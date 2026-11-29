from rest_framework import serializers

from .services import SUPPORTED_DEEPLINK_MODES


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
    origin = serializers.RegexField(r"^[A-Za-z]{3}$", error_messages={"invalid": "Ожидается IATA-код из 3 букв."})
    destination = serializers.RegexField(r"^[A-Za-z]{3}$", error_messages={"invalid": "Ожидается IATA-код из 3 букв."})
    date = serializers.DateField(input_formats=["%Y-%m-%d"])

    def validate(self, attrs):
        if attrs["origin"].upper() == attrs["destination"].upper():
            raise serializers.ValidationError("Пункты отправления и назначения совпадают.")
        return attrs
