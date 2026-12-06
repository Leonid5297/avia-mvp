from django.contrib import admin

from .models import City


@admin.register(City)
class CityAdmin(admin.ModelAdmin):
    list_display = ("name", "iata", "country_code", "weight")
    list_filter = ("country_code", "weight")
    search_fields = ("name", "name_en", "iata")
