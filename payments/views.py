from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import customer_required
from reservations.models import Reservation

from .gateways import (
    ESEWA_FORM_URL,
    build_esewa_payload,
    decode_esewa_response,
    esewa_amount,
    esewa_status_check,
)
from .models import ExtraPayment, Payment, generate_extra_uuid, generate_transaction_uuid
from .receipts import generate_receipt_pdf


# ---------------------------------------------------------------------
# PAYMENT HELPERS
# ---------------------------------------------------------------------

def _get_or_create_payment(reservation, method):
    payment, _ = Payment.objects.get_or_create(
        reservation=reservation,
        defaults={
            "method": method,
            "amount": reservation.total_amount,
        },
    )

    payment.method = method
    payment.amount = reservation.total_amount
    fields = ["method", "amount"]

    # A cancelled/failed attempt must not block a retry: start the new attempt as pending.
    if payment.status == "failed":
        payment.status = "pending"
        fields.append("status")

    payment.save(update_fields=fields)

    return payment


def _confirm_reservation(payment, gateway_reference=""):
    payment.status = "success"
    payment.paid_at = timezone.now()
    payment.gateway_reference = gateway_reference
    payment.save(
        update_fields=[
            "status",
            "paid_at",
            "gateway_reference",
        ]
    )

    reservation = payment.reservation

    reservation.status = "confirmed"
    reservation.save(update_fields=["status"])
    # The slot stays "reserved" until the driver checks in (check-in marks it occupied).


# ---------------------------------------------------------------------
# PAYMENT SELECTION
# ---------------------------------------------------------------------

@customer_required
def choose_payment(request, reference):
    reservation = get_object_or_404(
        Reservation,
        reference=reference,
        user=request.user,
    )

    if reservation.status != "pending_payment":
        return redirect(
            "reservations:detail",
            reference=reference,
        )

    return render(
        request,
        "payments/choose.html",
        {
            "reservation": reservation,
        },
    )


# ---------------------------------------------------------------------
# ESEWA
# ---------------------------------------------------------------------

@customer_required
def pay_esewa(request, reference):
    reservation = get_object_or_404(
        Reservation,
        reference=reference,
        user=request.user,
    )

    if reservation.status != "pending_payment":
        return redirect(
            "reservations:detail",
            reference=reference,
        )

    payment = _get_or_create_payment(
        reservation,
        "esewa",
    )

    # eSewa needs a new transaction ID for every attempt.
    if payment.status != "success":
        payment.transaction_uuid = generate_transaction_uuid()
        payment.save(update_fields=["transaction_uuid"])

    # Remember which payment this browser is paying, so a cancel/failure
    # redirect (which may carry no data) can still be matched to it.
    request.session["last_txn_uuid"] = payment.transaction_uuid

    payload = build_esewa_payload(
        request,
        payment,
    )

    return render(
        request,
        "payments/esewa_redirect.html",
        {
            "esewa_url": ESEWA_FORM_URL,
            "payload": payload,
            "reservation": reservation,
            "cancel_url": reverse("payments:choose", args=[reservation.reference]),
        },
    )


