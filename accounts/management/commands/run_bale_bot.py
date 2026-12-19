"""اجرای ربات پاسخگوی بله در پس‌زمینه برای پاسخ به /start و کد اتصال."""
import time

from django.core.management.base import BaseCommand

from accounts import bale


class Command(BaseCommand):
    help = "اجرای حلقه پاسخگوی ربات پیام‌رسان بله"

    def handle(self, *args, **options):
        if not bale.get_bot_token():
            self.stdout.write("BALE_BOT_TOKEN تنظیم نشده است؛ ربات بله اجرا نشد.")
            return
        self.stdout.write("ربات پاسخگوی بله فعال شد.")
        offset = None
        while True:
            try:
                offset = bale.poll_once(offset)
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f"خطای ربات بله: {exc}")
                time.sleep(3)
            time.sleep(1)
