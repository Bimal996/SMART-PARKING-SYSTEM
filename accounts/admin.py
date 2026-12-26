from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group, User
from django.utils import timezone

from spsproject.admin_utils import SafeAdminMixin, install_dashboard_stats
from .admin_forms import ParkingStaffAddForm
from .models import ParkingStaff, UserProfile, Vehicle
from .permissions import get_role

admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class CustomUserAdmin(SafeAdminMixin, DjangoUserAdmin):
    list_display = ("username", "email", "first_name", "last_name", "role", "is_active", "date_joined", "last_login")
    list_filter = ("is_staff", "is_superuser", "is_active", "date_joined")
    search_fields = ("username", "email", "first_name", "last_name")
    ordering = ("-date_joined",)
    date_hierarchy = "date_joined"

    @admin.display(description="Role")
    def role(self, obj):
        return get_role(obj)


@admin.register(UserProfile)
class UserProfileAdmin(SafeAdminMixin, admin.ModelAdmin):
    list_display = ("user", "phone_number", "address", "role", "created_at")
    list_filter = ("role", "created_at")
    search_fields = ("user__username", "user__email", "phone_number", "address")
    ordering = ("-id",)


@admin.register(Vehicle)
class VehicleAdmin(SafeAdminMixin, admin.ModelAdmin):
    list_display = ("vehicle_number", "vehicle_type", "user", "is_default", "created_at")
    list_filter = ("vehicle_type", "is_default")
    search_fields = ("vehicle_number", "user__username", "user__email")


@admin.register(ParkingStaff)
class ParkingStaffAdmin(SafeAdminMixin, admin.ModelAdmin):
    """Staff Management: approve, reject, activate, deactivate and assign the final lot."""

    list_display = ("user", "full_name", "phone", "requested_lot", "parking_lot", "status_badge", "is_active", "created_at")
    list_filter = ("approval_status", "is_active", "parking_lot")
    search_fields = ("user__username", "user__email", "user__first_name", "user__last_name")
    readonly_fields = ("requested_lot", "reviewed_by", "reviewed_at", "created_at")
    fields = ("user", "requested_lot", "parking_lot", "approval_status", "is_active",
              "rejection_reason", "reviewed_by", "reviewed_at", "created_at")
    actions = ["approve_selected", "reject_selected", "activate_selected", "deactivate_selected", "export_as_csv"]
    ordering = ("approval_status", "-created_at")
    add_fields = ("existing_user", "full_name", "phone", "email", "password",
                  "parking_lot", "approval_status", "is_active", "rejection_reason")

    def get_form(self, request, obj=None, change=False, **kwargs):
        if obj is None:
            kwargs["form"] = ParkingStaffAddForm
        return super().get_form(request, obj, change=change, **kwargs)

    def get_fields(self, request, obj=None):
        return self.add_fields if obj is None else self.fields

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        return tuple(super().get_readonly_fields(request, obj)) + ("user",)

    @admin.display(description="Name")
    def full_name(self, obj):
        return obj.user.get_full_name() or obj.user.username

    @admin.display(description="Phone")
    def phone(self, obj):
        profile = getattr(obj.user, "profile", None)
        return profile.phone_number if profile else "-"

    @admin.display(description="Approval", ordering="approval_status")
    def status_badge(self, obj):
        from spsproject.admin_utils import status_badge
        return status_badge(obj.approval_status, obj.get_approval_status_display())

    def save_model(self, request, obj, form, change):
        if not change:
            obj.user = form.save_account()
        # Record who reviewed: on a status change, or when added as already approved/rejected.
        status_changed = change and "approval_status" in form.changed_data
        added_reviewed = not change and obj.approval_status in (ParkingStaff.APPROVED, ParkingStaff.REJECTED)
        if status_changed or added_reviewed:
            obj.reviewed_by, obj.reviewed_at = request.user, timezone.now()
        if obj.approval_status == ParkingStaff.APPROVED and not obj.parking_lot_id:
            obj.parking_lot = obj.requested_lot
        super().save_model(request, obj, form, change)

    @admin.action(description="Approve selected (assign the requested lot if none chosen)")
    def approve_selected(self, request, queryset):
        done = skipped = 0
        for staff in queryset:
            lot = staff.parking_lot or staff.requested_lot
            if lot is None:
                skipped += 1
                continue
            staff.parking_lot, staff.approval_status, staff.is_active = lot, ParkingStaff.APPROVED, True
            staff.rejection_reason, staff.reviewed_by, staff.reviewed_at = "", request.user, timezone.now()
            staff.save()
            done += 1
        if done:
            self.message_user(request, f"{done} staff member(s) approved.", messages.SUCCESS)
        if skipped:
            self.message_user(request, f"{skipped} skipped: no parking lot chosen. Open them and assign a lot first.", messages.WARNING)

    @admin.action(description="Reject selected")
    def reject_selected(self, request, queryset):
        n = queryset.update(approval_status=ParkingStaff.REJECTED, reviewed_by=request.user, reviewed_at=timezone.now())
        self.message_user(request, f"{n} application(s) rejected.", messages.SUCCESS)

    @admin.action(description="Activate selected")
    def activate_selected(self, request, queryset):
        n = queryset.update(is_active=True)
        self.message_user(request, f"{n} staff account(s) activated.", messages.SUCCESS)

    @admin.action(description="Deactivate selected (suspend access)")
    def deactivate_selected(self, request, queryset):
        n = queryset.update(is_active=False)
        self.message_user(request, f"{n} staff account(s) deactivated.", messages.SUCCESS)


install_dashboard_stats()