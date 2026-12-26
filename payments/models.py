import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from reservations.models import Reservation


def generate_transaction_uuid():
    """Named function (not a lambda) so Django can write it into migrations."""
    return f"PSN-{uuid.uuid4().hex[:20]}"


def generate_extra_uuid():
    return f"EXT-{uuid.uuid4().hex[:20]}"


class Payment(models.Model):

    METHOD_CHOICES = [
        ("esewa", "eSewa"),
        ("khalti", "Khalti"),
        ("cash", "Cash"),
    ]

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("success", "Success"),
        ("failed", "Failed"),
    ]

    reservation = models.OneToOneField(
        Reservation,
        on_delete=models.CASCADE,
        related_name="payment",
    )

    method = models.CharField(max_length=20, choices=METHOD_CHOICES)

    amount = models.DecimalField(max_digits=10, decimal_places=2)

    transaction_uuid = models.CharField(
        max_length=100, unique=True, editable=False, default=generate_transaction_uuid,
    )

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")

    gateway_reference = models.CharField(max_length=150, blank=True, default="")

    paid_at = models.DateTimeField(null=True, blank=True)

    collected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", help_text="Gate staff member who collected the cash.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.reservation.reference} - {self.method} - {self.status}"


class ExtraPayment(models.Model):
    """Money paid AFTER the booking: an overstay fine, or extra parking time."""

    KIND_CHOICES = [("fine", "Overstay fine"), ("extension", "Booking extension")]
    METHOD_CHOICES = Payment.METHOD_CHOICES
    STATUS_CHOICES = Payment.STATUS_CHOICES

    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="extra_payments")
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    method = models.CharField(max_length=20, choices=METHOD_CHOICES)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    extension_hours = models.PositiveSmallIntegerField(null=True, blank=True)
    transaction_uuid = models.CharField(max_length=100, unique=True, editable=False, default=generate_extra_uuid)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    gateway_reference = models.CharField(max_length=150, blank=True, default="")
    applied = models.BooleanField(default=False, help_text="The effect (fine cleared / time added) was applied.")
    paid_at = models.DateTimeField(null=True, blank=True)
    collected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reservation.reference} - {self.get_kind_display()} - {self.status}"

    @transaction.atomic
    def mark_success(self, gateway_reference="", collected_by=None):
        """Record the payment and apply its effect exactly once. Returns True if applied."""
        if self.status == "success" and self.applied:
            return True
        r = Reservation.objects.select_for_update().get(pk=self.reservation_id)
        self.status, self.paid_at = "success", timezone.now()
        self.gateway_reference = gateway_reference or self.gateway_reference
        if collected_by is not None:
            self.collected_by = collected_by

        applied = False
        if self.kind == "fine":
            r.fine_paid, r.fine_paid_at = True, self.paid_at
            r.save(update_fields=["fine_paid", "fine_paid_at"])
            applied = True
        elif self.kind == "extension" and r.status == "confirmed" and self.extension_hours:
            r.end_time = r.end_time + timedelta(hours=self.extension_hours)
            r.total_amount = r.total_amount + int(self.amount)
            r.expiry_warning_sent = False
            r.save(update_fields=["end_time", "total_amount", "expiry_warning_sent"])
            applied = True
        self.applied = applied
        self.save()
        return applied
