from django.urls import path

from . import views

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("pacientes/", views.mis_pacientes, name="mis_pacientes"),
    path("pacientes/nuevo/", views.paciente_nuevo, name="paciente_nuevo"),
]