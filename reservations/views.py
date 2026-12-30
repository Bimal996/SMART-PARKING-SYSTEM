import math

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import customer_required
from parking.models import ParkingLot
from payments.models import Payment

from .forms import ReservationForm
from .models import Notification, Reservation
from .qr import qr_png, verify_url
from .services import notify, run_overstay_check


@customer_required
def create_reservation(request, slug):
    lot = get_object_or_404(ParkingLot, slug=slug, is_active=True)
    slots = lot.slots.bookable_by(request.user).order_by("floor", "slot_number")
    vehicles = request.user.vehicles.all()
    default_vehicle = vehicles.filter(is_default=True).first() or vehicles.first()

    if request.method == "POST":
        form = ReservationForm(request.POST, lot=lot, user=request.user)
        if form.is_valid():
            vehicle_type = form.cleaned_data["vehicle_type"]
            start_time = form.cleaned_data["start_time"]
            end_time = form.cleaned_data["end_time"]
            selected_slot_number = form.cleaned_data["selected_slot"]

            hourly_rate = lot.rate_for(vehicle_type)
            duration_hours = max(1, math.ceil((end_time - start_time).total_seconds() / 3600))
            total_amount = hourly_rate * duration_hours

            with transaction.atomic():
                available_slot = lot.slots.bookable_by(request.user).select_for_update().filter(
                    slot_number=selected_slot_number,
                    status="available",
                ).first()
                if not available_slot:
                    form.add_error("selected_slot", "That parking slot was just taken. Choose another slot.")
                    return render(request, "reservations/create.html", {
                        "lot": lot, "slots": slots, "form": form, "vehicles": vehicles})

                reservation = form.save(commit=False)
                reservation.user = request.user
                reservation.lot = lot
                reservation.slot = available_slot
                reservation.hourly_rate = hourly_rate
                reservation.total_amount = total_amount
                reservation.save()

                available_slot.status = "reserved"
                available_slot.save(update_fields=["status"])

            messages.success(request, f"Slot {available_slot.slot_number} held for you. Complete payment to confirm.")
            return redirect("payments:choose", reference=reservation.reference)
    else:
        initial = {"selected_slot": request.GET.get("slot", "")}
        if default_vehicle:
            initial.update(vehicle_type=default_vehicle.vehicle_type, vehicle_number=default_vehicle.vehicle_number)
        form = ReservationForm(lot=lot, user=request.user, initial=initial)

    return render(request, "reservations/create.html", {"lot": lot, "slots": slots, "form": form, "vehicles": vehicles})


@customer_required
def my_bookings(request):
    run_overstay_check(user=request.user)  # keeps fines/alerts fresh even without a scheduler
    reservations = Reservation.objects.filter(user=request.user).select_related("lot", "slot", "payment")
    notifications = Notification.objects.filter(
        user=request.user, is_read=False, kind__in=["warning", "danger"]
    )[:5]
    return render(request, "reservations/my_bookings.html", {
        "reservations": reservations,
        "notifications": notifications,
    })


@customer_required
def reservation_detail(request, reference):
    run_overstay_check(user=request.user)
    reservation = get_object_or_404(Reservation.objects.select_related("lot", "slot"), reference=reference, user=request.user)
    return render(request, "reservations/detail.html", {
        "reservation": reservation,
        "extras": reservation.extra_payments.all() if hasattr(reservation, "extra_payments") else [],
        "total_paid": (reservation.payment.amount if reservation.booking_paid else 0)
                      + sum(e.amount for e in reservation.extra_payments.all() if e.status == "success"),
    })


