import time
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.forms import ProfileForm, UserUpdateForm
from accounts.models import UserProfile
from accounts.permissions import staff_required
from payments.models import ExtraPayment
from reservations.models import Notification, Reservation
from reservations.qr import make_token, read_code
from reservations.services import GateError, check_in_reservation, check_out_reservation, run_overstay_check

from .models import ScanLog


def _log(request, action, reservation=None, ok=True, method="qr", detail="", reference=""):
    ScanLog.objects.create(
        staff=request.user, lot=request.lot, reservation=reservation, ok=ok, action=action,
        method=method, detail=detail[:255], reference=(reservation.reference if reservation else reference)[:20],
    )


# A check-in or check-out is accepted shortly after staff have opened the booking,
# either by scanning the signed QR or (if the camera is not working) by typing the
# booking reference. The scan log records which of the two was used.
SCAN_PASS_SECONDS = 300
SCAN_FIRST = "Scan the driver's QR code or enter the booking reference first."


def _grant_pass(request, reservation, method):
    passes = request.session.get("gate_passes", {})
    passes[str(reservation.pk)] = [time.time(), method]
    request.session["gate_passes"] = passes


def _pass_method(request, reservation):
    """'qr' or 'manual' while the pass is still valid, otherwise None."""
    entry = request.session.get("gate_passes", {}).get(str(reservation.pk))
    if not isinstance(entry, list) or time.time() - entry[0] > SCAN_PASS_SECONDS:
        return None
    return entry[1]


def _use_pass(request, reservation):
    passes = request.session.get("gate_passes", {})
    passes.pop(str(reservation.pk), None)
    request.session["gate_passes"] = passes


def _require_scan(request, reservation):
    """The form must carry this booking's QR token or reference AND it must have been opened recently."""
    found, method = read_code(request.POST.get("gate_token", ""))
    if found is None or found.pk != reservation.pk or _pass_method(request, reservation) != method:
        raise GateError(SCAN_FIRST)
    return method


def _verify_redirect(request, reservation):
    """Back to the booking page. It keeps its action buttons only while the pass is still valid."""
    method = _pass_method(request, reservation)
    if method == "qr":
        return redirect("staffportal:verify", code=make_token(reservation))
    url = reverse("staffportal:verify", args=[reservation.reference])
    return redirect(url if method else url + "?after=1")


def _lot_reservations(request):
    return Reservation.objects.filter(lot=request.lot).select_related("user", "slot", "payment")


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@staff_required
def dashboard(request):
    run_overstay_check(lot=request.lot)
    lot, now = request.lot, timezone.now()
    today = timezone.localdate()
    res = _lot_reservations(request)

    slot_counts = {row["status"]: row["n"] for row in lot.slots.values("status").annotate(n=Count("id"))}
    inside = res.filter(status__in=["confirmed", "overstay"], actual_entry_time__isnull=False, actual_exit_time__isnull=True)
    stats = {
        "total_slots": lot.slots.count(),
        "available": slot_counts.get("available", 0),
        "reserved": slot_counts.get("reserved", 0),
        "occupied": slot_counts.get("occupied", 0) + slot_counts.get("overstay", 0),
        "active": inside.count(),
        "overstay": res.filter(status="overstay", actual_exit_time__isnull=True).count(),
        "arrivals_today": res.filter(status="confirmed", actual_entry_time__isnull=True, start_time__date=today).count(),
        "in_today": res.filter(actual_entry_time__date=today).count(),
        "out_today": res.filter(actual_exit_time__date=today).count(),
        "fines_due": res.filter(status__in=["completed", "overstay"], fine_amount__gt=0, fine_paid=False, fine_waived=False)
                        .aggregate(t=Sum("fine_amount"))["t"] or 0,
    }
    expected = res.filter(status="confirmed", actual_entry_time__isnull=True, end_time__gt=now).order_by("start_time")[:6]
    return render(request, "staffportal/dashboard.html", {
        "stats": stats, "expected": expected,
        "recent": ScanLog.objects.filter(lot=lot).select_related("staff")[:8],
        "tab": "dashboard",
    })


