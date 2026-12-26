# Khalti Pay

## Start
    pip install -r requirements.txt
    python manage.py migrate
    python manage.py runserver

## Settings (put them in a `.env` file next to manage.py)
    KHALTI_SECRET_KEY=a75f1ef3ca5541cd84d4b6f58a9decee
    KHALTI_BASE_URL=https://dev.khalti.com/api/v2      # test (sandbox)
    # KHALTI_BASE_URL=https://khalti.com/api/v2        # live, with your LIVE key

Restart the server after changing them.

## Sandbox test
Khalti ID 9800000000 to 9800000005, MPIN 1111, OTP 987654.

## How it works
1. Driver chooses Khalti (booking, extension or overstay fine).
2. Khalti takes the payment and returns the driver to the site.
3. The server confirms with Khalti (lookup). Only "Completed" with the exact amount counts.
4. The booking QR code is shown. Staff scan it in the staff portal and check the driver in.

## Admin
Admin > Khalti Pay > Khalti transactions. Filter "needs refund" to find money that
was received but could not be applied (refund it from the Khalti merchant dashboard).

## Files
New: the `khaltipay/` folder, `payments/migrations/0005_...`, this file.
Small additions to existing files:
- spsproject/urls.py            the Khalti URLs
- payments/models.py            "Khalti" payment method
- payments/templates/payments/  choose.html, extend.html, fine_pay.html (Khalti buttons)
- pages (home, about), reservations/create.html, payments/receipts.py
                                "Khalti" added next to eSewa in text and labels
- requirements.txt              python-dotenv (settings.py already imports it)

## Tests
    python manage.py test khaltipay
