from django.urls import path

from . import views

urlpatterns = [
    path("calculate-route/", views.CalculateRouteView.as_view()),
]
