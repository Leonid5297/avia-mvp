from django.db import models


class PriceCache(models.Model):
    """Минимальная цена перелёта на дату. Города — IATA-коды, а не FK:
    границы между приложениями проходят только через services.py."""

    origin = models.CharField("Откуда", max_length=3)
    destination = models.CharField("Куда", max_length=3)
    date = models.DateField("Дата вылета")
    price = models.PositiveIntegerField("Цена, ₽")
    direct_price = models.PositiveIntegerField("Цена прямого рейса, ₽", null=True, blank=True)
    found_at = models.DateTimeField("Цена найдена")

    class Meta:
        db_table = "price_cache"
        verbose_name = "цена"
        verbose_name_plural = "цены"
        constraints = [
            models.UniqueConstraint(fields=["origin", "destination", "date"], name="price_cache_unique_route_date"),
        ]
        indexes = [models.Index(fields=["date"], name="price_cache_date_idx")]

    def __str__(self):
        return f"{self.origin}→{self.destination} {self.date}: {self.price} ₽"


class FetchLog(models.Model):
    """Когда пара + месяц последний раз запрашивались в Travelpayouts.

    Отличает «не запрашивали» от «запрашивали, рейсов нет» и определяет свежесть:
    `found_at` у цены для этого не годится — Travelpayouts сам отдаёт цены из
    своего кэша, и после обновления она может быть старой.
    """

    origin = models.CharField("Откуда", max_length=3)
    destination = models.CharField("Куда", max_length=3)
    month = models.DateField("Месяц (первое число)")
    fetched_at = models.DateTimeField("Запрошено")
    includes_direct_data = models.BooleanField(default=False)

    class Meta:
        db_table = "fetch_log"
        verbose_name = "запрос к API"
        verbose_name_plural = "запросы к API"
        constraints = [
            models.UniqueConstraint(fields=["origin", "destination", "month"], name="fetch_log_unique_route_month"),
        ]

    def __str__(self):
        return f"{self.origin}→{self.destination} {self.month:%Y-%m}"
