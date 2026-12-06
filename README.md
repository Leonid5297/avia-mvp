# Авиамаршруты

Планировщик поездок по России через несколько городов. Укажите старт, финиш, дату выезда и длительность остановок. Приложение сравнит ваш порядок посещения городов с оптимальным и покажет на карте участки маршрута, стоимость, время в пути и ссылки на поиск билетов.

Можно выбрать перелёты, поезда и автобусы, включить фильтр прямых рейсов и задать стоимость часа в пути. В личном кабинете доступны сохранённые маршруты и история расчётов.

## Архитектура

### HTTP и расчёт маршрутов

При открытии сайта nginx отдаёт `index.html` и файлы из `frontend/`. JavaScript выполняется в браузере и отправляет запросы на тот же домен. Запросы к `/api/` и подключения к `/ws/` nginx передаёт в Django ASGI. Пути API сопоставляются с обработчиками в Django через [`config/urls.py`](backend/config/urls.py).

Маршруты рассчитывает модульный монолит на Django и Django REST Framework. `routing` получает справочные данные и варианты перевозок через `services.py` приложений `reference`, `avia` и `ground`, затем возвращает результат в JSON. Браузер отображает маршрут на карте Leaflet.

```mermaid
flowchart LR
    Browser["Браузер"] <-->|"HTTP и WebSocket"| Nginx["nginx"]
    Nginx -->|"Читает файлы"| Frontend["frontend/"]
    Nginx <-->|"/api/ и /ws/"| Django["Django ASGI"]
    Django --> DB[("SQLite / PostgreSQL")]
    Django -->|"Цены перелётов"| Flights["Travelpayouts"]
    Django -->|"Наземное расписание"| Ground["Яндекс Расписания"]
    Django -->|"Кэш, блокировки и задачи"| Redis[("Redis")]
    Beat["Celery Beat"] -->|"Задачи по расписанию"| Redis
    Redis --> Worker["Celery worker"]
    Worker --> Flights
    Worker -->|"Обновление авиакэша"| DB
```

| Компонент | Назначение |
| --- | --- |
| [`routing`](backend/apps/routing) | Сравнивает порядок пользователя с оптимальным, подбирает транспорт и формирует альтернативы. |
| [`reference`](backend/apps/reference) | Хранит справочник городов, обслуживает поиск и формирует ссылки на билеты. |
| [`avia`](backend/apps/avia) | Получает цены перелётов из Travelpayouts и хранит кэш в базе. При отсутствии данных запрашивает цены во время расчёта. Устаревшие цены отдаёт из кэша и ставит обновление в очередь. |
| [`ground`](backend/apps/ground) | Получает расписание и доступные цены прямых поездов и автобусов из Яндекс Расписаний. В деморежиме оценивает цену и длительность. |
| [`accounts`](backend/apps/accounts) | Регистрация, вход по JWT, профиль, сохранённые маршруты и история. |
| Redis и Celery | Redis хранит кэш наземного расписания, блокировки авиазапросов и очередь Celery. Воркер обновляет авиакэш, а Celery Beat планирует прогрев популярных направлений и очистку прошлых дат. |

Алгоритм Хелда–Карпа ищет оптимальный порядок остановок. При заданной дате финиша состояние поиска учитывает также дату следующего выезда. Выезд из промежуточного города назначается на местную дату прибытия плюс заданное число дней. Маршрут должен завершиться к концу даты финиша по местному времени. Критерий оптимизации — `цена + часы в пути × стоимость часа`.

### Чат с ИИ

Браузер получает сессию через `GET /api/chat/session/` и открывает `/ws/chat/<id>/`. Django Channels принимает сообщения, сохраняет историю и состояние задач в базе и публикует задания в RabbitMQ.

