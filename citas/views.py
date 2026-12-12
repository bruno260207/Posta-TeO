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
from .forms import ContactoPacienteForm, PacienteForm
from .models import Bloqueo, Cita, Paciente, Turno, TurnoFijo


def _parsear_fecha(texto):
    """Convierte '2026-12-13' en fecha; 404 si no es un domingo reservable."""
    try:
        fecha = date.fromisoformat(texto)
    except ValueError:
        raise Http404
    if fecha not in servicios.proximos_domingos():
        raise Http404
    return fecha


def inicio(request):
    contexto = {}
    if request.user.is_authenticated:
        hoy = timezone.localdate()
        turnos_fijos = list(
            TurnoFijo.objects.filter(
                paciente__tutor=request.user, estado=TurnoFijo.Estado.ACTIVO
            ).select_related("paciente", "turno")
        )
        if turnos_fijos:  # que aparezcan las citas de los habituales
            for domingo in servicios.proximos_domingos():
                servicios.sincronizar_fijos(domingo)
        contexto = {
            "total_pacientes": request.user.pacientes.count(),
            "turnos_fijos": turnos_fijos,
            "proximas": Cita.objects.filter(
                paciente__tutor=request.user,
                fecha__gte=hoy,
                estado=Cita.Estado.AGENDADA,
            )
            .select_related("paciente", "turno")
            .order_by("fecha", "turno__orden")[:3],
        }
    return render(request, "citas/inicio.html", contexto)


# --- Pacientes ----------------------------------------------------------------


@login_required
def mis_pacientes(request):
    hoy = timezone.localdate()
    pacientes = list(request.user.pacientes.order_by("apellidos", "nombres"))
    fijos = {
        f.paciente_id: f
        for f in TurnoFijo.objects.filter(
            paciente__in=pacientes, estado=TurnoFijo.Estado.ACTIVO
        )
        .select_related("turno")
        .prefetch_related("congelamientos")
    }
    for p in pacientes:
        p.fijo = fijos.get(p.id)
        p.pausa = None
        if p.fijo:
            p.pausa = next(
                (
                    c
                    for c in p.fijo.congelamientos.all()
                    if c.fecha_hasta is None or c.fecha_hasta >= hoy
                ),
                None,
            )
    return render(request, "citas/mis_pacientes.html", {"pacientes": pacientes})


def _guardar_paciente(form, usuario):
    """Crea el paciente, o vincula a la cuenta uno que había registrado la posta."""
    ahora = timezone.now()
    datos = form.cleaned_data
    if form.existente:
        paciente = form.existente
        paciente.tutor = usuario
        paciente.consentimiento_datos = True
        paciente.fecha_consentimiento = ahora
        paciente.telefono = datos["telefono"]
        if datos.get("contacto_nombre"):
            paciente.contacto_nombre = datos["contacto_nombre"]
        paciente.save()
        return paciente
    paciente = form.save(commit=False)
    paciente.tutor = usuario
    paciente.fecha_consentimiento = ahora
    paciente.save()
    return paciente


@login_required
def paciente_nuevo(request):
    form = PacienteForm(request.POST or None, tutor=request.user)
    if request.method == "POST" and form.is_valid():
        paciente = _guardar_paciente(form, request.user)
        messages.success(request, f"Se registró a {paciente.nombres} correctamente.")
        return redirect("mis_pacientes")
    return render(request, "citas/paciente_form.html", {"form": form})


@login_required
def paciente_contacto(request, pk):
    paciente = get_object_or_404(Paciente, pk=pk, tutor=request.user)
    form = ContactoPacienteForm(request.POST or None, instance=paciente)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Se actualizó el contacto de {paciente.nombres}.")
        return redirect("mis_pacientes")
    return render(
        request, "citas/paciente_contacto.html", {"form": form, "paciente": paciente}
    )


# --- Reservas -----------------------------------------------------------------


