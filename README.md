# WhatsApp рассыльщик

Программа читает таблицу с номерами и текстами сообщений и обрабатывает рассылку в WhatsApp.

**Массовая рассылка по чужим номерам запрещена.** Реализованы два режима с жёсткими ограничениями.

## Режимы

| Режим | По умолчанию | Поведение |
|-------|--------------|-----------|
| **dry-run** | ✅ | Сообщения **не отправляются**. Результат пишется в `logs/dry_run_*.log` и `.json` |
| **live** | | Отправка **максимум 1–2 сообщений** только на номера из `ALLOWED_PHONES` в `.env` |

## Установка

```powershell
# Python 3.10+ (из папки Whatsapp_Mailing)
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# Если activate не работает (ExecutionPolicy) — venv активировать не обязательно:
.venv\Scripts\python -m src
```

**Python-библиотеки** (`requirements.txt`):

| Пакет | Зачем |
|-------|--------|
| `pandas` | чтение CSV/XLSX |
| `openpyxl` | поддержка Excel (.xlsx) |
| `phonenumbers` | проверка номеров |
| `python-dotenv` | загрузка `.env` (live-режим) |
| `colorama` | цветной вывод в консоли |

**Для live-режима** (Node.js 18+):

```powershell
cd node_sender
npm.cmd install    # если npm не работает из-за ExecutionPolicy — используйте npm.cmd
cd ..
```

Node-пакеты: `whatsapp-web.js`, `qrcode-terminal`.

Скопируйте `.env.example` → `.env` и укажите **свой** номер:

```
ALLOWED_PHONES=+77001234567
```

Опции для `node_sender/send.js`:

- `WWEBJS_DEBUG=true` — выводит подробные отладочные логи в Node.js.
- `WWEBJS_HEADLESS=false` — запускает браузер видно для ручного QR-сканирования.
- `WWEBJS_TIMEOUT=120` — таймаут соединения с WhatsApp Web в секундах.
- `WWEBJS_POST_SEND_WAIT_SECONDS=3` — сколько секунд ждать после отправки до закрытия сессии.
- `WWEBJS_USER_DATA_DIR=...` — путь для хранения сессии WhatsApp Web вне репозитория.

Не коммитьте в GitHub:

- `.env`
- `node_sender/.wwebjs_auth/`
- `node_sender/node_modules/`
- `.venv/`

Эти пути уже включены в `.gitignore`.

## Формат таблицы

CSV или XLSX с колонками (регистр не важен):

| phone | message |
|-------|---------|
| +77001234567 | Текст сообщения |

Допустимые имена колонок: `phone` / `номер` / `телефон`, `message` / `текст` / `сообщение`.

Пример базы: `data/recipients.csv` (10 записей).

## Запуск

### Dry-run (демонстрация на полной базе)

```powershell
.venv\Scripts\python -m src
# или явно:
.venv\Scripts\python -m src --input data/recipients.csv --mode dry-run
```

Вывод: консоль + файлы в `logs/`.

### Live (1–2 сообщения на свой номер)

1. В `.env` укажите свой номер в `ALLOWED_PHONES`.
2. В `data/recipients.csv` первая строка должна содержать **этот же** номер (остальные будут пропущены).
3. Запуск:

```powershell
.venv\Scripts\python -m src --mode live --confirm-live
```

При первом запуске в терминале появится QR-код WhatsApp Web — отсканируйте его телефоном. Сессия сохранится в `node_sender/.wwebjs_auth/`.

## Если QR сканирован, но сообщение не отправляется

- Убедитесь, что вы сканировали QR с тем аккаунтом, с которого хотите отправлять.
- Проверьте, что номер получателя есть в `ALLOWED_PHONES` и первый номер в `data/recipients.csv` совпадает с ним для live-режима.
- Запустите с debug-режимом для дополнительной информации:
  ```powershell
  $env:WWEBJS_DEBUG='true'
  .venv\Scripts\python -m src --mode live --confirm-live
  ```
- Временно установите `WWEBJS_HEADLESS=false`, чтобы увидеть браузер и QR в реальном окне.
- Если сообщение больше не отправляется сразу, добавьте небольшую паузу в `.env`:
  ```text
  WWEBJS_POST_SEND_WAIT_SECONDS=3
  ```
- Проверьте `node_sender/.wwebjs_auth/` и не сбрасывайте эту папку между запусками.

## Обработка ошибок

Программа **не падает** при типичных сбоях:

- **Невалидный номер** — строка пропускается, причина в логе
- **Пустое сообщение** — пропуск с пояснением
- **Номер не в белом списке (live)** — блокировка с сообщением о запрете массовой рассылки
- **Лимиты WhatsApp** — повтор до 3 раз с паузой, затем ошибка в отчёте
- **Обрыв соединения** — повтор с backoff, понятное сообщение
- **Node.js не установлен** — сообщение в live-режиме без traceback

## Типичные проблемы (Windows)

| Симптом | Причина | Решение |
|---------|---------|---------|
| `ModuleNotFoundError: dotenv` | Запущен системный `python`, не venv | `.venv\Scripts\pip install -r requirements.txt`, затем `.venv\Scripts\python -m src` |
| `Activate.ps1 cannot be loaded` | ExecutionPolicy PowerShell | Не активируйте venv — вызывайте `.venv\Scripts\python` напрямую |
| `npm.ps1 cannot be loaded` | ExecutionPolicy PowerShell | Используйте `npm.cmd install` вместо `npm install` |
| Кракозябры в консоли | Кодировка cp1251 | `chcp 65001` перед запуском или запуск из Windows Terminal |
| Live: QR не появляется | Нет Node / не `npm install` | `cd node_sender; npm install` |
| Live: «не в ALLOWED_PHONES» | Номер в CSV ≠ `.env` | Один и тот же формат: `+77001234567` |
| Puppeteer / Chrome ошибка | Chrome не скачан для Puppeteer | Программа ищет установленный Chrome/Edge автоматически; если нет — `cd node_sender; npm.cmd run setup-chrome` |

## Структура проекта

```
Whatsapp_Mailing/
├── data/recipients.csv      # тестовая база
├── logs/                    # dry-run логи
├── node_sender/             # WhatsApp Web (live)
├── src/
│   ├── cli.py               # точка входа CLI
│   ├── loader.py            # чтение CSV/XLSX
│   ├── sender.py            # dry-run / live
│   └── validators.py        # валидация номеров
├── requirements.txt
└── README.md
```

## GitHub-ready советы

Перед пушем на GitHub:

- Проверьте, что `.gitignore` содержит `node_sender/.wwebjs_auth/`, `.env`, `node_modules/` и `.venv/`.
- Используйте `.env.example` в качестве шаблона, а реальный `.env` держите локально.
- Если вы хотите хранить сессию WhatsApp Web вне репозитория, задайте в `.env`:

```text
WWEBJS_USER_DATA_DIR=C:\Users\YourName\AppData\Local\WhatsappMailing\wwebjs
```

- После настройки проекта проверьте, что в `git status` нет лишних приватных файлов.

## Скриншоты / демонстрация

- **Dry-run**: приложите скрин консоли и файл `logs/dry_run_*.log` с полной базой.
- **Live**: приложите скрин QR/отправки и скрин полученного сообщения на телефоне (1–2 шт.).
