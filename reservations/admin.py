from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from spsproject.admin_utils import SafeAdminMixin
from .lot_revenue import lot_revenue
from .models import Notification, Reservation
from .revenue_report import build_report, render_pdf, report_filename


@admin.register(Reservation)
class ReservationAdmin(SafeAdminMixin, admin.ModelAdmin):
    list_display = ("reference", "user", "lot", "slot", "slot_kind", "vehicle_number", "start_time",
                    "end_time", "total_amount", "fine_info", "status_badge", "created_at")
    list_filter = ("status", "slot__slot_type", "lot", "fine_paid", "fine_waived", "created_at", "start_time")
    search_fields = ("reference", "user__username", "user__email", "vehicle_number", "slot__slot_number")
    date_hierarchy = "created_at"
    ordering = ("-id",)
    readonly_fields = ("created_at", "checked_in_by", "checked_out_by")
    actions = ["waive_fines", "export_as_csv"]

    @admin.display(description="Slot type")
    def slot_kind(self, obj):
        return obj.slot.get_slot_type_display() if obj.slot else "-"

    @admin.display(description="Fine")
    def fine_info(self, obj):
        if not obj.fine_amount:
            return "-"
        state = "paid" if obj.fine_paid else ("waived" if obj.fine_waived else "UNPAID")
        return f"Rs. {obj.fine_amount} ({state})"

    # ---- VIP / Emergency: superuser only ----------------------------------
    def _is_locked(self, request, obj):
        return bool(obj and obj.slot and obj.slot.is_restricted and not request.user.is_superuser)

    def has_change_permission(self, request, obj=None):
        return not self._is_locked(request, obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not self._is_locked(request, obj) and super().has_delete_permission(request, obj)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "slot" and not request.user.is_superuser:
            kwargs["queryset"] = db_field.related_model.objects.public()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # Hold the slot when a booking is created from the admin panel
        if (not change and obj.slot and obj.slot.status == "available"
                and obj.status in ("pending_payment", "confirmed")):
            obj.slot.status = "reserved"
            obj.slot.save(update_fields=["status"])

    @admin.action(description="Waive the unpaid fine on selected bookings (admin only)")
    def waive_fines(self, request, queryset):
        if not request.user.is_superuser and not request.user.has_perm("reservations.change_reservation"):
            self.message_user(request, "You are not allowed to waive fines.", messages.ERROR)
            return
        if not request.user.is_superuser:
            queryset = queryset.exclude(slot__slot_type__in=["vip", "emergency"])
        n = queryset.filter(fine_amount__gt=0, fine_paid=False, fine_waived=False).update(fine_waived=True)
        self.message_user(request, f"{n} fine(s) waived.", messages.SUCCESS)

    # ---- Revenue report (PDF) ---------------------------------------------
    def get_urls(self):
        info = self.model._meta.app_label, self.model._meta.model_name
        custom = [
            path("revenue-report/", self.admin_site.admin_view(self.revenue_report_view),
                 name="%s_%s_revenue_report" % info),
            path("revenue-report/download/", self.admin_site.admin_view(self.revenue_report_download),
                 name="%s_%s_revenue_report_download" % info),
            path("lot-revenue/", self.admin_site.admin_view(self.lot_revenue_view),
                 name="%s_%s_lot_revenue" % info),
        ]
        return custom + super().get_urls()

    def lot_revenue_view(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        raw_from, raw_to = request.GET.get("from", ""), request.GET.get("to", "")
        today, error, dates = timezone.localdate(), "", []
        for raw in (raw_from, raw_to):
            try:
                dates.append(parse_date(raw) if raw else None)
            except ValueError:
                dates.append(None)
            if raw and dates[-1] is None:
                error = "Please choose a valid date."
        start, end = dates
        if start and start > today:
            error = "The From date cannot be in the future."
        elif start and end and end < start:
            error = "The To date cannot be before the From date."
        rows, totals = lot_revenue(None, None) if error else lot_revenue(start, end)
        context = dict(
            self.admin_site.each_context(request), title="Revenue by Parking Lot", opts=self.model._meta,
            rows=rows, totals=totals, error=error, raw_from=raw_from, raw_to=raw_to, today=today.isoformat(),
        )
        return TemplateResponse(request, "admin/reservations/lot_revenue.html", context)

    def revenue_report_view(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        today = timezone.localdate()
        context = dict(
            self.admin_site.each_context(request),
            title="Revenue Report (PDF)",
            opts=self.model._meta,
            today=today.isoformat(),
            this_month=today.strftime("%Y-%m"),
            this_year=today.year,
            download_url=reverse("admin:reservations_reservation_revenue_report_download"),
        )
        return TemplateResponse(request, "admin/reservations/revenue_report.html", context)

    def revenue_report_download(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        period = request.GET.get("period", "")
        value = (request.GET.get("value") or "").strip()
        try:
            report = build_report(period, value)
        except (ValueError, TypeError):
            messages.error(request, "Please choose a valid date, month or year for the report.")
            return redirect("admin:reservations_reservation_revenue_report")
        pdf = render_pdf(report, generated_by=request.user.get_username())
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{report_filename(report)}"'
        return response


@admin.register(Notification)
class NotificationAdmin(SafeAdminMixin, admin.ModelAdmin):
    list_display = ("user", "title", "is_read", "created_at")
    list_filter = ("is_read", "created_at")
    search_fields = ("user__username", "title", "message")
    ordering = ("-id",)