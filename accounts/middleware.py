"""
Session integrity, server-restart invalidation, and role validation middleware.
"""

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from .permissions import get_profile


def resolve_user_role(user):
    """Returns the authoritative role string for an authenticated user."""
    if not user or not user.is_authenticated:
        return 'anonymous'
    if user.is_staff:
        return 'staff'
    profile = get_profile(user)
    return profile.user_type if profile else 'student'


@receiver(user_logged_in)
def bind_session_boot_and_role(sender, request, user, **kwargs):
    """Bind the current server boot ID and authoritative user role on login."""
    if request is not None and hasattr(request, 'session'):
        request.session['_server_boot_id'] = getattr(settings, 'SERVER_BOOT_ID', '')
        request.session['_auth_role'] = resolve_user_role(user)


class SessionRoleAndBootMiddleware:
    """Validates on every request that:
    1. The session belongs to the current server process (invalidates stale sessions
       left over after stopping and restarting the Django server).
    2. The authenticated user is active and their current role matches the session's role.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user and user.is_authenticated:
            current_boot_id = getattr(settings, 'SERVER_BOOT_ID', '')
            session_boot_id = request.session.get('_server_boot_id')

            if session_boot_id != current_boot_id or not user.is_active:
                logout(request)
            else:
                current_role = resolve_user_role(user)
                session_role = request.session.get('_auth_role')
                if session_role and session_role != current_role:
                    logout(request)
                else:
                    request.user_role = current_role

        return self.get_response(request)
