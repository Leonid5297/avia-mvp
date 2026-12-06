import json
import re

from rest_framework import serializers

AVATAR_RE = re.compile(r"^data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$")
AVATAR_MAX_LEN = 400_000
STATE_MAX_LEN = 6_000


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)
    first_name = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")


class LoginSerializer(serializers.Serializer):
    email = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class RefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class ProfileUpdateSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=60, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=60, required=False, allow_blank=True)
    phone = serializers.RegexField(r"^[0-9+()\-\s]*$", max_length=32, required=False, allow_blank=True,
                                   error_messages={"invalid": "Телефон: цифры, пробелы, + - ( )."})
    home_city = serializers.CharField(max_length=128, required=False, allow_blank=True)
    avatar = serializers.CharField(max_length=AVATAR_MAX_LEN, required=False, allow_blank=True)

    def validate_avatar(self, value):
        if value and not AVATAR_RE.match(value):
            raise serializers.ValidationError("Фото должно быть изображением JPEG, PNG или WebP.")
        return value


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(max_length=128, trim_whitespace=False)
    new_password = serializers.CharField(max_length=128, trim_whitespace=False)


def _check_state(value):
    if not isinstance(value, dict):
        raise serializers.ValidationError("Ожидается объект.")
    if len(json.dumps(value, ensure_ascii=False)) > STATE_MAX_LEN:
        raise serializers.ValidationError("Слишком большой объём данных.")
    if not isinstance(value.get("from"), str) or not isinstance(value.get("finish"), str):
        raise serializers.ValidationError("Нужны поля from и finish.")
    stops = value.get("stops")
    if not isinstance(stops, list) or len(stops) > 12 or not all(
        isinstance(s, dict) and isinstance(s.get("city"), str) and isinstance(s.get("days"), int) for s in stops
    ):
        raise serializers.ValidationError("stops: список {city, days}.")
    return value


class SavedRouteSerializer(serializers.Serializer):
    key = serializers.RegexField(r"^[0-9a-f]{8,64}$")
    title = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    state = serializers.JSONField()
    summary = serializers.JSONField(required=False, default=dict)

    def validate_state(self, value):
        return _check_state(value)

    def validate_summary(self, value):
        if not isinstance(value, dict) or len(json.dumps(value, ensure_ascii=False)) > STATE_MAX_LEN:
            raise serializers.ValidationError("Ожидается небольшой объект.")
        return value
