# AI Shopping Analyzer

Веб-приложение для анализа покупок по фотографиям чеков. Распознаёт текст,
выделяет товары и суммы, позволяет исправить результат и посмотреть статистику расходов.
Локальная LLM формирует ежемесячные отчёты с рекомендациями.

## Возможности

- Загрузка фотографии и фоновое распознавание со статусами обработки.
- Ручная проверка магазина, даты, суммы, товаров и категорий.
- Аналитика по периодам, категориям, магазинам и товарам, сравнение месяцев.
- История LLM-отчётов и рекомендации на основе подтверждённых покупок.

В аналитику попадают только подтверждённые чеки. Модель отчётов получает только
агрегаты покупок. В экспериментальном режиме фото получает отдельная модель
распознавания через локальный Ollama.

## Стек

| Часть | Технологии |
| --- | --- |
| Интерфейс | React, TypeScript, Vite, TanStack Query, Radix UI |
| API | Python 3.12, FastAPI, Pydantic |
| База данных | PostgreSQL, SQLAlchemy, Alembic |
| Фоновые задачи и сессии | Redis, RQ, отдельный worker |
| Фотографии | MinIO (S3) |
| Распознавание | Ollama, `qwen3.5:9b-q4_K_M`, Pillow, локальная модель ориентации |
| LLM-отчёты | Ollama, `qwen3.5:9b-q4_K_M` |
| Запуск | Docker Compose, Nginx |
| Проверки | pytest, Vitest, Playwright, Ruff, Prettier |

## Запуск через Docker Compose

Нужны Docker Desktop с Linux-контейнерами и Docker Compose. Для `just start-ai`
на Windows установите `just` и Ollama. Команды ниже выполняются в PowerShell
из корня проекта.

### 1. Подготовить настройки

При первом запуске создайте файлы из примеров. Если настройки уже существуют,
не перезаписывайте их:

```powershell
Copy-Item infra/postgres/postgres.env.example infra/postgres/postgres.env
Copy-Item infra/minio/minio.env.example infra/minio/minio.env
Copy-Item backend/.env.docker.example backend/.env.docker
```

Укажите свои пароли вместо значений из примеров:

- `DATABASE_URL` в `backend/.env.docker` должен соответствовать пользователю,
  паролю и БД из `infra/postgres/postgres.env`. Адрес внутри Docker — `postgres:5432`.
- Настройки MinIO в `backend/.env.docker` должны совпадать с
  `infra/minio/minio.env`. Внутренний адрес — `http://minio:9000`,
  адрес для браузера — `MINIO_PUBLIC_URL=http://127.0.0.1:9000`.
- Redis внутри Docker доступен по `redis://redis:6379/0`.

Реальные env-файлы не коммитятся в Git.

### 2. Подготовить локальные OCR-модели

Для подготовки фото нужна локальная модель ориентации. Если используете
режим PaddleOCR, добавьте его веса в папку `ocr`:

```text
backend/models/
├── doc-orientation/                  # PP-LCNet_x1_0_doc_ori
│   ├── inference.json
│   ├── inference.pdiparams
│   └── inference.yml
└── ocr/
    ├── PP-OCRv5_mobile_det/
    └── cyrillic_PP-OCRv5_mobile_rec/
```

В каждой папке OCR-модели также нужны `inference.json`, `inference.pdiparams`
и `inference.yml`. Веса не хранятся в Git и подключаются к worker как read-only тома.
Если модели уже подготовлены, повторно скачивать их не нужно.

### 3. Запустить сервисы

Остановите локальные Vite и backend, если они занимают порты 5173 и 8000.

```powershell
docker compose up -d --build
docker compose ps
```

Compose запускает frontend, backend, worker, PostgreSQL, Redis и MinIO.
Служебный контейнер `minio-init` создаёт bucket и завершается.
Backend применяет миграции автоматически; frontend и worker ждут готовности API.

| Сервис | Адрес |
| --- | --- |
| Приложение | http://localhost:5173 |
| Swagger API | http://localhost:8000/docs |
| Консоль MinIO | http://localhost:9001 |

Откройте приложение, зарегистрируйтесь и загрузите чек. Сейчас поддерживаются
JPEG, PNG, WebP и HEIC/HEIF до 25 МиБ и 20 млн пикселей. Фото с iPhone можно загрузить напрямую. Приложение хранит оригинал, а для предпросмотра HEIC готовит JPEG без метаданных по запросу.
После распознавания проверьте данные и подтвердите чек.

