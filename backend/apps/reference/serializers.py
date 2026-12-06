from rest_framework import serializers

from .services import CITY_CODE_ERROR, CITY_CODE_PATTERN, SUPPORTED_DEEPLINK_MODES


class CitySerializer(serializers.Serializer):
    name = serializers.CharField()
    iata = serializers.CharField()
    country_code = serializers.CharField()
    lat = serializers.FloatField()
    lon = serializers.FloatField()


class CitySearchParamsSerializer(serializers.Serializer):
    q = serializers.CharField(allow_blank=True, required=False, default="", max_length=100)


class DeeplinkParamsSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=list(SUPPORTED_DEEPLINK_MODES))
    origin = serializers.RegexField(CITY_CODE_PATTERN, error_messages={"invalid": CITY_CODE_ERROR})
    destination = serializers.RegexField(CITY_CODE_PATTERN, error_messages={"invalid": CITY_CODE_ERROR})
    date = serializers.DateField(input_formats=["%Y-%m-%d"])

    def validate(self, attrs):
        if attrs["origin"].upper() == attrs["destination"].upper():
            raise serializers.ValidationError("Пункты отправления и назначения совпадают.")
        return attrs
