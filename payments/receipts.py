import io
from xml.sax.saxutils import escape

import qrcode
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

# pyright: reportMissingModuleSource=false
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

NAVY = colors.HexColor("#0E1826")
BLUE = colors.HexColor("#2563EB")
INK = colors.HexColor("#0F1720")
MUTED = colors.HexColor("#55677A")
LINE = colors.HexColor("#D9E0E7")
SOFT = colors.HexColor("#F4F6F8")
GREEN = colors.HexColor("#1A7F4B")
GREEN_SOFT = colors.HexColor("#E4F8ED")

WIDTH = A4[0] - 32 * mm

METHOD_LABELS = {"esewa": "eSewa Digital Wallet", "khalti": "Khalti Digital Wallet", "cash": "Cash on Arrival"}


def _p(text, size=8.6, color=INK, bold=False, align=0):
    """Wrapping text, so a long value moves to a new line instead of overlapping."""
    style = ParagraphStyle(
        "x", fontName="Helvetica-Bold" if bold else "Helvetica", fontSize=size,
        leading=size + 3, textColor=color, alignment=align,
    )
    return Paragraph(escape(str(text)), style)


def _table(rows, widths, style=(), pad=4):
    t = Table(rows, colWidths=widths)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), pad),
        ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
        *style,
    ]))
    return t


def _heading(text):
    return [
        Spacer(1, 11),
        _table([[_p(text, 10.5, NAVY, bold=True)]], [WIDTH],
               [("LINEBELOW", (0, 0), (-1, -1), 1, BLUE)]),
        Spacer(1, 3),
    ]


def _details(pairs, widths):
    """pairs = [(label, value), ...] laid out two per row."""
    cells = []
    for label, value in pairs:
        cells.append([_p(label, 8.2, MUTED), _p(value, bold=True)])
    if len(cells) % 2:
        cells.append(["", ""])
    rows = [cells[i] + cells[i + 1] for i in range(0, len(cells), 2)]
    return _table(rows, widths, pad=2.5)


def _when(dt):
    return timezone.localtime(dt).strftime("%d %b %Y, %I:%M %p") if dt else "—"


def _who(user):
    return (user.get_full_name() or user.username) if user else "—"


def _qr(payment, site):
    path = reverse("payments:verify_payment", kwargs={"transaction_uuid": payment.transaction_uuid})
    buf = io.BytesIO()
    qrcode.make(site["SITE_URL"].rstrip("/") + path, border=1).save(buf, format="PNG")
    buf.seek(0)
    return Image(buf, width=28 * mm, height=28 * mm)


