"""Общий разбор явно указанных условий НДС и причин отсутствия результата."""
import logging
import os
import json
from contextlib import ExitStack, contextmanager
from uuid import uuid4

from .collection_output import detail
from .records import STATUS_FOUND, now_dt, without_vat_rate
from .settings import PROJECT_ROOT

log = logging.getLogger(__name__)
# Не отправляем фрагменты объявлений в stderr через logging.lastResort.
# Для разбора спорных случаев есть JSONL и явная подписка на этот логгер.
log.addHandler(logging.NullHandler())
log.propagate = False


@contextmanager
def collection_vat_audit(source, log_path=None):
    """Потоковый отчёт основного сбора, включая запуск без --export."""
    base = PROJECT_ROOT / log_path if log_path else PROJECT_ROOT / (os.getenv("REMA_LOG_DIR") or "logs") / (
        "collect_" + now_dt().strftime("%Y-%m-%d_%H-%M-%S") + ".log")
    path = base.with_name(f"{base.stem}.{source}.{uuid4().hex[:8]}.vat.jsonl")
    counts = {"с НДС": 0, "НДС не включён/не облагается": 0, "не определён": 0, "карточка не получена": 0}
    # При паузе до первой карточки нет данных для отчёта.
    with ExitStack() as stack:
        stream = None

        def write(record):
            nonlocal stream
            if stream is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                stream = stack.enter_context(path.open("x", encoding="utf-8"))
                detail(f"[{source}/НДС] Отчёт: {path}")
            found = record.get("check_status") == STATUS_FOUND
            value = record.get("has_nds") if found else None
            category = ("карточка не получена" if not found else "с НДС" if value is True
                        else "НДС не включён/не облагается" if value is False else "не определён")
            counts[category] += 1
            row = {"source": record.get("source"), "id": record.get("external_id"),
                   "url": record.get("url"), "has_nds": value,
                   "check_status": record.get("check_status"), "notes": record.get("notes", []),
                   "diagnostic": record.get("vat_diagnostic", {"status": "not_checked",
                       "reason": "Разбор НДС не выполнен; проверьте статус и сообщения загрузки карточки"})}
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
        try:
            yield write
        finally:
            if stream is not None:
                detail(f"[{source}/НДС] Итог: " + "; ".join(f"{key}: {count}" for key, count in counts.items()))


def _words(value):
    text = without_vat_rate(str(value or "").casefold()).replace("ё", "е").replace("+", " + ")
    return " ".join("".join(char if char.isalnum() or char == "+" else " " for char in text).split())


def _vat_phrases():
    negative = ["без ндс", "без учета ндс", "не облагается ндс", "ндс не облагается",
                "ндс не предусмотрен", "ндс сверху", "ндс дополнительно", "ндс отдельно",
                "ндс оплачивается отдельно", "ндс уплачивается отдельно", "плюс ндс",
                "+ ндс", "ндс нет", "ндс не входит"]
    positive = ["с ндс", "с учетом ндс", "в том числе ндс", "в т ч ндс", "в тч ндс"]
    for form in ("включает", "включают", "включает в себя", "включают в себя", "включая"):
        negative.append(f"не {form} ндс")
        positive.append(f"{form} ндс")
    for amount in ("стоимость", "цену", "арендную плату", "арендную ставку"):
        negative.extend((f"ндс в {amount} не входит", f"ндс в {amount} не включен"))
        positive.extend((f"ндс входит в {amount}", f"ндс в {amount} входит"))
    for form in ("включен", "включена", "включено", "включены", "включается"):
        negative.extend((f"ндс не {form}", f"не {form} ндс"))
        positive.extend((f"ндс {form}", f"{form} ндс"))
    return (tuple(f" {phrase} " for phrase in sorted(negative, key=len, reverse=True)),
            tuple(f" {phrase} " for phrase in positive))


_NEGATIVE, _POSITIVE = _vat_phrases()


