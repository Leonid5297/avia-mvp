from django.contrib import admin

from .models import Profile, SavedRoute, SearchHistory


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "home_city", "created_at")
    exclude = ("avatar",)


@admin.register(SavedRoute)
class SavedRouteAdmin(admin.ModelAdmin):
    list_display = ("user", "title", "created_at")


@admin.register(SearchHistory)
class SearchHistoryAdmin(admin.ModelAdmin):
    list_display = ("user", "title", "created_at")
