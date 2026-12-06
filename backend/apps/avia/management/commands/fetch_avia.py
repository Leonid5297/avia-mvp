from datetime import datetime

from django.core.management.base import BaseCommand, CommandError

from apps.avia import services
from apps.avia.client import TravelpayoutsError
from apps.avia.models import PriceCache


def month_arg(value):
    return datetime.strptime(value, "%Y-%m").date()


class Command(BaseCommand):
    help = "Ручная проверка: manage.py fetch_avia MOW LED 2026-12"

    def add_arguments(self, parser):
        parser.add_argument("origin")
        parser.add_argument("destination")
        parser.add_argument("month", type=month_arg, help="Месяц в формате ГГГГ-ММ")
        parser.add_argument("--force", action="store_true", help="Запросить API, даже если данные свежие")

    def handle(self, origin, destination, month, force, **options):
        try:
            status = services.refresh_month(origin, destination, month, force=force)
        except TravelpayoutsError as exc:
            raise CommandError(str(exc))

        messages = {
            "updated": "Обновлено из API",
            "fresh": "Данные свежие, API не вызывался",
            "locked": "Обновление уже идёт, API не вызывался",
        }
        rows = PriceCache.objects.filter(
            origin=origin.upper(), destination=destination.upper(), date__year=month.year, date__month=month.month
        ).order_by("date")
        self.stdout.write(self.style.SUCCESS(f"{messages[status]}. Дат с ценой: {rows.count()}"))
        for row in rows:
            self.stdout.write(f"  {row.date}  {row.price} ₽")
