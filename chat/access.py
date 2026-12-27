from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def is_chat_user(user):
    """Lab staff and Dynamic admins — never client-portal accounts, and not the
    staff of a lab whose Team chat is switched off."""
    if not (user.is_authenticated and user.is_active) or hasattr(user, "client_profile"):
        return False
    from accounts.roles import is_dynamic_admin

    if is_dynamic_admin(user):
        return True
    member = getattr(user, "lab_membership", None)
    if member is not None and not member.lab.team_chat:
        return False
    return True


def chat_user_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_chat_user(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper
