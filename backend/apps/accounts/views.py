from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import services
from .authentication import JWTAuthentication
from .serializers import (
    ChangePasswordSerializer, LoginSerializer, ProfileUpdateSerializer, RefreshSerializer,
    RegisterSerializer, SavedRouteSerializer,
)


def error_response(message, field=None, code=status.HTTP_400_BAD_REQUEST):
    return Response({"error": message, "fields": {field: [message]} if field else {}}, status=code)


def invalid(serializer):
    fields = {k: [str(e) for e in (v if isinstance(v, list) else [v])] for k, v in serializer.errors.items()}
    first = next(iter(fields.values()))[0] if fields else "Проверьте введённые данные."
    return Response({"error": first, "fields": fields}, status=status.HTTP_400_BAD_REQUEST)


def auth_payload(user, token_set):
    return {**token_set, "user": services.serialize_user(user)}


class PublicAuthView(APIView):
    """Вход/регистрация/обновление токена: без токена, с ограничением частоты (защита от перебора)."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class PrivateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]


class RegisterView(PublicAuthView):
    """POST /api/auth/register/ {email, password, first_name?} -> {access, refresh, user}"""

    def post(self, request):
        params = RegisterSerializer(data=request.data)
        if not params.is_valid():
            return invalid(params)
        try:
            user = services.register(**params.validated_data)
        except services.AccountError as exc:
            return error_response(exc.message, exc.field, exc.status)
        return Response(auth_payload(user, services.issue_tokens(user)), status=status.HTTP_201_CREATED)


class LoginView(PublicAuthView):
    """POST /api/auth/login/ {email, password} -> {access, refresh, user}"""

    def post(self, request):
        params = LoginSerializer(data=request.data)
        if not params.is_valid():
            return invalid(params)
        try:
            user = services.login(**params.validated_data)
        except services.AccountError as exc:
            return error_response(exc.message, exc.field, exc.status)
        return Response(auth_payload(user, services.issue_tokens(user)))


class RefreshView(PublicAuthView):
    """POST /api/auth/refresh/ {refresh} -> {access, refresh}"""

    def post(self, request):
        params = RefreshSerializer(data=request.data)
        if not params.is_valid():
            return invalid(params)
        try:
            return Response(services.refresh(params.validated_data["refresh"]))
        except services.AccountError as exc:
            return error_response(exc.message, exc.field, exc.status)


class LogoutView(PrivateView):
    """POST /api/auth/logout/ — отзывает все токены пользователя."""

    def post(self, request):
        services.logout(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProfileView(PrivateView):
    """GET /api/profile/ -> пользователь; PATCH — изменить имя, телефон, город, фото ("" — убрать фото)."""

    def get(self, request):
        return Response(services.serialize_user(request.user))

    def patch(self, request):
        params = ProfileUpdateSerializer(data=request.data)
        if not params.is_valid():
            return invalid(params)
        return Response(services.update_profile(request.user, params.validated_data))


class PasswordView(PrivateView):
    """POST /api/profile/password/ {old_password, new_password} -> новая пара токенов"""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        params = ChangePasswordSerializer(data=request.data)
        if not params.is_valid():
            return invalid(params)
        try:
            token_set = services.change_password(request.user, **params.validated_data)
        except services.AccountError as exc:
            return error_response(exc.message, exc.field, exc.status)
        return Response(token_set)


class SavedRoutesView(PrivateView):
    """GET /api/saved-routes/ -> {results}; POST {key, title?, state, summary?} — сохранить (идемпотентно)."""

    def get(self, request):
        return Response({"results": services.list_saved(request.user)})

    def post(self, request):
        params = SavedRouteSerializer(data=request.data)
        if not params.is_valid():
            return invalid(params)
        try:
            item, created = services.save_route(request.user, **params.validated_data)
        except services.AccountError as exc:
            return error_response(exc.message, exc.field, exc.status)
        return Response(item, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class SavedRouteDetailView(PrivateView):
    def delete(self, request, pk):
        if not services.delete_saved(request.user, pk):
            return error_response("Маршрут не найден.", code=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


class HistoryView(PrivateView):
    """GET /api/history/ -> {results} (новые первыми); DELETE — очистить."""

    def get(self, request):
        return Response({"results": services.list_history(request.user)})

    def delete(self, request):
        services.clear_history(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class HistoryDetailView(PrivateView):
    def delete(self, request, pk):
        if not services.delete_history_item(request.user, pk):
            return error_response("Запись не найдена.", code=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)
