"""Сервисный слой `accounts`: регистрация, вход, токены, профиль, сохранённые маршруты, история.

Другие приложения (routing) ходят сюда только через эти функции.
"""

from datetime import date

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import tokens
from .models import Profile, SavedRoute, SearchHistory
from .tokens import TokenError

User = get_user_model()

SAVED_LIMIT = 100


class AccountError(Exception):
    """Ожидаемая ошибка для пользователя: поле (может быть пустым), текст, HTTP-статус."""

    def __init__(self, message, field=None, status=400):
        super().__init__(message)
        self.message, self.field, self.status = message, field, status


# --- токены ---------------------------------------------------------------

def _profile(user):
    return Profile.objects.get_or_create(user=user)[0]


def issue_tokens(user):
    version = _profile(user).token_version
    return {
        "access": tokens.make_token(user.pk, "access", version, settings.JWT_ACCESS_TTL),
        "refresh": tokens.make_token(user.pk, "refresh", version, settings.JWT_REFRESH_TTL),
        "token_type": "Bearer",
        "expires_in": settings.JWT_ACCESS_TTL,
    }


def user_from_token(token, token_type="access"):
    """Пользователь по токену. Токен отзывается выходом / сменой пароля (token_version)."""
    payload = tokens.decode(token, expected_type=token_type)
    try:
        user = User.objects.filter(pk=int(payload.get("sub")), is_active=True).first()
    except (TypeError, ValueError):
        user = None
    if user is None:
        raise TokenError("Пользователь не найден.")
    if payload.get("ver") != _profile(user).token_version:
        raise TokenError("Токен отозван.")
    return user


def refresh(refresh_token):
    """Новая пара токенов по refresh-токену (старый refresh после обмена выбрасывается клиентом)."""
    try:
        user = user_from_token(refresh_token, "refresh")
    except TokenError as exc:
        raise AccountError(str(exc), status=401) from exc
    return issue_tokens(user)


def logout(user):
    """Отозвать все выданные токены пользователя."""
    profile = _profile(user)
    profile.token_version += 1
    profile.save(update_fields=["token_version"])


# --- регистрация и вход ------------------------------------------------------

def register(email, password, first_name=""):
    email = email.strip().lower()
    if User.objects.filter(username__iexact=email).exists():
        raise AccountError("Пользователь с таким email уже зарегистрирован.", "email")
    candidate = User(username=email, email=email, first_name=first_name)
    try:
        validate_password(password, candidate)
    except DjangoValidationError as exc:
        raise AccountError(" ".join(exc.messages), "password") from exc
    try:
        with transaction.atomic():
            user = User.objects.create_user(username=email, email=email, password=password, first_name=first_name)
            Profile.objects.create(user=user)
    except IntegrityError as exc:
        raise AccountError("Пользователь с таким email уже зарегистрирован.", "email") from exc
    return user


def login(email, password):
    user = authenticate(username=email.strip().lower(), password=password)
    if user is None:
        raise AccountError("Неверный email или пароль.", status=401)
    return user


def change_password(user, old_password, new_password):
    if not user.check_password(old_password):
        raise AccountError("Текущий пароль указан неверно.", "old_password")
    try:
        validate_password(new_password, user)
    except DjangoValidationError as exc:
        raise AccountError(" ".join(exc.messages), "new_password") from exc
    user.set_password(new_password)
    user.save(update_fields=["password"])
    logout(user)  # старые токены недействительны; клиент получает новую пару
    return issue_tokens(user)


# --- профиль ---------------------------------------------------------------------

def serialize_user(user):
    profile = _profile(user)
    return {
        "id": user.pk,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "phone": profile.phone,
        "home_city": profile.home_city,
        "avatar": profile.avatar,
        "date_joined": user.date_joined.isoformat(),
        "saved_count": user.saved_routes.count(),
        "history_count": user.search_history.count(),
    }


def update_profile(user, data):
    profile = _profile(user)
    user_fields = [f for f in ("first_name", "last_name") if f in data]
    profile_fields = [f for f in ("phone", "home_city", "avatar") if f in data]
    for f in user_fields:
        setattr(user, f, data[f])
    for f in profile_fields:
        setattr(profile, f, data[f])
    if user_fields:
        user.save(update_fields=user_fields)
    if profile_fields:
        profile.save(update_fields=profile_fields)
    return serialize_user(user)


# --- сохранённые маршруты ----------------------------------------------------------

def serialize_item(item):
    data = {"id": item.pk, "title": item.title, "state": item.state, "summary": item.summary,
            "created_at": item.created_at.isoformat()}
    if isinstance(item, SavedRoute):
        data["key"] = item.key
    return data


def list_saved(user):
    return [serialize_item(i) for i in user.saved_routes.all()]


def save_route(user, key, title, state, summary):
    """Идемпотентно: тот же key — вернуть уже сохранённый. Возвращает (элемент, создан)."""
    existing = user.saved_routes.filter(key=key).first()
    if existing:
        return serialize_item(existing), False
    if user.saved_routes.count() >= SAVED_LIMIT:
        raise AccountError(f"Можно сохранить не больше {SAVED_LIMIT} маршрутов.")
    item = SavedRoute.objects.create(user=user, key=key, title=title, state=state, summary=summary or {})
    return serialize_item(item), True


def delete_saved(user, pk):
    deleted, _ = user.saved_routes.filter(pk=pk).delete()
    return bool(deleted)


# --- история ---------------------------------------------------------------------------

def record_search(user, result):
    """Записать успешный расчёт `routing.calculate` в историю пользователя."""
    your = result["your"]
    optimal = result["optimal"] or your
    order = your["order"]
    start = date.fromisoformat(result["meta"]["start_date"])
    end = date.fromisoformat(result["meta"]["end_date"])
    state = {
        "from": order[0]["name"],
        "finish": order[-1]["name"],
        "stops": [{"city": c["name"], "days": c["days"]} for c in order[1:-1]],
        "d1": start.strftime("%d.%m.%Y"),
        "d2": end.strftime("%d.%m.%Y"),
    }
    for key in ("transport_modes", "direct_only"):
        if key in result["meta"]:
            state[key] = result["meta"][key]
    saving = result.get("saving") or {}
    summary = {
        "your_price": your["total_price"] if your["complete"] else None,
        "opt_price": optimal["total_price"] if optimal["complete"] else None,
        "saving": saving.get("price"),
        "same_order": result["same_order"],
        "optimal_order": [c["name"] for c in optimal["order"]],
    }
    stops = len(state["stops"])
    title = f"{state['from']} → {state['finish']}" + (f", {stops} гор." if stops else "")
    now = timezone.now()

    last = user.search_history.first()
    if last is not None and last.state == state:
        SearchHistory.objects.filter(pk=last.pk).update(created_at=now, summary=summary)
        return
    SearchHistory.objects.create(user=user, title=title, state=state, summary=summary, created_at=now)
    keep = list(user.search_history.values_list("pk", flat=True)[: settings.ACCOUNTS_HISTORY_LIMIT])
    user.search_history.exclude(pk__in=keep).delete()


def list_history(user):
    return [serialize_item(i) for i in user.search_history.all()]


def delete_history_item(user, pk):
    deleted, _ = user.search_history.filter(pk=pk).delete()
    return bool(deleted)


def clear_history(user):
    user.search_history.all().delete()
