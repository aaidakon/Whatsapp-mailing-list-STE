from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional

import phonenumbers
from phonenumbers import NumberParseException


class RowStatus(str, Enum):
    OK = "ok"
    INVALID_PHONE = "invalid_phone"
    EMPTY_MESSAGE = "empty_message"
    MISSING_PHONE = "missing_phone"


@dataclass(frozen=True)
class RecipientRow:
    row_index: int
    phone_raw: str
    message: str
    phone_e164: Optional[str] = None
    status: RowStatus = RowStatus.OK
    error: Optional[str] = None


def normalize_phone(raw: str, default_region: str = "KZ") -> tuple[Optional[str], Optional[str]]:
    """Проверяет номер и возвращает (E.164, сообщение об ошибке)."""
    if raw is None or not str(raw).strip():
        return None, "Номер телефона не указан"

    text = str(raw).strip()
    # Убираем пробелы, скобки, дефисы
    cleaned = re.sub(r"[\s\-().]", "", text)

    try:
        parsed = phonenumbers.parse(cleaned, default_region)
    except NumberParseException as exc:
        return None, f"Невалидный номер «{text}»: {exc}"

    if not phonenumbers.is_possible_number(parsed):
        return None, f"Номер «{text}» невозможен (неверная длина или формат)"

    if not phonenumbers.is_valid_number(parsed):
        return None, f"Номер «{text}» не прошёл проверку валидности"

    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164), None


def validate_row(row_index: int, phone_raw: str, message: str, default_region: str = "KZ") -> RecipientRow:
    if phone_raw is None or not str(phone_raw).strip():
        return RecipientRow(
            row_index=row_index,
            phone_raw=str(phone_raw or ""),
            message=str(message or ""),
            status=RowStatus.MISSING_PHONE,
            error="Пропущен номер телефона",
        )

    msg = str(message or "").strip()
    if not msg:
        return RecipientRow(
            row_index=row_index,
            phone_raw=str(phone_raw),
            message="",
            status=RowStatus.EMPTY_MESSAGE,
            error="Пустой текст сообщения",
        )

    e164, err = normalize_phone(str(phone_raw), default_region)
    if err:
        return RecipientRow(
            row_index=row_index,
            phone_raw=str(phone_raw),
            message=msg,
            status=RowStatus.INVALID_PHONE,
            error=err,
        )

    return RecipientRow(
        row_index=row_index,
        phone_raw=str(phone_raw),
        message=msg,
        phone_e164=e164,
        status=RowStatus.OK,
    )
