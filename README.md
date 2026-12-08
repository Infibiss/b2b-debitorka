# Mandato

Сервис взыскания дебиторской задолженности для малого и среднего бизнеса: от первого напоминания должнику до суда и приставов. Работает на [mandato.ru](https://mandato.ru/); что именно сейчас запущено, показывает паспорт выпуска [mandato.ru/api/release](https://mandato.ru/api/release).

Клиент загружает реестр долгов, сервис ведёт каждый долг по шагам, считает деньги и сроки кодом, готовит документы для суда и исполнения, а ИИ разбирает ответы должников строго в рамках правил клиента. Деньги должника всегда идут напрямую на счёт клиента, через сервис они не проходят.

Демо без регистрации: кнопка «Демо-кабинет» в шапке сайта открывает кабинет с вымышленными должниками на всех этапах.

## Как это работает

```mermaid
flowchart LR
    A[Реестр долгов<br/>Excel, CSV, 1С] --> B[Досудебная работа<br/>письма, претензия]
    B -->|заплатил| Z[Деньги на счёте клиента]
    B -->|не платит| C[Суд<br/>приказ или иск]
    C --> D[Исполнение<br/>банк, ФССП, ФНС]
    D --> Z
```

1. **Реестр.** Excel или CSV с автопоиском колонок и запоминанием настройки, 1С, банковская выписка. Реквизиты компании и должника подтягиваются по ИНН.
2. **До суда.** Письма по расписанию с текстом клиента, претензия по сумме долга, проценты по ст. 395 ГК по ставкам ЦБ. ИИ отличает обещание заплатить от спора и от «уже оплатили».
3. **Суд.** Выбор приказа или иска, госпошлина, проверка доказательств, пакет для суда одним архивом с описью.
4. **Исполнение.** Присуждено, взыскано, осталось по листу; заявления в банк должника, ФССП и ФНС; сроки предъявления; дело закрывается само, когда присуждённое оплачено.

Подробно: [процесс взыскания](docs/recovery.md), [рабочий процесс и состояния](docs/workflow.md), [первый рабочий день пользователя](docs/first-working-day.md).

### ИИ-агент

```mermaid
flowchart LR
    A[Ответ должника<br/>недоверенный текст] --> B[Модель: что он хочет<br/>YandexGPT или локальная]
    B --> C[Проверки кодом<br/>сумма, дата, цитаты, спор]
    C --> D{Разрешено<br/>мандатом клиента?}
    D -->|да| E[Действие по правилам]
    D -->|нет или спорно| F[Решение человека]
    E --> G[Повторная проверка<br/>и одно исполнение]
    F --> G
    G --> H[Журнал]
```

Деньги, проценты, пошлины и сроки считает код, а не модель. Модель получает только текст входящего сообщения, без реестра и контактов, и возвращает структуру по схеме с дословными цитатами. Сообщение «оплатили» создаёт задачу сверки, а не платёж. Подробно: [агент входящих сообщений](docs/agent-runtime.md), замеры качества — [docs/evals](docs/evals/README.md).

## Архитектура

```mermaid
flowchart TB
    U[Сотрудники клиента и юрист] --> N[Nginx, HTTPS]
    N --> API[FastAPI: дела, деньги, документы, правила]
    API --> DB[(PostgreSQL)]
    W[Воркер: расписание писем,<br/>повторная проверка перед отправкой] --> DB
    API --> AI[Шлюз ИИ: сменный провайдер]
    W --> AI
    AI -->|облако РФ| Y[YandexGPT]
    AI -->|закрытый контур| L[Локальная модель:<br/>vLLM, Ollama, AI Studio on-prem]
    API --> I[Интеграции: 1С OData, выписка банка,<br/>Диадок, DaData, почта SMTP/IMAP]
```

**Стек.** Python 3.12, FastAPI, LangGraph, PostgreSQL в проде и SQLite для разработки, React 19 + TypeScript + Vite, Nginx, Docker Compose.

**Договорённости в коде.**

- Деньги хранятся в целых копейках; повтор операции с тем же ключом не создаёт второй платёж.
- Каждая запись привязана к организации; запрос к чужому объекту получает «не найдено».
- Роли (руководитель, бухгалтер, наблюдатель) проверяются на сервере при каждом запросе.
- Входы, изменения, скачивания и выгрузки пишутся в журнал, включая отклонённые попытки.
- Все строки интерфейса идут через `t('…')`, русский — исходный язык, английский — [web/src/i18n/en.json](web/src/i18n/en.json).
- Фоновая работа вынесена в отдельный процесс (`scripts/workflow_worker.py`); API не хранит состояние в памяти.

**Закрытый контур.** Профиль [`compose.onprem.yml`](compose.onprem.yml) поднимает приложение, воркер и локальную модель внутри сети. `MANDATO_OFFLINE=true` запрещает обращения в публичный интернет на уровне кода; внутренние адреса (1С, локальная модель) остаются доступны.

Подробно: [архитектура](docs/architecture.md), [контракт данных](docs/data-contract.md), [финансовый контур и API](docs/finance-api.md), [интеграции](docs/integrations.md), [сервисы Yandex](docs/yandex-services.md), [юридические правила и источники](docs/research/legal-rules.md).

## Структура репозитория

| Путь | Что внутри |
| --- | --- |
| `server/` | FastAPI: API (`main.py`), процесс взыскания (`recovery*.py`), правила и шаблоны документов (`legal*.py`, `recovery_templates.py`), ИИ-агент (`agent*.py`, `ai_provider.py`, `llm.py`), импорт, интеграции, хранилище (`database.py`, `storage_pg.py`) |
| `web/` | React-приложение: кабинет и публичный сайт (`web/src/components`), переводы (`web/src/i18n`), статика (`web/public`) |
| `tests/` | Серверные тесты pytest, включая прогоны на PostgreSQL |
| `e2e/` | Браузерные сценарии Playwright на компьютере и телефоне |
| `scripts/` | Локальный запуск, воркер, бэкапы и восстановление, пререндер публичных страниц, вспомогательные скрипты |
| `infra/yandex/` | Подготовка и эксплуатация сервера в Yandex Cloud |
| `docs/` | Документация (список ниже) |

## Запуск локально

Нужны Python 3.12 и Node.js 22.12+.

```sh
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -r requirements-dev.txt
npm ci && npm run build
cp -n .env.example .env
python -m scripts.run_local
```

Приложение откроется на <http://127.0.0.1:8000>. Для фронтенда с горячей перезагрузкой — `npm run dev` (Vite на :5173 проксирует API на :8000).

**Настройки** — в `.env`, образец с комментариями в [.env.example](.env.example). Основные группы:

| Группа | Переменные |
| --- | --- |
| Приложение | `APP_ENV`, `APP_URL`, `PORT`, `SECURE_COOKIES`, `DATABASE_URL` (PostgreSQL) или `DATABASE_PATH` (SQLite) |
| ИИ | `MANDATO_AI_PROVIDER`, `YANDEX_API_KEY`, `YANDEX_MODEL`, `LOCAL_LLM_*`, `MANDATO_OFFLINE` |
| Почта | `AUTH_SMTP_*` (служебные письма), `SMTP_*` и `IMAP_*` (переписка с должниками), `SUPPORT_EMAIL` |
| Интеграции | `DADATA_API_KEY`, `MANDATO_INTEGRATIONS_JSON`, `YANDEX_OCR_ENABLED`, `YANDEX_VOICE_ENABLED` |
| Наблюдаемость | `LANGFUSE_*` (локально — `compose.langfuse.yml`) |

Секреты только в `.env` (локально) и в `/etc/agentpay/production.env` на сервере; в Git их нет.

## Проверки

Перед пушем:

```sh
python -m pytest -q
npx tsc --noEmit
npm run build
npx playwright test
npx prettier --check web/src e2e
```

Код работы с базой проверяется и на PostgreSQL (Docker, `TEST_POSTGRES_URL`). Особенности Windows и запуск PostgreSQL для тестов — [docs/testing.md](docs/testing.md).

## Деплой

```mermaid
flowchart LR
    A[push в main] --> B[GitHub CI]
    B -->|зелёный| C[Сервер раз в 5 минут<br/>проверяет main]
    C --> D[Сборка и запуск<br/>на Yandex VM]
```

Сервер сам забирает точный коммит из `main` после зелёного CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)). После выкладки проверьте `/api/release` на сайте. Пути, проект Docker, база и системный пользователь на сервере по-прежнему называются `agentpay`. Имя репозитория `Infibiss/b2b-debitorka` записано в контроллере на сервере — не переименовывайте репозиторий, не поправив его. Подробно — [эксплуатация](docs/operations.md) и [infra/yandex](infra/yandex/README.md).

