from django.conf import settings
from django.db import models

from parking.models import ParkingLot
from reservations.models import Reservation


class ScanLog(models.Model):
    """Every QR scan and gate action. The administrator's QR Monitoring screen reads this."""

    ACTION_CHOICES = [
        ("scan", "QR scanned"),
        ("check_in", "Check-in"),
        ("check_out", "Check-out"),
        ("cash", "Cash collected"),
        ("denied", "Denied"),
    ]

    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="scan_logs")
    lot = models.ForeignKey(ParkingLot, on_delete=models.SET_NULL, null=True, related_name="scan_logs")
    reservation = models.ForeignKey(Reservation, on_delete=models.SET_NULL, null=True, blank=True, related_name="scan_logs")
    reference = models.CharField(max_length=20, blank=True)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    ok = models.BooleanField(default=True)
    method = models.CharField(max_length=10, default="qr", help_text="qr = camera scan, manual = typed reference")
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_action_display()} {self.reference or '-'} by {self.staff}"
