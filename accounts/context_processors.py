from .permissions import get_role


def role(request):
    """Gives every template `sps_role` (customer / staff / admin / None) for the navigation."""
    user = getattr(request, "user", None)
    return {"sps_role": get_role(user) if user is not None else None}
