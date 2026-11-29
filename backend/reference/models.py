from django.db import models


def normalize_name(value):
    """Нормализация для поиска: регистр, ё/е, лишние пробелы.

    Отдельное поле нужно, потому что SQLite сравнивает без учёта регистра
    только ASCII, а кириллицу — с учётом.
    """
    return " ".join(value.lower().replace("ё", "е").split())


class City(models.Model):
    name = models.CharField("Название", max_length=128)
    name_en = models.CharField("Название (англ.)", max_length=128, blank=True)
    name_search = models.CharField(max_length=128, db_index=True, editable=False)
    iata = models.CharField("IATA-код города", max_length=3, unique=True)
    country_code = models.CharField("Код страны", max_length=2, db_index=True)
    lat = models.FloatField("Широта")
    lon = models.FloatField("Долгота")
    # Порядок в подсказках: 2 — популярные города, 1 — остальные города РФ, 0 — прочие.
    weight = models.PositiveSmallIntegerField("Приоритет в подсказках", default=0)
    # Появится на шаге 4 (ground): код города в Яндекс.Расписаниях.
    # yandex_code = models.CharField(max_length=32, blank=True)

    class Meta:
        verbose_name = "город"
        verbose_name_plural = "города"
        ordering = ["-weight", "name"]

    def __str__(self):
        return f"{self.name} ({self.iata})"

    def save(self, *args, **kwargs):
        self.name_search = normalize_name(self.name)
        super().save(*args, **kwargs)
