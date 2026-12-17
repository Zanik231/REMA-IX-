"""Shared field validators used by request schemas."""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BeforeValidator,
    EmailStr,
    StringConstraints,
)
from pydantic.alias_generators import to_camel

# Local part: Latin letters, digits, and .-_+
# Domain: Latin letters, digits, hyphens, separated by dots, valid TLD
EMAIL_LOCAL_RE = re.compile(r"^[A-Za-z0-9._+-]+$")
EMAIL_DOMAIN_LABEL_RE = re.compile(r"^[A-Za-z0-9-]+$")
EMAIL_TLD_RE = re.compile(r"^(?:[A-Za-z]{2,}|xn--[A-Za-z0-9-]{2,})$")
EMAIL_PATTERN = r"^[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:[A-Za-z]{2,}|xn--[A-Za-z0-9-]{2,})$"

# Latin/Cyrillic letters (including ё/Ё), digits, spaces and allowed punctuation.
FULL_NAME_PATTERN = r"^[A-Za-zА-Яа-яЁё0-9 !#%&'*+\-/=?_~.,]+$"

# Password: Latin, Cyrillic (including ё/Ё), digits 0-9, and special chars:
# ! # $ % & ' * + - / = ? ^ _ ` { | } ~
PASSWORD_ALLOWED_RE = re.compile(r"^[A-Za-zА-Яа-яЁё0-9!#$%&'*+\-/=?^_`{|}~.]+$")
PASSWORD_UPPER_RE = re.compile(r"[A-ZА-ЯЁ]")
PASSWORD_LOWER_RE = re.compile(r"[a-zа-яё]")
PASSWORD_DIGIT_RE = re.compile(r"[0-9]")
PASSWORD_SPECIAL_RE = re.compile(r"[!#$%&'*+\-/=?^_`{|}~.]")
PASSWORD_REPEAT_RE = re.compile(r"(.)\1{3,}")

PASSWORD_SEQUENCES = (
    "01234567890",
    "abcdefghijklmnopqrstuvwxyz",
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    "абвгдежзийклмнопрстуфхцчшщъыьэюя",
    "qwertyuiop",
    "asdfghjkl",
    "zxcvbnm",
    "йцукенгшщзхъ",
    "фывапролджэ",
    "ячсмитьбю",
)

COMMON_WEAK_WORDS = {
    "password", "passw0rd", "pass", "qwerty", "qazwsx", "admin",
    "administrator", "welcome", "letmein", "iloveyou", "monkey", "dragon",
    "master", "football", "baseball", "sunshine", "princess", "shadow",
    "superman", "michael", "charlie", "donald", "trustno1", "freedom",
    "whatever", "secret", "access", "login", "user", "root", "test", "demo",
    "oracle", "support", "manager", "company", "landscope", "ocenshik",
    "пароль", "йцукен", "фывапр", "ячсмит", "привет", "любовь", "солнце",
    "счастье", "дракон", "админ", "пользователь", "работа", "россия",
    "москва", "томск", "оценка", "оценщик", "parol", "privet", "lyubov",
    "rossiya", "moskva",
}
LEET_TRANS = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s",
})


def _has_sequence(lower_pw: str) -> bool:
    if len(lower_pw) < 4:
        return False
    for seq in PASSWORD_SEQUENCES:
        rev = seq[::-1]
        for i in range(len(lower_pw) - 3):
            chunk = lower_pw[i : i + 4]
            if chunk in seq or chunk in rev:
                return True
    return False


def _is_dictionary_weak(lower_pw: str) -> bool:
    leet = lower_pw.translate(LEET_TRANS)
    letters_only = re.sub(r"[^a-zа-яё]", "", leet)
    if letters_only in COMMON_WEAK_WORDS:
        return True
    for word in COMMON_WEAK_WORDS:
        if len(word) >= 5 and (word in lower_pw or word in letters_only):
            return True
    return False


def validate_password_not_personal(
    password: str,
    email: str | None = None,
    full_name: str | None = None,
) -> str | None:
    lower_pw = password.lower()
    tokens: set[str] = set()
    if email and "@" in email:
        local = email.strip().lower().split("@", 1)[0]
        if len(local) >= 3:
            tokens.add(local)
        for part in re.split(r"[._+\-]+", local):
            if len(part) >= 3:
                tokens.add(part)
    if full_name:
        cleaned_name = full_name.strip().lower()
        if cleaned_name and cleaned_name != "user":
            compact = re.sub(r"\s+", "", cleaned_name)
            if len(compact) >= 3:
                tokens.add(compact)
            for part in re.split(r"[\s!#%&'*+\-/=?^_`{|}~.,]+", cleaned_name):
                if len(part) >= 3:
                    tokens.add(part)
    for tok in tokens:
        if tok in lower_pw:
            return "Пароль не должен содержать ваш email или имя."
    return None

