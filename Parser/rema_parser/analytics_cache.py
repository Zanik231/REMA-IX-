"""Пересчёт по зависимостям. Кэш можно удалить между запусками."""
from hashlib import sha256
import json
from pathlib import Path

from .collection_progress import write_json_atomic


def fingerprint(data):
    return sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class Results:
    """Сохраняем только результаты текущего снимка. Повреждение не останавливает расчёт."""
    def __init__(self, directory, name, version):
        self.path = Path(directory)/(name+".json") if directory else None
        self.version = version
        self.previous = {}
        self.current = {}
        self.hits = 0
        if self.path:
            try:
                if self.path.stat().st_size <= 32*1024**2:
                    data = json.loads(self.path.read_bytes())
                    if (data.get("version")==version and isinstance(data.get("results"), dict)
                            and data.get("digest")==fingerprint(data["results"])):
                        self.previous = data["results"]
            except (ValueError,TypeError,AttributeError,OSError,RecursionError):
                pass

    def lookup(self, key, revision):
        old = self.previous.get(str(key))
        if isinstance(old,list) and len(old)==2 and old[0]==revision:
            self.hits += 1
            self.current[str(key)] = old
            return old[1]

    def put(self, key, revision, result):
        self.current[str(key)] = [revision, result]

    def commit(self):
        if self.path and self.previous != self.current:
            try:
                write_json_atomic(self.path,dict(version=self.version,results=self.current,
                                                digest=fingerprint(self.current)))
            except (OSError,ValueError,TypeError,RecursionError):
                print("[Аналитика] Кэш недоступен. Результат сохранён в самом отчёте.")
        return dict(reused=self.hits,computed=len(self.current)-self.hits)


class PriceResults(Results):
    def __init__(self, directory):
        super().__init__(directory,"valuation-cache",1)
        self.segments = {}

    def peers(self, rows):
        # Одинаковое старение всех карточек не меняет порядок при равной близости.
        # Словари живут в offers до конца расчёта. В хранилище записывается только хеш.
        if id(rows) not in self.segments:
            ordered = sorted(rows.items(), key=lambda p:(p[1].get("hours",0),p[1]["id"]))
            self.segments[id(rows)] = fingerprint([
                (g,r["id"],r.get("street"),r["area"],r["unit"]) for g,r in ordered])
        return self.segments[id(rows)]

    def prices(self, row, own, rent, priced, calculate):
        if self.path is None:
            calculate(row,own,rent)
            return
        revision = fingerprint([row["id"],row.get("grp"),row["op"],row.get("street"),row["area"],
                                priced,row.get("unit"),self.peers(own),
                                self.peers(rent) if priced and row["op"]=="sale" else None])
        result = self.lookup(row["id"],revision)
        if result is None:
            calculate(row,own,rent)
            self.put(row["id"],revision,{k:row[k] for k in ("estimate","income") if k in row})
        else:
            row.update(result)
