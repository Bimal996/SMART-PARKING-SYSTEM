"""Revenue report for the admin portal: bookings, cancellations, overstays and money
collected, for one day, one month or one year, exported as a PDF.

Rules used for the figures
  * Bookings        -> reservations created in the period (Reservation.created_at)
  * Booking revenue -> successful payments made in the period (Payment.paid_at)
  * Cancellations   -> reservations cancelled in the period (cancelled_at; older rows
                       without it fall back to created_at)
  * Overstays       -> reservations with overstay minutes whose booking ended in the period
  * Fines collected -> overstay fines paid in the period (Reservation.fine_paid_at)
  * Total revenue   -> booking revenue + fines collected
"""
import io
from collections import OrderedDict
from datetime import date, datetime, timedelta

from django.conf import settings
from django.db.models import Count, Sum
from django.db.models.functions import Coalesce, TruncDate, TruncMonth
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from payments.models import ExtraPayment, Payment
from .models import Reservation

NAVY = colors.HexColor("#0E1826")
BLUE = colors.HexColor("#2F80ED")
AMBER = colors.HexColor("#F5A524")
INK = colors.HexColor("#0F1720")
MUTED = colors.HexColor("#55677A")
LINE = colors.HexColor("#D3D9DF")
ZEBRA = colors.HexColor("#F4F6F8")

PERIOD_LABELS = {"day": "Daily", "month": "Monthly", "year": "Yearly"}


# ---------------------------------------------------------------------------
# Period helpers
# ---------------------------------------------------------------------------
def _aware(d):
    return timezone.make_aware(datetime(d.year, d.month, d.day))


def parse_period(period, value):
    """Return (period, start_date, end_date_exclusive, title) or raise ValueError.

    value: 'YYYY-MM-DD' for day, 'YYYY-MM' for month, 'YYYY' for year.
    """
    if period == "day":
        start = datetime.strptime(value, "%Y-%m-%d").date()
        end = start + timedelta(days=1)
        title = start.strftime("%A, %d %B %Y")
    elif period == "month":
        start = datetime.strptime(value, "%Y-%m").date().replace(day=1)
        end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
        title = start.strftime("%B %Y")
    elif period == "year":
        start = date(int(value), 1, 1)
        end = date(start.year + 1, 1, 1)
        title = str(start.year)
    else:
        raise ValueError("Unknown period")
    return period, start, end, title


