from django.conf import settings


def posta(request):
    return {"POSTA": settings.POSTA}