# ---------------------------------------------------------------------------
# QR scanner + verification
# ---------------------------------------------------------------------------
@staff_required
def scanner(request):
    return render(request, "staffportal/scanner.html", {"tab": "scanner"})


@staff_required
def lookup(request):
    """Manual fallback: a typed booking reference (or a pasted QR link)."""
    code = (request.GET.get("code") or "").strip()
    if not code:
        messages.error(request, "Enter a booking reference or scan a QR code.")
        return redirect("staffportal:scanner")
    reservation, method = read_code(code)
    if reservation is None:
        _log(request, "denied", ok=False, method=method, detail="Unknown or invalid code", reference=code[:20])
        messages.error(request, "No booking found for that code. Check the reference and try again.")
        return redirect("staffportal:scanner")
    if method == "manual":
        return redirect("staffportal:verify", code=reservation.reference)
    return redirect("staffportal:verify", code=code.split("?")[0].rstrip("/").rsplit("/", 1)[-1])


@staff_required
def verify(request, code):
    reservation, method = read_code(code)
    ctx = {"tab": "scanner"}

    if reservation is None:
        _log(request, "denied", ok=False, method=method, detail="Invalid or tampered QR code", reference=code[:20])
        ctx.update(problem="This QR code is not valid. It may be fake, edited, or from another system.")
        return render(request, "staffportal/verify.html", ctx)

    if reservation.lot_id != request.lot.pk:
        _log(request, "denied", reservation, ok=False, method=method, detail=f"Booking is for {reservation.lot.name}")
        ctx.update(problem=f"Wrong parking lot. This booking is for {reservation.lot.name}, not {request.lot.name}.")
        return render(request, "staffportal/verify.html", ctx)

    run_overstay_check(lot=request.lot)
    reservation.refresh_from_db()
    if not request.GET.get("after"):   # not a new look-up, only the page shown after an action
        _log(request, "scan", reservation, method=method, detail=f"Status: {reservation.get_status_display()}")

    now = timezone.now()
    payment = getattr(reservation, "payment", None)
    early = timedelta(minutes=settings.SPS_SETTINGS["CHECKIN_EARLY_MINUTES"])
    in_window = reservation.start_time - early <= now <= reservation.end_time
    cash_due = reservation.cash_pending
    paid = reservation.booking_paid

    can_check_in = (
        reservation.status == "confirmed" and not reservation.actual_entry_time and in_window and (paid or cash_due)
        and reservation.user.is_active
    )
    live_fine = None
    if reservation.is_in_use:
        mins, fine = reservation.calculate_overstay(now)
        live_fine = {"minutes": mins, "amount": fine}

    # The page shown after an action (?after=1) has no buttons, so a second tap cannot check out by mistake.
    verified = not request.GET.get("after")
    if verified and (can_check_in or reservation.is_in_use):
        _grant_pass(request, reservation, method)

    ctx.update(
        r=reservation, code=code, payment=payment, paid=paid, cash_due=cash_due,
        in_window=in_window, can_check_in=can_check_in, can_check_out=reservation.is_in_use,
        live_fine=live_fine, method=method, verified=verified, scanned=method == "qr",
        pending_extras=reservation.extra_payments.filter(method="cash", status="pending"),
        too_early=reservation.status == "confirmed" and now < reservation.start_time - early,
        too_late=reservation.status == "confirmed" and now > reservation.end_time and not reservation.actual_entry_time,
    )
    return render(request, "staffportal/verify.html", ctx)


