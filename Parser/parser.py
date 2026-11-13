"""Совместимый запуск: python parser.py; основной код — rema_parser/."""
import sys
from rema_parser.cli import main

if __name__ == "__main__":
    sys.exit(main() or 0)
