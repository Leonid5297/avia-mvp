from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from . import services
from .tokens import TokenError


class JWTAuthentication(BaseAuthentication):
    """Authorization: Bearer <access-токен>. Нет заголовка — анонимный запрос."""

    def authenticate(self, request):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        if not header:
            return None
        parts = header.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise AuthenticationFailed("Неверный заголовок Authorization.")
        try:
            return services.user_from_token(parts[1], "access"), parts[1]
        except TokenError as exc:
            raise AuthenticationFailed(str(exc))

    def authenticate_header(self, request):
        return 'Bearer realm="api"'


class OptionalJWTAuthentication(JWTAuthentication):
    """Для публичных эндпоинтов, где вход нужен только чтобы вести историю:
    просроченный или плохой токен не ломает запрос, а делает его анонимным."""

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except AuthenticationFailed:
            return None
