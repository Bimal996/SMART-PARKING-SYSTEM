from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.permissions import customer_required
from payments.models import ExtraPayment
from payments.views import MAX_EXTENSION_HOURS, _get_or_create_payment
from reservations.models import Reservation

from . import gateway
from .models import KhaltiTransaction, generate_order_id
from .services import verify_and_apply


def _reservation(request, reference):
    return get_object_or_404(Reservation, reference=reference, user=request.user)


def _result(txn):
    return redirect("khaltipay:result", order_id=txn.order_id)


def _already_paid(reservation, purpose):
    """Re-check earlier attempts first, so a driver is never charged twice
    (for example when they paid but closed the tab before returning)."""
    for txn in reservation.khalti_transactions.filter(purpose=purpose, status__in=KhaltiTransaction.OPEN_STATUSES)[:3]:
        txn = verify_and_apply(txn)
        if txn.status == "completed":
            return txn
    return None


def _send_to_khalti(request, reservation, purpose, amount, back_url, hours=None):
    """Create the payment on Khalti, save it, and redirect the driver there."""
    if amount * 100 < gateway.MIN_AMOUNT_PAISA:
        messages.error(request, "Khalti needs at least Rs. 10. Please choose another method.")
        return redirect(back_url)

    order_id = generate_order_id()
    user = request.user
    customer = {"name": user.get_full_name() or user.username}
    if user.email:
        customer["email"] = user.email
    try:
        data = gateway.initiate(
            return_url=request.build_absolute_uri(reverse("khaltipay:return")),
            website_url=request.build_absolute_uri("/"),
            amount=int(amount * 100),
            purchase_order_id=order_id,
            purchase_order_name=f"Parking {purpose} {reservation.reference}",
            customer_info=customer,
        )
    except gateway.KhaltiError as exc:
        messages.error(request, f"{exc} Please try again or choose another method.")
        return redirect(back_url)

    extra = None
    if purpose == "booking":
        payment = _get_or_create_payment(reservation, "khalti")
        payment.gateway_reference = ""
        payment.save(update_fields=["gateway_reference"])
    else:
        if purpose == "fine":
            extra = ExtraPayment.objects.filter(reservation=reservation, kind="fine").exclude(status="success").first()
        else:  # replace any unfinished online attempt
            reservation.extra_payments.filter(kind="extension", status__in=["pending", "failed"]).delete()
        extra = extra or ExtraPayment(reservation=reservation, kind=purpose, extension_hours=hours)
        extra.method, extra.status, extra.amount = "khalti", "pending", amount
        extra.save()

    KhaltiTransaction.objects.create(
        order_id=order_id, pidx=data["pidx"], reservation=reservation, extra_payment=extra,
        purpose=purpose, extension_hours=hours, amount=amount,
    )
    return redirect(data["payment_url"])


@customer_required
def pay_booking(request, reference):
    reservation = _reservation(request, reference)
    if reservation.status != "pending_payment":
        return redirect("reservations:detail", reference=reference)
    back = reverse("payments:choose", args=[reference])
    try:
        paid = _already_paid(reservation, "booking")
    except gateway.KhaltiError as exc:
        messages.error(request, f"{exc} Please try again in a moment.")
        return redirect(back)
    if paid:
        return _result(paid)
    return _send_to_khalti(request, reservation, "booking", reservation.total_amount, back)


@customer_required
@require_POST
def pay_fine(request, reference):
    reservation = _reservation(request, reference)
    if reservation.status != "completed" or not reservation.fine_due:
        messages.info(request, "There is no overstay fine to pay for this booking.")
        return redirect("reservations:detail", reference=reference)
    back = reverse("payments:fine", args=[reference])
    try:
        paid = _already_paid(reservation, "fine")
    except gateway.KhaltiError as exc:
        messages.error(request, f"{exc} Please try again in a moment.")
        return redirect(back)
    if paid:
        return _result(paid)
    return _send_to_khalti(request, reservation, "fine", reservation.fine_amount, back)


@customer_required
@require_POST
def pay_extension(request, reference):
    reservation = _reservation(request, reference)
    if not reservation.can_extend:
        messages.info(request, "This booking can no longer be extended.")
        return redirect("reservations:detail", reference=reference)
    back = reverse("payments:extend", args=[reference])
    try:
        hours = int(request.POST.get("hours", ""))
    except ValueError:
        hours = 0
    if not 1 <= hours <= MAX_EXTENSION_HOURS:
        messages.error(request, "Please choose the extra hours.")
        return redirect(back)
    if reservation.extra_payments.filter(kind="extension", method="cash", status="pending").exists():
        messages.warning(request, "You already have a cash extension waiting for the gate staff.")
        return redirect("reservations:detail", reference=reference)
    try:
        paid = _already_paid(reservation, "extension")
    except gateway.KhaltiError as exc:
        messages.error(request, f"{exc} Please try again in a moment.")
        return redirect(back)
    if paid:
        return _result(paid)
    return _send_to_khalti(
        request, reservation, "extension", reservation.hourly_rate * hours, back, hours=hours
    )


def khalti_return(request):
    """Khalti sends the browser here. The URL parameters are NOT trusted:
    only the pidx is used, and the result is confirmed with Khalti's server.

    No login required on purpose, so a payment is recorded even if the session expired.
    """
    txn = KhaltiTransaction.objects.filter(pidx=request.GET.get("pidx", "")).first()
    if txn is None:
        messages.error(request, "We couldn't locate that Khalti transaction.")
        return redirect("pages:dashboard")
    try:
        txn = verify_and_apply(txn)
    except gateway.KhaltiError:
        messages.warning(request, "We could not confirm the payment with Khalti yet. Check the status below.")
        return _result(txn)

    if txn.status == "canceled" and txn.purpose == "booking" and txn.reservation.status == "pending_payment":
        messages.warning(request, "Khalti payment was cancelled. Your slot is still held - choose a payment method to try again.")
        return redirect("payments:choose", reference=txn.reservation.reference)
    return _result(txn)


@customer_required
def result(request, order_id):
    """Payment state page. Successful payments are sent on to the booking page."""
    txn = get_object_or_404(KhaltiTransaction, order_id=order_id, reservation__user=request.user)
    if request.method == "POST":
        try:
            verify_and_apply(txn)
        except gateway.KhaltiError as exc:
            messages.error(request, f"{exc} Please try again in a moment.")
        return _result(txn)
    reservation = txn.reservation
    # A successful payment goes straight to the booking page, which holds the
    # one and only QR code (with Extend parking time and all payments).
    if txn.status == "completed" and not txn.needs_refund:
        done = {
            "extension": f"Your booking was extended by {txn.extension_hours} hour(s).",
            "fine": "Your overstay fine is paid. Thank you!",
        }.get(txn.purpose, f"Reservation {reservation.reference} is confirmed.")
        messages.success(request, f"Payment successful! {done}")
        return redirect("reservations:detail", reference=reservation.reference)
    return render(request, "khaltipay/result.html", {"txn": txn, "reservation": reservation})
