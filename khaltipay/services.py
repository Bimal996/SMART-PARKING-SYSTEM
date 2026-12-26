"""Verify a Khalti payment with Khalti and apply it to the booking exactly once."""
from django.db import transaction
from django.utils import timezone

from payments.models import ExtraPayment, Payment
from payments.views import _confirm_reservation
from reservations.models import Reservation

from . import gateway
from .models import KhaltiTransaction


def verify_and_apply(txn):
    """Ask Khalti about `txn`, update everything, and return the fresh transaction.

    Safe to call any number of times. Raises gateway.KhaltiError if Khalti
    cannot be reached (nothing is changed in that case).
    """
    if txn.status == "completed":
        return txn
    data = gateway.lookup(txn.pidx)

    with transaction.atomic():
        txn = KhaltiTransaction.objects.select_for_update().get(pk=txn.pk)
        if txn.status == "completed":
            return txn
        status = data["status"]
        if status == "Completed":
            if data.get("total_amount") == txn.amount_paisa:
                txn.status = "completed"
                txn.transaction_id = data.get("transaction_id") or ""
                if txn.purpose == "booking":
                    _apply_booking(txn)
                else:
                    _apply_extra(txn)
            else:
                txn.status, txn.needs_refund = "failed", True
        elif status in ("User canceled", "Canceled", "Expired", "Failed"):
            txn.status = "canceled"
            _mark_attempt_failed(txn)
        elif status in ("Refunded", "Partially Refunded", "Partially refunded"):
            txn.status = "refunded"
        else:  # Initiated, Pending or anything new: wait, do not guess
            txn.status = "pending"
        txn.save()
    return txn


def _apply_booking(txn):
    reservation = Reservation.objects.select_for_update().get(pk=txn.reservation_id)
    payment, _ = Payment.objects.get_or_create(
        reservation=reservation, defaults={"method": "khalti", "amount": txn.amount}
    )
    if payment.status == "success":  # already paid another way: this is a second charge
        txn.needs_refund = True
        return
    payment.method, payment.amount = "khalti", txn.amount
    payment.save(update_fields=["method", "amount"])
    payment.reservation = reservation

    if reservation.status == "pending_payment":
        _confirm_reservation(payment, gateway_reference=txn.transaction_id)
        return

    payment.status, payment.paid_at = "success", timezone.now()
    payment.gateway_reference = txn.transaction_id
    payment.save(update_fields=["status", "paid_at", "gateway_reference"])
    if reservation.status != "confirmed":  # cancelled or expired while the driver was paying
        txn.needs_refund = True


def _apply_extra(txn):
    reservation = Reservation.objects.select_for_update().get(pk=txn.reservation_id)
    extra = ExtraPayment.objects.filter(pk=txn.extra_payment_id).first()
    if extra is None:  # the unfinished record was replaced meanwhile
        extra = ExtraPayment(reservation=reservation, kind=txn.purpose, extension_hours=txn.extension_hours)
    elif extra.status == "success":
        txn.needs_refund = True
        return
    fine_already_settled = txn.purpose == "fine" and not reservation.fine_due
    extra.method, extra.amount, extra.extension_hours = "khalti", txn.amount, txn.extension_hours
    applied = extra.mark_success(gateway_reference=txn.transaction_id)
    txn.extra_payment = extra
    if fine_already_settled or not applied:
        txn.needs_refund = True


def _mark_attempt_failed(txn):
    """A cancelled Khalti attempt must not overwrite a payment made another way."""
    newer = KhaltiTransaction.objects.filter(
        reservation_id=txn.reservation_id, purpose=txn.purpose, pk__gt=txn.pk
    )
    if newer.exists():
        return
    if txn.purpose == "booking":
        records = Payment.objects.filter(reservation_id=txn.reservation_id)
    else:
        records = ExtraPayment.objects.filter(pk=txn.extra_payment_id)
    records.filter(method="khalti", status="pending").update(status="failed")