def _money(v):
    return f"Rs. {int(v or 0):,}"


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def build_report(period, value):
    period, d0, d1, title = parse_period(period, value)
    t0, t1 = _aware(d0), _aware(d1)

    bookings = Reservation.objects.filter(created_at__gte=t0, created_at__lt=t1)
    payments = Payment.objects.filter(status="success", paid_at__gte=t0, paid_at__lt=t1)
    cancelled = (
        Reservation.objects.filter(status="cancelled")
        .annotate(cancel_dt=Coalesce("cancelled_at", "created_at"))
        .filter(cancel_dt__gte=t0, cancel_dt__lt=t1)
    )
    overstays = Reservation.objects.filter(overstay_minutes__gt=0, end_time__gte=t0, end_time__lt=t1)
    fines_paid = Reservation.objects.filter(fine_paid=True, fine_paid_at__gte=t0, fine_paid_at__lt=t1)

    extensions = ExtraPayment.objects.filter(
        kind="extension", status="success", applied=True, paid_at__gte=t0, paid_at__lt=t1
    )
    booking_revenue = (payments.aggregate(t=Sum("amount"))["t"] or 0) + (extensions.aggregate(t=Sum("amount"))["t"] or 0)
    fines_collected = fines_paid.aggregate(t=Sum("fine_amount"))["t"] or 0
    cancel_agg = cancelled.aggregate(n=Count("id"), v=Sum("total_amount"))
    over_agg = overstays.aggregate(n=Count("id"), m=Sum("overstay_minutes"), f=Sum("fine_amount"))
    refundable = Payment.objects.filter(
        status="success", reservation__in=cancelled
    ).aggregate(t=Sum("amount"))["t"] or 0

    summary = OrderedDict(
        bookings=bookings.count(),
        paid_bookings=payments.count(),
        booking_revenue=booking_revenue,
        cancellations=cancel_agg["n"] or 0,
        cancelled_value=cancel_agg["v"] or 0,
        cancelled_paid=refundable,
        overstays=over_agg["n"] or 0,
        overstay_minutes=over_agg["m"] or 0,
        fines_issued=over_agg["f"] or 0,
        fines_collected=fines_collected,
        total_revenue=booking_revenue + fines_collected,
    )

    by_method = list(
        payments.values("method").annotate(n=Count("id"), t=Sum("amount")).order_by("-t")
    )

    # ---- breakdown rows (per day for a month, per month for a year) -------
    breakdown, breakdown_label = [], None
    if period in ("month", "year"):
        trunc = TruncDate if period == "month" else TruncMonth
        breakdown_label = "Date" if period == "month" else "Month"

        def group(qs, field, **aggs):
            return {
                (r["k"].date() if isinstance(r["k"], datetime) else r["k"]): r
                for r in qs.annotate(k=trunc(field)).values("k").annotate(**aggs)
            }

        g_book = group(bookings, "created_at", n=Count("id"))
        g_pay = group(payments, "paid_at", n=Count("id"), t=Sum("amount"))
        g_ext = group(extensions, "paid_at", t=Sum("amount"))
        g_can = group(cancelled, "cancel_dt", n=Count("id"), t=Sum("total_amount"))
        g_over = group(overstays, "end_time", n=Count("id"), m=Sum("overstay_minutes"))
        g_fine = group(fines_paid, "fine_paid_at", t=Sum("fine_amount"))

        keys = []
        if period == "month":
            keys = [d0 + timedelta(days=i) for i in range((d1 - d0).days)]
        else:
            keys = [date(d0.year, m, 1) for m in range(1, 13)]
        for k in keys:
            row = dict(
                label=k.strftime("%d %b %Y") if period == "month" else k.strftime("%B"),
                bookings=g_book.get(k, {}).get("n", 0),
                revenue=(g_pay.get(k, {}).get("t") or 0) + (g_ext.get(k, {}).get("t") or 0),
                cancellations=g_can.get(k, {}).get("n", 0),
                overstays=g_over.get(k, {}).get("n", 0),
                overstay_minutes=g_over.get(k, {}).get("m") or 0,
                fines=g_fine.get(k, {}).get("t") or 0,
            )
            row["total"] = row["revenue"] + row["fines"]
            breakdown.append(row)

    # ---- detailed records (day and month only; a year would be thousands) --
    details = None
    if period in ("day", "month"):
        details = dict(
            bookings=bookings.select_related("user", "lot", "slot").order_by("created_at"),
            cancellations=cancelled.select_related("user", "lot", "slot").order_by("cancel_dt"),
            overstays=overstays.select_related("user", "lot", "slot").order_by("end_time"),
        )

    return dict(
        period=period, title=title, start=d0, end=d1 - timedelta(days=1),
        summary=summary, by_method=by_method,
        breakdown=breakdown, breakdown_label=breakdown_label, details=details,
    )


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def _styles():
    base = getSampleStyleSheet()
    return dict(
        title=ParagraphStyle("t", parent=base["Title"], fontName="Helvetica-Bold", fontSize=20,
                             textColor=NAVY, alignment=0, spaceAfter=2),
        sub=ParagraphStyle("s", parent=base["Normal"], fontSize=10, textColor=MUTED, spaceAfter=10),
        h2=ParagraphStyle("h2", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=12,
                          textColor=NAVY, spaceBefore=14, spaceAfter=6),
        cell=ParagraphStyle("c", parent=base["Normal"], fontSize=8, leading=10, textColor=INK),
        cellr=ParagraphStyle("cr", parent=base["Normal"], fontSize=8, leading=10, textColor=INK,
                             alignment=TA_RIGHT),
        note=ParagraphStyle("n", parent=base["Normal"], fontSize=8, textColor=MUTED, leading=11),
    )


