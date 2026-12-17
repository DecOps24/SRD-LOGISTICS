from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.utils import timezone

LOGIN_STARTED_AT_SESSION_KEY = "erp_login_started_at"


@receiver(user_logged_in, dispatch_uid="erp.record_login_timestamp")
def record_login_timestamp(sender, request, user, **kwargs):
    if request is not None:
        request.session[LOGIN_STARTED_AT_SESSION_KEY] = timezone.now().timestamp()
