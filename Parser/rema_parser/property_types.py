"""Единый справочник типов; неизвестные и земельные категории сохраняются."""
import json
from pathlib import Path


def type_key(value):
    return " ".join(str(value or "").split()).casefold().replace("ё", "е")


PROPERTY_TYPES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
OBJECT_TYPES = {type_key(alias): item["name"] for item in PROPERTY_TYPES
                for alias in [item["name"], *item["aliases"]]}


def normalize_object_type(value, object_view=None):
    value = " ".join(str(value or "").split())
    if type_key(object_view) == "земля":
        return value or None
    return OBJECT_TYPES.get(type_key(value), value or None)
