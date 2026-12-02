from django.conf import settings


def site(request):
    return {"allow_signup": settings.ACH_ALLOW_SIGNUP}
