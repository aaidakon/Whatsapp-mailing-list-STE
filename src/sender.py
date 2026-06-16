from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

from .validators import RecipientRow, RowStatus

logger = logging.getLogger(__name__)

LIVE_MAX_MESSAGES = 2
SEND_DELAY_SECONDS = 3.0
MAX_RETRIES = 3
RETRY_BACKOFF = 2.0
WWEBJS_TIMEOUT = int(os.environ.get("WWEBJS_TIMEOUT", "120"))


def _parse_node_error(stdout: str, stderr: str, returncode: int) -> str:
    """Извлекает читаемое сообщение из stdout/stderr Node-скрипта."""
    for raw in (stdout, stderr):
        if not raw:
            continue
        text = raw.strip()
        try:
            data = json.loads(text)
            if isinstance(data, dict) and data.get("error"):
                err = str(data["error"])
                if "Could not find Chrome" in err:
                    return (
                        "Chrome для Puppeteer не найден. Установите Google Chrome "
                        "или: cd node_sender && npm.cmd run setup-chrome"
                    )
                return err.split("\n")[0]
        except json.JSONDecodeError:
            pass
    combined = (stderr or stdout or f"Код выхода {returncode}").strip()
    if "Could not find Chrome" in combined:
        return (
            "Chrome для Puppeteer не найден. Установите Google Chrome "
            "или: cd node_sender && npm.cmd run setup-chrome"
        )
    return combined


class SendResult(str, Enum):
    SENT = "sent"
    SKIPPED = "skipped"
    FAILED = "failed"
    DRY_RUN = "dry_run"


@dataclass
class SendReport:
    row_index: int
    phone: str
    result: SendResult
    detail: str = ""


@dataclass
class CampaignReport:
    mode: str
    started_at: str
    finished_at: str = ""
    total: int = 0
    sent: int = 0
    skipped: int = 0
    failed: int = 0
    dry_run: int = 0
    entries: list[SendReport] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "summary": {
                "total": self.total,
                "sent": self.sent,
                "skipped": self.skipped,
                "failed": self.failed,
                "dry_run": self.dry_run,
            },
            "entries": [
                {
                    "row": e.row_index,
                    "phone": e.phone,
                    "result": e.result.value,
                    "detail": e.detail,
                }
                for e in self.entries
            ],
        }


class BaseSender(ABC):
    @abstractmethod
    def send_batch(self, rows: list[RecipientRow]) -> CampaignReport:
        ...


class DryRunSender(BaseSender):
    def __init__(self, log_dir: Path):
        self.log_dir = log_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def send_batch(self, rows: list[RecipientRow]) -> CampaignReport:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        log_file = self.log_dir / f"dry_run_{ts}.log"
        json_file = self.log_dir / f"dry_run_{ts}.json"

        report = CampaignReport(
            mode="dry-run",
            started_at=datetime.now(timezone.utc).isoformat(),
            total=len(rows),
        )

        lines: list[str] = [
            "=" * 60,
            "WhatsApp Mailing — DRY-RUN (сообщения НЕ отправляются)",
            f"Время: {report.started_at}",
            f"Записей в таблице: {len(rows)}",
            "=" * 60,
            "",
        ]

        for row in rows:
            if row.status != RowStatus.OK:
                detail = row.error or row.status.value
                report.entries.append(
                    SendReport(row.row_index, row.phone_raw, SendResult.SKIPPED, detail)
                )
                report.skipped += 1
                line = f"[SKIP] строка {row.row_index} | {row.phone_raw} | {detail}"
                lines.append(line)
                logger.debug(line)
                continue

            detail = f"Будет отправлено: «{row.message[:80]}{'…' if len(row.message) > 80 else ''}»"
            report.entries.append(
                SendReport(row.row_index, row.phone_e164 or row.phone_raw, SendResult.DRY_RUN, detail)
            )
            report.dry_run += 1
            line = (
                f"[DRY-RUN] строка {row.row_index} | {row.phone_e164} | "
                f"сообщение ({len(row.message)} симв.): {row.message}"
            )
            lines.append(line)
            logger.debug(line)

        report.finished_at = datetime.now(timezone.utc).isoformat()
        lines.extend(["", f"Итого dry-run: {report.dry_run}, пропущено: {report.skipped}", ""])

        log_file.write_text("\n".join(lines), encoding="utf-8")
        json_file.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

        logger.info("Dry-run лог: %s", log_file)
        logger.info("Dry-run JSON: %s", json_file)
        return report


