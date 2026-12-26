from django.contrib import admin

from spsproject.admin_utils import SafeAdminMixin

from .models import KhaltiTransaction


@admin.register(KhaltiTransaction)
class KhaltiTransactionAdmin(SafeAdminMixin, admin.ModelAdmin):
    list_display = ("order_id", "reservation", "purpose", "amount", "status_badge", "needs_refund", "created_at")
    list_filter = ("needs_refund", "status", "purpose", "created_at")
    search_fields = ("order_id", "pidx", "transaction_id", "reservation__reference")
    readonly_fields = (
        "order_id", "pidx", "reservation", "extra_payment", "purpose", "extension_hours",
        "amount", "status", "transaction_id", "created_at", "updated_at",
    )

    def has_add_permission(self, request):
        return False
