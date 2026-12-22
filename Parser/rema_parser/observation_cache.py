"""Пересчитываем локальные признаки только после изменения входа или алгоритма."""
from collections import defaultdict
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from .collection_progress import write_json_atomic


def _validated(observations):
    from .property_insights import AMENITIES, MEASUREMENTS, STATES
    if not isinstance(observations,dict):
        return False
    for field,items in observations.items():
        if not isinstance(items,list) or not 1<=len(items)<=20:
            return False
        for item in items:
            if not isinstance(item,(list,tuple)) or len(item)!=2:
                return False
            source,value = item
            if source not in ("характеристики","описание","заголовок"):
                return False
            if field in MEASUREMENTS:
                if type(value) not in (int,float) or not -1e10<value<1e10 or not isfinite(value):
                    return False
            elif field in AMENITIES:
                if type(value) is not bool:
                    return False
            elif field not in STATES or type(value) is not str or value not in STATES[field]:
                return False
    return True


class ObservationCache:
    def __init__(self, directory):
        self.path = Path(directory)/"description-signals.json" if directory is not None else None
        self.entries = {}
        self.prior = {}
        self.hits = 0
        if not self.path:
            return
        try:
            self.version = sha256(b"1" + Path(__file__).with_name("property_insights.py").read_bytes()
                                  + Path(__file__).with_name("renovation.py").read_bytes()).hexdigest()
        except OSError:
            self.path = None
            return
        try:
            if self.path.is_symlink() or self.path.stat().st_size>64*1024**2:
                return
            data = json.loads(self.path.read_bytes())
            if (isinstance(data,dict) and data.get("version")==self.version
                    and isinstance(data.get("entries"),dict)):
                self.prior = data["entries"]
        except (OSError,ValueError,RecursionError):
            pass

    def describe(self, extract, row, description, renovation):
        from .property_insights import MEASUREMENTS
        if not self.path:
            return extract(row,description,renovation)
        signature = [description,renovation,row.get("title"),row.get("entrance"),
                     *[row.get(k) for k in MEASUREMENTS]]
        key = sha256(json.dumps(signature,ensure_ascii=False).encode()).hexdigest()
        obs = self.entries.get(key,self.prior.get(key))
        if _validated(obs):
            self.hits += 1
        else:
            obs = extract(row,description,renovation)
        self.entries[key] = obs
        # Сверка с фотографиями добавляет свои наблюдения только в текущую карточку.
        return defaultdict(list,{k:[tuple(v) for v in group] for k,group in obs.items()})

    def commit(self):
        if not self.path:
            return
        print(f"[Описание] Повторно использовано разборов {self.hits}.")
        if self.entries == self.prior:
            return
        try:
            write_json_atomic(self.path,dict(version=self.version,entries=self.entries))
        except OSError:
            print("[Описание] Не удалось сохранить признаки. Следующий обход повторит разбор.")
