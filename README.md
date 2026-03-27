# Searcher — умный поиск вакансий на hh.ru

Async-модуль для автоматического поиска, фильтрации и анализа вакансий с hh.ru. Использует 3-ступенчатую воронку для отсечения нерелевантных вакансий и LLM для оценки соответствия резюме кандидата.

## Как работает

```
HH API → Дедупликация → Salary-фильтр → ИП-фильтр
    ↓
  Stage 1: NLP-фильтр по категориям (ключевые слова в заголовке)
    ↓
  Stage 2: Fuzzy matching + быстрая LLM-проверка (только названия)
    ↓
  Stage 3: Полный LLM-анализ (резюме + описание вакансии)
    ↓
  Excel-отчёт + Telegram-уведомление
```

## Быстрый старт

### 1. Установите зависимости

```sh
pip install -r requirements.txt
```

### 2. Настройте окружение

```sh
cp .env.example .env
```

Заполните `.env`:

| Переменная | Описание |
|---|---|
| `HH_ACCESS_TOKEN` | Токен приложения hh.ru ([получить](https://dev.hh.ru/)) |
| `TELEGRAM_BOT_TOKEN` | Токен Telegram-бота (через [@BotFather](https://t.me/BotFather)) |
| `TELEGRAM_CHAT_ID` | ID чата для ежедневных отчётов |
| `LLM_BASE_URL` | URL LLM API (OpenAI-compatible или Ollama) |
| `LLM_MODEL` | Название модели |
| `LLM_API_KEY` | API-ключ (если требуется) |

### 3. Настройте профиль поиска

```sh
cp search_profile_example.yaml search_profile.yaml
```

Отредактируйте `search_profile.yaml` — укажите свои поисковые запросы, навыки, резюме и пожелания.

### 4. Запустите

```sh
python main.py
```

Без `TELEGRAM_BOT_TOKEN` pipeline выполнится один раз и сохранит отчёт. С токеном — запустится Telegram-бот с командами.

## Telegram-бот

| Команда | Описание |
|---|---|
| `/start` | Приветствие и список команд |
| `/search` | Запустить поиск вакансий |
| `/hot` | Показать топ-5 из последнего поиска |
| `/status` | Статус последнего запуска |

Если задан `TELEGRAM_CHAT_ID` и `SCHEDULE_HOUR` / `SCHEDULE_MINUTE` — бот автоматически запускает поиск по расписанию.

## Структура файлов

```
searcher/
├── main.py              # Точка входа, wiring
├── bot.py               # Telegram-бот (aiogram)
├── scheduler.py         # Ежедневный запуск по расписанию
├── pipeline.py          # Воронка: поиск → фильтрация → LLM
├── analyzer.py          # LLM-оценка вакансий
├── hh_client.py         # Async-клиент HH API
├── models.py            # SQLAlchemy-модели
├── database.py          # Инициализация БД
├── reporter.py          # Генерация Excel-отчётов
├── config.py            # Настройки (pydantic-settings)
├── search_profile.yaml  # Профиль поиска (ваши данные, в .gitignore)
├── search_profile_example.yaml  # Пример профиля
├── .env                 # Секреты (в .gitignore)
├── .env.example         # Пример .env
└── requirements.txt     # Зависимости
```

## Воронка фильтрации

### Stage 1 — NLP-фильтр (мгновенный)

Отсекает вакансии по ключевым словам в заголовке. Категории задаются в `search_profile.yaml` → `exclude_categories`. Примеры: "врач", "повар", "сварщик".

### Stage 2 — Fuzzy + быстрый LLM (условный)

Включается, если после Stage 1 осталось больше `batch_size × 20` вакансий. Сравнивает названия вакансий с поисковыми запросами через fuzzy matching (rapidfuzz):

- **score >= 60** — проходит без проверки
- **score < 30** — отсекается без LLM
- **30–60** — отправляется на быструю LLM-проверку (только названия, без описаний)

### Stage 3 — Полный LLM-анализ (параллельный)

Загружает полные описания вакансий с HH API, отправляет батчами в LLM для оценки соответствия резюме. Параллелизация через `asyncio.gather` + `Semaphore`.

## Конфигурация

### Переменные окружения (.env)

```sh
# LLM
LLM_MODE=batch              # batch или single
LLM_BATCH_SIZE=15            # вакансий в одном LLM-запросе
LLM_MAX_WORKERS=5            # параллельных LLM-запросов

# Пороги fuzzy matching (Stage 2)
FUZZY_THRESHOLD_GREEN=60     # выше — проходит без LLM
FUZZY_THRESHOLD_RED=30       # ниже — отсекается без LLM
QUICK_FILTER_BATCH_SIZE=80   # названий в одном запросе быстрого фильтра

# Расписание
SCHEDULE_HOUR=9
SCHEDULE_MINUTE=0
```

### Профиль поиска (search_profile.yaml)

| Поле | Описание |
|---|---|
| `queries` | Поисковые запросы для HH API |
| `area_id` | Регион (1 = Москва, 2 = СПб) |
| `experience` | Фильтр по опыту |
| `salary_min` | Минимальная ЗП (0 = не фильтровать) |
| `include_no_salary` | Показывать вакансии без ЗП |
| `exclude_individual_employers` | Исключать ИП |
| `skills` | Навыки для LLM-оценки |
| `preferences` | Пожелания кандидата |
| `exclude_categories` | Категории для NLP-фильтра |
| `resume_text` | Текстовое резюме |

## Зависимости

- **httpx** — async HTTP-клиент (HH API + LLM)
- **aiogram** — Telegram-бот
- **sqlalchemy** — ORM для хранения вакансий
- **rapidfuzz** — fuzzy matching для Stage 2
- **openpyxl** — генерация Excel-отчётов
- **apscheduler** — ежедневный запуск
- **pydantic-settings** — конфигурация из .env
- **loguru** — логирование