@staff_required
@require_POST
def check_in(request, pk):
    reservation = get_object_or_404(Reservation, pk=pk, lot=request.lot)
    try:
        method = _require_scan(request, reservation)
        check_in_reservation(reservation.pk, request.user, request.lot, collect_cash=bool(request.POST.get("collect_cash")))
    except GateError as exc:
        _log(request, "denied", reservation, ok=False, detail=str(exc))
        messages.error(request, str(exc))
    else:
        _use_pass(request, reservation)
        if request.POST.get("collect_cash"):
            _log(request, "cash", reservation, method=method, detail=f"Rs. {reservation.total_amount} booking cash collected")
        _log(request, "check_in", reservation, method=method, detail=f"Slot {reservation.slot.slot_number if reservation.slot else '-'}")
        messages.success(request, f"Checked in {reservation.vehicle_number}. Slot {reservation.slot.slot_number if reservation.slot else '-'} is now occupied.")
    return _verify_redirect(request, reservation)


@staff_required
@require_POST
def check_out(request, pk):
    reservation = get_object_or_404(Reservation, pk=pk, lot=request.lot)
    try:
        method = _require_scan(request, reservation)
        r = check_out_reservation(reservation.pk, request.user, request.lot, fine_cash=bool(request.POST.get("fine_cash")))
    except GateError as exc:
        _log(request, "denied", reservation, ok=False, detail=str(exc))
        messages.error(request, str(exc))
    else:
        _use_pass(request, reservation)
        detail = "On time" if not r.overstay_minutes else f"Overstay {r.overstay_minutes} min, fine Rs. {r.fine_amount}"
        _log(request, "check_out", r, method=method, detail=detail)
        if request.POST.get("fine_cash") and r.fine_amount:
            _log(request, "cash", r, method=method, detail=f"Rs. {r.fine_amount} fine cash collected")
        if r.fine_due:
            messages.warning(request, f"Checked out {r.vehicle_number}. Fine Rs. {r.fine_amount} is still unpaid.")
        else:
            messages.success(request, f"Checked out {r.vehicle_number}. Slot {r.slot.slot_number if r.slot else '-'} is free again.")
    return _verify_redirect(request, reservation)


@staff_required
@require_POST
def collect_extra(request, pk):
    """Collect the cash for a fine or an extension the driver chose to pay at the gate."""
    extra = get_object_or_404(ExtraPayment, pk=pk, reservation__lot=request.lot, method="cash", status="pending")
    reservation = extra.reservation
    if extra.kind == "fine" and not reservation.fine_due:
        messages.info(request, "That fine is already settled. Do not collect it again.")
        return _verify_redirect(request, reservation)
    applied = extra.mark_success(gateway_reference="CASH-AT-GATE", collected_by=request.user)
    _log(request, "cash", reservation, detail=f"Rs. {extra.amount:.0f} {extra.get_kind_display().lower()} cash collected")
    if extra.kind == "extension" and not applied:
        messages.warning(request, "Cash recorded, but this booking can no longer be extended. Tell the driver to contact support.")
    else:
        messages.success(request, f"Collected Rs. {extra.amount:.0f} ({extra.get_kind_display().lower()}).")
    return _verify_redirect(request, reservation)


# ---------------------------------------------------------------------------
# Lists
# ---------------------------------------------------------------------------
@staff_required
def active_vehicles(request):
    run_overstay_check(lot=request.lot)
    rows = _lot_reservations(request).filter(
        status__in=["confirmed", "overstay"], actual_entry_time__isnull=False, actual_exit_time__isnull=True
    ).order_by("end_time")
    return render(request, "staffportal/active.html", {"rows": rows, "now": timezone.now(), "tab": "active"})


@staff_required
def overstay_vehicles(request):
    run_overstay_check(lot=request.lot)
    now = timezone.now()
    current = list(_lot_reservations(request).filter(status="overstay", actual_exit_time__isnull=True).order_by("end_time"))
    for r in current:
        r.live_minutes, r.live_fine = r.calculate_overstay(now)
    recent = _lot_reservations(request).filter(
        status="completed", overstay_minutes__gt=0, actual_exit_time__gte=now - timedelta(days=7)
    ).order_by("-actual_exit_time")
    return render(request, "staffportal/overstay.html", {"current": current, "recent": recent, "tab": "overstay"})


