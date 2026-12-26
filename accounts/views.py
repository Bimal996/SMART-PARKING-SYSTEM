from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from parking.models import ParkingLot
from reservations.models import Notification, Reservation

from .forms import (
    AdminLoginForm, CustomerLoginForm, CustomerSignUpForm, ProfileForm, SPSPasswordChangeForm,
    StaffLoginForm, StaffSignUpForm, UserUpdateForm, VehicleForm,
)
from .models import UserProfile, Vehicle
from .permissions import ADMIN, CUSTOMER, STAFF, admin_required, customer_required, get_role, home_for


# ---------------------------------------------------------------------------
# Sign up
# ---------------------------------------------------------------------------
def _already_signed_in(request):
    return request.user.is_authenticated


def signup_choice(request):
    """Sign Up: choose User/Driver or Parking Staff. (There is no administrator option.)"""
    if _already_signed_in(request):
        return redirect(home_for(request.user))
    return render(request, "accounts/signup_choice.html")


def customer_signup(request):
    if _already_signed_in(request):
        return redirect(home_for(request.user))
    form = CustomerSignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Your account is ready. Please log in.")
        return redirect("accounts:user_login")
    return render(request, "accounts/signup_form.html", {
        "form": form, "kind": "customer", "title": "Create your driver account",
        "subtitle": "Reserve parking bays in seconds in Dhangadhi and across Nepal.",
    })


def staff_signup(request):
    if _already_signed_in(request):
        return redirect(home_for(request.user))
    form = StaffSignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(
            request,
            "Application submitted! An administrator will review it. You can log in once it is approved.",
        )
        return redirect("accounts:staff_login")
    return render(request, "accounts/signup_form.html", {
        "form": form, "kind": "staff", "title": "Parking staff registration",
        "subtitle": "Your account is reviewed by an administrator, who also confirms your parking lot.",
    })


# ---------------------------------------------------------------------------
# Login (three separate pages, each checks the account's role)
# ---------------------------------------------------------------------------
def login_choice(request):
    """The page @login_required sends people to: pick which kind of login."""
    if request.user.is_authenticated:
        return redirect(home_for(request.user))
    return render(request, "accounts/login_choice.html", {"next": request.GET.get("next", "")})


class RoleLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = False
    expected_role = CUSTOMER
    portal_title = "User / Driver login"
    portal_subtitle = "Log in to book parking and manage your reservations."
    signup_url_name = "accounts:signup_user"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            if get_role(request.user) == self.expected_role:
                return redirect(home_for(request.user))
            return redirect(home_for(request.user))
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        nxt = self.request.POST.get("next") or self.request.GET.get("next") or ""
        if nxt and url_has_allowed_host_and_scheme(nxt, {self.request.get_host()}, self.request.is_secure()):
            # never bounce someone into another role's area
            if self.expected_role == ADMIN or not nxt.startswith("/admin"):
                return nxt
        return reverse(home_for(self.request.user))

    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.get_user()
        messages.success(self.request, f"Welcome back, {user.first_name or user.username}!")
        return response

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(portal_title=self.portal_title, portal_subtitle=self.portal_subtitle,
                   role=self.expected_role, signup_url_name=self.signup_url_name,
                   next_value=self.request.POST.get("next") or self.request.GET.get("next") or "")
        return ctx


class CustomerLoginView(RoleLoginView):
    authentication_form = CustomerLoginForm


class StaffLoginView(RoleLoginView):
    authentication_form = StaffLoginForm
    expected_role = STAFF
    portal_title = "Parking staff login"
    portal_subtitle = "Approved staff only. You will see only your own parking lot."
    signup_url_name = "accounts:signup_staff"


class AdminLoginView(RoleLoginView):
    authentication_form = AdminLoginForm
    expected_role = ADMIN
    portal_title = "Administrator login"
    portal_subtitle = "Administrator accounts are created by the system owner. There is no public sign up."
    signup_url_name = None