def esewa_success(request):
    """eSewa sends the browser here after a payment: ?data=<base64 JSON>.

    No @customer_required on purpose: the response is protected by eSewa's HMAC
    signature, and bouncing the user through the login page would lose `data`.
    """
    data = decode_esewa_response(request.GET.get("data"))

    if not data:
        messages.error(request, "We could not verify the eSewa response. If money was deducted, contact support.")
        return redirect("pages:dashboard")

    if str(data.get("transaction_uuid", "")).startswith("EXT-"):
        return _extra_esewa_success(request, data)

    payment = Payment.objects.filter(
        transaction_uuid=data.get("transaction_uuid", "")
    ).select_related("reservation").first()

    if not payment:
        messages.error(request, "We couldn't locate that transaction.")
        return redirect("pages:dashboard")

    reservation = payment.reservation
    detail = redirect("reservations:detail", reference=reservation.reference)

    # Already confirmed (page refreshed / eSewa called twice): nothing more to do.
    if payment.status == "success":
        return detail

    amount_ok = esewa_amount(str(data.get("total_amount", "0")).replace(",", "")) == esewa_amount(payment.amount)
    status = data.get("status")
    if status == "COMPLETE":
        # Ask eSewa too. None means eSewa was unreachable (offline demo): the signature is already valid.
        remote = esewa_status_check(data.get("product_code", ""), esewa_amount(payment.amount), payment.transaction_uuid)
        if remote is not None and remote != "COMPLETE":
            status = remote

    if status == "COMPLETE" and amount_ok:
        if reservation.status == "cancelled":
            # Paid for a booking that was cancelled meanwhile: record it, flag it for refund.
            payment.status = "success"
            payment.paid_at = timezone.now()
            payment.gateway_reference = data.get("transaction_code", "")
            payment.save(update_fields=["status", "paid_at", "gateway_reference"])
            messages.warning(request, "This booking was cancelled, so the payment will be refunded. Please contact support.")
            return redirect("reservations:refund", reference=reservation.reference)
        _confirm_reservation(payment, gateway_reference=data.get("transaction_code", ""))
        messages.success(
            request,
            f"Payment successful! Reservation {reservation.reference} is confirmed.",
        )
        return detail

    if payment.status != "success":
        payment.status = "failed"
        payment.save(update_fields=["status"])
    messages.error(request, "eSewa payment could not be verified. You can try again.")
    return redirect("payments:choose", reference=reservation.reference)


def esewa_failure(request):
    """The user cancelled on eSewa (or the payment failed).

    The booking is NOT lost: the slot stays held, the payment is marked failed
    and the user lands back on the payment options to retry or pick another method.
    """
    txn_uuid = request.session.pop("last_txn_uuid", None)

    data = decode_esewa_response(request.GET.get("data"))
    if data and data.get("transaction_uuid"):
        txn_uuid = data["transaction_uuid"]

    if txn_uuid and str(txn_uuid).startswith("EXT-"):
        return _extra_esewa_failure(request, txn_uuid)

    payment = (
        Payment.objects.filter(transaction_uuid=txn_uuid).select_related("reservation").first()
        if txn_uuid else None
    )

    if not payment:
        messages.error(request, "eSewa payment was cancelled.")
        return redirect("reservations:my_bookings")

    if payment.status != "success":      # never downgrade a paid payment
        payment.status = "failed"
        payment.save(update_fields=["status"])

    reservation = payment.reservation
    if reservation.status == "pending_payment":
        messages.warning(
            request,
            "eSewa payment was cancelled. Your slot is still held - choose a payment method to try again.",
        )
        return redirect("payments:choose", reference=reservation.reference)

    return redirect("reservations:detail", reference=reservation.reference)


# ---------------------------------------------------------------------
# CASH PAYMENT
# ---------------------------------------------------------------------

@customer_required
def pay_cash(request, reference):
    reservation = get_object_or_404(
        Reservation,
        reference=reference,
        user=request.user,
    )

    if reservation.status != "pending_payment":
        return redirect("reservations:detail", reference=reference)

    if request.method == "POST":
        # The slot is held, but the payment is only marked successful when the
        # gate staff actually collect the cash (at check-in).
        payment = _get_or_create_payment(reservation, "cash")
        payment.status = "pending"
        payment.gateway_reference = "PAY-AT-GATE"
        payment.save(update_fields=["status", "gateway_reference"])

        reservation.status = "confirmed"
        reservation.save(update_fields=["status"])

        messages.success(
            request,
            f"Reservation {reservation.reference} confirmed. Show your QR code at the gate "
            f"and pay Rs. {reservation.total_amount} in cash to the parking staff.",
        )
        return redirect("reservations:detail", reference=reservation.reference)

    return render(request, "payments/cash_confirm.html", {"reservation": reservation})


# ---------------------------------------------------------------------
# PDF RECEIPT
# ---------------------------------------------------------------------

