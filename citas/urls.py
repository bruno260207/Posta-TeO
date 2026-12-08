from django.urls import path

from . import views

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("pacientes/", views.mis_pacientes, name="mis_pacientes"),
    path("pacientes/nuevo/", views.paciente_nuevo, name="paciente_nuevo"),
    path("reservar/", views.calendario, name="calendario"),
    path("reservar/<str:fecha>/", views.turnos_dia, name="turnos_dia"),
    path("reservar/<str:fecha>/confirmar/", views.reservar, name="reservar"),
    path("citas/", views.mis_citas, name="mis_citas"),
    path("citas/<int:cita_id>/cancelar/", views.cancelar, name="cancelar"),
]