"""Slot lifecycle automation: expiry warnings, overstay detection, fines, no-shows.

Called by:
  * `python manage.py check_overstays`   (scheduled / looped)
  * the notification bell (context processor + live feed) and My Bookings
Every step is idempotent: running it 100 times gives the same result as once.
"""
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Notification, Reservation


def notify(user, title, message, kind="info", reservation=None):
    """Create one in-app notification (shown in the navbar bell)."""
    return Notification.objects.create(
        user=user, reservation=reservation, title=title, message=message, kind=kind
    )


def notify_lot_staff(lot, title, message, kind="info", reservation=None):
    """Alert every approved, active staff member who works at `lot`."""
    from accounts.models import ParkingStaff

    staff = ParkingStaff.objects.filter(
        parking_lot=lot, approval_status="approved", is_active=True
    ).select_related("user")
    for member in staff:
        notify(member.user, title, message, kind=kind, reservation=reservation)


class GateError(Exception):
    """A gate action was refused; the message is safe to show to the staff member."""


def check_in_reservation(reservation_id, staff_user, lot, collect_cash=False):
    """Staff check-in: slot RESERVED -> OCCUPIED. All rules are enforced here, on the server."""
    from payments.models import Payment

    with transaction.atomic():
        r = Reservation.objects.select_for_update().get(pk=reservation_id)
        if r.lot_id != lot.pk:
            raise GateError("This booking belongs to a different parking lot.")
        if not r.user.is_active:
            raise GateError("This driver's account is deactivated.")
        if r.status != "confirmed" or r.actual_entry_time:
            raise GateError(f"This booking cannot be checked in (status: {r.get_status_display()}).")
        early = timedelta(minutes=settings.SPS_SETTINGS["CHECKIN_EARLY_MINUTES"])
        now = timezone.now()
        if now < r.start_time - early:
            raise GateError(f"Too early. This booking starts at {timezone.localtime(r.start_time):%d %b, %I:%M %p}.")
        if now > r.end_time:
            raise GateError("This booking time has already ended.")

        payment = Payment.objects.select_for_update().filter(reservation=r).first()
        if payment is None:
            raise GateError("No payment found for this booking.")
        if payment.status != "success":
            if payment.method == "cash" and payment.status == "pending":
                if not collect_cash:
                    raise GateError(f"Cash payment of Rs. {r.total_amount} must be collected first.")
                payment.status, payment.paid_at = "success", now
                payment.gateway_reference, payment.collected_by = "CASH-AT-GATE", staff_user
                payment.save(update_fields=["status", "paid_at", "gateway_reference", "collected_by"])
            else:
                raise GateError("Payment has not been completed for this booking.")

        r.actual_entry_time, r.checked_in_by = now, staff_user
        r.save(update_fields=["actual_entry_time", "checked_in_by"])
        if r.slot:
            r.slot.status = "occupied"
            r.slot.save(update_fields=["status"])

    notify(
        r.user, "Checked In",
        f"Staff checked you in at slot {r.slot.slot_number if r.slot else '-'}. Please leave before "
        f"{timezone.localtime(r.end_time):%I:%M %p}.",
        kind="success", reservation=r,
    )
    return r