```mermaid
flowchart LR
    Django["Django Channels"] -->|"История и статусы задач"| DB[("База Django")]
    Django -->|"Публикация задач"| Queue["RabbitMQ"]
    Queue -->|"Очередь ai.tasks"| Worker["AI-воркер FastAPI"]
    Worker <-->|"Responses API"| OpenAI["OpenAI"]
    Worker -->|"Внутренние HTTP-запросы"| Django
    Worker -->|"Фрагменты и результат"| Redis[("Redis чата")]
    Redis -->|"События для WebSocket"| Django
```

Воркер вызывает Django напрямую для поиска городов, расчёта маршрута и изменения статуса задачи. Фрагменты ответа и итоговое событие идут через Redis в Django Channels, а оттуда по открытому WebSocket в браузер. В деморежиме воркер формирует ответы по сценариям из [`ai_service/demo.py`](ai_service/demo.py).

## Локальный запуск

Создайте виртуальное окружение и подготовьте `.env` из шаблона. Команды запускаются из корня репозитория.

**Windows PowerShell**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

**macOS и Linux**

```sh
cd backend
python3 -m venv .venv
. .venv/bin/activate
test -f .env || cp .env.example .env
```

Остальные команды выполняются в активированном окружении из `backend/`. Справочник городов нужно загрузить при первом запуске с пустой базой.

```sh
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py loaddata cities
python manage.py runserver
```

