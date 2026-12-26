from django.contrib import admin

from spsproject.admin_utils import SafeAdminMixin
from .models import ExtraPayment, Payment


@admin.register(Payment)
class PaymentAdmin(SafeAdminMixin, admin.ModelAdmin):
    list_display = ("reservation", "method", "amount", "status_badge", "collected_by", "paid_at", "created_at")
    list_filter = ("status", "method", "created_at", "paid_at")
    search_fields = ("transaction_uuid", "reservation__reference", "reservation__user__username")
    date_hierarchy = "created_at"
    ordering = ("-id",)
    readonly_fields = ("created_at", "updated_at", "transaction_uuid", "collected_by")


@admin.register(ExtraPayment)
class ExtraPaymentAdmin(SafeAdminMixin, admin.ModelAdmin):
    """Fine Management: every overstay-fine and extension payment."""

    list_display = ("reservation", "kind", "method", "amount", "extension_hours", "status_badge", "applied", "collected_by", "paid_at")
    list_filter = ("kind", "status", "method", "paid_at")
    search_fields = ("transaction_uuid", "reservation__reference", "reservation__user__username")
    date_hierarchy = "created_at"
    ordering = ("-id",)
    readonly_fields = ("created_at", "updated_at", "transaction_uuid", "collected_by", "applied")
