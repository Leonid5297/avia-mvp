from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    """401/403/404/405/429 и т. п. приводим к общему формату {"error": ..., "fields": {}}.
    Ошибки валидации по полям (словарь без единственного ключа detail) не трогаем."""
    response = exception_handler(exc, context)
    if response is not None and isinstance(response.data, dict) and set(response.data) == {"detail"}:
        response.data = {"error": str(response.data["detail"]), "fields": {}}
    return response
