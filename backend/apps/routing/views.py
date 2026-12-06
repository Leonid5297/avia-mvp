import logging

from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import services as accounts
from apps.accounts.authentication import OptionalJWTAuthentication

from . import services
from .serializers import CalculateRouteSerializer

logger = logging.getLogger(__name__)


def error_response(message, fields=None, status=400):
    return Response({"error": message, "fields": fields or {}}, status=status)


class CalculateRouteView(APIView):
    """POST /api/calculate-route/ — оптимальный порядок городов и сравнение с порядком пользователя.

    Запрос:  {origin, destination, stops: [{city, days}], start_date, end_date?, hour_cost?, transport_modes?, direct_only?}
    Ответ:   {your, optimal, same_order, saving, meta}. Города — IATA-коды.
    Ошибки:  400 {"error": "<текст для пользователя>", "fields": {поле: [сообщения]}}

    Публичный. Если передан действующий Bearer-токен, расчёт попадает в историю пользователя.
    """

    authentication_classes = [OptionalJWTAuthentication]

    def post(self, request):
        params = CalculateRouteSerializer(data=request.data)
        if not params.is_valid():
            fields = {k: [str(e) for e in (v if isinstance(v, list) else [v])] for k, v in params.errors.items()}
            return error_response("Проверьте параметры поездки.", fields)
        try:
            result = services.calculate(**params.validated_data)
        except services.RouteInputError as exc:
            return error_response(exc.message, {exc.field: [exc.message]})
        if request.user is not None:
            try:
                accounts.record_search(request.user, result)
            except Exception:  # история — не повод ронять расчёт
                logger.exception("Не удалось записать историю запросов")
        return Response(result)
