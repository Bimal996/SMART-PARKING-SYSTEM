<<<<<<< HEAD
# ParkSmart Nepal — Smart Parking System (SPS)

A full-stack Django project that lets drivers search parking lots in **Dhangadhi, Kailali**,
see live slot availability, reserve a bay ahead of time, and
pay with **eSewa** or **cash on arrival**. Built as a BITM
university viva project, but wired up with genuine, working integrations
rather than mock screenshots.

---

## 1. Features

- **Professional public site** — Home (product overview + live stats),
  About (mission, project timeline, team), Contact (form, phone, email,
  address, social links), all in a custom "Asphalt & Sensor" design system.
- **Three roles, three logins** — *User/Driver*, *Parking Staff* and *Administrator*
  each have their own sign-in page and dashboard (details in section 5).
  Staff must be approved by an administrator, who also assigns the final
  parking lot. Nobody can register as an administrator.
- **Gate staff portal** — staff scan each booking's unique QR code, check
  vehicles in and out, see active and overstaying vehicles, fines and the
  booking history of **their own lot only**.
- **Driver tools** — My Vehicles, Extend Booking, Payments (charges + fines),
  notifications, a downloadable QR code for every booking, and a PDF booking
  record that unlocks **after the staff check the vehicle out**.
- **Parking lots** — searchable/filterable list (by city, EV charging,
  covered parking, CCTV), lot detail page with an embedded Google Map
  (no API key required) and a live slot grid.
- **Reservations** — booking form with a **live price calculator** in
  JavaScript that recalculates as you change vehicle type or time window,
  slot auto-assignment, cancellation, and a bookings history page.
- **Payments** — two real, working flows:
  - **eSewa** — genuine ePay v2 integration (HMAC-SHA256 signed request,
    posts to eSewa's UAT test gateway).
  - **Cash on arrival** — reserve now, pay at the gate.
- **Admin portal** — manage lots, slots, bookings, payments and fines,
  approve / reject / deactivate staff, monitor every QR scan and check-in /
  check-out (QR Monitoring), waive fines, and download daily / monthly /
  yearly **Revenue Report PDFs**.
- **MySQL-ready** — runs on SQLite out of the box with zero setup; flip one
  environment variable to switch to MySQL for deployment.

---

## 2. Tech stack

| Layer      | Choice                                            |
|------------|----------------------------------------------------|
| Backend    | Django 5.1 (Python 3.12)                            |
| Database   | SQLite (default) / MySQL (optional, via env var)    |
| Frontend   | Django templates + Bootstrap 5 (grid/modal/JS) + custom CSS design system |
| Maps       | Google Maps embed (no API key needed)               |
| Payments   | eSewa ePay v2                                       |

---

## 3. Project structure

```
spsproject/
├── manage.py
├── requirements.txt
├── .env.example
├── spsproject/          # project settings, root urls
├── pages/                # Home, About, Contact
├── accounts/              # roles, 3 logins, signup, profile, vehicles, staff approval model
├── staffportal/           # gate staff: QR scanner, check-in/out, active/overstay, fines, history, scan log
├── parking/               # ParkingLot, ParkingSlot, search & detail views
├── reservations/           # Reservation model, booking flow, live pricing
├── payments/                # Payment model, eSewa/cash gateways
├── templates/                # base.html (navbar, footer, logout modal)
└── static/
    ├── css/style.css          # design system
    └── js/main.js              # nav toggle, alerts, live price calculator
```

Every app has its own `urls.py` with an `app_name`, so all URLs are
namespaced (e.g. `{% url 'parking:lot_detail' lot.slug %}`,
`{% url 'payments:choose' reservation.reference %}`).

---

## 4. Getting started

```bash
# 1. Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy the environment example (optional — the project runs with defaults)
cp .env.example .env

# 4. Run migrations
python manage.py migrate

# 5. Replace parking data with five Dhangadhi, Kailali lots and their slots
python manage.py seed_demo

# 6. Create an admin account
python manage.py createsuperuser

# 7. Run the server
python manage.py runserver
```

Visit **http://127.0.0.1:8000/** for the site and
**http://127.0.0.1:8000/admin/** for the admin portal.

---

## 5. Trying the payment flows

- **eSewa**: the booking → payment → eSewa screen posts to eSewa's public
  **UAT test gateway** using the standard test merchant code `EPAYTEST`.
  On eSewa's test payment page you can log in with their published test
  credentials (eSewa ID `9806800001`–`9806800005`, password `Nepal@123`,
  MPIN `1122`, token `123456`) to complete a simulated payment.
- **Cash on arrival**: the slot is held and the QR code appears, but the
  payment only counts as *paid* when the gate staff collect the cash at check-in.
- **Fines and extensions** can be paid with eSewa or in cash to the staff.

---

## 5b. Roles, sign up and login

| Page | URL |
|---|---|
| Sign up (choose User or Staff) | `/accounts/signup/` |
| User / Driver login | `/accounts/user-login/` |
| Parking staff login | `/accounts/staff-login/` |
| Administrator login | `/accounts/admin-login/` (also used by `/admin/login/`) |
| Dashboards | `/accounts/user-dashboard/`, `/accounts/staff-dashboard/`, `/accounts/admin-dashboard/` |

- Every login page checks the account's **role on the server**; a driver cannot
  sign in on the staff page and vice versa. Staff can use the portal only when
  approved, active and assigned a lot. Role is never read from a form.
- Administrators are created with `python manage.py createsuperuser`
  (or by an existing admin in the Django admin). There is no public admin sign-up.
- You can sign in with your **email or username**.

**Approving staff:** Admin portal -> *Accounts -> Parking staff* ->
open an application, check or change the **Parking lot**, then use the
*Approve selected* action (or set the status). Reject, activate and
deactivate are the same list's actions.

**Gate workflow:** the driver's booking page shows a unique QR code (also
downloadable as PNG). Staff open *QR Scanner*, scan it (camera needs HTTPS or
`localhost`; a reference box is the fallback), verify the vehicle number, and
press *Check in*. At exit they scan again and press *Check out*; any overstay
fine is fixed at that moment. Only then can the driver download the PDF.

