"""Ограниченный набор обезличенных HTML-примеров для проверки после обновления кода."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock

from .collection_plan import NAMES, read, save
from .records import STATUS_FOUND, STATUS_FAILED, TOMSK_TIMEZONE, area_unit_code, now_dt, split_address
from .release_check import build_id

FIELDS = ("price","area_m2","price_basis","rent_period","source_price_per_m2")
MAX_CASES = 240

# В файле остаётся лишь вид адреса. Все названия, номера и буквы заменены.
_ADDRESS = {
    "slash": ("ул. Примерная 18/3", "18/3"),
    "letter": ("ул. Примерная 18а", "18а"),
    "building": ("ул. Примерная 18, стр. 1", "18 стр. 1"),
    "block": ("ул. Примерная 18, корп. 2", "18 корп. 2"),
    "locality": ("с. Вымышленное, ул. Примерная 18", "18"),
    "brackets": ("ул. Примерная 18 (центральный район)", "18"),
}


def _address_variant(row):
    address = (row.get("address_raw") or "").casefold()
    number = str(row.get("house_number") or "").casefold()
    full = address+" "+number
    if any(token in full for token in (" корп.", " корпус ", " корп ")):
        return "block"
    if any(token in full for token in (" стр.", " строение ", " стр ")):
        return "building"
    if "/" in number or any("/" in s and s[:1].isdecimal() for s in address.split()):
        return "slash"
    if number[-1:].isalpha() and number[:1].isdecimal():
        return "letter"
    if "(" in address and ")" in address:
        return "brackets"
    if "," in address and address.startswith(("с. ", "п. ", "д. ", "пос. ", "село ")):
        return "locality"


def _formats(row, operation):
    formats = set()
    if address := _address_variant(row):
        formats.add("address:"+address)
    unit = area_unit_code(row.get("area_unit_raw"))
    if unit in ("sotka", "hectare"):
        formats.add("area:"+unit)
    area = row.get("area_m2")
    if type(area) is float and not area.is_integer():
        formats.add("area:fraction")
    if row.get("price_basis") == "per_sqm":
        formats.add("price:per_sqm")
    if type(row.get("price")) is float and not row["price"].is_integer():
        formats.add("price:fraction")
    if row.get("source_price_per_m2"):
        formats.add("price:dual")
    if operation == "rent":
        if row.get("rent_period") == "year":
            formats.add("period:annual")
        if row.get("price") and not row.get("rent_period"):
            formats.add("period:unknown")
        if row.get("_rent_period_source") in ("conditions", "conditions_rate"):
            formats.add("period:conditions")
    return formats


def _fields(row):
    if not row or row.get("check_status", STATUS_FOUND)!=STATUS_FOUND:
        return {}
    return {k:row[k] for k in FIELDS if row.get(k) is not None}


def _parse(case):
    from .page_sample import parse
    fields = _fields(parse(case["source"],case["html"],case["kind"],case["operation"]))
    if variant := case.get("address_variant"):
        street, house = split_address(_ADDRESS[variant][0])
        fields.update(street=street, house=house)
    return fields


def _failure(error):
    reason = str(error).casefold()
    return next((field for key,field in (("площад","area_m2"),("цен","price"),("заголов","title"),
                                         ("ссыл","url"),("идентификатор","external_id")) if key in reason),"layout")


class Samples:
    """Без сохранения HTTP-ответов. С одного раздела за проход берём несколько разных примеров."""
    def __init__(self,folder,source):
        self.folder = folder/"parser-cases"
        self.source = source
        self.lock = Lock()
        self.taken = {}
        self.failures = {}
        self.errors = 0
        self.covered = set()
        self.controls = 0
        try:
            for file in sorted(self.folder.glob("*.json"))[:MAX_CASES]:
                if file.is_symlink() or file.stat().st_size > 131072:
                    continue
                case = read(file)
                if case.get("field") == "control":
                    self.controls += 1
                    if case.get("source") == self.source and isinstance(case.get("formats"), list):
                        for label in case["formats"]:
                            self.covered.add((str(case.get("kind")), str(case.get("operation")), str(label)))
        except OSError:
            self.errors += 1

    def observe(self,html,kind,operation,row,error=None):
        try:
            self._capture(html,kind,operation,row,error)
        except Exception:
            # Диагностика не должна останавливать загрузку карточек.
            self.errors += 1
            if self.errors == 1:
                print("[Разметка] Не удалось сохранить обезличенный пример.")

    def _capture(self,html,kind,operation,row,error):
        if row and row.get("check_status") not in (STATUS_FOUND,STATUS_FAILED):
            return
        if not row or row.get("check_status")==STATUS_FAILED:
            target = _failure(error or (row or {}).get("notes",[]))
        elif row.get("_price_state")=="parse_error":
            target = "price"
        elif not row.get("area_m2"):
            target = "area_m2"
        elif (row.get("_price_check") or {}).get("status")=="conflict":
            target = "price_check"
        else:
            target = "control"
        key = (kind,operation,target)
        formats = _formats(row, operation) if target == "control" else set()
        with self.lock:
            if target!="control":
                self.failures[key] = self.failures.get(key,0)+1
            else:
                fresh = sorted(f for f in formats if (kind,operation,f) not in self.covered)
                if self.controls >= (120 if fresh else 48):
                    return
                if fresh:
                    key = (kind, operation, fresh[0])
            if self.taken.get(key,0)>=(1 if target=="control" else 4):
                return
            self.taken[key] = self.taken.get(key,0)+1
        from .page_sample import extract
        minimal = extract(self.source,html,kind,operation)
        if not minimal or len(minimal.encode())>48000:
            return
        case = dict(source=self.source,kind=kind,operation=operation,field=target,html=minimal)
        if formats:
            case["formats"] = sorted(formats)
            if variant := _address_variant(row):
                case["address_variant"] = variant
        digest = sha256(json.dumps(case,sort_keys=True).encode()).hexdigest()[:24]
        path = self.folder/(digest+".json")
        if path.exists():
            return
        # Контрольный образец сравниваем с оригиналом и исключаем артефакты сокращения HTML.
        try:
            before = _parse(case)
        except Exception:
            before = {}
        original = _fields(row)
        expected = {k:v for k,v in original.items() if before.get(k)==v}
        if target=="control" and not {"price","area_m2"}<=expected.keys():
            return
        if target == "control":
            if variant := case.get("address_variant"):
                expected.update(street="Примерная", house=_ADDRESS[variant][1])
            if "period:unknown" in formats:
                if "rent_period" in before:
                    return
                expected["rent_period"] = None
            if row.get("rent_period") and "rent_period" not in expected:
                return
        case.update(expected=expected,parsed=bool(before))
        with self.lock:
            existing = list(self.folder.glob("*.json"))
            if len(existing)>=MAX_CASES:
                return
            if target == "control":
                if self.controls >= (120 if fresh else 48):
                    return
                self.covered.update((kind, operation, f) for f in formats)
                self.controls += 1
            save(path,case)


def replay(folder,*,force=False):
    """Проверяем прежние значения и восстановленные поля. Никаких запросов к сайтам или БД."""
    path = folder/"replay.json"
    previous = read(path)
    version = build_id()
    files = sorted((folder/"parser-cases").glob("*.json"))[:MAX_CASES]
    # Добавленные прошлым обходом примеры проходят проверку и без обновления кода.
    sample_set = sha256(json.dumps([f.name for f in files]).encode()).hexdigest()[:16]
    if not force and version==previous.get("version") and sample_set==previous.get("sample_set"):
        return previous
    results = []
    for file in files:
        if not file.is_file() or file.is_symlink() or file.stat().st_size>131072:
            continue
        case = read(file)
        if (case.get("source") not in NAMES or case.get("kind") not in ("land","commercial")
                or case.get("operation") not in ("sale","rent") or not isinstance(case.get("html"),str)
                or not isinstance(case.get("expected"),dict)):
            results.append(dict(case=file.stem,status="invalid"))
            continue
        try:
            fields = _parse(case)
        except Exception:
            fields = {}
        changed = [k for k,v in case["expected"].items() if fields.get(k)!=v]
        target = case.get("field")
        if changed or (case.get("parsed") and not fields):
            status = "regression"
        elif target=="control" or case.get("recovered"):
            status = "ok"
        elif target in ("area_m2","price") and fields.get(target) and target not in case["expected"]:
            status = "recovered"
            case["expected"][target] = fields[target]
            case.update(parsed=True,recovered=True)
            save(file,case)
        else:
            status = "review"
        results.append(dict(case=file.stem,source=case["source"],field=target,status=status,
                            changed=changed,values=fields))
    report = dict(version=version,sample_set=sample_set,updated=now_dt().astimezone(TOMSK_TIMEZONE).isoformat(),
                  total=len(results), regressions=sum(r["status"]=="regression" for r in results),
                  recovered=sum(r["status"]=="recovered" for r in results),cases=results)
    save(path,report)
    print(f"[Разметка] Проверено примеров {len(results)}, восстановлено полей {report['recovered']}, регрессий {report['regressions']}.")
    return report


def test_suite(folder):
    """Каждый образец становится отдельным тестом. Данные никогда не исполняются как код."""
    import unittest
    suite = unittest.TestSuite()
    for path in sorted((folder/"parser-cases").glob("*.json"))[:MAX_CASES]:
        def verify(path=path):
            test = unittest.TestCase()
            test.assertFalse(path.is_symlink())
            test.assertLessEqual(path.stat().st_size,131072)
            case = read(path)
            test.assertIn(case.get("source"),NAMES)
            test.assertIsInstance(case.get("expected"),dict)
            if not case.get("parsed") and not case["expected"]:
                raise unittest.SkipTest("Ждёт повторного разбора")
            fields = _parse(case)
            for key,expected in case["expected"].items():
                test.assertEqual(fields.get(key),expected,key)
            if "area_m2" in fields:
                test.assertGreater(fields["area_m2"],0)
            if "rent_period" in fields:
                test.assertIn(fields["rent_period"],("month","year"))
        verify.__name__ = "test_card_"+path.stem
        suite.addTest(unittest.FunctionTestCase(verify))
    return suite


def main():
    import os
    from .settings import PROJECT_ROOT
    parser = argparse.ArgumentParser(description="Повторно разобрать сохранённые примеры без сети и БД")
    parser.add_argument("--directory",type=Path,default=PROJECT_ROOT/(os.getenv("REMA_LOG_DIR") or "logs")/"market")
    parser.add_argument("--test",action="store_true",help="проверить сохранённые значения без обновления эталонов")
    args = parser.parse_args()
    if args.test:
        import unittest
        return int(not unittest.TextTestRunner().run(test_suite(args.directory)).wasSuccessful())
    report = replay(args.directory,force=True)
    return int(bool(report["regressions"] or any(r["status"]=="invalid" for r in report["cases"])))


if __name__=="__main__":
    raise SystemExit(main())
