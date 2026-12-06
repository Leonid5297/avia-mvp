# Авиамаршруты

Планировщик поездок по России через несколько городов. Укажите старт, финиш, дату выезда и длительность остановок. Приложение сравнит ваш порядок посещения городов с оптимальным и покажет на карте участки маршрута, стоимость, время в пути и ссылки на поиск билетов.

Можно выбрать перелёты, поезда и автобусы, включить фильтр прямых рейсов и задать стоимость часа в пути. В личном кабинете доступны сохранённые маршруты и история расчётов.

## Архитектура

Фронтенд на HTML, CSS и JavaScript использует Leaflet для карты и обращается к API по относительным путям `/api/`. При развёртывании nginx раздаёт фронтенд и проксирует HTTP и WebSocket в Django ASGI. Бэкенд представляет собой модульный монолит на Django и Django REST Framework. Приложения взаимодействуют через `services.py`.

```mermaid
flowchart LR
    UI["Браузер · JavaScript и Leaflet"] --> Nginx["nginx"]
    Nginx --> API["Django ASGI"]
    API --> Routing["routing"]
    API --> Reference["reference"]
    API --> Accounts["accounts"]
    Routing --> Reference
    Routing --> Avia["avia"]
    Routing --> Ground["ground"]
    Reference --> DB[("SQLite / PostgreSQL")]
    Accounts --> DB
    Avia --> DB
    Avia --> TP["Travelpayouts"]
    Avia --> Redis[("Redis")]
    Beat["Celery Beat"] --> Redis
    Redis --> Worker["Celery worker"]
    Worker --> Avia
```

| Компонент | Назначение |
| --- | --- |
| [`routing`](backend/routing) | Сравнивает порядок пользователя с оптимальным, подбирает транспорт и формирует альтернативы. |
| [`reference`](backend/reference) | Хранит справочник городов, обслуживает поиск и формирует ссылки на билеты. |
| [`avia`](backend/avia) | Получает цены перелётов из Travelpayouts и хранит кэш в базе. При отсутствии данных запрашивает цены во время расчёта. Устаревшие цены отдаёт из кэша и ставит обновление в очередь. |
| [`ground`](backend/ground) | Оценивает стоимость и длительность поездок на поездах и автобусах по демоданным. |
| [`accounts`](backend/accounts) | Регистрация, вход по JWT, профиль, сохранённые маршруты и история. |
| Redis и Celery | Redis хранит очередь и блокировки от повторных запросов. Воркер обновляет авиакэш, а Celery Beat планирует прогрев популярных направлений и очистку прошлых дат. |

Алгоритм Хелда–Карпа ищет оптимальный порядок остановок при заданных старте и финише. Дата каждого участка зависит от суммарного числа дней в уже посещённых городах. Критерий оптимизации — `цена + часы в пути × стоимость часа`. Данные для расчёта подготавливаются до запуска алгоритма.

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

- По умолчанию используется SQLite. Для PostgreSQL задайте `POSTGRES_DB` и параметры подключения из [шаблона `.env.example`](backend/.env.example).
- Шаблон `.env` включает демоданные для всех видов транспорта. Для реальных цен на перелёты задайте `TRAVELPAYOUTS_MOCK=0` и `TRAVELPAYOUTS_TOKEN`. Наземные цены остаются демонстрационными при `GROUND_MOCK=1`.
- Для фонового обновления цен установите зависимости брокера командой `python -m pip install "celery[redis]>=5.4,<6"` и запустите Redis по адресу `REDIS_URL`. В отдельных терминалах с активированным окружением выполните `python -m celery -A config worker --pool=solo` и `python -m celery -A config beat` из `backend/`.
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

Расчёт принимает `origin`, `destination`, `stops` (список объектов с `city` и `days`) и `start_date` в формате `YYYY-MM-DD`. Дополнительно можно передать `hour_cost`, `transport_modes` и `direct_only`. Ответ содержит исходный маршрут (`your`), оптимальный (`optimal`), экономию (`saving`) и доступные альтернативы (`alternatives`).

## Развёртывание с nginx

[Конфигурация nginx](deploy/nginx/aviaroutes.conf) раздаёт `frontend/` по `/` и проксирует `/api/` и `/ws/` на `127.0.0.1:8000`. Внешние запросы к `/api/chat/internal/` получают `404`. Если подключён AI-воркер, он обращается к Django напрямую по `DJANGO_API_URL=http://127.0.0.1:8000`.

После установки зависимостей и миграций по инструкции локального запуска запустите Django через ASGI из `backend/`.

```sh
python -m pip install "uvicorn[standard]>=0.34,<1"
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

В режиме `?mock=1` или при отсутствии API приложение рассчитывает маршруты в браузере и хранит демо-профиль, сохранённые маршруты и историю в `localStorage`.
