# Авиамаршруты — MVP

Подбор оптимального порядка городов для поездки по России: цена перелётов + поезда/автобусы,
сравнение «ваш порядок / оптимальный» (алгоритм Хелда–Карпа).

## Запуск демо (одна команда после установки)

```bash
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate          # создаст таблицы accounts (профили, сохранённые, история)
python manage.py loaddata reference/fixtures/cities.json   # если база пустая (в db.sqlite3 уже есть)
python manage.py runserver
```

Открыть <http://127.0.0.1:8000/> — Django сам отдаёт `frontend/` и `/api/`.
Leaflet и контур карты входят в проект. Интернет нужен для загрузки внешних шрифтов
и обращения к реальным поставщикам цен. Redis не обязателен: без него блокировки
отключаются, расчёт работает.

Файл `backend/.env` включает имитацию: `TRAVELPAYOUTS_MOCK=1` (цены авиа по расстоянию и дню недели)
и `GROUND_MOCK=1` (поезда/автобусы). Для реальных цен: убрать `TRAVELPAYOUTS_MOCK`, задать `TRAVELPAYOUTS_TOKEN`.

Тесты: `python manage.py test` (должно быть ~70 тестов, включая сверку Хелда–Карпа с перебором).

## Режимы фронтенда

- Обычный (`/`): сервер → реальный расчёт; в левом нижнем углу плашка с источником данных.
- `?mock=1`: только мок на `flights.js`, сервер не нужен.
- Без сервера (GitHub Pages) сайт сам откатывается на мок — плашка «демо-режим».
- Без сервера (GitHub Pages) сайт работает в **демо-режиме**: расчёт идёт в браузере, а вход, профиль, ♥ и история
  хранятся в localStorage этого браузера (данные никуда не отправляются; для демонстрации, не для реальных паролей).

## Публикация демо на GitHub Pages

1. Залить проект в репозиторий (корень репозитория = папка `aviaroutes/`, ветка `main`).
2. Settings → Pages → Source: **GitHub Actions**.
3. `git push` — workflow `.github/workflows/pages.yml` опубликует папку `frontend/`.
   Адрес: `https://<логин>.github.io/<репозиторий>/`.
Файлы `backend/.env` и `db.sqlite3` в `.gitignore` и в репозиторий не попадут.

## Аккаунты (JWT)

Вход, регистрация и профиль: `#login`, `#register`, `#profile` (данные, фото, сохранённые ♥, история, смена пароля).
Данные всех форм уходят на сервер. JWT (HS256) реализован на стандартной библиотеке — новых зависимостей нет.
Access живёт 15 мин, refresh 7 дней; выход и смена пароля отзывают все выданные токены.
Для прода задайте `JWT_SIGNING_KEY` и `DJANGO_SECRET_KEY`. Токены хранятся в localStorage (риск XSS — весь
пользовательский текст в разметке экранируется). Если `makemigrations` покажет изменения в `accounts` —
выполните его и `migrate`: миграция написана вручную.

## API

- `GET /api/cities/search?q=мос`
- `POST /api/calculate-route/` — `{origin, destination, stops:[{city,days}], start_date:"YYYY-MM-DD", hour_cost?, transport_modes?, direct_only?}` (коды городов из справочника)
  `transport_modes` задаёт предпочтения для `your` и `optimal`. Альтернативы сравнивают все виды транспорта (`plane`, `train`, `bus`).
  При `direct_only: true` во всех вариантах учитываются только прямые перелёты на даты маршрута.
  В ответе `alternatives` содержит дополнительные маршруты `{kind, route}`, а `meta.overall_kind` указывает на лучший по цене и времени маршрут среди всех видов транспорта.
- `GET /api/deeplink?mode=plane|train|bus&origin=MOW&destination=LED&date=2026-12-20`
- `GET /api/health/`
- `POST /api/auth/register/`, `/api/auth/login/`, `/api/auth/refresh/`, `/api/auth/logout/`
- `GET|PATCH /api/profile/`, `POST /api/profile/password/`
- `GET|POST /api/saved-routes/`, `DELETE /api/saved-routes/<id>/`
- `GET|DELETE /api/history/`, `DELETE /api/history/<id>/` (расчёты залогиненного пользователя пишутся автоматически)

## Что в MVP имитируется

Цены авиа (Travelpayouts), поезда и автобусы (Яндекс.Расписания). Контракты `avia.get_matrix`
и `ground.get_option(s)` не меняются при подключении реальных API. Время вылета/авиакомпания в
ответе не приходят (month-matrix отдаёт только цену), поэтому в интерфейсе показаны вид транспорта,
длительность и ссылка на покупку.
