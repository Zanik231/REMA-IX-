"""Shared field validators used by request schemas."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BeforeValidator,
    EmailStr,
    StringConstraints,
)
from pydantic.alias_generators import to_camel

# Deliberately strict: local part, domain label(s), at least one dot in the
# domain. EmailStr adds RFC-level checks on top of this pattern.
EMAIL_PATTERN = r"^[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$"

# Latin/Cyrillic letters (including ё/Ё), digits, spaces and the punctuation
# the product allows in display names.
FULL_NAME_PATTERN = r"^[A-Za-zА-Яа-яЁё0-9 !#%&'*+\-/=?_~.,]+$"

MAX_EMAIL_LENGTH = 255
MAX_FULL_NAME_LENGTH = 255
MIN_PASSWORD_LENGTH = 6
MAX_PASSWORD_LENGTH = 72
MAX_ID = 99_999_999


def normalize_email(value: str) -> str:
    return value.strip().lower()


def normalize_full_name(value: Any) -> Any:
    if value is None:
        return "user"
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped:
        raise ValueError("Имя не может состоять только из пробелов.")
    return stripped


def validate_password(value: str) -> str:
    if not value.strip():
        raise ValueError("Пароль не может состоять только из пробелов.")
    if len(value.encode("utf-8")) > MAX_PASSWORD_LENGTH:
        raise ValueError("Пароль не должен превышать 72 байта UTF-8.")
    return value


NormalizedEmail = Annotated[
    EmailStr,
    StringConstraints(max_length=MAX_EMAIL_LENGTH, pattern=EMAIL_PATTERN),
    AfterValidator(normalize_email),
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

Password = Annotated[
    str,
    StringConstraints(
        min_length=MIN_PASSWORD_LENGTH,
        max_length=MAX_PASSWORD_LENGTH,
    ),
    AfterValidator(validate_password),
]

__all__ = [
    "MAX_ID",
    "FullName",
    "NormalizedEmail",
    "Password",
    "normalize_email",
    "to_camel",
]