@customer_required
def receipt_pdf(request, reference):
    """
    Download the PDF booking record. Released only after staff check-out.
    """

    reservation = get_object_or_404(
        Reservation,
        reference=reference,
        user=request.user,
    )

    if not reservation.pdf_available:
        messages.info(
            request,
            "Your PDF booking record is released after the parking staff check you out.",
        )
        return redirect("reservations:detail", reference=reservation.reference)

    payment = get_object_or_404(
        Payment,
        reservation=reservation,
        status="success",
    )

    pdf_bytes = generate_receipt_pdf(
        payment
    )

    response = HttpResponse(
        pdf_bytes,
        content_type="application/pdf",
    )

    response["Content-Disposition"] = (
        f'attachment; '
        f'filename="ParkSmart-Receipt-'
        f'{reservation.reference}.pdf"'
    )

    return response


# ---------------------------------------------------------------------
# FINES + BOOKING EXTENSIONS (paid after the booking)
# ---------------------------------------------------------------------

MAX_EXTENSION_HOURS = 6


def _start_extra(request, extra, method):
    """Send the user to eSewa, or record a cash payment for the gate staff to collect."""
    if method == "esewa":
        extra.method, extra.status = "esewa", "pending"
        extra.save()
        return redirect("payments:extra_esewa", pk=extra.pk)
    extra.method, extra.status = "cash", "pending"
    extra.save()
    what = "fine" if extra.kind == "fine" else "extension"
    messages.success(
        request,
        f"Your cash {what} of Rs. {extra.amount:.0f} is recorded. Pay it to the gate staff"
        + (" and your time will be extended right away." if extra.kind == "extension" else "."),
    )
    return redirect("reservations:detail", reference=extra.reservation.reference)


@customer_required
def fine_pay(request, reference):
    reservation = get_object_or_404(Reservation, reference=reference, user=request.user)
    if reservation.status != "completed" or not reservation.fine_due:
        messages.info(request, "There is no overstay fine to pay for this booking.")
        return redirect("reservations:detail", reference=reference)

    if request.method == "POST":
        method = request.POST.get("method")
        if method not in ("esewa", "cash"):
            messages.error(request, "Please choose a payment method.")
            return redirect("payments:fine", reference=reference)
        extra = ExtraPayment.objects.filter(reservation=reservation, kind="fine").exclude(status="success").first()
        if extra is None:
            extra = ExtraPayment(reservation=reservation, kind="fine")
        extra.amount = reservation.fine_amount
        return _start_extra(request, extra, method)

    return render(request, "payments/fine_pay.html", {"reservation": reservation})


@customer_required
def extend_booking(request, reference):
    reservation = get_object_or_404(Reservation, reference=reference, user=request.user)
    if not reservation.can_extend:
        messages.info(request, "This booking can no longer be extended. Extensions are allowed on a confirmed booking before it ends.")
        return redirect("reservations:detail", reference=reference)

    pending_cash = reservation.extra_payments.filter(kind="extension", method="cash", status="pending").first()
    hours_choices = list(range(1, MAX_EXTENSION_HOURS + 1))

    if request.method == "POST":
        try:
            hours = int(request.POST.get("hours", ""))
        except ValueError:
            hours = 0
        method = request.POST.get("method")
        if hours not in hours_choices or method not in ("esewa", "cash"):
            messages.error(request, "Please choose the extra hours and a payment method.")
            return redirect("payments:extend", reference=reference)
        if pending_cash:
            messages.warning(request, "You already have a cash extension waiting for the gate staff.")
            return redirect("reservations:detail", reference=reference)
        # replace any unfinished online attempt
        reservation.extra_payments.filter(kind="extension", status__in=["pending", "failed"]).delete()
        extra = ExtraPayment(
            reservation=reservation, kind="extension", extension_hours=hours,
            amount=reservation.hourly_rate * hours,
        )
        return _start_extra(request, extra, method)

    return render(request, "payments/extend.html", {
        "reservation": reservation, "hours_choices": hours_choices, "pending_cash": pending_cash,
    })


@customer_required
def extra_esewa(request, pk):
    extra = get_object_or_404(ExtraPayment, pk=pk, reservation__user=request.user)
    if extra.status == "success":
        return redirect("reservations:detail", reference=extra.reservation.reference)
    extra.transaction_uuid = generate_extra_uuid()
    extra.save(update_fields=["transaction_uuid"])
    request.session["last_txn_uuid"] = extra.transaction_uuid
    return render(request, "payments/esewa_redirect.html", {
        "esewa_url": ESEWA_FORM_URL,
        "payload": build_esewa_payload(request, extra),
        "reservation": extra.reservation,
        "cancel_url": reverse("reservations:detail", args=[extra.reservation.reference]),
    })


