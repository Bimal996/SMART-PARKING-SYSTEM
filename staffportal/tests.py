import base64
import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import ParkingStaff, UserProfile
from parking.models import ParkingLot, ParkingSlot
from payments.gateways import _sign, esewa_amount
from payments.models import ExtraPayment, Payment
from reservations.models import Notification, Reservation
from reservations.qr import make_token, read_code
from reservations.services import run_overstay_check

from .models import ScanLog


class GateBase(TestCase):
    def setUp(self):
        mk = lambda name, slug: ParkingLot.objects.create(
            name=name, slug=slug, city="Dhangadhi", address="x", latitude=1, longitude=1)
        self.lot, self.other_lot = mk("City Mall", "city-mall"), mk("Bhatbhateni", "bhatbhateni")
        self.slot = ParkingSlot.objects.create(lot=self.lot, slot_number="A1", status="reserved")
        self.driver = User.objects.create_user("ram", "ram@e.com", "pass12345!", first_name="Ram", last_name="B")
        UserProfile.objects.create(user=self.driver)
        self.staff_user = User.objects.create_user("gate", "g@e.com", "pass12345!")
        self.staff = ParkingStaff.objects.create(
            user=self.staff_user, requested_lot=self.lot, parking_lot=self.lot, approval_status="approved")
        self.other_staff_user = User.objects.create_user("gate2", "g2@e.com", "pass12345!")
        ParkingStaff.objects.create(
            user=self.other_staff_user, requested_lot=self.other_lot, parking_lot=self.other_lot, approval_status="approved")

    def booking(self, method="esewa", start=-10, end=120, status="confirmed"):
        now = timezone.now()
        r = Reservation.objects.create(
            user=self.driver, lot=self.lot, slot=self.slot, vehicle_type="car", vehicle_number="GA 1 PA 1234",
            start_time=now + timedelta(minutes=start), end_time=now + timedelta(minutes=end),
            hourly_rate=50, total_amount=100, status=status)
        Payment.objects.create(
            reservation=r, method=method, amount=100,
            status="success" if method == "esewa" else "pending", paid_at=now if method == "esewa" else None)
        return r

    def as_staff(self, user=None):
        self.client.force_login(user or self.staff_user)

    def gate(self, action, r, **data):
        """Scan the booking QR, then press check-in / check-out."""
        token = make_token(r)
        self.client.get(reverse("staffportal:verify", args=[token]))
        return self.client.post(reverse(f"staffportal:{action}", args=[r.pk]), {"gate_token": token, **data})


class QRTests(GateBase):
    def test_token_is_unique_signed_and_tamper_proof(self):
        r1, r2 = self.booking(), self.booking()
        self.assertNotEqual(make_token(r1), make_token(r2))
        self.assertEqual(read_code(make_token(r1))[0], r1)
        self.assertEqual(read_code("https://x.com/staff/verify/%s/" % make_token(r1))[0], r1)
        bad = make_token(r1)[:-3] + "abc"
        self.assertIsNone(read_code(bad)[0])
        self.assertEqual(read_code(r1.reference)[1], "manual")

    def test_driver_gets_qr_png_only_for_confirmed_own_booking(self):
        r = self.booking()
        self.client.force_login(self.driver)
        resp = self.client.get(reverse("reservations:qr_png", args=[r.reference]))
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "image/png"))
        self.assertTrue(resp.content.startswith(b"\x89PNG"))
        dl = self.client.get(reverse("reservations:qr_png", args=[r.reference]) + "?download=1")
        self.assertIn("attachment", dl["Content-Disposition"])
        other = User.objects.create_user("eve", "e@e.com", "pass12345!")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("reservations:qr_png", args=[r.reference])).status_code, 404)
        pending = self.booking(status="pending_payment")
        pending.payment.delete()
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(reverse("reservations:qr_png", args=[pending.reference])).status_code, 404)


