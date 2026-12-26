"""Role checks. Roles are decided on the SERVER from the database, never from request data.

customer = ordinary driver, staff = approved ParkingStaff, admin = is_staff / is_superuser.
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect

from .models import ParkingStaff

CUSTOMER, STAFF, ADMIN = "customer", "staff", "admin"


def get_role(user):
    if not getattr(user, "is_authenticated", False):
        return None
    if user.is_superuser or user.is_staff:
        return ADMIN
    if not hasattr(user, "_sps_is_staff_role"):
        user._sps_is_staff_role = ParkingStaff.objects.filter(user=user).exists()
    return STAFF if user._sps_is_staff_role else CUSTOMER


def get_staff_profile(user):
    return ParkingStaff.objects.select_related("parking_lot").filter(user=user).first()


def home_for(user):
    role = get_role(user)
    return {
        ADMIN: "accounts:admin_dashboard",
        STAFF: "accounts:staff_dashboard",
        CUSTOMER: "accounts:user_dashboard",
    }.get(role, "pages:home")


def customer_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"/accounts/user-login/?next={request.get_full_path()}")
        if get_role(request.user) != CUSTOMER:
            messages.warning(request, "That page is only for drivers. You were sent to your own dashboard.")
            return redirect(home_for(request.user))
        return view(request, *args, **kwargs)
    return wrapper


def staff_required(view):
    """Approved + active staff only. Adds request.parking_staff and request.lot."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"/accounts/staff-login/?next={request.get_full_path()}")
        if get_role(request.user) != STAFF:
            messages.warning(request, "That page is only for parking staff.")
            return redirect(home_for(request.user))
        staff = get_staff_profile(request.user)
        if staff is None or not staff.can_work:
            logout(request)
            messages.error(request, "Your staff account is not active. Please contact the administrator.")
            return redirect("accounts:staff_login")
        request.parking_staff = staff
        request.lot = staff.parking_lot
        return view(request, *args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"/accounts/admin-login/?next={request.get_full_path()}")
        if get_role(request.user) != ADMIN:
            messages.warning(request, "That page is only for administrators.")
            return redirect(home_for(request.user))
        return view(request, *args, **kwargs)
    return wrapper
