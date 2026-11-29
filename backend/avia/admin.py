from django.contrib import admin

from .models import FetchLog, PriceCache


@admin.register(PriceCache)
class PriceCacheAdmin(admin.ModelAdmin):
    list_display = ("origin", "destination", "date", "price", "found_at")
    list_filter = ("origin", "destination")
    search_fields = ("origin", "destination")
    date_hierarchy = "date"


@admin.register(FetchLog)
class FetchLogAdmin(admin.ModelAdmin):
    list_display = ("origin", "destination", "month", "fetched_at")
    search_fields = ("origin", "destination")
    date_hierarchy = "fetched_at"
