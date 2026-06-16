from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from colorama import Fore, Style, init as colorama_init
from dotenv import load_dotenv

from .loader import load_recipients
from .sender import DryRunSender, LiveSender

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "data" / "recipients.csv"
DEFAULT_LOG_DIR = ROOT / "logs"
NODE_SCRIPT = ROOT / "node_sender" / "send.js"
SESSION_DIR = ROOT / "node_sender" / ".wwebjs_auth"


def _parse_allowed_phones(raw: str | None) -> set[str]:
    if not raw or not raw.strip():
        return set()
    from .validators import normalize_phone

    allowed: set[str] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        e164, err = normalize_phone(part)
        if err:
            logging.warning("Пропуск номера в ALLOWED_PHONES «%s»: %s", part, err)
            continue
        if e164:
            allowed.add(e164)
    return allowed


def _print_banner(mode: str) -> None:
    if mode == "live":
        print(Fore.RED + Style.BRIGHT + "[!] LIVE-РЕЖИМ: отправка только на свой/тестовый номер (макс. 2)" + Style.RESET_ALL)
    else:
        print(Fore.CYAN + "[i] DRY-RUN: сообщения НЕ отправляются, результат пишется в logs/" + Style.RESET_ALL)


def _print_report(report) -> None:
    s = report.to_dict()["summary"]
    print()
    print("=" * 50)
    print(f"Режим: {report.mode}")
    print(f"Всего строк: {s['total']}")
    if report.mode == "dry-run":
        print(Fore.GREEN + f"  Запланировано (dry-run): {s['dry_run']}" + Style.RESET_ALL)
    else:
        print(Fore.GREEN + f"  Отправлено: {s['sent']}" + Style.RESET_ALL)
        print(Fore.RED + f"  Ошибки: {s['failed']}" + Style.RESET_ALL)
    print(Fore.YELLOW + f"  Пропущено: {s['skipped']}" + Style.RESET_ALL)
    print("=" * 50)

    for entry in report.entries:
        if entry.result.value == "failed":
            color = Fore.RED
        elif entry.result.value in ("skipped",):
            color = Fore.YELLOW
        elif entry.result.value == "sent":
            color = Fore.GREEN
        else:
            color = Fore.CYAN
        print(color + f"  [{entry.result.value.upper()}] строка {entry.row_index} | {entry.phone}" + Style.RESET_ALL)
        if entry.detail:
            print(f"         {entry.detail}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="WhatsApp рассыльщик: таблица → сообщения (dry-run по умолчанию)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры:
  python -m src                          # dry-run на data/recipients.csv
  python -m src --input data/recipients.csv
  python -m src --mode live --confirm-live   # 1–2 сообщения на ALLOWED_PHONES

ВАЖНО: массовая рассылка по чужим номерам запрещена.
        """,
    )
    parser.add_argument(
        "--input", "-i",
        type=Path,
        default=DEFAULT_INPUT,
        help="Путь к CSV/XLSX (колонки: phone, message)",
    )
    parser.add_argument(
        "--mode", "-m",
        choices=["dry-run", "live"],
        default="dry-run",
        help="dry-run (по умолчанию) или live",
    )
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="Обязательный флаг для live-режима (защита от случайной отправки)",
    )
    parser.add_argument(
        "--region",
        default="KZ",
        help="Регион по умолчанию для номеров без кода страны (по умолчанию KZ)",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=DEFAULT_LOG_DIR,
        help="Папка для dry-run логов",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Подробный вывод",
    )
    return parser


def _configure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    colorama_init()
    load_dotenv(ROOT / ".env")

    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    _print_banner(args.mode)

    if not args.input.exists():
        logging.error("Файл не найден: %s", args.input)
        return 1

    try:
        rows, warnings = load_recipients(args.input, default_region=args.region)
    except (ValueError, FileNotFoundError) as exc:
        logging.error("Ошибка загрузки таблицы: %s", exc)
        return 1
    except Exception as exc:
        logging.error("Не удалось прочитать файл: %s", exc)
        return 1

    for w in warnings:
        logging.warning(w)

    if args.mode == "live":
        if not args.confirm_live:
            logging.error(
                "Live-режим требует явного флага --confirm-live. "
                "Это защита от случайной массовой рассылки."
            )
            return 1

        import os
        allowed = _parse_allowed_phones(os.getenv("ALLOWED_PHONES"))
        if not allowed:
            logging.error(
                "Укажите ALLOWED_PHONES в .env (скопируйте .env.example). "
                "Только эти номера могут получить сообщение в live-режиме."
            )
            return 1

        if not NODE_SCRIPT.exists():
            logging.error("Не найден node_sender/send.js — выполните npm install в node_sender/")
            return 1

        sender = LiveSender(allowed, NODE_SCRIPT, SESSION_DIR)
    else:
        sender = DryRunSender(args.log_dir)

    try:
        report = sender.send_batch(rows)
    except RuntimeError as exc:
        logging.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        logging.warning("Прервано пользователем")
        return 130
    except Exception as exc:
        logging.exception("Непредвиденная ошибка: %s", exc)
        return 1

    _print_report(report)

    if args.mode == "dry-run":
        print(f"\nЛог сохранён в: {args.log_dir.resolve()}")

    return 0 if (report.failed == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
