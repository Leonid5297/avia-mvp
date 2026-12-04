from datetime import date

from celery import shared_task
from django.conf import settings

from . import services
from .client import TravelpayoutsError


@shared_task(  # celery delay или apply_async
    name="avia.refresh_month", # Уникальное имя задачи в реестре Celery
    rate_limit=settings.AVIA_TASK_RATE_LIMIT, # Ограничивает частоту запуска задач этого типа "60/m" 60 зад в мин
    autoretry_for=(TravelpayoutsError,), # 	Автоматически повторяет задачу при указанных исключениях
    retry_backoff=30, # Задаёт экспоненциальное увеличение задержки между попытками
    max_retries=3, # означает 1 первоначальная попытка + 3 повторные = максимум 4 попытки выполнения задачи.
)
def refresh_month_task(origin, destination, month):
    return services.refresh_month(origin, destination, date.fromisoformat(month))


@shared_task(name="avia.warm_popular") # для celery beat 
def warm_popular_task():
    return services.warm_popular()


@shared_task(name="avia.delete_past") # для celery beat
def delete_past_task():
    services.delete_past()
