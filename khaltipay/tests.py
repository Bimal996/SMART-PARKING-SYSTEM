"""Run with:  python manage.py test khaltipay   (Khalti is faked; no network or money)."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import ParkingStaff
from parking.models import ParkingLot, ParkingSlot
from payments.models import ExtraPayment, Payment
from reservations.models import Reservation
from reservations.qr import make_token

from . import gateway
from .models import KhaltiTransaction


@override_settings(KHALTI_SECRET_KEY="test-key")
class KhaltiFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("driver", "d@example.com", "pass12345")
        self.lot = ParkingLot.objects.create(name="Lot A", slug="lot-a", city="dhangadhi",
                                             address="x", latitude=28.7, longitude=80.6)
        self.slot = ParkingSlot.objects.create(lot=self.lot, slot_number="A1", status="reserved")
        now = timezone.now()
        self.res = Reservation.objects.create(
            user=self.user, lot=self.lot, slot=self.slot, vehicle_type="car", vehicle_number="SE 1 PA 1",
            start_time=now, end_time=now + timedelta(hours=2), hourly_rate=50, total_amount=100)
        self.client.force_login(self.user)
        self.reply = {"status": "Completed", "total_amount": 10000, "transaction_id": "TXN1"}
        self.n = 0
        p1 = patch.object(gateway, "initiate", side_effect=self._initiate)
        p2 = patch.object(gateway, "lookup", side_effect=lambda pidx: dict(self.reply))
        self.initiate, self.lookup = p1.start(), p2.start()
        self.addCleanup(patch.stopall)

    def _initiate(self, **kw):
        self.sent, self.n = kw, self.n + 1
        return {"pidx": f"PIDX{self.n}", "payment_url": "https://pay.example/x"}

    def start(self):
        return self.client.get(reverse("khaltipay:pay", args=[self.res.reference]))

    def back(self, pidx="PIDX1", **extra):
        return self.client.get(reverse("khaltipay:return"), {"pidx": pidx, **extra}, follow=True)

    def refresh(self):
        self.res.refresh_from_db()
        return KhaltiTransaction.objects.order_by("pk").last()

    def test_success_shows_qr_and_staff_can_approve(self):
        self.assertEqual(self.start().url, "https://pay.example/x")
        self.assertEqual(self.sent["amount"], 10000)
        page = self.back()
        txn = self.refresh()
        self.assertEqual(self.res.status, "confirmed")
        self.assertEqual((self.res.payment.method, self.res.payment.status), ("khalti", "success"))
        self.assertContains(page, reverse("reservations:qr_png", args=[self.res.reference]))
        self.assertEqual(self.client.get(reverse("reservations:qr_png", args=[self.res.reference]))["Content-Type"], "image/png")

        staff = User.objects.create_user("gate", password="pass12345")
        ParkingStaff.objects.create(user=staff, parking_lot=self.lot, approval_status="approved")
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse("staffportal:verify", args=[make_token(self.res)])), "Paid (Khalti)")
        token = make_token(self.res)
        self.client.get(reverse("staffportal:verify", args=[token]))
        self.client.post(reverse("staffportal:check_in", args=[self.res.pk]), {"gate_token": token})
        self.res.refresh_from_db()
        self.assertIsNotNone(self.res.actual_entry_time)
        self.assertFalse(txn.needs_refund)

    def test_fake_callback_is_not_trusted(self):
        self.start()
        self.reply = {"status": "Initiated", "total_amount": 10000, "transaction_id": None}
        self.back(status="Completed", transaction_id="FAKE")
        self.refresh()
        self.assertEqual(self.res.status, "pending_payment")
        self.assertEqual(self.res.payment.status, "pending")

    def test_wrong_amount_rejected(self):
        self.start()
        self.reply["total_amount"] = 1000
        self.back()
        txn = self.refresh()
        self.assertEqual(self.res.status, "pending_payment")
        self.assertTrue(txn.needs_refund)

    def test_cancel_keeps_slot_and_allows_retry(self):
        self.start()
        self.reply = {"status": "User canceled", "total_amount": 10000}
        page = self.back()
        self.refresh()
        self.assertEqual(self.res.payment.status, "failed")
        self.assertContains(page, "Your slot is still held")
        self.start()
        self.reply = {"status": "Completed", "total_amount": 10000, "transaction_id": "TXN2"}
        self.back("PIDX2")
        self.refresh()
        self.assertEqual(self.res.status, "confirmed")

    def test_paid_but_never_returned_is_not_charged_again(self):
        self.start()
        response = self.start()
        self.assertEqual(self.initiate.call_count, 1)
        self.assertIn("/khalti/result/", response.url)
        self.refresh()
        self.assertEqual(self.res.status, "confirmed")

    def test_callback_twice_and_logged_out(self):
        self.start()
        self.client.logout()
        self.client.get(reverse("khaltipay:return"), {"pidx": "PIDX1"})
        self.client.get(reverse("khaltipay:return"), {"pidx": "PIDX1"})
        self.refresh()
        self.assertEqual(self.res.status, "confirmed")
        self.assertEqual(self.lookup.call_count, 1)

    def test_khalti_unreachable_changes_nothing_then_recovers(self):
        self.start()
        self.lookup.side_effect = gateway.KhaltiError("down")
        page = self.back()
        self.refresh()
        self.assertEqual(self.res.status, "pending_payment")
        self.assertContains(page, "Check payment status")
        self.lookup.side_effect = lambda pidx: dict(self.reply)
        self.client.post(reverse("khaltipay:result", args=[KhaltiTransaction.objects.get().order_id]))
        self.refresh()
        self.assertEqual(self.res.status, "confirmed")

    def test_cancelled_booking_is_flagged_for_refund(self):
        self.start()
        Reservation.objects.filter(pk=self.res.pk).update(status="cancelled")
        page = self.back()
        self.assertTrue(self.refresh().needs_refund)
        self.assertContains(page, "refund needed")
        self.assertEqual(self.res.status, "cancelled")

    def test_other_driver_cannot_see_result(self):
        self.start()
        self.back()
        other = User.objects.create_user("other", password="pass12345")
        self.client.force_login(other)
        url = reverse("khaltipay:result", args=[KhaltiTransaction.objects.get().order_id])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_extension(self):
        self.start()
        self.back()
        end = Reservation.objects.get(pk=self.res.pk).end_time
        self.reply = {"status": "Completed", "total_amount": 10000, "transaction_id": "TXN3"}
        self.client.post(reverse("khaltipay:extend", args=[self.res.reference]), {"hours": "2"})
        self.back("PIDX2")
        self.back("PIDX2")
        self.refresh()
        self.assertEqual(self.res.end_time, end + timedelta(hours=2))
        self.assertEqual(self.res.total_amount, 200)
        self.assertEqual(ExtraPayment.objects.get().method, "khalti")

    def test_fine(self):
        Payment.objects.create(reservation=self.res, method="cash", amount=100, status="success")
        Reservation.objects.filter(pk=self.res.pk).update(status="completed", fine_amount=40)
        self.client.post(reverse("khaltipay:fine", args=[self.res.reference]))
        self.reply = {"status": "Completed", "total_amount": 4000, "transaction_id": "TXN4"}
        self.back()
        self.refresh()
        self.assertTrue(self.res.fine_paid)
        self.assertEqual(self.res.payment.method, "cash")

    def test_buttons_present(self):
        self.assertContains(self.client.get(reverse("payments:choose", args=[self.res.reference])),
                            reverse("khaltipay:pay", args=[self.res.reference]))
        self.start()
        self.back()
        self.assertContains(self.client.get(reverse("payments:extend", args=[self.res.reference])), "Pay with Khalti")
