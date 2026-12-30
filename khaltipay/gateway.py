"""Talks to Khalti's ePayment API (web checkout).

1. initiate(): our server asks Khalti for a payment page.
2. The driver pays there and Khalti sends the browser back to our return URL.
3. lookup(): our server asks Khalti what really happened. Only "Completed" counts.

Settings (spsproject/settings.py, or override them in .env):
    KHALTI_SECRET_KEY, KHALTI_BASE_URL
"""
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

MIN_AMOUNT_PAISA = 1000  # Khalti's minimum is Rs. 10


class KhaltiError(Exception):
    pass


def _post(path, payload):
    if not settings.KHALTI_SECRET_KEY:
        raise KhaltiError("KHALTI_SECRET_KEY is not set.")
    url = f"{settings.KHALTI_BASE_URL.rstrip('/')}/{path}"
    try:
        response = requests.post(
            url, json=payload, timeout=15,
            headers={"Authorization": f"Key {settings.KHALTI_SECRET_KEY}"},
        )
        return response.status_code, response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Khalti request to %s failed: %s", url, exc)
        raise KhaltiError("Could not reach Khalti.") from exc


def initiate(**payload):
    """Returns Khalti's reply containing `pidx` and `payment_url`."""
    status, data = _post("epayment/initiate/", payload)
    if status != 200 or not data.get("pidx") or not data.get("payment_url"):
        logger.warning("Khalti initiate rejected (%s): %s", status, data)
        if status == 401:
            raise KhaltiError("Khalti refused the secret key. Set a valid KHALTI_SECRET_KEY in the .env file.")
        raise KhaltiError("Khalti rejected the payment request.")
    return data


def lookup(pidx):
    """Returns Khalti's reply containing `status`, `total_amount`, `transaction_id`.

    Expired and cancelled payments come back as HTTP 400 but still carry `status`.
    """
    status, data = _post("epayment/lookup/", {"pidx": pidx})
    if not data.get("status"):
        logger.warning("Khalti lookup failed (%s): %s", status, data)
        raise KhaltiError("Khalti could not report this payment.")
    return data
