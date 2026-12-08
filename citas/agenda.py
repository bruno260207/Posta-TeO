import re
from calendar import Calendar
from datetime import date, timedelta

from django.contrib import messages
from django.db.models import Count
from django.http import Http404
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.formats import date_format
from django.views.generic import TemplateView
from unfold.views import UnfoldModelAdminViewMixin

from . import servicios
from .models import Bloqueo, Cita, Paciente, Turno, calcular_edad

DIAS_MAX_ADELANTE = 180  # hasta ~6 meses hacia adelante


class AgendaView(UnfoldModelAdminViewMixin, TemplateView):
    """Calendario mensual: cada domingo muestra cuántas citas tiene."""

    title = "Calendario de domingos"
    permission_required = ("citas.view_cita",)
    template_name = "citas/admin/agenda.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        hoy = timezone.localdate()
        limite = hoy + timedelta(days=DIAS_MAX_ADELANTE)
        try:
            anio, mes = map(int, self.request.GET.get("mes", "").split("-"))
            primero = date(anio, mes, 1)
        except ValueError:
            primero = hoy.replace(day=1)
        if primero > limite:
            primero = limite.replace(day=1)

        semanas = Calendar(firstweekday=0).monthdatescalendar(primero.year, primero.month)
        inicio, fin = semanas[0][0], semanas[-1][-1]

        # Que los habituales ya figuren en los domingos cercanos
        for semana in semanas:
            domingo = semana[6]
            if domingo.month == primero.month and hoy <= domingo <= limite:
                servicios.sincronizar_fijos(domingo)

        conteo = dict(
            Cita.objects.filter(fecha__range=(inicio, fin))
            .exclude(estado=Cita.Estado.CANCELADA)
            .values_list("fecha")
            .annotate(n=Count("id"))
        )
        cerrados = set(
            Bloqueo.objects.filter(
                fecha__range=(inicio, fin), turno__isnull=True
            ).values_list("fecha", flat=True)
        )

        filas = []
        for semana in semanas:
            filas.append(
                [
                    {
                        "fecha": d,
                        "en_mes": d.month == primero.month,
                        "domingo": d.weekday() == 6,
                        "citas": conteo.get(d, 0),
                        "cerrado": d in cerrados,
                        "hoy": d == hoy,
                    }
                    for d in semana
                ]
            )

        anterior = (primero - timedelta(days=1)).replace(day=1)
        siguiente = (primero + timedelta(days=32)).replace(day=1)
        context.update(
            filas=filas,
            mes_nombre=date_format(primero, "F Y").capitalize(),
            anterior=anterior.strftime("%Y-%m"),
            siguiente=siguiente.strftime("%Y-%m") if siguiente <= limite else None,
        )
        return context