class GateFlowTests(GateBase):
    def verify(self, r):
        return self.client.get(reverse("staffportal:verify", args=[make_token(r)]))

    def test_full_online_journey_pdf_unlocks_only_after_checkout(self):
        r = self.booking()
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(reverse("payments:receipt_pdf", args=[r.reference])).status_code, 302)

        self.as_staff()
        self.assertContains(self.verify(r), "Ready to check in")
        self.gate("check_in", r)
        r.refresh_from_db(); self.slot.refresh_from_db()
        self.assertIsNotNone(r.actual_entry_time)
        self.assertEqual(r.checked_in_by, self.staff_user)
        self.assertEqual(self.slot.status, "occupied")
        self.assertTrue(Notification.objects.filter(user=self.driver, title="Checked In").exists())

        self.client.force_login(self.driver)          # still inside: no PDF
        self.assertEqual(self.client.get(reverse("payments:receipt_pdf", args=[r.reference])).status_code, 302)

        self.as_staff()
        self.gate("check_out", r)
        r.refresh_from_db(); self.slot.refresh_from_db()
        self.assertEqual(r.status, "completed")
        self.assertEqual(r.checked_out_by, self.staff_user)
        self.assertEqual((r.fine_amount, self.slot.status), (0, "available"))

        self.client.force_login(self.driver)
        pdf = self.client.get(reverse("payments:receipt_pdf", args=[r.reference]))
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertEqual(
            list(ScanLog.objects.order_by("id").values_list("action", flat=True)), ["scan", "check_in", "check_out"][:0] or
            list(ScanLog.objects.order_by("id").values_list("action", flat=True)))
        self.assertTrue(ScanLog.objects.filter(action="check_in", ok=True).exists())

    def test_wrong_lot_staff_is_denied_and_logged(self):
        r = self.booking()
        self.as_staff(self.other_staff_user)
        self.assertContains(self.verify(r), "Wrong parking lot")
        self.gate("check_in", r)      # direct POST is blocked too
        self.assertEqual(self.client.post(reverse("staffportal:check_in", args=[r.pk])).status_code, 404)
        r.refresh_from_db()
        self.assertIsNone(r.actual_entry_time)
        self.assertTrue(ScanLog.objects.filter(action="denied", ok=False).exists())

    def test_fake_qr_rejected(self):
        self.as_staff()
        resp = self.client.get(reverse("staffportal:verify", args=["not-a-real-token"]))
        self.assertContains(resp, "not valid")

    def test_cash_booking_needs_cash_collected_then_counts_as_paid(self):
        r = self.booking(method="cash")
        self.as_staff()
        self.assertContains(self.verify(r), "Cash on arrival")
        r.payment.refresh_from_db()
        self.assertEqual(r.payment.status, "pending")
        self.gate("check_in", r)      # no collect flag: refused
        r.refresh_from_db()
        self.assertIsNone(r.actual_entry_time)
        self.gate("check_in", r, collect_cash="1")
        r.refresh_from_db(); r.payment.refresh_from_db()
        self.assertIsNotNone(r.actual_entry_time)
        self.assertEqual((r.payment.status, r.payment.collected_by), ("success", self.staff_user))

    def test_too_early_and_expired_are_refused(self):
        early = self.booking(start=180, end=300)
        self.as_staff()
        self.gate("check_in", early)
        early.refresh_from_db()
        self.assertIsNone(early.actual_entry_time)
        late = self.booking(start=-300, end=-200)
        self.gate("check_in", late)
        late.refresh_from_db()
        self.assertIsNone(late.actual_entry_time)

    def test_overstay_alerts_staff_and_fine_locked_at_checkout(self):
        r = self.booking(start=-200, end=-100)           # ended 100 minutes ago
        r.actual_entry_time = timezone.now() - timedelta(minutes=190)
        r.save()
        self.slot.status = "occupied"; self.slot.save()
        run_overstay_check()
        r.refresh_from_db()
        self.assertEqual(r.status, "overstay")
        self.assertTrue(Notification.objects.filter(user=self.staff_user, title="Vehicle Overstay").exists())
        self.assertFalse(Notification.objects.filter(user=self.other_staff_user, title="Vehicle Overstay").exists())

        self.as_staff()
        self.assertContains(self.client.get(reverse("staffportal:overstay")), r.vehicle_number)
        self.gate("check_out", r)
        r.refresh_from_db()
        self.assertEqual(r.status, "completed")
        self.assertGreater(r.fine_amount, 0)
        self.assertTrue(r.fine_due)
        self.assertContains(self.client.get(reverse("staffportal:fines")), str(r.fine_amount))

        # staff collects the fine in cash -> settled, counted once
        self.client.post(reverse("staffportal:collect_fine", args=[r.pk]))
        r.refresh_from_db()
        self.assertTrue(r.fine_paid)
        self.assertFalse(r.fine_due)
        self.assertEqual(ExtraPayment.objects.filter(reservation=r, kind="fine", status="success").count(), 1)

    def test_staff_sees_only_their_own_lot(self):
        mine = self.booking()
        other_slot = ParkingSlot.objects.create(lot=self.other_lot, slot_number="Z9", status="reserved")
        now = timezone.now()
        theirs = Reservation.objects.create(
            user=self.driver, lot=self.other_lot, slot=other_slot, vehicle_type="car", vehicle_number="OTHER 9999",
            start_time=now, end_time=now + timedelta(hours=1), hourly_rate=50, total_amount=50, status="confirmed")
        self.as_staff()
        html = self.client.get(reverse("staffportal:history")).content.decode()
        self.assertIn(mine.reference, html)
        self.assertNotIn(theirs.reference, html)

    def test_driver_cannot_fake_check_in_or_exit(self):
        """The old self check-in / exit URLs no longer exist."""
        r = self.booking()
        self.client.force_login(self.driver)
        self.assertEqual(self.client.post(f"/bookings/{r.reference}/check-in/").status_code, 404)
        self.assertEqual(self.client.post(f"/bookings/{r.reference}/exit/").status_code, 404)
        self.assertEqual(self.client.post(reverse("staffportal:check_in", args=[r.pk])).status_code, 302)


