# ParkSmart Nepal - change log

## Version 4 - sidebar panels, QR-only gate, responsive fixes
- Driver and staff panels use a left sidebar (a slide-in menu on phones and tablets). The public site and admin are unchanged.
- Check-in and check-out need the driver's signed QR code. One scan allows one action, for 5 minutes.
  A typed booking reference only shows the booking. Deactivated driver accounts are refused.
- Scanner can read a photo of the QR; the scanner library is now served from the project.
- Unpaid cash extensions are closed at check-out, and a settled fine cannot be collected twice.
- Fixed: Change Password crashed on Linux (template file name case); `requirements.txt` could not be installed;
  merge-conflict markers in README; booking estimate did not match the charge (now every started hour is charged);
  bookings could start in the past; on-page status boxes vanished after a few seconds; eSewa crash on a numeric amount.

## Version 3 - staff roles, QR gate flow, role logins
**Authentication and roles**
- Sign up chooser (User/Driver or Parking Staff). No administrator sign-up exists.
- Three separate login pages (user, staff, administrator). Each verifies the account role on the server.
- Staff registration collects the lot they *request*; staff stay *pending* until an administrator approves,
  rejects, activates or deactivates them and sets the final lot. Staff cannot assign themselves.
- Login with email or username. Role-based dashboards and navigation. Old `/admin/login/` redirects to the admin login page.

**Staff portal (`/staff/`)** - dashboard, QR scanner (camera + manual reference), check-in, check-out,
active vehicles, overstay vehicles, fine details (collect cash), booking history, notifications, profile.
Every query is limited to the staff member's own lot; wrong-lot scans are refused and logged.

**QR + PDF**
- A unique, signed QR code per booking (tamper-proof). Shown on the booking page and downloadable as PNG.
- The PDF booking record (QR, entry/exit times, who checked in/out, extensions, fine) is released only after staff check-out.
- Check-in and check-out are done by staff only; the driver's self check-in / exit buttons were removed.

**Driver features** - My Vehicles (replaces the single "default vehicle"), Extend Booking (eSewa or cash),
Payments page (charges, extensions, fines), Notifications page, pay fines via eSewa or cash.

**Admin** - Staff Management (approve/reject/activate/deactivate), QR Monitoring (scan log), Fine Management
(extra payments, waive fines), dashboard counters (pending staff, vehicles inside, overstays, unpaid fines),
Revenue Report PDF now includes extension revenue.

**Fixes / removed**
- Cash bookings were marked paid immediately; now they count as paid only when the staff collect the cash.
- The demo "pay fine" screen let a driver clear a fine without paying; replaced by real eSewa / cash payments.
- `check_overstays` command lived in the wrong folder and never ran; moved to `management/commands`.
- `requirements.txt` was missing `qrcode` and `Pillow`.
- Accounts admin used field names that do not exist; rewritten.
- Duplicate slot status choice removed; duplicate eSewa route removed.

**Migrations to run:** `python manage.py migrate` (accounts 0003, reservations 0006, payments 0004,
staffportal 0001, parking 0007). The bundled `db.sqlite3` is already migrated; old default-vehicle data was copied into My Vehicles.

## Version 2 - Khalti removed, eSewa cancel/failure fix
## Version 1 - Admin Revenue Report (PDF)
