from django.db import models
from django.urls import reverse


class ParkingLot(models.Model):
    CITY_CHOICES = [
        ("Dhangadhi", "Dhangadhi"),
        ("Kathmandu", "Kathmandu"),
        ("Lalitpur", "Lalitpur"),
        ("Bhaktapur", "Bhaktapur"),
    ]

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    city = models.CharField(max_length=20, choices=CITY_CHOICES)
    address = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    image = models.ImageField(upload_to="lots/", blank=True, null=True)
    hourly_rate_bike = models.PositiveIntegerField(default=20, help_text="NPR per hour")
    hourly_rate_car = models.PositiveIntegerField(default=50, help_text="NPR per hour")
    opening_time = models.TimeField(default="06:00")
    closing_time = models.TimeField(default="22:00")
    is_24_hours = models.BooleanField(default=False)
    has_cctv = models.BooleanField(default=True)
    has_covered_parking = models.BooleanField(default=False)
    has_ev_charging = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_city_display()})"

    def get_absolute_url(self):
        return reverse("parking:lot_detail", kwargs={"slug": self.slug})

    @property
    def hours_label(self):
        if self.is_24_hours:
            return "Open 24 hours"
        if not self.opening_time or not self.closing_time:
            return "Hours not set"
        opening = self.opening_time.strftime("%I:%M %p").lstrip("0")
        closing = self.closing_time.strftime("%I:%M %p").lstrip("0")
        return f"{opening} – {closing}"

    @property
    def google_maps_url(self):
        """Open this seeded lot at its stored coordinates in Google Maps."""
        return f"https://www.google.com/maps/search/?api=1&query={self.latitude},{self.longitude}"

    @property
    def total_slots(self):
        return self.slots.count()

    @property
    def emergency_slots(self):
        return self.slots.filter(slot_type="emergency")

    @property
    def vip_slots(self):
        return self.slots.filter(slot_type="vip")

    @property
    def available_slots_count(self):
        """Free slots that normal users can book."""
        return self.slots.public().filter(status="available").count()

    @property
    def occupancy_percent(self):
        total = self.total_slots
        if not total:
            return 0
        free = self.slots.filter(status="available").count()
        return round(((total - free) / total) * 100)

    def rate_for(self, vehicle_type):
        return self.hourly_rate_bike if vehicle_type == "bike" else self.hourly_rate_car


class ParkingSlotQuerySet(models.QuerySet):
    def public(self):
        """Only regular slots. VIP and Emergency are left out."""
        return self.filter(slot_type="regular")

    def bookable_by(self, user):
        """Superusers get every slot. Everyone else gets regular slots."""
        return self if user.is_superuser else self.public()


class ParkingSlot(models.Model):
    VEHICLE_CHOICES = [
        ("bike", "Bike / Scooter"),
        ("car", "Car"),
        ("suv", "SUV / Jeep"),
        ("van", "Van / Microbus"),
        ("truck", "Pickup / Truck"),
    ]
    STATUS_CHOICES = [
        ("available", "Available"),
        ("occupied", "Occupied"),
        ("reserved", "Reserved"),
        ("overstay", "Overstay"),
        ("maintenance", "Under Maintenance"),
    ]
    SLOT_TYPE_CHOICES = [
        ("regular", "Regular"),
        ("vip", "VIP"),
        ("emergency", "Emergency"),
    ]

    lot = models.ForeignKey(ParkingLot, on_delete=models.CASCADE, related_name="slots")
    slot_number = models.CharField(max_length=10, help_text="e.g. A1, B12")
    slot_type = models.CharField(max_length=20, choices=SLOT_TYPE_CHOICES, default="regular")
    vehicle_type = models.CharField(max_length=10, choices=VEHICLE_CHOICES, default="car")
    floor = models.CharField(max_length=20, default="Ground")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="available")

    objects = ParkingSlotQuerySet.as_manager()

    class Meta:
        ordering = ["lot", "floor", "slot_number"]
        unique_together = ("lot", "slot_number")

    def __str__(self):
        return f"{self.lot.name} - {self.slot_number}"

    @property
    def is_restricted(self):
        return self.slot_type != "regular"