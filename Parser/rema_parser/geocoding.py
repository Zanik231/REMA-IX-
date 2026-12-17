"""Geoapify: заполнение координат адресов, без перезаписи известных точек."""
import os
import time
from contextlib import closing
from pathlib import Path

import requests

from .database import ensure_address_coordinates
from .records import to_float

ENDPOINT = 'https://api.geoapify.com/v1/geocode/search'
ATTRIBUTION = ('Geocoding by Geoapify — https://www.geoapify.com/; '
               '© OpenStreetMap contributors — https://www.openstreetmap.org/copyright')

# Одно и то же выражение используется для выбора адреса и проверки после HTTP.
ADDRESS_QUERY = """
    SELECT a.id_address, a.house_number, a.latitude, a.longitude,
           concat_ws(', ', 'Россия', btrim(r.name), btrim(s.name),
                     btrim(a.street), btrim(a.house_number)) AS query,
           a.geocode_query, a.geocode_status, r.name, s.name, a.street
    FROM address a
    JOIN settlement s USING (id_settlement)
    JOIN district_or_okrug d USING (id_district_or_okrug)
    JOIN region r USING (id_region)
"""


def ensure_geocoding(conn):
    ensure_address_coordinates(conn)
    with conn, conn.cursor() as cur:
        migration = Path(__file__).resolve().parents[1] / 'sql/add_address_geocoding.sql'
        cur.execute(migration.read_text(encoding='utf-8'))


def _house(value):
    return ''.join(str(value or '').split()).casefold().replace('ё', 'е')


def _name(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split()).strip(" .")


def _street(value):
    words = _name(value).split()
    markers = {"улица", "ул", "переулок", "пер", "проспект", "пр-т", "пр-кт"}
    if words and words[0].rstrip(".") in markers:
        words.pop(0)
    if words and words[-1].rstrip(".") in markers:
        words.pop()
    return " ".join(words)


def _matches_address(result, expected):
    # Высокая оценка Geoapify возможна и для одноимённой улицы в другом регионе.
    region, settlement, street = map(_name, expected)
    for prefix in ("г.", "с.", "д.", "пос.", "рп.", "пгт.", "город ", "село ", "деревня "):
        if settlement.startswith(prefix):
            settlement = settlement[len(prefix):].strip()
            break
    same_region = _name(result.get("state")) == region
    if region == "томская область" and result.get("iso3166_2"):
        same_region = result["iso3166_2"] == "RU-TOM"
    return (same_region and bool(settlement) and settlement == _name(result.get("city"))
            and bool(_street(street)) and _street(street) == _street(result.get("street")))


def classify(payload, house_number, *, expected=None):
    """Только уверенный результат для нужного дома можно использовать для расстояния."""
    if not isinstance(payload, dict) or not isinstance(payload.get('results'), list):
        raise ValueError('Геокодер вернул некорректный JSON: нет results')
    results = payload['results']
    if not results:
        return 'not_found', None
    matches = []
    for result in results:
        if not isinstance(result, dict):
            raise ValueError('Некорректный результат геокодера')
        rank = result.get('rank') or {}
        if not isinstance(rank, dict):
            raise ValueError('Некорректная оценка уверенности геокодера')
        lat, lon = to_float(result.get('lat')), to_float(result.get('lon'))
        confidence = to_float(rank.get('confidence'))
        building = to_float(rank.get('confidence_building_level'))
        # Не все источники возвращают отдельную оценку здания.
        # Для полного совпадения дополнительно проверяем оценки города и улицы.
        building_ok = building is not None and building >= 0.95
        if building is None and rank.get('match_type') == 'full_match':
            city = to_float(rank.get('confidence_city_level'))
            street = to_float(rank.get('confidence_street_level'))
            building_ok = city is not None and city >= 0.95 and street is not None and street >= 0.95
        if (result.get('country_code') == 'ru'
                and result.get('result_type') == 'building'
                and _house(result.get('housenumber')) == _house(house_number)
                and (expected is None or _matches_address(result, expected))
                and confidence is not None and confidence >= 0.95
                and building_ok
                and lat is not None and lon is not None
                and -90 <= lat <= 90 and -180 <= lon <= 180):
            matches.append((lat, lon))
    # Несколько разных домов с одинаковым номером требуют проверки человеком.
    if len(set(matches)) == 1:
        return 'confirmed', matches[0]
    return 'review', None


