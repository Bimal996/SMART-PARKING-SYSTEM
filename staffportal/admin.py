from django.contrib import admin

from spsproject.admin_utils import SafeAdminMixin
from .models import ScanLog


@admin.register(ScanLog)
class ScanLogAdmin(SafeAdminMixin, admin.ModelAdmin):
    """QR Monitoring: every scan, check-in and check-out. Read-only audit trail."""

    list_display = ("created_at", "action", "ok", "reference", "lot", "staff", "method", "detail")
    list_filter = ("action", "ok", "lot", "method", "created_at")
    search_fields = ("reference", "staff__username", "staff__first_name", "detail")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
