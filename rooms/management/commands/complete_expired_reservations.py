"""
Management command to automatically transition expired approved reservations to 'completed'.
Can be executed periodically via Windows Task Scheduler or cron:
    python manage.py complete_expired_reservations
"""

from django.core.management.base import BaseCommand
from django.utils import timezone

from rooms.services import complete_expired_reservations


class Command(BaseCommand):
    help = "Automatically marks approved reservations whose scheduled end times have passed as completed."

    def handle(self, *args, **options):
        now = timezone.localtime()
        self.stdout.write(f"Checking for expired reservations as of {now.strftime('%Y-%m-%d %H:%M:%S')}...")
        count = complete_expired_reservations(now=now)
        if count > 0:
            self.stdout.write(
                self.style.SUCCESS(f"Successfully auto-completed {count} expired reservation(s).")
            )
        else:
            self.stdout.write("No expired reservations needed completion.")
