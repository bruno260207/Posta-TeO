from django.contrib import admin
from simple_history.admin import SimpleHistoryAdmin

from .models import Bloqueo, Cita, Congelamiento, Paciente, Turno, TurnoFijo


@admin.register(Paciente)
class PacienteAdmin(SimpleHistoryAdmin):
    list_display = ("apellidos", "nombres", "numero_documento", "tipo", "tutor")
    search_fields = ("apellidos", "nombres", "numero_documento")
    list_filter = ("tipo",)


@admin.register(Cita)
class CitaAdmin(SimpleHistoryAdmin):
    list_display = ("fecha", "turno", "paciente", "categoria", "estado", "origen")
    list_filter = ("fecha", "estado", "origen")


admin.site.register([Turno, TurnoFijo, Congelamiento, Bloqueo], SimpleHistoryAdmin)