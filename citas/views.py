from calendar import Calendar
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_POST

from . import servicios
from .forms import PacienteForm
from .models import Bloqueo, Cita, Paciente, Turno


def inicio(request):
    return render(request, "citas/inicio.html")


@login_required
def mis_pacientes(request):
    pacientes = request.user.pacientes.order_by("apellidos", "nombres")
    return render(request, "citas/mis_pacientes.html", {"pacientes": pacientes})


@login_required
def paciente_nuevo(request):
    form = PacienteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        paciente = form.save(commit=False)
        paciente.tutor = request.user
        paciente.fecha_consentimiento = timezone.now()
        paciente.save()
        messages.success(request, f"Se registró a {paciente.nombres} correctamente.")
        return redirect("mis_pacientes")
    return render(request, "citas/paciente_form.html", {"form": form})


# ➕ Desde aquí es nuevo ------------------------------------------------------


def _parsear_fecha(texto):
    """Convierte '2026-12-13' en fecha; 404 si no es un domingo reservable."""
    try:
        fecha = date.fromisoformat(texto)
    except ValueError:
        raise Http404
    if fecha not in servicios.proximos_domingos():
        raise Http404
    return fecha


def _id_o_404(valor):
    if not str(valor).isdigit():
        raise Http404
    return int(valor)


@login_required
def calendario(request):
    if not request.user.pacientes.exists():
        messages.info(request, "Primero registra a la persona que se atenderá.")
        return redirect("paciente_nuevo")

    domingos = servicios.proximos_domingos()
    cerrados = set(
        Bloqueo.objects.filter(fecha__in=domingos, turno__isnull=True).values_list(
            "fecha", flat=True
        )
    )
    meses, vistos = [], set()
    for d in domingos:
        if (d.year, d.month) in vistos:
            continue
        vistos.add((d.year, d.month))
        semanas = []
        for semana in Calendar(firstweekday=0).monthdatescalendar(d.year, d.month):
            semanas.append(
                [
                    {
                        "fecha": dia,
                        "en_mes": dia.month == d.month,
                        "domingo": dia.weekday() == 6,
                        "cerrado": dia in cerrados,
                        "reservable": dia.month == d.month
                        and dia in domingos
                        and dia not in cerrados,
                    }
                    for dia in semana
                ]
            )
        meses.append(
            {"nombre": date_format(d, "F Y").capitalize(), "semanas": semanas}
        )
    return render(request, "citas/calendario.html", {"meses": meses})


@login_required
def turnos_dia(request, fecha):
    fecha = _parsear_fecha(fecha)
    cupos = servicios.cupos_del_dia(fecha)

    pacientes = list(request.user.pacientes.order_by("nombres"))
    citas_del_dia = list(
        Cita.objects.filter(paciente__in=pacientes, fecha=fecha)
        .exclude(estado=Cita.Estado.CANCELADA)
        .select_related("paciente", "turno")
    )
    con_cita = {c.paciente_id for c in citas_del_dia}
    habituales = [p for p in pacientes if p.tipo == Paciente.Tipo.HABITUAL]
    disponibles = [
        p
        for p in pacientes
        if p.tipo != Paciente.Tipo.HABITUAL and p.id not in con_cita
    ]

    ahora = timezone.localtime()
    for fila in cupos:
        fila["iniciado"] = (
            fecha == ahora.date() and fila["turno"].hora_inicio <= ahora.time()
        )
        fila["pacientes"] = [
            p
            for p in disponibles
            if (
                fila["ninos_libres"]
                if p.categoria_en(fecha) == "NINO"
                else fila["adultos_libres"]
            )
            > 0
        ]

    return render(
        request,
        "citas/turnos_dia.html",
        {
            "fecha": fecha,
            "turnos": cupos,
            "citas_del_dia": citas_del_dia,
            "habituales": habituales,
            "hay_disponibles": bool(disponibles),
        },
    )


@login_required
@require_POST
def reservar(request, fecha):
    fecha = _parsear_fecha(fecha)
    paciente = get_object_or_404(
        Paciente, pk=_id_o_404(request.POST.get("paciente", "")), tutor=request.user
    )
    turno = get_object_or_404(
        Turno, pk=_id_o_404(request.POST.get("turno", "")), activo=True
    )
    try:
        servicios.reservar_cita(request.user, paciente, fecha, turno)
    except servicios.ErrorReserva as error:
        messages.error(request, str(error))
        return redirect("turnos_dia", fecha=fecha.isoformat())
    messages.success(
        request, f"Cita reservada para {paciente.nombres} a las {turno.hora_inicio:%H:%M}."
    )
    return redirect("mis_citas")


@login_required
def mis_citas(request):
    for d in servicios.proximos_domingos():
        servicios.sincronizar_fijos(d)  # que aparezcan las citas de los habituales

    hoy = timezone.localdate()
    citas = Cita.objects.filter(paciente__tutor=request.user).select_related(
        "paciente", "turno"
    )
    proximas = citas.filter(fecha__gte=hoy, estado=Cita.Estado.AGENDADA).order_by(
        "fecha", "turno__orden"
    )
    historial = citas.exclude(pk__in=proximas.values("pk")).order_by(
        "-fecha", "turno__orden"
    )[:20]
    return render(
        request, "citas/mis_citas.html", {"proximas": proximas, "historial": historial}
    )


@login_required
@require_POST
def cancelar(request, cita_id):
    cita = get_object_or_404(Cita, pk=cita_id, paciente__tutor=request.user)
    era_fija = cita.origen == Cita.Origen.FIJO
    try:
        servicios.cancelar_cita(request.user, cita)
    except servicios.ErrorReserva as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            "Registramos que no asistirá ese domingo."
            if era_fija
            else "La cita fue cancelada.",
        )
    return redirect("mis_citas")