import re
import unicodedata

from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import ParkingStaff, UserProfile


class ParkingStaffAddForm(forms.ModelForm):
    """Admin "Add parking staff" form: works with or without an existing account."""

    existing_user = forms.ModelChoiceField(
        label="Existing account (optional)",
        queryset=User.objects.none(),
        required=False,
        help_text="Leave empty to create a new account for this person.",
    )
    full_name = forms.CharField(max_length=150, help_text="First and last name.")
    phone = forms.CharField(max_length=20, help_text="Nepal mobile number, e.g. 9812345678.")
    email = forms.EmailField(max_length=150, help_text="For a new account, this is also the login username.")
    password = forms.CharField(
        required=False,
        widget=forms.PasswordInput,
        help_text="Required for a new account. Leave empty for an existing one.",
    )

    class Meta:
        model = ParkingStaff
        fields = ("parking_lot", "approval_status", "is_active", "rejection_reason")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Superusers and people already registered as staff are not offered.
        self.fields["existing_user"].queryset = (
            User.objects.filter(is_superuser=False)
            .exclude(pk__in=ParkingStaff.objects.values("user_id"))
            .order_by("username")
        )

    def clean_full_name(self):
        name = " ".join(self.cleaned_data["full_name"].split())
        # Letters and vowel signs (so Nepali names work), plus . ' -
        valid = all(c in " .'-" or unicodedata.category(c)[0] in "LM" for c in name)
        if not valid or len(name.split()) < 2:
            raise ValidationError("Enter a first and last name, using letters only.")
        return name

    def clean_phone(self):
        phone = re.sub(r"[\s-]", "", self.cleaned_data["phone"])
        match = re.fullmatch(r"(?:\+977)?(9[678][0-9]{8})", phone)
        if not match:
            raise ValidationError("Enter a valid 10-digit Nepal mobile number.")
        return match.group(1)

    def clean_email(self):
        return self.cleaned_data["email"].lower()

    def clean(self):
        data = super().clean()
        user = data.get("existing_user")
        email, phone = data.get("email"), data.get("phone")
        password = data.get("password")

        if email:
            taken = User.objects.filter(email__iexact=email) | User.objects.filter(username__iexact=email)
            if user:
                taken = taken.exclude(pk=user.pk)
            if taken.exists():
                self.add_error("email", "Another account already uses this email. If it is the same person, "
                                        "choose it under Existing account.")

        if phone:
            profiles = UserProfile.objects.filter(phone_number__in=[phone, "+977" + phone])
            if user:
                profiles = profiles.exclude(user=user)
            if profiles.exists():
                self.add_error("phone", "Another account already uses this phone number.")

        if user and password:
            self.add_error("password", "Leave this empty. The existing password is kept.")
        elif not user:
            if not password:
                self.add_error("password", "Set a password for the new account.")
            else:
                try:
                    validate_password(password, User(username=email or "", email=email or ""))
                except ValidationError as error:
                    self.add_error("password", error)

        if data.get("approval_status") == ParkingStaff.APPROVED and not data.get("parking_lot"):
            self.add_error("parking_lot", "Choose a parking lot for approved staff.")
        return data

    def save_account(self):
        """Create or update the account and phone number, and return the user."""
        data = self.cleaned_data
        user = data["existing_user"]
        if user is None:
            user = User(username=data["email"])
            user.set_password(data["password"])
        user.first_name, _, user.last_name = data["full_name"].partition(" ")
        user.email = data["email"]
        user.save()

        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.phone_number = data["phone"]
        profile.save()
        return user