class Geoapify:
    def __init__(self, session, api_key):
        if not api_key or not api_key.strip():
            raise ValueError('Задайте REMA_GEOAPIFY_API_KEY в config/rema_config.bat')
        self.session, self.api_key = session, api_key.strip()
        self.last_request = None

    def search(self, query):
        # Последовательные запросы: не более одного в секунду, включая ошибки.
        if self.last_request is not None:
            time.sleep(max(0, 1.1 - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        try:
            response = self.session.get(ENDPOINT, params={
                'text': query, 'format': 'json', 'lang': 'ru',
                'filter': 'countrycode:ru', 'limit': 3, 'apiKey': self.api_key,
            }, headers={'User-Agent': 'REMA-Geocoding/1.0'}, timeout=(5, 20))
        except requests.RequestException:
            # Исключения requests могут содержать URL с ключом: не выводим их.
            raise ValueError('Не удалось связаться с Geoapify; повторите запуск позже') from None
        if response.status_code != 200:
            raise ValueError(f'Geoapify: HTTP {response.status_code}; проверьте ключ и лимит тарифа')
        try:
            return response.json()
        except ValueError:
            raise ValueError('Geoapify вернул ответ, отличный от JSON') from None


def geocode_addresses(config, limit=100):
    import psycopg2
    from psycopg2.extras import Json

    if limit < 1 or limit > 3000:
        raise ValueError('Лимит геокодирования должен быть от 1 до 3000 адресов')
    with requests.Session() as session:
        client = Geoapify(session, os.getenv('REMA_GEOAPIFY_API_KEY'))
        with closing(psycopg2.connect(**config)) as conn:
            ensure_geocoding(conn)
            # Межпроцессная блокировка на всё время запуска: не допускаем две очереди.
            with conn, conn.cursor() as cur:
                cur.execute('SELECT pg_try_advisory_lock(742319, 1)')
                if not cur.fetchone()[0]:
                    raise ValueError('Геокодирование уже запущено для этой базы')
            with conn, conn.cursor() as cur:
                cur.execute('SELECT * FROM (' + ADDRESS_QUERY + """
                    WHERE a.latitude IS NULL AND a.longitude IS NULL
                      AND NULLIF(btrim(a.street), '') IS NOT NULL
                      AND NULLIF(btrim(a.house_number), '') IS NOT NULL
                      AND btrim(s.name) NOT IN ('', 'Не указан')
                      AND btrim(r.name) NOT IN ('', 'Не указан')
                    ) candidates WHERE geocode_query IS DISTINCT FROM query
                        OR geocode_status IS NULL
                    ORDER BY id_address LIMIT %s
                """, (limit,))
                candidates = cur.fetchall()
            print('[Геокодер] ' + ATTRIBUTION)
            stats = {'confirmed': 0, 'review': 0, 'not_found': 0, 'skipped': 0, 'requests': 0}
            for id_address, house, _, _, query, _, _, region, settlement, street in candidates:
                # Кэш используется и для одинаковых адресов с разными ID.
                with conn, conn.cursor() as cur:
                    cur.execute("SELECT geocode_result FROM address WHERE geocode_query=%s "
                                "AND geocode_status IS NOT NULL AND geocode_result IS NOT NULL "
                                "ORDER BY geocoded_at DESC LIMIT 1", (query,))
                    cached = cur.fetchone()
                payload = cached[0]['response'] if cached else client.search(query)
                stats['requests'] += int(not cached)
                status, point = classify(payload, house, expected=(region, settlement, street))
                with conn, conn.cursor() as cur:
                    cur.execute(ADDRESS_QUERY + ' WHERE a.id_address=%s FOR UPDATE OF a', (id_address,))
                    current = cur.fetchone()
                    if (not current or current[2] is not None or current[3] is not None
                            or current[4] != query):
                        stats['skipped'] += 1
                        continue
                    metadata = {'provider': 'geoapify', 'attribution': ATTRIBUTION, 'response': payload}
                    cur.execute('UPDATE address SET geocode_query=%s, geocode_status=%s, '
                                'geocode_result=%s, geocoded_at=clock_timestamp() WHERE id_address=%s',
                                (query, status, Json(metadata), id_address))
                    if point:
                        cur.execute('UPDATE address SET latitude=%s, longitude=%s WHERE id_address=%s',
                                    (*point, id_address))
                        # Каталог пока читает координаты паспорта. Полные известные точки сохраняем.
                        cur.execute('UPDATE object_profile SET latitude=%s, longitude=%s '
                                    'WHERE id_address=%s AND latitude IS NULL AND longitude IS NULL',
                                    (*point, id_address))
                stats[status] += 1
                print(f'[Геокодер] Адрес {id_address}: {status}')
            print(f'[Геокодер] Готово: {stats}')
    return 0
