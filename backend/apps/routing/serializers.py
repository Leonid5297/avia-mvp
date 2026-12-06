from rest_framework import serializers

from apps.reference.services import CITY_CODE_ERROR, CITY_CODE_PATTERN

from .services import TRANSPORT_MODES

CODE_ERRORS = {"invalid": CITY_CODE_ERROR}


class StopSerializer(serializers.Serializer):
    city = serializers.RegexField(CITY_CODE_PATTERN, error_messages=CODE_ERRORS)
    days = serializers.IntegerField(min_value=1, max_value=60)


class CalculateRouteSerializer(serializers.Serializer):
    origin = serializers.RegexField(CITY_CODE_PATTERN, error_messages=CODE_ERRORS)
    destination = serializers.RegexField(CITY_CODE_PATTERN, error_messages=CODE_ERRORS)
    stops = StopSerializer(many=True, allow_empty=True)
    start_date = serializers.DateField(input_formats=["%Y-%m-%d"])
    end_date = serializers.DateField(input_formats=["%Y-%m-%d"], required=False)
    # Стоимость часа в пути, ₽: чем больше, тем сильнее оптимизация смещается к времени.
    hour_cost = serializers.IntegerField(min_value=0, max_value=5000, required=False)
    transport_modes = serializers.ListField(
        child=serializers.ChoiceField(choices=TRANSPORT_MODES), allow_empty=False, required=False,
        max_length=len(TRANSPORT_MODES),
    )
    direct_only = serializers.BooleanField(required=False)
