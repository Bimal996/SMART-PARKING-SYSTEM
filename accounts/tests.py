from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from parking.models import ParkingLot

from .models import ParkingStaff, UserProfile, Vehicle
from .permissions import get_role


def make_lot(name="City Mall", slug="city-mall"):
    return ParkingLot.objects.create(
        name=name, slug=slug, city="Dhangadhi", address="Main road", latitude=28.7, longitude=80.6,
    )


CUSTOMER_DATA = {
    "full_name": "Ram Bahadur", "email": "ram@example.com", "phone_number": "9800000000",
    "address": "Hasanpur, Dhangadhi", "password1": "StrongPass123!", "password2": "StrongPass123!",
}


class SignupTests(TestCase):
    def test_signup_page_offers_user_and_staff_but_no_admin(self):
        html = self.client.get(reverse("accounts:signup")).content.decode()
        main = html[html.index("<main>"):html.index("</main>")]
        self.assertIn("Sign up as Driver", main)
        self.assertIn("Parking Staff", main)
        self.assertNotIn("Sign up as Admin", main)
        self.assertEqual(self.client.get("/accounts/signup/admin/").status_code, 404)

    def test_customer_signup_creates_customer_with_profile(self):
        r = self.client.post(reverse("accounts:signup_user"), CUSTOMER_DATA)
        self.assertRedirects(r, reverse("accounts:user_login"))
        user = User.objects.get(email="ram@example.com")
        self.assertEqual(get_role(user), "customer")
        self.assertEqual(user.profile.role, "customer")
        self.assertEqual(user.profile.address, "Hasanpur, Dhangadhi")
        self.assertFalse(user.is_staff or user.is_superuser)

    def test_role_cannot_be_forced_through_the_form(self):
        data = dict(CUSTOMER_DATA, role="admin", is_staff="on", is_superuser="on")
        self.client.post(reverse("accounts:signup_user"), data)
        user = User.objects.get(email="ram@example.com")
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertEqual(user.profile.role, "customer")

    def test_password_mismatch_and_duplicate_email_rejected(self):
        r = self.client.post(reverse("accounts:signup_user"), dict(CUSTOMER_DATA, password2="nope"))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.exists())
        User.objects.create_user("x", email="ram@example.com", password="p")
        r = self.client.post(reverse("accounts:signup_user"), CUSTOMER_DATA)
        self.assertContains(r, "already exists")

    def test_staff_signup_is_pending_and_has_no_assigned_lot(self):
        lot = make_lot()
        data = dict(CUSTOMER_DATA, email="staff@example.com", requested_lot=lot.pk, parking_lot=lot.pk)
        r = self.client.post(reverse("accounts:signup_staff"), data)
        self.assertRedirects(r, reverse("accounts:staff_login"))
        staff = ParkingStaff.objects.get(user__email="staff@example.com")
        self.assertEqual(staff.approval_status, "pending")
        self.assertEqual(staff.requested_lot, lot)
        self.assertIsNone(staff.parking_lot)      # self-assignment is impossible
        self.assertFalse(staff.can_work)
        self.assertFalse(staff.user.is_staff)


