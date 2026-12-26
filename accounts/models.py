from django.conf import settings
from django.db import models

from parking.models import ParkingLot

VEHICLE_CHOICES = [
    ("bike", "Bike / Scooter"),
    ("car", "Car"),
    ("suv", "SUV / Jeep"),
    ("van", "Van / Microbus"),
    ("truck", "Pickup / Truck"),
]


class UserProfile(models.Model):
    """Extra profile data for every account (kept separate from auth.User).

    `role` is only ever set on the server (sign-up views / admin), never from a form.
    """

    ROLE_CUSTOMER = "customer"
    ROLE_STAFF = "staff"
    ROLE_ADMIN = "admin"
    ROLE_CHOICES = [
        (ROLE_CUSTOMER, "Customer / Driver"),
        (ROLE_STAFF, "Parking staff"),
        (ROLE_ADMIN, "Administrator"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    phone_number = models.CharField(max_length=15, blank=True)
    address = models.CharField(max_length=255, blank=True, help_text="e.g. Lakeside, Pokhara")
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=ROLE_CUSTOMER)
    avatar = models.ImageField(upload_to="avatars/", blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Profile: {self.user.username}"


class ParkingStaff(models.Model):
    """A parking staff account. The administrator controls approval and the final lot."""

    PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
    STATUS_CHOICES = [
        (PENDING, "Pending approval"),
        (APPROVED, "Approved"),
        (REJECTED, "Rejected"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="parking_staff"
    )
    requested_lot = models.ForeignKey(
        ParkingLot, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="staff_requests", help_text="Lot the applicant asked for at registration.",
    )
    parking_lot = models.ForeignKey(
        ParkingLot, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="staff_members", help_text="Final lot, assigned by the administrator.",
    )
    approval_status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    is_active = models.BooleanField(default=True, help_text="Untick to suspend this staff member.")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Parking staff"
        verbose_name_plural = "Parking staff"

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.get_approval_status_display()})"

    @property
    def can_work(self):
        """True only for an approved, active staff member who has been given a lot."""
        return (
            self.approval_status == self.APPROVED
            and self.is_active
            and self.parking_lot_id is not None
            and self.user.is_active
        )


class Vehicle(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="vehicles")
    nickname = models.CharField(max_length=40, blank=True, help_text="e.g. My Scooty")
    vehicle_type = models.CharField(max_length=10, choices=VEHICLE_CHOICES, default="car")
    vehicle_number = models.CharField(max_length=20, help_text="e.g. GA 2 PA 1234")
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_default", "-created_at"]
        unique_together = ("user", "vehicle_number")

    def __str__(self):
        return f"{self.vehicle_number} ({self.get_vehicle_type_display()})"

    def save(self, *args, **kwargs):
        self.vehicle_number = " ".join(self.vehicle_number.upper().split())
        super().save(*args, **kwargs)
        if self.is_default:
            Vehicle.objects.filter(user=self.user).exclude(pk=self.pk).update(is_default=False)
