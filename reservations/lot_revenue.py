"""Money actually collected, per parking lot and for all lots together.

Total = parking charges (online + cash) + paid extensions + collected fines.
"""
from django.db.models import Sum

from parking.models import ParkingLot
from payments.models import ExtraPayment, Payment
from .models import Reservation


def _by_lot(qs, lot_field, amount_field, date_field, start, end):
    if start:
        qs = qs.filter(**{f"{date_field}__date__gte": start})
    if end:
        qs = qs.filter(**{f"{date_field}__date__lte": end})
    # order_by() clears default ordering, which would otherwise split the groups
    rows = qs.order_by().values(lot_field).annotate(t=Sum(amount_field))
    return {r[lot_field]: int(r["t"] or 0) for r in rows}


def lot_revenue(start=None, end=None):
    """Return (rows, totals). start/end are inclusive dates; None means no limit."""
    parking = _by_lot(Payment.objects.filter(status="success"),
                      "reservation__lot", "amount", "paid_at", start, end)
    extension = _by_lot(ExtraPayment.objects.filter(kind="extension", status="success", applied=True),
                        "reservation__lot", "amount", "paid_at", start, end)
    fines = _by_lot(Reservation.objects.filter(fine_paid=True),
                    "lot", "fine_amount", "fine_paid_at", start, end)
    # outstanding fines are a current balance, so the date filter does not apply
    unpaid = _by_lot(Reservation.objects.filter(status="completed", fine_paid=False, fine_waived=False),
                     "lot", "fine_amount", "created_at", None, None)

    rows = []
    for lot in ParkingLot.objects.all():
        row = dict(name=lot.name, parking=parking.get(lot.pk, 0), extension=extension.get(lot.pk, 0),
                   fines=fines.get(lot.pk, 0), unpaid=unpaid.get(lot.pk, 0))
        row["total"] = row["parking"] + row["extension"] + row["fines"]
        rows.append(row)
    rows.sort(key=lambda r: r["total"], reverse=True)
    totals = {k: sum(r[k] for r in rows) for k in ("parking", "extension", "fines", "unpaid", "total")}
    top = max((r["total"] for r in rows), default=0)
    for r in rows:
        r["bar"] = round(r["total"] * 100 / top) if top else 0
        r["share"] = round(r["total"] * 100 / totals["total"], 1) if totals["total"] else 0
    return rows, totals
