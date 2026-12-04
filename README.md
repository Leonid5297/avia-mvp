# Авиамаршруты

Планировщик поездок по России через несколько городов. Укажите старт, финиш, дату выезда и длительность остановок. Приложение сравнит ваш порядок посещения городов с оптимальным и покажет на карте участки маршрута, стоимость, время в пути и ссылки на поиск билетов.

Можно выбрать перелёты, поезда и автобусы, включить фильтр прямых рейсов и задать стоимость часа в пути. В личном кабинете доступны сохранённые маршруты и история расчётов.

## Архитектура

Фронтенд на HTML, CSS и JavaScript использует Leaflet для карты и обращается к API по относительным путям `/api/`. Бэкенд представляет собой модульный монолит на Django и Django REST Framework. Приложения взаимодействуют через `services.py`.

```mermaid
flowchart LR
    UI["Браузер · JavaScript и Leaflet"] --> API["Django REST Framework"]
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

## Демо на GitHub Pages

При пуше в `main` публикуется `frontend/`, если в настройках GitHub Pages выбран источник **GitHub Actions**. [Конфигурация публикации](.github/workflows/pages.yml).

В режиме `?mock=1` или при отсутствии API приложение рассчитывает маршруты в браузере и хранит демо-профиль, сохранённые маршруты и историю в `localStorage`.