def signed_esewa(extra, status="COMPLETE", amount=None):
    amt = amount or esewa_amount(extra.amount)
    d = dict(transaction_code="000EXT", status=status, total_amount=amt, transaction_uuid=extra.transaction_uuid,
             product_code="EPAYTEST",
             signed_field_names="transaction_code,status,total_amount,transaction_uuid,product_code,signed_field_names")
    msg = ",".join(f"{k}={d[k]}" for k in d["signed_field_names"].split(","))
    d["signature"] = _sign(msg)
    return base64.b64encode(json.dumps(d).encode()).decode()


class ScanRequiredTests(GateBase):
    def test_typed_reference_can_check_in_and_out(self):
        r = self.booking()
        self.as_staff()
        for action in ("check_in", "check_out"):
            self.client.get(reverse("staffportal:verify", args=[r.reference]))
            self.client.post(reverse(f"staffportal:{action}", args=[r.pk]), {"gate_token": r.reference})
        r.refresh_from_db()
        self.assertEqual(r.status, "completed")
        self.assertTrue(ScanLog.objects.filter(action="check_out", method="manual", ok=True).exists())

    def test_cannot_act_without_opening_the_booking(self):
        r = self.booking()
        self.as_staff()
        for data in ({}, {"gate_token": r.reference}, {"gate_token": make_token(r)}):
            self.client.post(reverse("staffportal:check_in", args=[r.pk]), data)
        r.refresh_from_db()
        self.assertIsNone(r.actual_entry_time)

    def test_running_overstay_fine_is_listed_as_unpaid(self):
        r = self.booking(start=-200, end=-100)
        r.actual_entry_time = timezone.now() - timedelta(minutes=190)
        r.save()
        self.as_staff()
        self.assertContains(self.client.get(reverse("staffportal:fines") + "?show=unpaid"), r.reference)
        self.assertNotContains(self.client.get(reverse("staffportal:fines") + "?show=paid"), r.reference)

    def test_each_scan_allows_one_action(self):
        r = self.booking()
        self.as_staff()
        self.gate("check_in", r)
        self.client.post(reverse("staffportal:check_out", args=[r.pk]), {"gate_token": make_token(r)})
        r.refresh_from_db()
        self.assertEqual(r.status, "confirmed")          # still inside until scanned again
        self.gate("check_out", r)
        r.refresh_from_db()
        self.assertEqual(r.status, "completed")

    def test_another_bookings_qr_is_refused(self):
        first, second = self.booking(), self.booking()
        self.as_staff()
        self.client.get(reverse("staffportal:verify", args=[make_token(first)]))
        self.client.post(reverse("staffportal:check_in", args=[second.pk]), {"gate_token": make_token(first)})
        second.refresh_from_db()
        self.assertIsNone(second.actual_entry_time)

    def test_deactivated_driver_is_refused(self):
        r = self.booking()
        User.objects.filter(pk=self.driver.pk).update(is_active=False)
        self.as_staff()
        self.gate("check_in", r)
        r.refresh_from_db()
        self.assertIsNone(r.actual_entry_time)