def _extra_esewa_success(request, data):
    extra = ExtraPayment.objects.filter(transaction_uuid=data.get("transaction_uuid", "")).select_related("reservation").first()
    if not extra:
        messages.error(request, "We couldn't locate that transaction.")
        return redirect("pages:dashboard")
    detail = redirect("reservations:detail", reference=extra.reservation.reference)
    if extra.status == "success":
        return detail

    amount_ok = esewa_amount(str(data.get("total_amount", "0")).replace(",", "")) == esewa_amount(extra.amount)
    status = data.get("status")
    if status == "COMPLETE":
        remote = esewa_status_check(data.get("product_code", ""), esewa_amount(extra.amount), extra.transaction_uuid)
        if remote is not None and remote != "COMPLETE":
            status = remote

    if status == "COMPLETE" and amount_ok:
        applied = extra.mark_success(gateway_reference=data.get("transaction_code", ""))
        if extra.kind == "fine":
            messages.success(request, "Fine paid. Thank you!")
        elif applied:
            messages.success(request, f"Payment successful! Your booking was extended by {extra.extension_hours} hour(s).")
        else:
            messages.warning(request, "Payment received, but the booking could no longer be extended. Please contact support for a refund.")
        return detail

    extra.status = "failed"
    extra.save(update_fields=["status"])
    messages.error(request, "eSewa payment could not be verified. You can try again.")
    return detail


def _extra_esewa_failure(request, txn_uuid):
    extra = ExtraPayment.objects.filter(transaction_uuid=txn_uuid).select_related("reservation").first()
    if extra and extra.status != "success":
        extra.status = "failed"
        extra.save(update_fields=["status"])
    messages.warning(request, "eSewa payment was cancelled. Nothing was charged.")
    if extra:
        return redirect("reservations:detail", reference=extra.reservation.reference)
    return redirect("reservations:my_bookings")


@customer_required
def payment_history(request):
    """Payments page: every booking payment, extension and fine, plus fines still due."""
    bookings = Payment.objects.filter(reservation__user=request.user).select_related("reservation", "reservation__lot")
    extras = ExtraPayment.objects.filter(reservation__user=request.user).select_related("reservation", "reservation__lot")
    due = Reservation.objects.filter(
        user=request.user, status="completed", fine_amount__gt=0, fine_paid=False, fine_waived=False
    ).select_related("lot")
    pending = Reservation.objects.filter(user=request.user, status="pending_payment").select_related("lot")
    rows = [
        {"when": p.paid_at or p.created_at, "ref": p.reservation.reference, "lot": p.reservation.lot.name,
         "what": "Booking", "method": p.get_method_display(), "amount": p.amount, "status": p.status,
         "status_label": p.get_status_display()}
        for p in bookings
    ] + [
        {"when": e.paid_at or e.created_at, "ref": e.reservation.reference, "lot": e.reservation.lot.name,
         "what": e.get_kind_display(), "method": e.get_method_display(), "amount": e.amount, "status": e.status,
         "status_label": e.get_status_display()}
        for e in extras
    ]
    rows.sort(key=lambda r: r["when"], reverse=True)
    return render(request, "payments/history.html", {"rows": rows, "fines_due": due, "pending": pending})


# ---------------------------------------------------------------------
# QR PAYMENT VERIFICATION
# ---------------------------------------------------------------------