# ---------------------------------------------------------------------------
# Dashboards
# ---------------------------------------------------------------------------
@customer_required
def user_dashboard(request):
    mine = Reservation.objects.filter(user=request.user)
    active = mine.filter(status__in=["confirmed", "overstay"])
    fines_due = mine.filter(status="completed", fine_amount__gt=0, fine_paid=False, fine_waived=False)
    stats = {
        "active": active.count(),
        "pending_payment": mine.filter(status="pending_payment").count(),
        "completed": mine.filter(status="completed").count(),
        "fines_due": fines_due.aggregate(t=Sum("fine_amount"))["t"] or 0,
        "vehicles": request.user.vehicles.count(),
        "unread": Notification.objects.filter(user=request.user, is_read=False).count(),
        "total_lots": ParkingLot.objects.filter(is_active=True).count(),
    }
    return render(request, "pages/dashboard.html", {
        "stats": stats,
        "reservations": mine.select_related("lot", "slot")[:5],
        "active_booking": active.select_related("lot", "slot").first(),
        "lots": ParkingLot.objects.filter(is_active=True)[:3],
    })


@login_required
def staff_dashboard(request):
    if get_role(request.user) != STAFF:
        return redirect(home_for(request.user))
    return redirect("staffportal:dashboard")


@admin_required
def admin_dashboard(request):
    return redirect("admin:index")


# ---------------------------------------------------------------------------
# Profile, password
# ---------------------------------------------------------------------------
@customer_required
def profile_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    if request.method == "POST":
        user_form = UserUpdateForm(request.POST, instance=request.user)
        profile_form = ProfileForm(request.POST, request.FILES, instance=profile)
        if user_form.is_valid() and profile_form.is_valid():
            user_form.save()
            profile_form.save()
            messages.success(request, "Your profile has been updated.")
            return redirect("accounts:profile")
    else:
        user_form = UserUpdateForm(instance=request.user)
        profile_form = ProfileForm(instance=profile)
    return render(request, "accounts/profile.html", {"user_form": user_form, "profile_form": profile_form})


@login_required
def change_password_view(request):
    role = get_role(request.user)
    back = {CUSTOMER: "accounts:profile", STAFF: "staffportal:profile"}.get(role, "pages:home")
    if request.method == "POST":
        form = SPSPasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)
            messages.success(request, "Your password has been changed.")
            return redirect(back)
    else:
        form = SPSPasswordChangeForm(request.user)
    return render(request, "accounts/change_password.html", {"form": form, "back_url": back})


# ---------------------------------------------------------------------------
# My Vehicles
# ---------------------------------------------------------------------------
@customer_required
def vehicle_list(request):
    return render(request, "accounts/vehicles.html", {
        "vehicles": Vehicle.objects.filter(user=request.user),
        "form": VehicleForm(user=request.user),
    })


@customer_required
def vehicle_save(request, pk=None):
    vehicle = get_object_or_404(Vehicle, pk=pk, user=request.user) if pk else None
    form = VehicleForm(request.POST or None, instance=vehicle, user=request.user)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.user = request.user
        if not Vehicle.objects.filter(user=request.user).exclude(pk=obj.pk).exists():
            obj.is_default = True          # the first vehicle is the default
        obj.save()
        messages.success(request, "Vehicle saved.")
        return redirect("accounts:vehicles")
    return render(request, "accounts/vehicle_form.html", {"form": form, "vehicle": vehicle})


@customer_required
@require_POST
def vehicle_delete(request, pk):
    vehicle = get_object_or_404(Vehicle, pk=pk, user=request.user)
    vehicle.delete()
    messages.success(request, "Vehicle removed.")
    return redirect("accounts:vehicles")


@customer_required
@require_POST
def vehicle_default(request, pk):
    vehicle = get_object_or_404(Vehicle, pk=pk, user=request.user)
    vehicle.is_default = True
    vehicle.save()
    messages.success(request, f"{vehicle.vehicle_number} is now your default vehicle.")
    return redirect("accounts:vehicles")
