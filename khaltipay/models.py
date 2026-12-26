import uuid

from django.db import models

from payments.models import ExtraPayment
from reservations.models import Reservation


def generate_order_id():
    return f"KHL-{uuid.uuid4().hex[:20]}"


class KhaltiTransaction(models.Model):
    """One row for every time a driver is sent to Khalti."""

    PURPOSE_CHOICES = [("booking", "Booking"), ("fine", "Overstay fine"), ("extension", "Booking extension")]
    STATUS_CHOICES = [
        ("initiated", "Initiated"),
        ("pending", "Pending"),
        ("completed", "Completed"),
        ("canceled", "Cancelled / expired"),
        ("failed", "Failed"),
        ("refunded", "Refunded"),
    ]
    OPEN_STATUSES = ("initiated", "pending")

    order_id = models.CharField(max_length=40, unique=True, editable=False, default=generate_order_id)
    pidx = models.CharField(max_length=64, unique=True)
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="khalti_transactions")
    extra_payment = models.ForeignKey(
        ExtraPayment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    purpose = models.CharField(max_length=12, choices=PURPOSE_CHOICES)
    extension_hours = models.PositiveSmallIntegerField(null=True, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="initiated")
    transaction_id = models.CharField(max_length=64, blank=True, default="")
    needs_refund = models.BooleanField(
        default=False, help_text="Money was received but could not be applied to the booking."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.order_id} - {self.get_status_display()}"

    @property
    def amount_paisa(self):
        return int(self.amount * 100)
