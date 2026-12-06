from django.conf import settings
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path, re_path
from django.views.static import serve


def health(request):
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health),
    path("api/", include("apps.reference.urls")),
    path("api/", include("apps.routing.urls")),
    path("api/", include("apps.accounts.urls")),
    path("api/chat/", include("apps.chat.urls")),
]

# Для локального запуска без nginx: фронтенд из ../frontend по тому же origin.
# В проде статику раздаёт nginx, а FRONTEND_DIR не задан.
if settings.FRONTEND_DIR:
    urlpatterns += [
        re_path(r"^$", serve, {"path": "index.html", "document_root": settings.FRONTEND_DIR}),
        re_path(r"^(?P<path>(?:assets/.+|[\w.-]+\.(?:js|css|png|svg|ico)))$", serve, {"document_root": settings.FRONTEND_DIR}),
    ]