class AgendaDiaView(UnfoldModelAdminViewMixin, TemplateView):
    """Un domingo: turnos, citas, y formulario para agendar o quitar."""

    title = "Agenda del día"
    permission_required = ("citas.view_cita",)
    template_name = "citas/admin/agenda_dia.html"

    def _fecha(self):
        try:
            fecha = date.fromisoformat(self.kwargs["fecha"])
        except ValueError:
            raise Http404
        if fecha.weekday() != 6 or fecha > timezone.localdate() + timedelta(
            days=DIAS_MAX_ADELANTE + 10
        ):
            raise Http404
        return fecha

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        fecha = self._fecha()
        filas = servicios.cupos_del_dia(fecha)  # también genera las citas de habituales
        citas = (
            Cita.objects.filter(fecha=fecha)
            .exclude(estado=Cita.Estado.CANCELADA)
            .select_related("paciente", "paciente__tutor", "turno")
            .order_by("turno__orden", "categoria", "paciente__apellidos")
        )
        por_turno = {}
        for cita in citas:
            cita.edad = calcular_edad(cita.paciente.fecha_nacimiento, fecha)
            por_turno.setdefault(cita.turno_id, []).append(cita)
        for fila in filas:
            fila["citas"] = por_turno.get(fila["turno"].id, [])
            fila["ninos_total"] = fila["turno"].cupo_ninos
            fila["adultos_total"] = fila["turno"].cupo_adultos

        context.update(
            fecha=fecha,
            filas=filas,
            total=len(citas),
            pacientes=Paciente.objects.order_by("apellidos", "nombres"),
            domingo_anterior=fecha - timedelta(weeks=1),
            domingo_siguiente=fecha + timedelta(weeks=1),
            mes=fecha.strftime("%Y-%m"),
        )
        return context

    def post(self, request, *args, **kwargs):
        fecha = self._fecha()
        if not request.user.has_perm("citas.change_cita"):
            messages.error(request, "No tienes permiso para modificar citas.")
        else:
            try:
                self._procesar(request, fecha)
            except servicios.ErrorReserva as error:
                messages.error(request, str(error))
        return redirect("admin:citas_cita_agenda_dia", fecha=fecha.isoformat())

    def _procesar(self, request, fecha):
        accion = request.POST.get("accion")

        if accion == "agendar":
            valor = request.POST.get("paciente", "").strip()
            coincide = re.search(r"#(\d+)\s*$", valor)
            if coincide:
                candidatos = Paciente.objects.filter(pk=int(coincide.group(1)))
            else:
                candidatos = Paciente.objects.filter(numero_documento=valor)
            if candidatos.count() != 1:
                raise servicios.ErrorReserva(
                    "No encontré a ese paciente. Elígelo de la lista (escribe su DNI o "
                    "apellido) o regístralo primero."
                )
            turno_id = request.POST.get("turno", "")
            turno = Turno.objects.filter(pk=turno_id).first() if turno_id.isdigit() else None
            if turno is None:
                raise servicios.ErrorReserva("Turno no válido.")
            paciente = candidatos.first()
            servicios.reservar_cita_personal(paciente, fecha, turno)
            messages.success(
                request, f"Agendado: {paciente.nombres} {paciente.apellidos} a las {turno.hora_inicio:%H:%M}."
            )
            return

        cita_id = request.POST.get("cita", "")
        cita = (
            Cita.objects.filter(pk=cita_id, fecha=fecha).first()
            if cita_id.isdigit()
            else None
        )
        if cita is None:
            raise servicios.ErrorReserva("Cita no encontrada.")

        if accion == "cancelar":
            servicios.cancelar_cita(request.user, cita, es_personal=True)
            messages.success(request, "Cita quitada de la agenda.")
        elif accion in ("asistio", "no_asistio"):
            cita.estado = (
                Cita.Estado.ASISTIO if accion == "asistio" else Cita.Estado.NO_ASISTIO
            )
            cita.save()
            messages.success(request, "Asistencia actualizada.")


def _seguro(valor):
    """Evita que Excel interprete un texto como fórmula."""
    texto = str(valor or "")
    return "'" + texto if texto[:1] in ("=", "+", "-", "@") else texto


def construir_excel(fecha, destino):
    """Escribe el Excel del domingo en `destino` (por ejemplo, la respuesta HTTP)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = fecha.strftime("%d-%m-%Y")

    ws.append([f"Terapia Ocupacional - Domingo {fecha:%d/%m/%Y}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    encabezados = [
        "Turno", "Categoría", "Paciente", "Documento", "Edad", "Tipo",
        "Contacto", "Teléfono", "Estado", "Origen", "Observaciones",
    ]
    ws.append(encabezados)
    for celda in ws[3]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="1F4E79")
        celda.alignment = Alignment(horizontal="center")

    citas = (
        Cita.objects.filter(fecha=fecha)
        .exclude(estado=Cita.Estado.CANCELADA)
        .select_related("paciente", "paciente__tutor", "turno")
        .order_by("turno__orden", "categoria", "paciente__apellidos")
    )
    for c in citas:
        p = c.paciente
        contacto = p.contacto_nombre or (p.tutor.email if p.tutor else "")
        ws.append(
            [
                str(c.turno),
                "Niño" if c.categoria == "NINO" else "Adulto",
                _seguro(f"{p.apellidos}, {p.nombres}"),
                _seguro(f"{p.get_tipo_documento_display()} {p.numero_documento}"),
                calcular_edad(p.fecha_nacimiento, fecha),
                p.get_tipo_display(),
                _seguro(contacto),
                _seguro(p.telefono),
                c.get_estado_display(),
                c.get_origen_display(),
                "",
            ]
        )

    anchos = [14, 11, 32, 22, 7, 14, 28, 14, 13, 22, 30]
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[chr(64 + i)].width = ancho
    ws.freeze_panes = "A4"
    wb.save(destino)