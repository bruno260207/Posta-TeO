from django.contrib import admin, messages
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, User
from simple_history.admin import SimpleHistoryAdmin
from unfold.admin import ModelAdmin, TabularInline
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from . import servicios
from .models import Bloqueo, Cita, Congelamiento, Paciente, Turno, TurnoFijo

from datetime import date

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.urls import path

from .agenda import AgendaDiaView, AgendaView, construir_excel

from django import forms
from django.utils import timezone

# --- Usuarios y grupos con el nuevo estilo ---------------------------------
admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass


# --- Inlines (tablas dentro de otra pantalla) ------------------------------
class TurnoFijoInline(TabularInline):
    model = TurnoFijo
    extra = 0
    fields = ("turno", "estado", "fecha_inicio", "fecha_fin")
    show_change_link = True


class CongelamientoInline(TabularInline):
    model = Congelamiento
    extra = 0
    fields = ("fecha_desde", "fecha_hasta", "motivo")


# --- Pacientes --------------------------------------------------------------
class PacienteAdminForm(forms.ModelForm):
    class Meta:
        model = Paciente
        fields = "__all__"
        widgets = {
            "fecha_nacimiento": forms.DateInput(
                attrs={
                    "type": "date",
                    "style": "padding:.5rem .75rem;border:1px solid rgba(128,128,128,.4);"
                    "border-radius:.5rem;background:transparent;color:inherit;width:100%;max-width:20rem",
                },
                format="%Y-%m-%d",
            ),
        }


@admin.register(Paciente)
class PacienteAdmin(SimpleHistoryAdmin, ModelAdmin):
    form = PacienteAdminForm
    exclude = ("fecha_consentimiento",)
    list_display = ("apellidos", "nombres", "numero_documento", "tipo", "contacto_nombre", "telefono", "tutor")
    list_filter = ("tipo",)
    search_fields = ("apellidos", "nombres", "numero_documento", "telefono", "tutor__email")
    autocomplete_fields = ("tutor",)
    inlines = [TurnoFijoInline]

    def save_model(self, request, obj, form, change):
        if obj.consentimiento_datos and not obj.fecha_consentimiento:
            obj.fecha_consentimiento = timezone.now()
        super().save_model(request, obj, form, change)


# --- Turnos fijos (habituales) y congelamientos ----------------------------
@admin.register(TurnoFijo)
class TurnoFijoAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ("paciente", "turno", "estado", "fecha_inicio", "fecha_fin")
    list_filter = ("estado", "turno")
    search_fields = ("paciente__apellidos", "paciente__nombres", "paciente__numero_documento")
    autocomplete_fields = ("paciente",)
    inlines = [CongelamientoInline]


@admin.register(Congelamiento)
class CongelamientoAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ("turno_fijo", "fecha_desde", "fecha_hasta", "motivo")


# --- Turnos y bloqueos ------------------------------------------------------
@admin.register(Turno)
class TurnoAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ("orden", "hora_inicio", "hora_fin", "cupo_ninos", "cupo_adultos", "activo")
    list_editable = ("cupo_ninos", "cupo_adultos", "activo")


@admin.register(Bloqueo)
class BloqueoAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ("fecha", "turno", "motivo")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        citas = Cita.objects.filter(fecha=obj.fecha, estado=Cita.Estado.AGENDADA)
        if obj.turno_id:
            citas = citas.filter(turno_id=obj.turno_id)
        n = citas.count()
        if n:
            messages.warning(
                request,
                f"Ojo: ya hay {n} cita(s) agendadas en ese bloqueo. Revísalas en "
                "Citas y cancélalas o avisa a los pacientes.",
            )


# --- Citas: la "lista del domingo" -----------------------------------------
@admin.register(Cita)
class CitaAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ("fecha", "turno", "paciente", "categoria", "estado", "origen")
    list_filter = ("turno", "estado", "origen")
    search_fields = ("paciente__apellidos", "paciente__nombres", "paciente__numero_documento")
    date_hierarchy = "fecha"
    ordering = ("-fecha", "turno__orden")
    list_select_related = ("paciente", "turno")
    readonly_fields = ("paciente", "turno", "fecha", "estado", "origen", "categoria")
    actions = ["marcar_asistio", "marcar_no_asistio", "cancelar_citas"]

    # Las citas se crean por la web; aquí solo se gestionan con acciones.
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        # Las rutas propias van primero para que el admin no las confunda con un id
        return [
            path(
                "agenda/",
                self.admin_site.admin_view(AgendaView.as_view(model_admin=self)),
                name="citas_cita_agenda",
            ),
            path(
                "agenda/<str:fecha>/",
                self.admin_site.admin_view(AgendaDiaView.as_view(model_admin=self)),
                name="citas_cita_agenda_dia",
            ),
            path(
                "agenda/<str:fecha>/excel/",
                self.admin_site.admin_view(self.agenda_excel),
                name="citas_cita_agenda_excel",
            ),
        ] + super().get_urls()

    def agenda_excel(self, request, fecha):
        if not self.has_view_permission(request):
            raise PermissionDenied
        try:
            dia = date.fromisoformat(fecha)
        except ValueError:
            raise Http404
        servicios.sincronizar_fijos(dia)
        respuesta = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        respuesta["Content-Disposition"] = f'attachment; filename="agenda-{dia.isoformat()}.xlsx"'
        construir_excel(dia, respuesta)
        return respuesta

    def changelist_view(self, request, extra_context=None):
        # Asegura que las citas de los habituales de los próximos domingos existan
        for domingo in servicios.proximos_domingos():
            servicios.sincronizar_fijos(domingo)
        return super().changelist_view(request, extra_context)

    def _cambiar_estado(self, request, queryset, estado):
        n = 0
        for cita in queryset.exclude(estado=Cita.Estado.CANCELADA):
            cita.estado = estado
            cita.save()  # save() para que quede en el historial
            n += 1
        self.message_user(request, f"{n} cita(s) actualizada(s).", messages.SUCCESS)

    @admin.action(description="Marcar como asistió")
    def marcar_asistio(self, request, queryset):
        self._cambiar_estado(request, queryset, Cita.Estado.ASISTIO)

    @admin.action(description="Marcar como no asistió")
    def marcar_no_asistio(self, request, queryset):
        self._cambiar_estado(request, queryset, Cita.Estado.NO_ASISTIO)

    @admin.action(description="Cancelar citas seleccionadas")
    def cancelar_citas(self, request, queryset):
        n = 0
        for cita in queryset.filter(estado=Cita.Estado.AGENDADA):
            servicios.cancelar_cita(request.user, cita, es_personal=True)
            n += 1
        self.message_user(request, f"{n} cita(s) cancelada(s).", messages.SUCCESS)