class LiveSender(BaseSender):
    """Live-режим: максимум 2 сообщения, только на номера из ALLOWED_PHONES."""

    def __init__(self, allowed_phones: set[str], node_script: Path, session_dir: Path):
        self.allowed_phones = allowed_phones
        self.node_script = node_script
        self.session_dir = session_dir
        self.session_dir.mkdir(parents=True, exist_ok=True)

    def _call_whatsapp(self, phone: str, message: str) -> tuple[bool, str]:
        env = os.environ.copy()
        env["WWEBJS_SESSION_PATH"] = str(self.session_dir)

        payload = json.dumps({"phone": phone, "message": message}, ensure_ascii=False)

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                proc = subprocess.run(
                    ["node", str(self.node_script)],
                    input=payload,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=WWEBJS_TIMEOUT,
                    env=env,
                    cwd=str(self.node_script.parent),
                )
            except subprocess.TimeoutExpired:
                msg = "Таймаут соединения с WhatsApp Web (120 с)"
                logger.error("%s (попытка %d/%d)", msg, attempt, MAX_RETRIES)
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_BACKOFF * attempt)
                    continue
                return False, msg
            except FileNotFoundError:
                return False, "Node.js не найден. Установите Node.js для live-режима."
            except OSError as exc:
                msg = f"Ошибка запуска отправки: {exc}"
                logger.error(msg)
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_BACKOFF * attempt)
                    continue
                return False, msg

            stdout = (proc.stdout or "").strip()
            stderr = (proc.stderr or "").strip()

            if proc.returncode == 0:
                try:
                    data = json.loads(stdout)
                    if data.get("ok"):
                        return True, data.get("detail", "Сообщение отправлено")
                    return False, data.get("error", "Неизвестная ошибка отправки")
                except json.JSONDecodeError:
                    return True, stdout or "Сообщение отправлено"

            err_text = _parse_node_error(stdout, stderr, proc.returncode or 1)
            lower = err_text.lower()

            if "rate" in lower or "limit" in lower or "429" in lower:
                detail = f"Лимит WhatsApp: {err_text}"
                logger.warning("%s (попытка %d/%d)", detail, attempt, MAX_RETRIES)
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_BACKOFF * attempt * 2)
                    continue
                return False, detail

            if "disconnect" in lower or "connection" in lower or "econnreset" in lower:
                detail = f"Обрыв соединения: {err_text}"
                logger.warning("%s (попытка %d/%d)", detail, attempt, MAX_RETRIES)
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_BACKOFF * attempt)
                    continue
                return False, detail

            return False, err_text

        return False, "Не удалось отправить после нескольких попыток"

    def send_batch(self, rows: list[RecipientRow]) -> CampaignReport:
        valid = [r for r in rows if r.status == RowStatus.OK]
        if not valid:
            raise RuntimeError("Нет валидных строк для live-отправки")

        # Фильтр белого списка
        allowed_rows = [r for r in valid if r.phone_e164 in self.allowed_phones]
        blocked = [r for r in valid if r.phone_e164 not in self.allowed_phones]

        if not allowed_rows:
            raise RuntimeError(
                "Ни один номер из таблицы не входит в ALLOWED_PHONES. "
                "Live-режим разрешён только на свой/тестовый номер."
            )

        to_send = allowed_rows[:LIVE_MAX_MESSAGES]

        report = CampaignReport(
            mode="live",
            started_at=datetime.now(timezone.utc).isoformat(),
            total=len(rows),
        )

        for row in rows:
            if row.status != RowStatus.OK:
                report.entries.append(
                    SendReport(row.row_index, row.phone_raw, SendResult.SKIPPED, row.error or "")
                )
                report.skipped += 1

        for row in blocked:
            detail = (
                f"Номер {row.phone_e164} не в белом списке ALLOWED_PHONES — "
                "массовая рассылка запрещена"
            )
            report.entries.append(SendReport(row.row_index, row.phone_e164 or "", SendResult.SKIPPED, detail))
            report.skipped += 1
            logger.warning("[BLOCKED] строка %d | %s", row.row_index, detail)

        for i, row in enumerate(to_send):
            if i > 0:
                time.sleep(SEND_DELAY_SECONDS)

            ok, detail = self._call_whatsapp(row.phone_e164 or "", row.message)
            if ok:
                report.entries.append(
                    SendReport(row.row_index, row.phone_e164 or "", SendResult.SENT, detail)
                )
                report.sent += 1
                logger.info("[SENT] строка %d | %s | %s", row.row_index, row.phone_e164, detail)
            else:
                report.entries.append(
                    SendReport(row.row_index, row.phone_e164 or "", SendResult.FAILED, detail)
                )
                report.failed += 1
                logger.error("[FAIL] строка %d | %s | %s", row.row_index, row.phone_e164, detail)

        # Остальные разрешённые, но сверх лимита 2
        for row in allowed_rows[LIVE_MAX_MESSAGES:]:
            detail = f"Пропущено: live-режим ограничен {LIVE_MAX_MESSAGES} сообщениями"
            report.entries.append(
                SendReport(row.row_index, row.phone_e164 or "", SendResult.SKIPPED, detail)
            )
            report.skipped += 1

        report.finished_at = datetime.now(timezone.utc).isoformat()
        return report
