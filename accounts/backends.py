from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class EmailOrUsernameBackend(ModelBackend):
    """Lets people sign in with their e-mail address (or their username)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        identifier = (username or kwargs.get(User.USERNAME_FIELD) or "").strip()
        if not identifier or password is None:
            return None
        user = User.objects.filter(username__iexact=identifier).first()
        if user is None:
            matches = list(User.objects.filter(email__iexact=identifier)[:2])
            user = matches[0] if len(matches) == 1 else None
        if user and user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
