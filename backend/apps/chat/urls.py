from django.urls import path

from .views import ChatSessionView, WorkerTaskView


urlpatterns = [
    path("session/", ChatSessionView.as_view()),
    path("internal/tasks/<uuid:task_id>/claim/", WorkerTaskView.as_view(), {"action": "claim"}),
    path("internal/tasks/<uuid:task_id>/finish/", WorkerTaskView.as_view(), {"action": "finish"}),
]
