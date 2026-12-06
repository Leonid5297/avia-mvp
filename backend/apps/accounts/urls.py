from django.urls import path

from . import views

urlpatterns = [
    path("auth/register/", views.RegisterView.as_view()),
    path("auth/login/", views.LoginView.as_view()),
    path("auth/refresh/", views.RefreshView.as_view()),
    path("auth/logout/", views.LogoutView.as_view()),
    path("profile/", views.ProfileView.as_view()),
    path("profile/password/", views.PasswordView.as_view()),
    path("saved-routes/", views.SavedRoutesView.as_view()),
    path("saved-routes/<int:pk>/", views.SavedRouteDetailView.as_view()),
    path("history/", views.HistoryView.as_view()),
    path("history/<int:pk>/", views.HistoryDetailView.as_view()),
]
