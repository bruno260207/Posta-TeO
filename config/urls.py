from allauth.account.decorators import secure_admin_login
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

# El panel usa el mismo login de la página (cuentas/login)
admin.autodiscover()
admin.site.login = secure_admin_login(admin.site.login)

urlpatterns = [
    path("panel/", RedirectView.as_view(pattern_name="admin:citas_cita_agenda")),
    path("panel/", admin.site.urls),
    path("cuentas/", include("allauth.urls")),
    path("", include("citas.urls")),
]