def generate_receipt_pdf(payment):
    """Build and return the receipt PDF as raw bytes."""
    site = settings.SPS_SETTINGS
    currency = site["CURRENCY_SYMBOL"]
    reservation = payment.reservation
    lot = reservation.lot
    user = reservation.user
    slot = reservation.slot.slot_number if reservation.slot else "Not assigned"
    phone = getattr(getattr(user, "profile", None), "phone_number", "") or "—"

    story = []

    # ---- title and status ---------------------------------------------
    ok = payment.status == "success"
    story.append(_table(
        [[
            [_p("Payment Receipt", 18, NAVY, bold=True), Spacer(1, 6),
             _p(f"Receipt no. RCPT-{payment.transaction_uuid[:10].upper()}", 9, MUTED),
             _p(f"Booking reference {reservation.reference}", 9, MUTED)],
            [_p("PAID" if ok else payment.get_status_display().upper(), 15,
                GREEN if ok else colors.HexColor("#B93A3A"), bold=True, align=TA_CENTER),
             _p(_when(payment.paid_at), 8, MUTED, align=TA_CENTER)],
        ]],
        [WIDTH - 55 * mm, 55 * mm],
        [("BACKGROUND", (1, 0), (1, 0), GREEN_SOFT if ok else SOFT),
         ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("RIGHTPADDING", (0, 0), (-1, -1), 0)],
        pad=8,
    ))

    # ---- details --------------------------------------------------------
    four = [30 * mm, WIDTH / 2 - 30 * mm] * 2

    story += _heading("Customer and vehicle")
    story.append(_details([
        ("Customer name", _who(user)), ("Username", user.username),
        ("Email", user.email or "—"), ("Phone", phone),
        ("Vehicle number", reservation.vehicle_number), ("Vehicle type", reservation.get_vehicle_type_display()),
    ], four))

    story += _heading("Parking booking")
    story.append(_details([
        ("Parking lot", lot.name), ("Assigned slot", slot),
        ("City", lot.get_city_display()), ("Duration", f"{reservation.duration_hours} hr"),
        ("Start time", _when(reservation.start_time)), ("End time", _when(reservation.end_time)),
    ], four))
    story.append(_table([[_p("Address", 8.2, MUTED), _p(lot.address)]],
                        [30 * mm, WIDTH - 30 * mm], pad=2.5))

    story += _heading("Parking activity")
    fine = reservation.fine_amount or 0
    fine_state = "Paid" if reservation.fine_paid else ("Waived" if reservation.fine_waived else "Unpaid")
    story.append(_details([
        ("Checked in", _when(reservation.actual_entry_time)), ("Checked out", _when(reservation.actual_exit_time)),
        ("Checked in by", _who(reservation.checked_in_by)), ("Checked out by", _who(reservation.checked_out_by)),
        ("Overstay", f"{reservation.overstay_minutes} min" if reservation.overstay_minutes else "None"),
        ("Overstay fine", f"{currency} {fine:,} ({fine_state})" if fine else "None"),
    ], four))

    # ---- payment breakdown ---------------------------------------------
    extensions = list(
        reservation.extra_payments.filter(kind="extension", status="success", applied=True).order_by("paid_at")
    )
    total = int(payment.amount) + sum(int(e.amount) for e in extensions)
    total += fine if reservation.fine_paid else 0

    rows = [(f"Parking charge, {lot.name}", "Booked amount", int(payment.amount))]
    for e in extensions:
        rows.append((f"Extension +{e.extension_hours} hr ({e.get_method_display()})",
                     f"{currency} {reservation.hourly_rate} × {e.extension_hours} hr", int(e.amount)))
    if fine:
        waived = reservation.fine_waived and not reservation.fine_paid
        note = "" if reservation.fine_paid else ", not in total"
        rows.append((f"Overstay fine ({fine_state.lower()}{note})", "—", 0 if waived else fine))

    white = colors.white
    data = [[_p("Description", color=white, bold=True), _p("Rate", color=white, bold=True, align=TA_RIGHT),
             _p(f"Amount ({currency})", color=white, bold=True, align=TA_RIGHT)]]
    data += [[_p(d), _p(r, color=MUTED, align=TA_RIGHT), _p(f"{a:,}", bold=True, align=TA_RIGHT)]
             for d, r, a in rows]
    data.append([_p("TOTAL PAID", 11, NAVY, bold=True), "",
                 _p(f"{currency} {total:,}", 12, NAVY, bold=True, align=TA_RIGHT)])

    story += _heading("Payment breakdown")
    story.append(_table(data, [WIDTH - 72 * mm, 40 * mm, 32 * mm], [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("LINEBELOW", (0, 1), (-1, -2), 0.5, LINE),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E8F2FF")),
        ("SPAN", (0, -1), (1, -1)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ], pad=6))

    # ---- transaction details + QR side by side ------------------------
    pairs = [
        ("Payment method", METHOD_LABELS.get(payment.method, payment.get_method_display())),
        ("Transaction ID", payment.transaction_uuid),
        ("Gateway reference", payment.gateway_reference or "—"),
        ("Payment status", payment.get_status_display()),
        ("Booking status", reservation.get_status_display()),
    ]
    info = _table([[_p(k, 8.2, MUTED), _p(v, bold=True)] for k, v in pairs],
                  [34 * mm, WIDTH - 34 * mm - 40 * mm], pad=2.5)
    qr_cell = [_qr(payment, site), _p("Scan to verify", 7.5, MUTED, align=TA_CENTER)] if ok else ""
    story += _heading("Transaction details")
    story.append(_table([[info, qr_cell]], [WIDTH - 40 * mm, 40 * mm],
                        [("ALIGN", (1, 0), (1, 0), "CENTER"), ("RIGHTPADDING", (0, 0), (-1, -1), 0)], pad=0))

    # ---- header and footer drawn on every page -------------------------
    def frame(c, doc):
        w, h = A4
        left = 16 * mm
        c.saveState()
        c.setFillColor(NAVY)
        c.rect(0, h - 28 * mm, w, 28 * mm, stroke=0, fill=1)
        c.setFillColor(BLUE)
        c.roundRect(left, h - 20 * mm, 12 * mm, 12 * mm, 2.5 * mm, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 20)
        c.drawCentredString(left + 6 * mm, h - 16.5 * mm, "P")
        c.setFont("Helvetica-Bold", 16)
        c.drawString(left + 17 * mm, h - 13.5 * mm, site["SITE_NAME"])
        c.setFont("Helvetica", 8.5)
        c.drawString(left + 17 * mm, h - 19 * mm, site["SITE_TAGLINE"])
        c.drawRightString(w - left, h - 13.5 * mm, f"Generated {_when(timezone.now())}")
        c.drawRightString(w - left, h - 19 * mm, "Computer-generated, no signature required")

        c.setStrokeColor(LINE)
        c.line(left, 15 * mm, w - left, 15 * mm)
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 7.5)
        c.drawString(left, 10 * mm, f"{site['SUPPORT_ADDRESS']}  |  {site['SUPPORT_PHONE']}  |  {site['SUPPORT_EMAIL']}")
        c.drawRightString(w - left, 10 * mm, f"Page {doc.page}")
        c.restoreState()

    buf = io.BytesIO()
    # the frame adds 6pt padding per side, so margins are 6pt less than 16mm
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=16 * mm - 6, rightMargin=16 * mm - 6,
        topMargin=33 * mm, bottomMargin=18 * mm, title=f"Receipt {reservation.reference}",
    )
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()