## Документация

| Документ | О чём |
| --- | --- |
| [docs/recovery.md](docs/recovery.md), [docs/workflow.md](docs/workflow.md) | Процесс взыскания, этапы и переходы |
| [docs/agent-runtime.md](docs/agent-runtime.md), [docs/intelligence.md](docs/intelligence.md) | ИИ-агент, сценарии денег и переговоры в рамках правил |
| [docs/architecture.md](docs/architecture.md), [docs/data-contract.md](docs/data-contract.md) | Архитектура и контракт данных |
| [docs/finance-api.md](docs/finance-api.md), [docs/payment-model.md](docs/payment-model.md) | Финансовый контур, бухгалтерские источники, модель оплат |
| [docs/integrations.md](docs/integrations.md), [docs/yandex-services.md](docs/yandex-services.md), [docs/connection-access.md](docs/connection-access.md) | Внешние источники, распознавание, голос, доступы к подключениям |
| [docs/legal-compliance.md](docs/legal-compliance.md), [docs/research/legal-rules.md](docs/research/legal-rules.md) | 152-ФЗ, 115-ФЗ, 230-ФЗ, правила расчётов и источники |
| [docs/payment-terms.md](docs/payment-terms.md), [docs/commercial.md](docs/commercial.md) | Тарифы и коммерческий доступ |
| [docs/design-system.md](docs/design-system.md), [docs/product-navigation.md](docs/product-navigation.md), [docs/assets.md](docs/assets.md) | Интерфейс, навигация, визуальные материалы |
| [docs/operations.md](docs/operations.md), [docs/testing.md](docs/testing.md) | Эксплуатация, бэкапы, локальные проверки |
| [docs/launch-plan.md](docs/launch-plan.md) | Что подключить до полноценного запуска |
| [docs/research](docs/research/README.md) | Исследования для разработки: данные и модели, голосовые агенты, дизайн |
