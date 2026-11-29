from django.conf import settings
from django.db import models


class Profile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    phone = models.CharField(max_length=32, blank=True)
    home_city = models.CharField(max_length=128, blank=True)
    # Фото — data-URL уже уменьшенного изображения (~20–60 КБ): без Pillow и раздачи media.
    avatar = models.TextField(blank=True)
    # Растёт при выходе и смене пароля: все выданные ранее токены перестают действовать.
    token_version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "профиль"
        verbose_name_plural = "профили"

    def __str__(self):
        return f"Профиль {self.user}"


class SavedRoute(models.Model):
    """Маршрут, отмеченный сердечком. `state` — параметры поиска (чтобы открыть заново)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_routes")
    key = models.CharField(max_length=64)  # отпечаток поиска + варианта; считает клиент
    title = models.CharField(max_length=200, blank=True)
    state = models.JSONField()
    summary = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "сохранённый маршрут"
        verbose_name_plural = "сохранённые маршруты"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="saved_route_unique_user_key"),
        ]

    def __str__(self):
        return f"{self.user}: {self.title}"


class SearchHistory(models.Model):
    """Запись о расчёте маршрута залогиненным пользователем."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="search_history")
    title = models.CharField(max_length=200, blank=True)
    state = models.JSONField()
    summary = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField()

    class Meta:
        verbose_name = "запрос маршрута"
        verbose_name_plural = "история запросов"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.user}: {self.title}"
