from django.contrib import admin
from django.urls import include, path

from citas import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("cuentas/", include("allauth.urls")),
    path("", views.inicio, name="inicio"),
]