@login_required
def calendario(request):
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
    habituales = [p for p in pacientes if p.tipo == Paciente.Tipo.HABITUAL]

    ahora = timezone.localtime()
    for fila in cupos:
        fila["iniciado"] = (
            fecha == ahora.date() and fila["turno"].hora_inicio <= ahora.time()
        )
        fila["disponible"] = (
            not fila["bloqueado"]
            and not fila["iniciado"]
            and (fila["ninos_libres"] > 0 or fila["adultos_libres"] > 0)
        )

    return render(
        request,
        "citas/turnos_dia.html",
        {
            "fecha": fecha,
            "turnos": cupos,
            "citas_del_dia": citas_del_dia,
            "habituales": habituales,
        },
    )


def _reservar_y_responder(request, paciente, fecha, turno):
    """Intenta reservar. Devuelve la redirección si salió bien, o None si falló."""
    try:
        servicios.reservar_cita(request.user, paciente, fecha, turno)
    except servicios.ErrorReserva as error:
        messages.error(request, str(error))
        return None
    messages.success(
        request,
        f"Cita reservada para {paciente.nombres} el domingo {fecha:%d/%m/%Y} "
        f"a las {turno.hora_inicio:%H:%M}.",
        extra_tags="popup",
    )
    return redirect("mis_citas")


@login_required
def reservar_turno(request, fecha, turno_id):
    fecha = _parsear_fecha(fecha)
    turno = get_object_or_404(Turno, pk=turno_id, activo=True)
    fila = next(
        (f for f in servicios.cupos_del_dia(fecha) if f["turno"].id == turno.id), None
    )
    ahora = timezone.localtime()
    ya_comenzo = fecha == ahora.date() and turno.hora_inicio <= ahora.time()
    if fila is None or fila["bloqueado"] or ya_comenzo:
        messages.error(request, "Ese turno no está disponible.")
        return redirect("turnos_dia", fecha=fecha.isoformat())

    aqui = redirect("reservar_turno", fecha=fecha.isoformat(), turno_id=turno.id)
    form = PacienteForm(tutor=request.user)

    if request.method == "POST":
        accion = request.POST.get("accion")

        if accion == "existente":
            pk = request.POST.get("paciente", "")
            paciente = (
                Paciente.objects.filter(pk=pk, tutor=request.user).first()
                if pk.isdigit()
                else None
            )
            if paciente is None:
                messages.error(request, "Elige a la persona que se atenderá.")
                return aqui
            return _reservar_y_responder(request, paciente, fecha, turno) or aqui

        if accion == "nuevo":
            form = PacienteForm(request.POST, tutor=request.user)
            if form.is_valid():
                paciente = _guardar_paciente(form, request.user)
                messages.info(
                    request, f"Guardamos los datos de {paciente.nombres} en tu lista."
                )
                return _reservar_y_responder(request, paciente, fecha, turno) or aqui

    pacientes = list(request.user.pacientes.order_by("nombres"))
    con_cita = set(
        Cita.objects.filter(paciente__in=pacientes, fecha=fecha)
        .exclude(estado=Cita.Estado.CANCELADA)
        .values_list("paciente_id", flat=True)
    )
    elegibles, no_disponibles = [], []
    for p in pacientes:
        libres = (
            fila["ninos_libres"] if p.categoria_en(fecha) == "NINO" else fila["adultos_libres"]
        )
        if p.tipo == Paciente.Tipo.HABITUAL:
            motivo = "su turno lo asigna la posta."
        elif p.id in con_cita:
            motivo = "ya tiene una cita ese día."
        elif libres <= 0:
            motivo = "no quedan cupos para su edad en este turno."
        else:
            elegibles.append(p)
            continue
        no_disponibles.append((p, motivo))

    return render(
        request,
        "citas/reservar_turno.html",
        {
            "fecha": fecha,
            "turno": turno,
            "fila": fila,
            "form": form,
            "elegibles": elegibles,
            "no_disponibles": no_disponibles,
            "mostrar_nuevo": (not elegibles) or form.is_bound,
        },
    )


# --- Mis citas ----------------------------------------------------------------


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
            extra_tags="popup cancelado",
        )
    return redirect("mis_citas")