MAX_EMAIL_LENGTH = 255
MAX_FULL_NAME_LENGTH = 255
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 72
MAX_ID = 99_999_999


def normalize_email(value: str) -> str:
    return value.strip().lower()


def prepare_and_validate_email(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    cleaned = value.strip().lower()
    if not cleaned:
        raise ValueError("Введите почту.")
    if len(cleaned) > MAX_EMAIL_LENGTH:
        raise ValueError("Почта слишком длинная (максимум 255 символов).")
    if cleaned.count("@") != 1:
        raise ValueError("Введите корректную почту, например name@domain.ru.")
    local, domain = cleaned.split("@", 1)
    if (
        not local
        or len(local) > 64
        or not EMAIL_LOCAL_RE.fullmatch(local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
    ):
        raise ValueError("Некорректная почта. Проверьте адрес до символа @.")
    labels = domain.split(".")
    if (
        len(labels) < 2
        or any(
            not lbl
            or not EMAIL_DOMAIN_LABEL_RE.fullmatch(lbl)
            or lbl.startswith("-")
            or lbl.endswith("-")
            for lbl in labels
        )
        or not EMAIL_TLD_RE.fullmatch(labels[-1])
    ):
        raise ValueError("Введите корректную почту, например name@domain.ru.")
    return cleaned


def normalize_full_name(value: Any) -> Any:
    if value is None:
        return "user"
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped:
        raise ValueError("Имя не может состоять только из пробелов.")
    return stripped


def validate_login_password(value: str) -> str:
    if not value:
        raise ValueError("Введите пароль.")
    if not value.strip():
        raise ValueError("Пароль не может состоять из пробелов.")
    if len(value.encode("utf-8")) > MAX_PASSWORD_LENGTH:
        raise ValueError("Пароль слишком длинный.")
    return value


def validate_current_password(value: str) -> str:
    if not value:
        raise ValueError("Введите текущий пароль.")
    if not value.strip():
        raise ValueError("Текущий пароль не может состоять из пробелов.")
    if len(value.encode("utf-8")) > MAX_PASSWORD_LENGTH:
        raise ValueError("Текущий пароль слишком длинный.")
    return value


def validate_password(value: str) -> str:
    if not value:
        raise ValueError("Введите пароль.")
    if not value.strip():
        raise ValueError("Пароль не может состоять только из пробелов.")
    if len(value) < MIN_PASSWORD_LENGTH:
        raise ValueError("Пароль должен быть не короче 8 символов.")
    if len(value.encode("utf-8")) > MAX_PASSWORD_LENGTH:
        raise ValueError("Пароль слишком длинный.")
    if not PASSWORD_ALLOWED_RE.fullmatch(value):
        raise ValueError("Пароль содержит недопустимые символы или пробелы.")
    if not PASSWORD_UPPER_RE.search(value):
        raise ValueError("Добавьте в пароль хотя бы одну заглавную букву.")
    if not PASSWORD_LOWER_RE.search(value):
        raise ValueError("Добавьте в пароль хотя бы одну строчную букву.")
    if not PASSWORD_DIGIT_RE.search(value):
        raise ValueError("Добавьте в пароль хотя бы одну цифру.")
    if not PASSWORD_SPECIAL_RE.search(value):
        raise ValueError("Добавьте в пароль хотя бы один спецсимвол (например: ! . # $ % & * - _).")
    lower_pw = value.lower()
    if PASSWORD_REPEAT_RE.search(lower_pw):
        raise ValueError("Не используйте 4 и более одинаковых символов подряд.")
    if _has_sequence(lower_pw):
        raise ValueError("Избегайте простых последовательностей вроде 1234, abcd или qwerty.")
    if _is_dictionary_weak(lower_pw):
        raise ValueError("Этот пароль слишком простой или словарный. Придумайте более надёжный.")
    return value


NormalizedEmail = Annotated[
    EmailStr,
    BeforeValidator(prepare_and_validate_email),
]

FullName = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_FULL_NAME_LENGTH,
        pattern=FULL_NAME_PATTERN,
    ),
    BeforeValidator(normalize_full_name),
]

LoginPassword = Annotated[
    str,
    AfterValidator(validate_login_password),
]

CurrentPassword = Annotated[
    str,
    AfterValidator(validate_current_password),
]

Password = Annotated[
    str,
    AfterValidator(validate_password),
]

__all__ = [
    "MAX_ID",
    "CurrentPassword",
    "LoginPassword",
    "FullName",
    "NormalizedEmail",
    "Password",
    "normalize_email",
    "to_camel",
    "validate_password_not_personal",
]