def check_out_reservation(reservation_id, staff_user, lot, fine_cash=False):
    """Staff check-out: OCCUPIED/OVERSTAY -> COMPLETED, slot freed, final fine locked in."""
    from payments.models import ExtraPayment

    with transaction.atomic():
        r = Reservation.objects.select_for_update().get(pk=reservation_id)
        if r.lot_id != lot.pk:
            raise GateError("This booking belongs to a different parking lot.")
        if not r.is_in_use:
            raise GateError("This vehicle is not currently checked in.")
        now = timezone.now()
        r.actual_exit_time, r.checked_out_by = now, staff_user
        r.overstay_minutes, r.fine_amount = r.calculate_overstay(now)
        r.status = "completed"
        r.save()
        if r.slot:
            r.slot.status = "available"
            r.slot.save(update_fields=["status"])
        # an unpaid cash extension is meaningless once the vehicle has left
        ExtraPayment.objects.filter(
            reservation=r, kind="extension", method="cash", status="pending"
        ).update(status="failed")

        if r.fine_amount > 0 and fine_cash:
            extra = ExtraPayment.objects.filter(reservation=r, kind="fine").exclude(status="success").first()
            if extra is None:
                extra = ExtraPayment(reservation=r, kind="fine", method="cash", amount=r.fine_amount)
            extra.amount, extra.method = r.fine_amount, "cash"
            extra.save()
            extra.mark_success(gateway_reference="CASH-AT-GATE", collected_by=staff_user)

    r.refresh_from_db()
    if r.fine_due:
        notify(r.user, "Fine Due",
               f"You left with an overstay of {r.overstay_minutes} minutes. Final fine: Rs. {r.fine_amount}. "
               "Please pay it from your booking page.", kind="danger", reservation=r)
    else:
        notify(r.user, "Parking Completed",
               "Staff checked you out. Your booking PDF with QR code is now ready to download.",
               kind="success", reservation=r)
    return r


def run_overstay_check(user=None, lot=None):
    cfg = settings.SPS_SETTINGS
    now = timezone.now()
    grace = timedelta(minutes=cfg["OVERSTAY_GRACE_MINUTES"])
    warn = timedelta(minutes=cfg["EXPIRY_WARNING_MINUTES"])

    with transaction.atomic():
        qs = Reservation.objects.select_for_update()
        if user is not None:
            qs = qs.filter(user=user)
        if lot is not None:
            qs = qs.filter(lot=lot)

        # 1. "Parking expiring soon": once per reservation, only if the vehicle is inside
        for r in qs.filter(
            status="confirmed", actual_entry_time__isnull=False, actual_exit_time__isnull=True,
            expiry_warning_sent=False, end_time__gt=now, end_time__lte=now + warn,
        ):
            minutes_left = max(int((r.end_time - now).total_seconds() // 60), 1)
            notify(
                r.user, "Parking Expiring",
                f"Your parking at slot {r.slot.slot_number if r.slot else '-'} expires in {minutes_left} minutes.",
                kind="warning", reservation=r,
            )
            r.expiry_warning_sent = True
            r.save(update_fields=["expiry_warning_sent"])

        # 2. Vehicle still inside after end_time + grace -> OVERSTAY
        for r in qs.filter(
            status="confirmed", actual_entry_time__isnull=False, actual_exit_time__isnull=True,
            end_time__lt=now - grace,
        ):
            r.status = "overstay"
            r.save(update_fields=["status"])
            if r.slot:
                r.slot.status = "overstay"
                r.slot.save(update_fields=["status"])

        # 3. Refresh the single fine value + send the overstay alert once
        for r in qs.filter(status="overstay", actual_exit_time__isnull=True):
            r.overstay_minutes, r.fine_amount = r.calculate_overstay(now)
            fields = ["overstay_minutes", "fine_amount"]
            if not r.overstay_notified:
                notify(
                    r.user, "Overstay Detected",
                    f"Your parking time has expired. Current overstay: {r.overstay_minutes} minutes. "
                    f"Current fine: Rs. {r.fine_amount}.",
                    kind="danger", reservation=r,
                )
                r.overstay_notified = True
                fields.append("overstay_notified")
                notify_lot_staff(
                    r.lot, "Vehicle Overstay",
                    f"{r.vehicle_number} (slot {r.slot.slot_number if r.slot else '-'}) is past its end time.",
                    kind="danger", reservation=r,
                )
            r.save(update_fields=fields)

        # 4. No-show: paid booking whose window ended and the vehicle never arrived
        for r in qs.filter(status="confirmed", actual_entry_time__isnull=True, end_time__lt=now):
            r.status = "no_show"
            r.save(update_fields=["status"])
            if r.slot and r.slot.status == "reserved":
                r.slot.status = "available"
                r.slot.save(update_fields=["status"])
            notify(
                r.user, "Booking Missed",
                f"You did not check in for slot {r.slot.slot_number if r.slot else '-'} at {r.lot.name}. The slot was released.",
                kind="warning", reservation=r,
            )