def _vat_values(value, *, labeled):
    """Сохраняем оба признака при конфликте, чтобы не брать менее надёжный источник."""
    if isinstance(value, bool):
        return {value}
    text = _words(value)
    if labeled and text in ("included", "notincluded", "usn", "усн", "да", "нет",
                             "включен", "не включен", "включен в стоимость"):
        return {text in ("included", "да", "включен", "включен в стоимость")}
    remaining = " " + text + " "
    if " ндс " not in remaining or " не с ндс " in remaining or " не без ндс " in remaining:
        return set()
    conditional = ("возмож", "можно", "готовы", "работаем", "работа", "вариант")
    for fragment in str(value or "").replace(";", ".").replace("!", ".").replace("?", ".").split("."):
        words = _words(fragment).replace("возможен торг", "").replace("торг возможен", "").split()
        if "ндс" in words and any(word.startswith(conditional) for word in words):
            return set()
    values = set()
    # Сначала длинные отрицания: их короткие части не должны стать положительными.
    for phrase in _NEGATIVE:
        if phrase in remaining:
            values.add(False)
            remaining = remaining.replace(phrase, " ")
    if any(phrase in remaining for phrase in _POSITIVE):
        values.add(True)
    return values


def parse_vat(value, *, labeled=False):
    """True — включён в цену, False — не включён/не облагается, None — неизвестно."""
    values = _vat_values(value, labeled=labeled)
    return next(iter(values)) if len(values) == 1 else None


def apply_vat(record, explicit=(), price_text=None, *, restricted=False):
    """Приоритет: поля карточки, ценовой блок, затем явная фраза в описании.

    Каждая неизвестная запись оставляет причину в notes и отчёте с URL.
    """
    candidates = [(name, value, True) for name, value in explicit if value is not None]
    fields = [item for item in candidates if item[0] not in ("vatType", "vatIncluded", "has_nds")]
    structured = [item for item in candidates if item not in fields]
    known = record.get("has_nds")
    if isinstance(known, bool):
        structured.append(("structured", known, True))
    tiers = (fields, structured, [("price", price_text, False)],
             [("description", record.get("description"), False)])
    evidence = []
    status = "not_specified"
    for tier in tiers:
        parsed = []
        for name, raw, labeled in tier:
            if raw is None or raw == "":
                continue
            if not labeled and "ндс" not in str(raw).casefold():
                continue
            signals = _vat_values(raw, labeled=labeled)
            rent_context = (name == "description" and record.get("operation_kind") == "sale"
                            and any(word.startswith("аренд") or word in ("мап", "ап")
                                    for word in _words(raw).split()))
            if rent_context:
                signals = set()
            if labeled or "ндс" in _words(raw).split():
                original = str(raw)
                position = original.casefold().find("ндс")
                start = max(0, position - 180)
                item = {"source": name, "text": original[start:start + 500]}
                if rent_context:
                    item["reason"] = "НДС в описании продажи может относиться к аренде; требуется явное условие цены продажи"
                evidence.append(item)
            parsed.extend((name, value) for value in signals)
        values = {value for _, value in parsed}
        if len(values) > 1:
            status = "conflict"
            break
        if values:
            record["has_nds"] = parsed[0][1]
            record["vat_diagnostic"] = {"status": "parsed", "source": parsed[0][0], "evidence": evidence}
            return
    else:
        status = "unrecognized" if evidence else "access_restricted" if restricted else "not_specified"
    record["has_nds"] = None
    reasons = {
        "conflict": "противоречащие условия НДС",
        "unrecognized": "условия НДС найдены, но формулировка не распознана или неоднозначна",
        "access_restricted": "часть карточки скрыта авторизацией; НДС в доступных данных отсутствует",
        "not_specified": "НДС не указан в полученных полях, цене и описании карточки",
    }
    record["vat_diagnostic"] = {"status": status, "reason": reasons[status], "evidence": evidence}
    note = "НДС: " + reasons[status]
    if note not in record.setdefault("notes", []):
        record["notes"].append(note)
        log_missing_vat(record)


def log_missing_vat(record):
    diagnostic = record.get("vat_diagnostic", {})
    if diagnostic.get("status") not in (None, "parsed") and record.get("url"):
        # Отсутствие НДС в исходных данных штатно. Подробности есть в JSONL.
        write = log.info if diagnostic["status"] == "not_specified" else log.warning
        write("НДС: %s [%s %s] %s; %s", diagnostic["reason"], record.get("source"),
              record.get("external_id"), record["url"], diagnostic.get("evidence"))
