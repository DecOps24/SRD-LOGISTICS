import math

from django.utils import timezone

from .signals import LOGIN_STARTED_AT_SESSION_KEY


def topbar_status(request):
    now = timezone.now()
    now_timestamp = now.timestamp()
    session_started_at = None
    if request.user.is_authenticated:
        value = request.session.get(LOGIN_STARTED_AT_SESSION_KEY)
        try:
            session_started_at = float(value)
        except (TypeError, ValueError):
            session_started_at = now_timestamp
        if not math.isfinite(session_started_at) or session_started_at > now_timestamp:
            session_started_at = now_timestamp
        request.session[LOGIN_STARTED_AT_SESSION_KEY] = session_started_at
    return {
        "topbar_server_now": now_timestamp,
        "topbar_server_iso": timezone.localtime(now).isoformat(),
        "topbar_timezone": timezone.get_current_timezone_name(),
        "session_started_at": session_started_at,
    }