Django обслуживает сайт и API с одного адреса. [Открыть локальное приложение](http://127.0.0.1:8000/).

- SQLite по умолчанию использует `backend/databases/db.sqlite3`. Для существующих установок поддерживается путь `backend/db.sqlite3`, пока файл лежит в корне `backend/`. Для PostgreSQL задайте `POSTGRES_DB` и параметры подключения из [шаблона `.env.example`](backend/.env.example).
- Шаблон `.env` включает демоданные для всех видов транспорта. Для реальных цен на перелёты задайте `TRAVELPAYOUTS_MOCK=0` и `TRAVELPAYOUTS_TOKEN`. Для наземного расписания задайте `GROUND_MOCK=0` и `YANDEX_RASP_API_KEY`.
- Для фонового обновления цен запустите Redis по адресу `REDIS_URL`. В отдельных терминалах с активированным окружением выполните `python -m celery -A config worker --pool=solo` и `python -m celery -A config beat` из `backend/`.
- Тесты запускаются командой `python manage.py test` из `backend/`.

## Контракт API

| Метод и путь | Назначение |
| --- | --- |
| `GET /api/health/` | Проверка доступности API |
| `GET /api/cities/search?q=мос` | Поиск городов по названию или коду IATA |
| `POST /api/calculate-route/` | Расчёт и сравнение маршрутов |
| `GET /api/deeplink` | Ссылка на поиск билетов по виду транспорта, городам и дате |
| `POST /api/auth/{register,login,refresh,logout}/` | Регистрация и управление сессией JWT |
| `GET /api/profile/`, `PATCH /api/profile/`, `POST /api/profile/password/` | Профиль и смена пароля |
| `GET /api/saved-routes/`, `POST /api/saved-routes/`, `DELETE /api/saved-routes/<id>/` | Сохранённые маршруты |
| `GET /api/history/`, `DELETE /api/history/`, `DELETE /api/history/<id>/` | История расчётов |
| `GET /api/chat/session/` | Сессия чата и доступность подключения |
| `WS /ws/chat/<id>/` | Сообщения и потоковые ответы ассистента |

Расчёт принимает `origin`, `destination`, `stops` (список объектов с `city` и `days`) и `start_date` в формате `YYYY-MM-DD`. Сайт также передаёт `end_date` в том же формате для расчёта по расписанию. Дополнительно можно передать `hour_cost`, `transport_modes` и `direct_only`. Ответ содержит исходный маршрут (`your`), оптимальный (`optimal`), экономию (`saving`) и доступные альтернативы (`alternatives`). При расчёте по расписанию маршрут содержит `schedule_status` и фактическую `arrival_date`, если нашлась подходящая цепочка рейсов.

## Локальный запуск чата

Поднимите RabbitMQ и Redis для чата. Compose публикует RabbitMQ на `127.0.0.1:5672`, Redis чата на `127.0.0.1:6380`. Redis для цен и Celery по умолчанию использует `127.0.0.1:6379`. Команды, кроме отмеченных, запускаются из корня репозитория в активированном виртуальном окружении.

```sh
docker compose -f compose.chat.yml up -d --wait
python -m pip install -r backend/requirements.txt -r ai_service/requirements.txt
```

Заполните `AI_RABBITMQ_URL`, `AI_REDIS_URL` и `AI_INTERNAL_TOKEN` в `backend/.env`. Скопируйте [шаблон воркера](ai_service/.env.example) в `ai_service/.env` и укажите те же значения. Для локального RabbitMQ из Compose используйте `amqp://aviaroutes:aviaroutes-dev@127.0.0.1:5672/`, для Redis — `redis://127.0.0.1:6380/0`. Внутренний токен можно сгенерировать командой `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

Для сценарных ответов задайте `AI_CHAT_DEMO=1` в `ai_service/.env`. Для работы с OpenAI задайте `AI_CHAT_DEMO=0` и добавьте `OPENAI_API_KEY` в тот же файл. Модель по умолчанию — `gpt-5.4-mini`. После изменения настроек перезапустите воркер. [Ключи OpenAI API](https://platform.openai.com/api-keys)

Запустите Django через ASGI из каталога `backend/`.

```sh
python manage.py migrate
python -m uvicorn config.asgi:application --host 127.0.0.1 --port 8000 --ws-max-size 16384
```

В отдельном терминале из корня репозитория запустите воркер.

```sh
python -m uvicorn ai_service.main:app --host 127.0.0.1 --port 8001
```

## Развёртывание с nginx

[Конфигурация nginx](deploy/nginx/aviaroutes.conf) раздаёт `frontend/` по `/` и проксирует `/api/` и `/ws/` на `127.0.0.1:8000`. Внешние запросы к `/api/chat/internal/` получают `404`. Если подключён AI-воркер, он обращается к Django напрямую по `DJANGO_API_URL=http://127.0.0.1:8000`.

После установки зависимостей и миграций по инструкции локального запуска запустите Django через ASGI из `backend/`.

```sh
python -m uvicorn config.asgi:application --host 127.0.0.1 --port 8000 --ws-max-size 16384
```

На Linux-хосте с nginx и systemd выполните команды ниже из корня репозитория. Путь к конфигу рассчитан на стандартное подключение `/etc/nginx/conf.d/*.conf` внутри блока `http`.

```sh
sudo mkdir -p /var/www/aviaroutes/frontend
sudo cp -R frontend/. /var/www/aviaroutes/frontend/
sudo install -m 644 deploy/nginx/aviaroutes.conf /etc/nginx/conf.d/aviaroutes.conf
sudo nginx -t && sudo systemctl reload-or-restart nginx
```

Проверьте `http://127.0.0.1/` и `http://127.0.0.1/api/health/` на хосте. Для публичного запуска укажите свой домен в `server_name` и `DJANGO_ALLOWED_HOSTS`, подключите TLS в nginx и задайте `DJANGO_DEBUG=0`, `DJANGO_BEHIND_PROXY=1` и `DJANGO_CSRF_TRUSTED_ORIGINS=https://ваш-домен` в `backend/.env`.

## Демо на GitHub Pages

При пуше в `main` публикуется `frontend/`, если в настройках GitHub Pages выбран источник **GitHub Actions**. [Конфигурация публикации](.github/workflows/pages.yml).

В режиме `?mock=1` или при отсутствии API приложение рассчитывает маршруты в браузере и хранит демо-профиль, сохранённые маршруты и историю в `localStorage`. Для демонстрации чата откройте локальный сайт после [запуска Django ASGI и воркера](#локальный-запуск-чата).
