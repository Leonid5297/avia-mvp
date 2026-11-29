from datetime import date

from celery import shared_task
from django.conf import settings

from . import services
from .client import TravelpayoutsError


@shared_task(
    name="avia.refresh_month",
    rate_limit=settings.AVIA_TASK_RATE_LIMIT,
    autoretry_for=(TravelpayoutsError,),
    retry_backoff=30,
    max_retries=3,
)
def refresh_month_task(origin, destination, month):
    return services.refresh_month(origin, destination, date.fromisoformat(month))


@shared_task(name="avia.warm_popular")
def warm_popular_task():
    return services.warm_popular()


@shared_task(name="avia.delete_past")
def delete_past_task():
    services.delete_past()