@staff_required
def fines(request):
    run_overstay_check(lot=request.lot)   # bring running fines up to date
    everything = _lot_reservations(request).filter(fine_amount__gt=0, status__in=["completed", "overstay"])
    unpaid = everything.filter(fine_paid=False, fine_waived=False)
    paid = everything.filter(fine_paid=True)
    show = request.GET.get("show")
    if show not in ("unpaid", "paid"):
        show = "all"
    rows = {"all": everything, "unpaid": unpaid, "paid": paid}[show]
    pending_cash = ExtraPayment.objects.filter(
        reservation__lot=request.lot, kind="fine", method="cash", status="pending"
    ).select_related("reservation")
    return render(request, "staffportal/fines.html", {
        "rows": rows.order_by("fine_paid", "fine_waived", "-end_time")[:100],
        "pending_cash": {e.reservation_id: e for e in pending_cash},
        "totals": {"due": unpaid.aggregate(t=Sum("fine_amount"))["t"], "paid": paid.aggregate(t=Sum("fine_amount"))["t"]},
        "counts": {"all": everything.count(), "unpaid": unpaid.count(), "paid": paid.count()},
        "show": show, "tab": "fines",
    })


@staff_required
@require_POST
def collect_fine(request, pk):
    """Collect an unpaid fine in cash from the Fine Details page."""
    reservation = get_object_or_404(Reservation, pk=pk, lot=request.lot, status="completed")
    if not reservation.fine_due:
        messages.info(request, "That fine is already settled.")
        return redirect("staffportal:fines")
    extra = ExtraPayment.objects.filter(reservation=reservation, kind="fine").exclude(status="success").first()
    if extra is None:
        extra = ExtraPayment(reservation=reservation, kind="fine")
    extra.method, extra.amount = "cash", reservation.fine_amount
    extra.save()
    extra.mark_success(gateway_reference="CASH-AT-GATE", collected_by=request.user)
    _log(request, "cash", reservation, detail=f"Rs. {reservation.fine_amount} fine cash collected")
    messages.success(request, f"Fine of Rs. {reservation.fine_amount} collected for {reservation.vehicle_number}.")
    return redirect("staffportal:fines")


@staff_required
def history(request):
    qs = _lot_reservations(request)
    q = (request.GET.get("q") or "").strip()
    status = request.GET.get("status") or ""
    if q:
        qs = qs.filter(
            Q(reference__icontains=q) | Q(vehicle_number__icontains=q)
            | Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q) | Q(user__username__icontains=q)
        )
    if status:
        qs = qs.filter(status=status)
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "staffportal/history.html", {
        "page": page, "q": q, "status": status, "statuses": Reservation.STATUS_CHOICES, "tab": "history",
    })


@staff_required
def notifications(request):
    items = Notification.objects.filter(user=request.user).select_related("reservation")[:100]
    return render(request, "staffportal/notifications.html", {"items": items, "tab": "notifications"})


@staff_required
def profile(request):
    profile_obj, _ = UserProfile.objects.get_or_create(user=request.user)
    if request.method == "POST":
        uf = UserUpdateForm(request.POST, instance=request.user)
        pf = ProfileForm(request.POST, request.FILES, instance=profile_obj)
        if uf.is_valid() and pf.is_valid():
            uf.save()
            pf.save()
            messages.success(request, "Profile updated.")
            return redirect("staffportal:profile")
    else:
        uf, pf = UserUpdateForm(instance=request.user), ProfileForm(instance=profile_obj)
    return render(request, "staffportal/profile.html", {"uf": uf, "pf": pf, "staff": request.parking_staff, "tab": "profile"})
