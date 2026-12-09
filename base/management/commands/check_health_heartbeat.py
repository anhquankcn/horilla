from django.core.management.base import BaseCommand

from base.health_alerts import check_heartbeat


class Command(BaseCommand):
    help = "Cảnh báo khi quá 3 giờ không nhận được trạng thái từ hnhlocal (cron mỗi giờ)"

    def handle(self, *args, **options):
        stale = check_heartbeat()
        if stale:
            self.stdout.write(f"STALE: {', '.join(stale)}")
