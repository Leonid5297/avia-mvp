from rest_framework import serializers

IATA = r"^[A-Za-z]{3}$"
IATA_ERROR = {"invalid": "Ожидается IATA-код из 3 букв."}


class StopSerializer(serializers.Serializer):
    city = serializers.RegexField(IATA, error_messages=IATA_ERROR)
    days = serializers.IntegerField(min_value=1, max_value=60)


class CalculateRouteSerializer(serializers.Serializer):
    origin = serializers.RegexField(IATA, error_messages=IATA_ERROR)
    destination = serializers.RegexField(IATA, error_messages=IATA_ERROR)
    stops = StopSerializer(many=True, allow_empty=True)
    start_date = serializers.DateField(input_formats=["%Y-%m-%d"])
    # Стоимость часа в пути, ₽: чем больше, тем сильнее оптимизация смещается к времени.
    hour_cost = serializers.IntegerField(min_value=0, max_value=5000, required=False)
