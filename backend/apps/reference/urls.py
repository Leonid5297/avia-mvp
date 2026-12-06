from django.urls import path

from . import views

urlpatterns = [
    path("cities/search", views.CitySearchView.as_view()),
    path("deeplink", views.DeeplinkView.as_view()),
]