def verify_payment(request, transaction_uuid):
    """
    Public verification endpoint used by the QR code
    printed on the PDF receipt.
    """

    payment = get_object_or_404(
        Payment,
        transaction_uuid=transaction_uuid,
        status="success",
    )

    reservation = payment.reservation
    lot = reservation.lot

    paid_at = (
        timezone.localtime(payment.paid_at).strftime(
            "%d %b %Y, %I:%M %p"
        )
        if payment.paid_at
        else "—"
    )

    try:
        method_label = payment.get_method_display()
    except AttributeError:
        method_label = payment.method

    html = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">

        <meta
            name="viewport"
            content="width=device-width,
            initial-scale=1.0"
        >

        <title>
            Payment Verification —
            ParkSmart Nepal
        </title>

        <style>
            * {{
                box-sizing: border-box;
            }}

            body {{
                margin: 0;
                padding: 30px 15px;
                font-family:
                    Arial, Helvetica, sans-serif;
                background: #f4f6f8;
                color: #0f1720;
            }}

            .container {{
                width: 100%;
                max-width: 680px;
                margin: 0 auto;
            }}

            .card {{
                background: #ffffff;
                border-radius: 18px;
                padding: 30px;
                box-shadow:
                    0 10px 35px
                    rgba(0, 0, 0, 0.08);
            }}

            .brand {{
                font-size: 27px;
                font-weight: 800;
                color: #2f80ed;
            }}

            .tagline {{
                margin-top: 4px;
                color: #667085;
                font-size: 14px;
            }}

            .verified {{
                display: inline-block;
                margin: 22px 0;
                padding: 10px 17px;
                background: #e4f8ed;
                color: #218653;
                border-radius: 999px;
                font-size: 14px;
                font-weight: 700;
            }}

            .row {{
                display: flex;
                justify-content: space-between;
                gap: 25px;
                padding: 14px 0;
                border-bottom:
                    1px solid #e5e7eb;
            }}

            .label {{
                color: #667085;
                font-size: 14px;
            }}

            .value {{
                max-width: 60%;
                text-align: right;
                font-weight: 700;
                overflow-wrap: anywhere;
            }}

            .amount {{
                margin-top: 24px;
                padding: 18px 20px;
                border-radius: 13px;
                background: #0a121c;
                color: #ffffff;
                display: flex;
                align-items: center;
                justify-content:
                    space-between;
                gap: 20px;
                font-size: 18px;
                font-weight: 800;
            }}

            .footer {{
                margin-top: 24px;
                padding-top: 18px;
                border-top:
                    1px solid #e5e7eb;
                text-align: center;
                color: #667085;
                font-size: 12px;
                line-height: 1.6;
            }}

            @media (max-width: 600px) {{
                body {{
                    padding: 15px 10px;
                }}

                .card {{
                    padding: 20px;
                    border-radius: 14px;
                }}

                .brand {{
                    font-size: 23px;
                }}

                .row {{
                    display: block;
                }}

                .value {{
                    max-width: 100%;
                    margin-top: 5px;
                    text-align: left;
                }}

                .amount {{
                    font-size: 16px;
                }}
            }}
        </style>
    </head>

    <body>
        <div class="container">
            <div class="card">

                <div class="brand">
                    ParkSmart Nepal
                </div>

                <div class="tagline">
                    Smart Parking System
                </div>

                <div class="verified">
                    ✓ PAYMENT VERIFIED
                </div>

                <div class="row">
                    <div class="label">
                        Booking Reference
                    </div>
                    <div class="value">
                        {reservation.reference}
                    </div>
                </div>

                <div class="row">
                    <div class="label">
                        Transaction UUID
                    </div>
                    <div class="value">
                        {payment.transaction_uuid}
                    </div>
                </div>

                <div class="row">
                    <div class="label">
                        Parking Lot
                    </div>
                    <div class="value">
                        {lot.name}
                    </div>
                </div>

                <div class="row">
                    <div class="label">
                        Payment Method
                    </div>
                    <div class="value">
                        {method_label}
                    </div>
                </div>

                <div class="row">
                    <div class="label">
                        Paid At
                    </div>
                    <div class="value">
                        {paid_at}
                    </div>
                </div>

                <div class="amount">
                    <span>
                        Amount Paid
                    </span>

                    <span>
                        Rs. {payment.amount}
                    </span>
                </div>

                <div class="footer">
                    This payment has been successfully
                    verified by ParkSmart Nepal.
                    <br>
                    Smart Parking System • Nepal
                </div>

            </div>
        </div>
    </body>
    </html>
    """

    return HttpResponse(html)