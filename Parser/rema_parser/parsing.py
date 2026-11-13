"""Совместимый импорт парсера ru09 для старых скриптов."""
import sys

from . import ru09

sys.modules[__name__] = ru09
