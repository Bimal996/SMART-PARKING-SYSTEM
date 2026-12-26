import re

from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth.models import User
from django.db import transaction

from parking.models import ParkingLot

from .models import ParkingStaff, UserProfile, Vehicle
from .permissions import ADMIN, CUSTOMER, STAFF, get_role

PHONE_RE = re.compile(r"^\+?\d{7,15}$")


def _ctl(cls="form-control", **attrs):
    return {"class": cls, **attrs}


# ---------------------------------------------------------------------------
# Registration (customer + staff). Roles are NEVER read from the form.
# ---------------------------------------------------------------------------
class CustomerSignUpForm(forms.Form):
    full_name = forms.CharField(max_length=80, widget=forms.TextInput(attrs=_ctl(placeholder="Your full name")))
    email = forms.EmailField(widget=forms.EmailInput(attrs=_ctl(placeholder="you@example.com")))
    phone_number = forms.CharField(max_length=15, widget=forms.TextInput(attrs=_ctl(placeholder="98XXXXXXXX")))
    address = forms.CharField(max_length=255, widget=forms.TextInput(attrs=_ctl(placeholder="e.g. Hasanpur, Dhangadhi")))
    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs=_ctl(placeholder="Password")))
    password2 = forms.CharField(label="Confirm password", strip=False, widget=forms.PasswordInput(attrs=_ctl(placeholder="Confirm password")))

    role = UserProfile.ROLE_CUSTOMER   # fixed on the server

    def clean_full_name(self):
        name = " ".join(self.cleaned_data["full_name"].split())
        if len(name) < 3:
            raise forms.ValidationError("Please enter your full name.")
        return name

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean_phone_number(self):
        phone = re.sub(r"[\s-]", "", self.cleaned_data["phone_number"])
        if not PHONE_RE.match(phone):
            raise forms.ValidationError("Enter a valid phone number, e.g. 98XXXXXXXX.")
        return phone

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two passwords do not match.")
        elif p1:
            try:
                password_validation.validate_password(p1)
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned

    def _unique_username(self, email):
        base = re.sub(r"[^a-z0-9_.]", "", email.split("@")[0].lower()) or "user"
        name, n = base[:140], 1
        while User.objects.filter(username__iexact=name).exists():
            n += 1
            name = f"{base[:135]}{n}"
        return name

    @transaction.atomic
    def save(self):
        d = self.cleaned_data
        first, _, last = d["full_name"].partition(" ")
        user = User.objects.create_user(
            username=self._unique_username(d["email"]), email=d["email"], password=d["password1"],
            first_name=first[:150], last_name=last[:150],
        )
        UserProfile.objects.update_or_create(
            user=user,
            defaults={"phone_number": d["phone_number"], "address": d["address"], "role": self.role},
        )
        return user


class StaffSignUpForm(CustomerSignUpForm):
    requested_lot = forms.ModelChoiceField(
        queryset=ParkingLot.objects.none(), empty_label="Select the parking lot you work at",
        label="Parking lot", widget=forms.Select(attrs=_ctl("form-select")),
    )
    role = UserProfile.ROLE_STAFF

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["requested_lot"].queryset = ParkingLot.objects.filter(is_active=True)

    @transaction.atomic
    def save(self):
        user = super().save()
        # Only a REQUEST. The administrator approves and assigns the final lot.
        ParkingStaff.objects.create(
            user=user, requested_lot=self.cleaned_data["requested_lot"],
            approval_status=ParkingStaff.PENDING, parking_lot=None,
        )
        return user


# ---------------------------------------------------------------------------
# Role-checked login forms
# ---------------------------------------------------------------------------
class RoleLoginForm(AuthenticationForm):
    expected_role = CUSTOMER
    wrong_portal = "This account cannot sign in here."

    username = forms.CharField(label="Email or username", widget=forms.TextInput(
        attrs=_ctl(placeholder="Email or username", autofocus=True)))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs=_ctl(placeholder="Password")))

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Incorrect email/username or password.",
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        role = get_role(user)
        if role != self.expected_role:
            names = {CUSTOMER: "User / Driver Login", STAFF: "Parking Staff Login", ADMIN: "Administrator Login"}
            raise forms.ValidationError(
                f"This is a {role} account. Please use the {names[role]} page.", code="wrong_portal"
            )
        self.check_role_rules(user)

    def check_role_rules(self, user):
        pass


class CustomerLoginForm(RoleLoginForm):
    expected_role = CUSTOMER


class StaffLoginForm(RoleLoginForm):
    expected_role = STAFF

    def check_role_rules(self, user):
        staff = ParkingStaff.objects.filter(user=user).first()
        if staff is None:
            raise forms.ValidationError("No staff profile found for this account.")
        if staff.approval_status == ParkingStaff.PENDING:
            raise forms.ValidationError("Your registration is still waiting for administrator approval.")
        if staff.approval_status == ParkingStaff.REJECTED:
            msg = "Your staff registration was rejected."
            if staff.rejection_reason:
                msg += f" Reason: {staff.rejection_reason}"
            raise forms.ValidationError(msg)
        if not staff.is_active:
            raise forms.ValidationError("Your staff account has been deactivated. Contact the administrator.")
        if not staff.parking_lot_id:
            raise forms.ValidationError("No parking lot has been assigned to you yet. Contact the administrator.")


class AdminLoginForm(RoleLoginForm):
    expected_role = ADMIN


# ---------------------------------------------------------------------------
# Profile / vehicles / password
# ---------------------------------------------------------------------------
class ProfileForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ["phone_number", "address", "avatar"]
        widgets = {
            "phone_number": forms.TextInput(attrs=_ctl()),
            "address": forms.TextInput(attrs=_ctl()),
            "avatar": forms.ClearableFileInput(attrs=_ctl()),
        }

    def clean_phone_number(self):
        phone = re.sub(r"[\s-]", "", self.cleaned_data["phone_number"])
        if phone and not PHONE_RE.match(phone):
            raise forms.ValidationError("Enter a valid phone number, e.g. 98XXXXXXXX.")
        return phone


class UserUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email"]
        widgets = {
            "first_name": forms.TextInput(attrs=_ctl()),
            "last_name": forms.TextInput(attrs=_ctl()),
            "email": forms.EmailInput(attrs=_ctl()),
        }

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another account already uses this email.")
        return email


class VehicleForm(forms.ModelForm):
    class Meta:
        model = Vehicle
        fields = ["nickname", "vehicle_type", "vehicle_number", "is_default"]
        widgets = {
            "nickname": forms.TextInput(attrs=_ctl(placeholder="e.g. My scooter")),
            "vehicle_type": forms.Select(attrs=_ctl("form-select")),
            "vehicle_number": forms.TextInput(attrs=_ctl(placeholder="e.g. GA 2 PA 1234")),
            "is_default": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_vehicle_number(self):
        number = " ".join(self.cleaned_data["vehicle_number"].upper().split())
        qs = Vehicle.objects.filter(user=self.user, vehicle_number=number)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("You already saved this vehicle number.")
        return number


class SPSPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].widget.attrs.update(_ctl(placeholder="Current password", autofocus=True))
        self.fields["new_password1"].widget.attrs.update(_ctl(placeholder="New password"))
        self.fields["new_password2"].widget.attrs.update(_ctl(placeholder="Confirm new password"))