**Overstay alerts:** run `python manage.py check_overstays` every minute
(PythonAnywhere scheduled task). Staff dashboards also refresh the check
whenever they are opened.

---

## 6. Switching to MySQL

1. Install the MySQL client driver: `pip install mysqlclient`
   (uncomment it in `requirements.txt`).
2. Create a database, e.g. `CREATE DATABASE smart_parking_db CHARACTER SET utf8mb4;`
3. In `.env`, set `USE_MYSQL=True` and fill in `DB_NAME`, `DB_USER`,
   `DB_PASSWORD`, `DB_HOST`, `DB_PORT`.
4. Run `python manage.py migrate` again against the new database.

---

## 7. Customising for your viva

- **Developer profile** in the About page lives in `pages/views.py` →
  `about()` → the `team` list.
- **Contact details / social links** live in `spsproject/settings.py` →
  `SPS_SETTINGS`.
- **Demo lots & slots** live in `parking/management/commands/seed_demo.py`.
  Running `python manage.py seed_demo` replaces all existing parking lots and
  slots with the five Dhangadhi, Kailali entries.
- **Colors/fonts** live in `static/css/style.css` as CSS variables at the
  top of the file (`--asphalt-*`, `--sensor-amber*`, `--font-display`,
  `--font-body`).

---

## 8. References

- Django Software Foundation, *Django Documentation* (v5.1) — https://docs.djangoproject.com/
- eSewa Pvt. Ltd., *ePay v2 Integration Documentation* — https://developer.esewa.com.np/
- Google, *Maps Embed API* — https://developers.google.com/maps/documentation/embed
- Bootstrap Team, *Bootstrap 5.3 Documentation* — https://getbootstrap.com/docs/5.3/
- Google Fonts, *Space Grotesk* & *Inter* type families — https://fonts.google.com/
- Nepal Rastra Bank, *Payment and Settlement Systems in Nepal* (context for local digital payment adoption) — https://www.nrb.org.np/

---

## 9. Default demo login

After running `createsuperuser` log in at `/accounts/admin-login/` with the
credentials you set. To try the other roles: sign up a driver at
`/accounts/signup/user/`, sign up a staff member at `/accounts/signup/staff/`,
then approve that staff account from the admin portal (section 5b).

<!-- For Esewa Payment System -->
Your project uses eSewa's test (sandbox) mode, with the merchant code EPAYTEST in your settings. So you log in with eSewa's public test account, not a real one, and no real money moves.

Credentials to enter on the eSewa login page:

eSewa ID: 9806800001, 9806800002, 'Workable no = 9806800003', 9806800004 or 9806800005 (any one)
esewa
Password: Nepal@123
esewa
MPIN (the PIN step): 1122
esewa
Verification token / OTP: 123456
esewa

That is the current list on eSewa's developer "Try" page.

If those IDs are rejected, eSewa's older docs list a different set of test numbers. The older ePay page gives the eSewa IDs 9711111111 to 9711111114, password Nepal@123, MPIN 1122 and token 123456. One older page instead lists 9711111111/2/3 with password Test@123. Try these in order:
Esewa
Esewa

9806800001 with Nepal@123
9711111111 with Nepal@123
9711111111 with Test@123

Steps in your site:

Choose eSewa on the payment page and click Pay.
On the eSewa page, enter the eSewa ID and password.
Enter the MPIN 1122 and the token 123456.
Confirm the payment. You are sent back to your site, and the booking becomes Confirmed.

If the payment still doesn't succeed, check these in SPS_SETTINGS:

ESEWA_MERCHANT_CODE must be EPAYTEST.
The test secret key from eSewa's docs is 8gBm/:&EnhH.1/q. Your project should use the same key for signing
Esewa
ESEWA_SUCCESS_URL and ESEWA_FAILURE_URL are empty in your settings. Your code probably builds the return URLs itself, but if the redirect fails, send me your payments/gateways.py and I'll check the.
=======
# SMART-PARKING-SYSTEM
HELPS TO MANAGE PARKING LOTS DIGITALLY
>>>>>>> 4050d03e8bb0c2da154f9f06a28cfd5de787a2bf
