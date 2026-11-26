"""Совместимый запуск: python parser.py; основной код — rema_parser/."""
import sys
from rema_parser.cli import main

if __name__ == "__main__":
    if main is None:
        print("Функция main из rema_parser.cli не найдена! Проверь целостность файлов!")
        sys.exit(-1)
    else:
        sys.exit(main())