Для следующих запусков достаточно `docker compose up -d`.
После изменения кода пересоберите образы с `--build`.

### 4. Подключить Ollama для чеков и отчётов

Скачайте модель, если она ещё не установлена:

```powershell
ollama pull qwen3.5:9b-q4_K_M
```

После подготовки окружения запускайте приложение и Ollama одной командой:

```powershell
just start-ai
```

Команда использует уже запущенную Ollama или запускает её в фоне с привязкой
к `127.0.0.1`. Затем она проверяет модель отчётов из `llm-worker` через
`host.docker.internal`. При включённом Qwen для чеков она также проверяет модель
из `worker`. При недоступной модели Compose продолжает работать, а команда
завершается с сообщением о причине. Веса скачиваются отдельно командой `ollama pull`.
Для обычного запуска Compose используйте `just start`.

### 5. Настроить Qwen для чеков

По умолчанию Qwen 9B распознаёт чеки и генерирует отчёты. Их параметры можно
переопределить в `backend/.env.docker` для Compose или в `backend/.env.backend`
для запуска вне Docker:

```dotenv
RECEIPT_VLM_ENABLED=true
RECEIPT_VLM_MODEL_NAME=qwen3.5:9b-q4_K_M
RECEIPT_VLM_TIMEOUT_SECONDS=210
PARSING_TIMEZONE=Europe/Moscow
```

Для `PARSING_TIMEZONE` укажите часовой пояс места покупки. Фискальный QR
содержит местное время. Без настроенного пояса дату нужно подтвердить вручную.
В том же запросе Qwen предлагает категорию каждой позиции из справочника.
Категорию можно изменить при проверке чека.
В Compose воркер обращается к `host.docker.internal:11434`, а при обычном запуске
по умолчанию к `127.0.0.1:11434`. Чтобы применить код и настройки Docker, выполните
`docker compose up -d --build backend worker`. API применяет миграции при старте.
При запуске вне Docker примените миграции через `just migration_upgrade`.
Настройки `LLM_*` относятся к отчётам.

ZXing читает QR локально. Для второй попытки WeChat QRCode положите
`detect.prototxt`, `detect.caffemodel`, `sr.prototxt` и `sr.caffemodel`
в `backend/models/wechat-qrcode`. Дополнительный каталог сети подключается через
`RECEIPT_VLM_PRODUCT_DICTIONARY`. Для Docker путь к файлу
`backend/models/receipt-catalog/catalog.json` указывается как
`/models/receipt-catalog/catalog.json`. Формат справочника:

```json
{"Название сети": {"сокращение с чека": "Подтверждённое название товара"}}
```

После подтверждения чека приложение добавляет все его позиции в общий каталог.
Справочник Qwen ищет совпадение исходной строки сначала по сети, затем во всём
каталоге, включая чеки без магазина. При нескольких названиях для одной строки
подсказка скрывается. Записи прежнего справочника переходят в общий каталог,
а остальные позиции поступают при новых подтверждениях.

В дополнительном каталоге сети можно добавить ключи вида `артикул 12345678` и
`штрихкод 12345678`. Такие ключи сопоставляются с явно подписанными кодами в
распознанной строке. Артикул действует только внутри указанной сети.
Выбранное название пользователь сохраняет вручную. Для возврата к PaddleOCR задайте
`RECEIPT_VLM_ENABLED=false` и пересоздайте воркер.

## Управление

```powershell
docker compose logs -f backend worker    # Логи обработки
docker compose stop                     # Остановка сервисов
docker compose down                     # Удаление контейнеров и сети, данные в томах сохраняются
```

`docker compose down -v` также удаляет тома с БД, фотографиями и Redis.
Используйте эту команду только для намеренного полного сброса данных.

## Структура проекта

```text
backend/             API, worker, OCR, парсинг, аналитика и LLM-отчёты
frontend/            React-приложение, Nginx и браузерные тесты
infra/               Настройки PostgreSQL и MinIO
docker-compose.yaml  Запуск сервисов приложения
```

Локальный запуск frontend и браузерные проверки описаны в
[frontend/README.md](frontend/README.md).
