"""One unique, tamper-proof QR code per booking.

The QR holds a signed token (the booking reference + id, signed with SECRET_KEY),
wrapped in the gate-staff verification URL. A forged or edited code fails the signature check,
and only logged-in staff of the booking's own lot can act on it.
"""
import io
import re
from importlib import import_module

from django.conf import settings
from django.core import signing
from django.urls import reverse

from .models import Reservation

SALT = "sps.booking.qr.v1"


def make_token(reservation):
    return signing.dumps({"ref": reservation.reference, "id": reservation.pk}, salt=SALT, compress=True)


def verify_url(reservation, request=None):
    path = reverse("staffportal:verify", args=[make_token(reservation)])
    if request is not None:
        return request.build_absolute_uri(path)
    return settings.SPS_SETTINGS["SITE_URL"].rstrip("/") + path


def read_code(raw):
    """Accept a scanned URL, a bare token, or (manual fallback) a booking reference.

    Returns (reservation or None, method) where method is 'qr' or 'manual'.
    """
    raw = (raw or "").strip().split("?")[0].rstrip("/")
    typed = re.fullmatch(r"(?:SPS[- ]?)?([0-9A-F]{8})", raw, re.IGNORECASE)
    if typed:   # accept "SPS-C1EA1CEA", "sps c1ea1cea" or just "C1EA1CEA"
        raw = f"SPS-{typed.group(1).upper()}"
    if not raw:
        return None, "qr"
    code = raw.rsplit("/", 1)[-1]
    if code.upper().startswith("SPS-") and ":" not in code:
        return Reservation.objects.filter(reference=code.upper()).select_related("lot", "slot", "user").first(), "manual"
    try:
        data = signing.loads(code, salt=SALT)
    except signing.BadSignature:
        return None, "qr"
    res = Reservation.objects.filter(pk=data.get("id"), reference=data.get("ref")).select_related("lot", "slot", "user").first()
    return res, "qr"


def qr_png(data, box_size=9, border=3):
    qrcode = import_module("qrcode")
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=box_size, border=border)
    qr.add_data(data)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return buf.getvalue()
