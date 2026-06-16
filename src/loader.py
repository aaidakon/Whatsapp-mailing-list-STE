from __future__ import annotations

from pathlib import Path
from typing import Iterable

import pandas as pd

from .validators import RecipientRow, validate_row

PHONE_ALIASES = ("phone", "номер", "телефон", "tel", "mobile", "whatsapp")
MESSAGE_ALIASES = ("message", "text", "сообщение", "текст", "msg", "body")


def _find_column(columns: Iterable[str], aliases: tuple[str, ...]) -> str | None:
    lowered = {c.lower().strip(): c for c in columns}
    for alias in aliases:
        if alias in lowered:
            return lowered[alias]
    return None


def load_recipients(path: Path, default_region: str = "KZ") -> tuple[list[RecipientRow], list[str]]:
    """Загружает таблицу CSV/XLSX и валидирует строки."""
    warnings: list[str] = []
    suffix = path.suffix.lower()

    if suffix == ".csv":
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
    elif suffix in (".xlsx", ".xls"):
        df = pd.read_excel(path, dtype=str, keep_default_na=False)
    else:
        raise ValueError(f"Неподдерживаемый формат файла: {suffix}. Используйте .csv или .xlsx")

    if df.empty:
        raise ValueError("Таблица пуста — нет строк для обработки")

    phone_col = _find_column(df.columns, PHONE_ALIASES)
    message_col = _find_column(df.columns, MESSAGE_ALIASES)

    if not phone_col:
        raise ValueError(
            f"Не найдена колонка с номером. Ожидаются: {', '.join(PHONE_ALIASES)}. "
            f"Найдены колонки: {list(df.columns)}"
        )
    if not message_col:
        raise ValueError(
            f"Не найдена колонка с текстом. Ожидаются: {', '.join(MESSAGE_ALIASES)}. "
            f"Найдены колонки: {list(df.columns)}"
        )

    rows: list[RecipientRow] = []
    for idx, record in df.iterrows():
        row_num = int(idx) + 2  # +1 header, +1 human-readable
        rows.append(
            validate_row(
                row_index=row_num,
                phone_raw=str(record.get(phone_col, "")),
                message=str(record.get(message_col, "")),
                default_region=default_region,
            )
        )

    ok_count = sum(1 for r in rows if r.status.value == "ok")
    if ok_count == 0:
        warnings.append("Ни одна строка не прошла валидацию — отправка невозможна")

    return rows, warnings