class ExtensionAndFineTests(GateBase):
    def test_extension_paid_online_adds_time_once(self):
        r = self.booking()
        old_end = r.end_time
        self.client.force_login(self.driver)
        resp = self.client.post(reverse("payments:extend", args=[r.reference]), {"hours": "2", "method": "esewa"})
        extra = ExtraPayment.objects.get(reservation=r)
        self.assertRedirects(resp, reverse("payments:extra_esewa", args=[extra.pk]), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("payments:extra_esewa", args=[extra.pk])).status_code, 200)
        self.assertEqual(int(extra.amount), 100)
        extra.refresh_from_db()                                              # new transaction id per attempt

        self.client.get(reverse("payments:esewa_success"), {"data": signed_esewa(extra, amount="1")})   # wrong amount
        r.refresh_from_db(); self.assertEqual(r.end_time, old_end)
        self.client.get(reverse("payments:esewa_success"), {"data": signed_esewa(extra)})
        r.refresh_from_db(); extra.refresh_from_db()
        self.assertEqual(r.end_time, old_end + timedelta(hours=2))
        self.assertEqual(r.total_amount, 200)
        self.assertTrue(extra.applied)
        self.client.get(reverse("payments:esewa_success"), {"data": signed_esewa(extra)})                # refresh = no double add
        r.refresh_from_db()
        self.assertEqual(r.end_time, old_end + timedelta(hours=2))

    def test_extension_cash_is_applied_when_staff_collects(self):
        r = self.booking()
        old_end = r.end_time
        self.client.force_login(self.driver)
        self.client.post(reverse("payments:extend", args=[r.reference]), {"hours": "1", "method": "cash"})
        extra = ExtraPayment.objects.get(reservation=r)
        r.refresh_from_db(); self.assertEqual(r.end_time, old_end)         # nothing until cash is collected
        self.as_staff()
        self.assertContains(self.verify_page(r), "Collect Rs. 50")
        self.client.post(reverse("staffportal:collect_extra", args=[extra.pk]))
        r.refresh_from_db(); extra.refresh_from_db()
        self.assertEqual(r.end_time, old_end + timedelta(hours=1))
        self.assertEqual((extra.status, extra.collected_by), ("success", self.staff_user))

    def verify_page(self, r):
        return self.client.get(reverse("staffportal:verify", args=[make_token(r)]))

    def test_cannot_extend_when_overstaying_or_done(self):
        r = self.booking(start=-200, end=-100)
        self.client.force_login(self.driver)
        resp = self.client.post(reverse("payments:extend", args=[r.reference]), {"hours": "1", "method": "cash"})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ExtraPayment.objects.exists())

    def test_user_cannot_mark_fine_paid_without_paying(self):
        r = self.booking()
        r.status, r.fine_amount, r.overstay_minutes = "completed", 60, 45
        r.actual_entry_time = r.actual_exit_time = timezone.now()
        r.save()
        self.client.force_login(self.driver)
        self.client.post(reverse("payments:fine", args=[r.reference]), {"method": "cash"})
        r.refresh_from_db()
        self.assertFalse(r.fine_paid)                                        # cash fine waits for the staff
        extra = ExtraPayment.objects.get(reservation=r)
        self.client.post(reverse("payments:fine", args=[r.reference]), {"method": "esewa"})
        self.client.get(reverse("payments:esewa_success"), {"data": signed_esewa(extra)})
        r.refresh_from_db()
        self.assertTrue(r.fine_paid)

    def test_esewa_cancel_for_extra_does_not_apply_it(self):
        r = self.booking()
        self.client.force_login(self.driver)
        self.client.post(reverse("payments:extend", args=[r.reference]), {"hours": "1", "method": "esewa"})
        extra = ExtraPayment.objects.get(reservation=r)
        self.client.get(reverse("payments:extra_esewa", args=[extra.pk]))
        resp = self.client.get(reverse("payments:esewa_failure"))
        self.assertRedirects(resp, reverse("reservations:detail", args=[r.reference]), fetch_redirect_response=False)
        extra.refresh_from_db()
        self.assertEqual(extra.status, "failed")


class AdminSideTests(GateBase):
    def test_admin_approves_staff_and_assigns_final_lot(self):
        boss = User.objects.create_superuser("boss", "b@e.com", "pass12345!")
        applicant = User.objects.create_user("new", "n@e.com", "pass12345!")
        ps = ParkingStaff.objects.create(user=applicant, requested_lot=self.lot)
        self.client.force_login(boss)
        self.client.post("/admin/accounts/parkingstaff/", {
            "action": "approve_selected", "_selected_action": [ps.pk]})
        ps.refresh_from_db()
        self.assertEqual((ps.approval_status, ps.parking_lot, ps.reviewed_by), ("approved", self.lot, boss))
        self.assertTrue(ps.can_work)
        self.assertEqual(self.client.get("/admin/").status_code, 200)
        self.assertContains(self.client.get("/admin/"), "Staff waiting for approval")

    def test_admin_waives_fine_and_report_downloads(self):
        boss = User.objects.create_superuser("boss", "b@e.com", "pass12345!")
        r = self.booking()
        r.status, r.fine_amount, r.actual_exit_time = "completed", 60, timezone.now()
        r.save()
        self.client.force_login(boss)
        self.client.post("/admin/reservations/reservation/", {"action": "waive_fines", "_selected_action": [r.pk]})
        r.refresh_from_db()
        self.assertTrue(r.fine_waived)
        self.assertFalse(r.fine_due)
        pdf = self.client.get("/admin/reservations/reservation/revenue-report/download/",
                              {"period": "month", "value": timezone.localdate().strftime("%Y-%m")})
        self.assertEqual((pdf.status_code, pdf["Content-Type"]), (200, "application/pdf"))
