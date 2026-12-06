from hmac import compare_digest

from django.conf import settings
from redis import Redis
from redis.exceptions import RedisError
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.authentication import OptionalJWTAuthentication
from apps.routing.serializers import CalculateRouteSerializer

from . import services


class ChatSessionView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "chat_session"

    def get(self, request):
        if not settings.AI_RABBITMQ_URL or not settings.AI_INTERNAL_TOKEN:
            return Response({"enabled": False, "message": "Чат с ИИ ещё не подключён."})
        try:
            with Redis.from_url(settings.AI_REDIS_URL, socket_connect_timeout=1, socket_timeout=1) as redis:
                available = redis.exists("ai:worker:ready")
        except RedisError:
            available = False
        if not available:
            return Response({"enabled": False, "message": "AI-сервис пока недоступен."})
        session = services.open_session(request.session, request.user)
        return Response({"enabled": True, "session_id": str(session.pk)},
                        headers={"Cache-Control": "no-store"})


class WorkerClaimSerializer(serializers.Serializer):
    attempt_id = serializers.UUIDField()
    redelivered = serializers.BooleanField(default=False)


class WorkerFinishSerializer(serializers.Serializer):
    attempt_id = serializers.UUIDField()
    text = serializers.CharField(max_length=8000, required=False)
    error = serializers.CharField(max_length=200, required=False)
    route_params = CalculateRouteSerializer(required=False)

    def validate(self, attrs):
        if bool(attrs.get("text")) == bool(attrs.get("error")):
            raise serializers.ValidationError("Ожидается ответ или сообщение об ошибке.")
        return attrs


class WorkerTaskView(APIView):
    def post(self, request, task_id, action):
        token = settings.AI_INTERNAL_TOKEN
        provided = request.headers.get("Authorization", "")
        if not token or not compare_digest(provided.encode(), f"Bearer {token}".encode()):
            raise PermissionDenied()
        if action == "claim":
            data = WorkerClaimSerializer(data=request.data)
            data.is_valid(raise_exception=True)
            return Response({"accepted": services.claim(task_id, **data.validated_data)})

        data = WorkerFinishSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        params = dict(data.validated_data)
        if "route_params" in params:
            params["route_params"] = data.data["route_params"]
        event = services.finish(task_id, **params)
        return Response({"accepted": event is not None, "event": event})