@customer_required
@require_POST
def cancel_reservation(request, reference):
    """Unpaid and cash bookings cancel in one click. Paid bookings show the refund page first."""
    run_overstay_check(user=request.user)
    with transaction.atomic():
        reservation = get_object_or_404(
            Reservation.objects.select_for_update(), reference=reference, user=request.user
        )
        if not reservation.can_cancel:
            messages.error(request, "This booking can no longer be cancelled.")
            return redirect("reservations:detail", reference=reference)

        paid = reservation.paid_amount
        if paid and not request.POST.get("confirm"):
            return redirect("reservations:refund", reference=reference)

        reservation.status = "cancelled"
        reservation.cancelled_at = timezone.now()
        reservation.save(update_fields=["status", "cancelled_at"])
        if reservation.slot and reservation.slot.status == "reserved":
            reservation.slot.status = "available"
            reservation.slot.save(update_fields=["status"])
        # cash that was never handed over must not be collected any more
        Payment.objects.filter(reservation=reservation, method="cash", status="pending").update(status="failed")
        reservation.extra_payments.filter(method="cash", status="pending").update(status="failed")

    notify(request.user, "Booking Cancelled", f"Reservation {reservation.reference} has been cancelled.", kind="info", reservation=reservation)
    if paid:
        for admin in User.objects.filter(is_superuser=True, is_active=True):
            notify(admin, "Refund Needed",
                   f"{reservation.reference} was cancelled by {request.user.username}. Paid: Rs. {paid:.0f}.",
                   kind="warning", reservation=reservation)
        messages.success(request, f"Reservation {reservation.reference} has been cancelled. Contact us below for your refund.")
        return redirect("reservations:refund", reference=reference)
    messages.success(request, f"Reservation {reservation.reference} has been cancelled.")
    return redirect("reservations:my_bookings")


@customer_required
def refund_request(request, reference):
    """Admin contact details for getting money back on a paid booking."""
    reservation = get_object_or_404(Reservation, reference=reference, user=request.user)
    paid = reservation.paid_amount
    if not paid or not (reservation.can_cancel or reservation.status == "cancelled"):
        return redirect("reservations:detail", reference=reference)
    return render(request, "reservations/refund.html", {"reservation": reservation, "paid": paid})


# ---------------------------------------------------------------------------
# Booking QR code (the driver shows this to the gate staff)
# ---------------------------------------------------------------------------
@customer_required
def booking_qr(request, reference):
    """PNG of this booking's unique QR. Add ?download=1 to save it as a file."""
    reservation = get_object_or_404(Reservation, reference=reference, user=request.user)
    if not reservation.qr_available:
        raise Http404("The QR code is available once the booking is confirmed.")
    png = qr_png(verify_url(reservation, request))
    response = HttpResponse(png, content_type="image/png")
    response["Cache-Control"] = "private, no-store"
    if request.GET.get("download"):
        response["Content-Disposition"] = f'attachment; filename="ParkSmart-QR-{reservation.reference}.png"'
    return response


@customer_required
@require_POST
def dismiss_notification(request, pk):
    Notification.objects.filter(pk=pk, user=request.user).update(is_read=True)
    return redirect("reservations:my_bookings")


# ---------------------------------------------------------------------------
# Notifications (bell + full page) - every role has its own notifications
# ---------------------------------------------------------------------------
@login_required
def notifications_page(request):
    run_overstay_check(user=request.user)
    items = Notification.objects.filter(user=request.user).select_related("reservation")[:100]
    return render(request, "reservations/notifications.html", {"items": items})


@login_required
def notification_feed(request):
    """JSON used by the bell to refresh itself every 30 seconds without a page reload."""
    run_overstay_check(user=request.user)
    qs = Notification.objects.filter(user=request.user)
    return JsonResponse({
        "unread": qs.filter(is_read=False).count(),
        "items": [
            {
                "id": n.pk,
                "title": n.title,
                "message": n.message,
                "kind": n.kind,
                "is_read": n.is_read,
                "time": n.time_ago,
                "url": reverse("reservations:notification_open", args=[n.pk]),
            }
            for n in qs[:8]
        ],
    })


@login_required
def notification_open(request, pk):
    """Mark one notification read, then jump to what it is about."""
    from accounts.permissions import STAFF, get_role

    n = get_object_or_404(Notification, pk=pk, user=request.user)
    if not n.is_read:
        n.is_read = True
        n.save(update_fields=["is_read"])
    if get_role(request.user) == STAFF:
        return redirect("staffportal:notifications")
    if n.reservation_id and n.reservation.user_id == request.user.pk:
        return redirect("reservations:detail", reference=n.reservation.reference)
    return redirect("reservations:notifications")


@login_required
@require_POST
def notifications_read_all(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": True})
    return redirect(request.META.get("HTTP_REFERER") or "reservations:notifications")