def _table(data, col_widths, right_cols=(), header=True, total_row=False):
    t = Table(data, colWidths=col_widths, repeatRows=1 if header else 0)
    style = [
        ("FONT", (0, 0), (-1, -1), "Helvetica", 8),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, LINE),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA]),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                  ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8)]
    if total_row:
        style += [("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 8),
                  ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FFF3D6")),
                  ("LINEABOVE", (0, -1), (-1, -1), 0.8, AMBER)]
    for c in right_cols:
        style.append(("ALIGN", (c, 0), (c, -1), "RIGHT"))
    t.setStyle(TableStyle(style))
    return t


def _local(dt, fmt="%d %b %H:%M"):
    return timezone.localtime(dt).strftime(fmt) if dt else "-"


def render_pdf(report, generated_by=""):
    buf = io.BytesIO()
    site = settings.SPS_SETTINGS.get("SITE_NAME", "ParkSmart")
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=16 * mm,
        bottomMargin=16 * mm, title=f"{site} - {PERIOD_LABELS[report['period']]} Revenue Report",
    )
    S = _styles()
    W = A4[0] - 30 * mm
    p = lambda text, st="cell": Paragraph(str(text), S[st])
    sm = report["summary"]
    story = []

    story.append(Paragraph(f"{PERIOD_LABELS[report['period']]} Revenue Report", S["title"]))
    period_txt = report["title"]
    if report["period"] != "day":
        period_txt += f"  ({report['start']:%d %b %Y} - {report['end']:%d %b %Y})"
    story.append(Paragraph(f"{site} &nbsp;|&nbsp; {period_txt}", S["sub"]))

    # ---- headline numbers -------------------------------------------------
    kpis = [
        ["TOTAL REVENUE", "BOOKING REVENUE", "FINES COLLECTED"],
        [_money(sm["total_revenue"]), _money(sm["booking_revenue"]), _money(sm["fines_collected"])],
    ]
    k = Table(kpis, colWidths=[W / 3] * 3)
    k.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#9FB3C8")),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.white),
        ("TEXTCOLOR", (0, 1), (0, 1), AMBER),
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.5),
        ("FONT", (0, 1), (-1, 1), "Helvetica-Bold", 15),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, 0), 9),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
        ("LINEAFTER", (0, 0), (1, -1), 0.5, colors.HexColor("#1C3049")),
    ]))
    story += [k, Spacer(1, 8)]

    # ---- summary ------------------------------------------------------------
    story.append(Paragraph("Summary", S["h2"]))
    rows = [
        ["Metric", "Count", "Amount"],
        ["Bookings made", sm["bookings"], ""],
        ["Paid bookings (successful payments)", sm["paid_bookings"], _money(sm["booking_revenue"])],
        ["Cancellations", sm["cancellations"], _money(sm["cancelled_value"])],
        ["   of which already paid (refund to review)", "", _money(sm["cancelled_paid"])],
        ["Vehicle overstays", sm["overstays"], f"{sm['overstay_minutes']:,} min total"],
        ["Overstay fines issued", "", _money(sm["fines_issued"])],
        ["Overstay fines collected", "", _money(sm["fines_collected"])],
        ["TOTAL REVENUE (bookings + fines collected)", "", _money(sm["total_revenue"])],
    ]
    story.append(_table(rows, [W * 0.58, W * 0.14, W * 0.28], right_cols=(1, 2), total_row=True))

    if report["by_method"]:
        story.append(Paragraph("Revenue by payment method", S["h2"]))
        labels = dict(Payment.METHOD_CHOICES)
        rows = [["Method", "Payments", "Amount"]] + [
            [labels.get(m["method"], m["method"]), m["n"], _money(m["t"])] for m in report["by_method"]
        ]
        story.append(_table(rows, [W * 0.5, W * 0.2, W * 0.3], right_cols=(1, 2)))

    # ---- per-day / per-month breakdown --------------------------------------
    if report["breakdown"]:
        label = "Daily breakdown" if report["period"] == "month" else "Monthly breakdown"
        story.append(Paragraph(label, S["h2"]))
        rows = [[report["breakdown_label"], "Bookings", "Cancelled", "Overstays", "Overstay min",
                 "Booking Rs.", "Fines Rs.", "Total Rs."]]
        for r in report["breakdown"]:
            rows.append([r["label"], r["bookings"], r["cancellations"], r["overstays"],
                         r["overstay_minutes"], f"{int(r['revenue']):,}", f"{r['fines']:,}", f"{int(r['total']):,}"])
        rows.append(["TOTAL", sm["bookings"], sm["cancellations"], sm["overstays"], sm["overstay_minutes"],
                     f"{int(sm['booking_revenue']):,}", f"{sm['fines_collected']:,}", f"{int(sm['total_revenue']):,}"])
        cw = [W * 0.19] + [W * 0.115] * 3 + [W * 0.125] + [W * 0.12, W * 0.105, W * 0.12]
        story.append(_table(rows, cw, right_cols=range(1, 8), total_row=True))

    # ---- detailed records -----------------------------------------------------
    if report["details"]:
        d = report["details"]

        story.append(Paragraph(f"Booking records ({sm['bookings']})", S["h2"]))
        if sm["bookings"]:
            rows = [["Created", "Reference", "User", "Lot / Slot", "Vehicle", "Amount", "Status"]]
            for r in d["bookings"]:
                rows.append([_local(r.created_at), r.reference, p(r.user.username),
                             p(f"{r.lot.name} / {r.slot.slot_number if r.slot else '-'}"),
                             r.vehicle_number, f"{r.total_amount:,}", r.get_status_display()])
            story.append(_table(rows, [W * .12, W * .13, W * .12, W * .24, W * .13, W * .09, W * .17], right_cols=(5,)))
        else:
            story.append(Paragraph("No bookings in this period.", S["note"]))

        story.append(Paragraph(f"Cancellation records ({sm['cancellations']})", S["h2"]))
        if sm["cancellations"]:
            rows = [["Cancelled", "Reference", "User", "Lot / Slot", "Booked for", "Amount", "Paid?"]]
            for r in d["cancellations"]:
                paid = Payment.objects.filter(reservation=r, status="success").exists()
                rows.append([_local(r.cancel_dt), r.reference, p(r.user.username),
                             p(f"{r.lot.name} / {r.slot.slot_number if r.slot else '-'}"),
                             _local(r.start_time), f"{r.total_amount:,}", "Yes" if paid else "No"])
            story.append(_table(rows, [W * .12, W * .13, W * .12, W * .24, W * .13, W * .09, W * .17], right_cols=(5,)))
        else:
            story.append(Paragraph("No cancellations in this period.", S["note"]))

        story.append(Paragraph(f"Vehicle overstay records ({sm['overstays']})", S["h2"]))
        if sm["overstays"]:
            rows = [["Booking ended", "Reference", "Vehicle", "Lot / Slot", "Overstay", "Fine Rs.", "Fine status"]]
            for r in d["overstays"]:
                rows.append([_local(r.end_time), r.reference, r.vehicle_number,
                             p(f"{r.lot.name} / {r.slot.slot_number if r.slot else '-'}"),
                             f"{r.overstay_minutes} min", f"{r.fine_amount:,}", "Paid" if r.fine_paid else "Unpaid"])
            story.append(_table(rows, [W * .13, W * .13, W * .13, W * .24, W * .11, W * .1, W * .16], right_cols=(4, 5)))
        else:
            story.append(Paragraph("No overstays in this period.", S["note"]))
    elif report["period"] == "year":
        story.append(Spacer(1, 8))
        story.append(Paragraph("Detailed records are listed in the daily and monthly reports.", S["note"]))

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(MUTED)
        stamp = timezone.localtime().strftime("%d %b %Y, %H:%M")
        by = f" by {generated_by}" if generated_by else ""
        canvas.drawString(15 * mm, 9 * mm, f"{site} - Revenue report generated {stamp}{by}")
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"Page {doc_.page}")
        canvas.setStrokeColor(AMBER)
        canvas.setLineWidth(2)
        canvas.line(15 * mm, A4[1] - 10 * mm, A4[0] - 15 * mm, A4[1] - 10 * mm)
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def report_filename(report):
    return f"revenue-report-{report['period']}-{report['title'].replace(' ', '-').replace(',', '')}.pdf"