class LoginRoleTests(TestCase):
    def setUp(self):
        self.lot = make_lot()
        self.customer = User.objects.create_user("cust", "c@e.com", "pass12345!")
        UserProfile.objects.create(user=self.customer)
        self.staff_user = User.objects.create_user("gate", "g@e.com", "pass12345!")
        self.staff = ParkingStaff.objects.create(user=self.staff_user, requested_lot=self.lot)
        self.admin = User.objects.create_superuser("boss", "b@e.com", "pass12345!")

    def login(self, url_name, username, password="pass12345!"):
        return self.client.post(reverse(url_name), {"username": username, "password": password})

    def test_each_role_uses_its_own_login_page_and_dashboard(self):
        self.staff.approval_status, self.staff.parking_lot = "approved", self.lot
        self.staff.save()
        r = self.login("accounts:user_login", "cust")
        self.assertRedirects(r, reverse("accounts:user_dashboard"), fetch_redirect_response=False)
        self.client.logout()
        r = self.login("accounts:staff_login", "gate")
        self.assertRedirects(r, reverse("accounts:staff_dashboard"), fetch_redirect_response=False)
        self.client.logout()
        r = self.login("accounts:admin_login", "boss")
        self.assertRedirects(r, reverse("accounts:admin_dashboard"), fetch_redirect_response=False)

    def test_login_with_email_works(self):
        r = self.login("accounts:user_login", "c@e.com")
        self.assertEqual(r.status_code, 302)

    def test_wrong_portal_is_refused(self):
        self.assertContains(self.login("accounts:staff_login", "cust"), "Please use the User / Driver Login")
        self.assertContains(self.login("accounts:user_login", "boss"), "Please use the Administrator Login")
        self.assertContains(self.login("accounts:admin_login", "cust"), "Please use the User / Driver Login")
        self.assertContains(self.login("accounts:user_login", "gate"), "Please use the Parking Staff Login")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_pending_rejected_inactive_and_unassigned_staff_cannot_log_in(self):
        self.assertContains(self.login("accounts:staff_login", "gate"), "waiting for administrator approval")
        self.staff.approval_status, self.staff.rejection_reason = "rejected", "Not an employee"
        self.staff.save()
        self.assertContains(self.login("accounts:staff_login", "gate"), "Not an employee")
        self.staff.approval_status = "approved"
        self.staff.save()
        self.assertContains(self.login("accounts:staff_login", "gate"), "No parking lot has been assigned")
        self.staff.parking_lot, self.staff.is_active = self.lot, False
        self.staff.save()
        self.assertContains(self.login("accounts:staff_login", "gate"), "deactivated")

    def test_customer_cannot_open_staff_or_admin_pages(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get(reverse("staffportal:dashboard")).status_code, 302)
        self.assertEqual(self.client.get("/staff/scanner/").status_code, 302)
        self.assertEqual(self.client.get("/admin/").status_code, 302)   # not an administrator

    def test_staff_cannot_use_driver_pages(self):
        self.staff.approval_status, self.staff.parking_lot = "approved", self.lot
        self.staff.save()
        self.client.force_login(self.staff_user)
        self.assertEqual(self.client.get(reverse("reservations:my_bookings")).status_code, 302)
        self.assertEqual(self.client.get(reverse("accounts:vehicles")).status_code, 302)
        self.assertEqual(self.client.get("/admin/").status_code, 302)

    def test_deactivated_staff_is_kicked_out_mid_session(self):
        self.staff.approval_status, self.staff.parking_lot = "approved", self.lot
        self.staff.save()
        self.client.force_login(self.staff_user)
        self.assertEqual(self.client.get(reverse("staffportal:dashboard")).status_code, 200)
        self.staff.is_active = False
        self.staff.save()
        r = self.client.get(reverse("staffportal:dashboard"))
        self.assertRedirects(r, reverse("accounts:staff_login"), fetch_redirect_response=False)

    def test_old_admin_login_url_goes_to_the_new_page(self):
        r = self.client.get("/admin/login/?next=/admin/")
        self.assertEqual(r.status_code, 301 if r.status_code == 301 else 302)
        self.assertIn("/accounts/admin-login/", r["Location"])


class VehicleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("cust", "c@e.com", "pass12345!")
        self.client.force_login(self.user)

    def test_add_edit_default_delete(self):
        self.client.post(reverse("accounts:vehicle_add"), {"vehicle_type": "car", "vehicle_number": "ga 1 pa 1111"})
        self.client.post(reverse("accounts:vehicle_add"), {"vehicle_type": "bike", "vehicle_number": "GA 2 PA 2222"})
        v1, v2 = Vehicle.objects.order_by("id")
        self.assertEqual(v1.vehicle_number, "GA 1 PA 1111")
        self.assertTrue(v1.is_default)                     # first one becomes default
        self.client.post(reverse("accounts:vehicle_default", args=[v2.pk]))
        v1.refresh_from_db(); v2.refresh_from_db()
        self.assertTrue(v2.is_default and not v1.is_default)
        self.client.post(reverse("accounts:vehicle_delete", args=[v1.pk]))
        self.assertEqual(Vehicle.objects.count(), 1)

    def test_cannot_touch_someone_elses_vehicle(self):
        other = User.objects.create_user("other", "o@e.com", "pass12345!")
        v = Vehicle.objects.create(user=other, vehicle_number="BA 1 PA 1")
        self.assertEqual(self.client.post(reverse("accounts:vehicle_delete", args=[v.pk])).status_code, 404)
