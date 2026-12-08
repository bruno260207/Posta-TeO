from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from .models import Bloqueo, Cita, Congelamiento, Paciente, Turno, TurnoFijo


class ErrorReserva(Exception):
    """Error de reglas de negocio, con un mensaje que se puede mostrar al usuario."""


def proximos_domingos(hoy=None):
    """Los próximos N domingos que se pueden reservar (incluye hoy si es domingo)."""
    hoy = hoy or timezone.localdate()
    primero = hoy + timedelta(days=(6 - hoy.weekday()) % 7)
    return [
        primero + timedelta(weeks=i) for i in range(settings.CITAS_DOMINGOS_ANTICIPACION)
    ]


def _bloqueado(fecha, turno):
    return (
        Bloqueo.objects.filter(fecha=fecha)
        .filter(Q(turno__isnull=True) | Q(turno=turno))
        .exists()
    )


def _congelado(turno_fijo, fecha):
    return (
        turno_fijo.congelamientos.filter(fecha_desde__lte=fecha)
        .filter(Q(fecha_hasta__isnull=True) | Q(fecha_hasta__gte=fecha))
        .exists()
    )


def sincronizar_fijos(fecha):
    """
    Crea las citas de los habituales para ese domingo (si faltan) y cancela las que
    quedaron congeladas o bloqueadas. Se puede ejecutar muchas veces sin duplicar nada.
    """
    if fecha < timezone.localdate():
        return
    fijos = (
        TurnoFijo.objects.filter(estado=TurnoFijo.Estado.ACTIVO, fecha_inicio__lte=fecha)
        .filter(Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=fecha))
        .select_related("paciente", "turno")
    )
    with transaction.atomic():
        for fijo in fijos:
            activas = Cita.objects.filter(paciente=fijo.paciente, fecha=fecha).exclude(
                estado=Cita.Estado.CANCELADA
            )
            if _congelado(fijo, fecha) or _bloqueado(fecha, fijo.turno):
                for cita in activas.filter(
                    origen=Cita.Origen.FIJO, estado=Cita.Estado.AGENDADA
                ):
                    cita.estado = Cita.Estado.CANCELADA
                    cita.save()  # save() (no update()) para que quede en el historial
            elif not activas.exists():
                try:
                    with transaction.atomic():
                        Cita.objects.create(
                            paciente=fijo.paciente,
                            turno=fijo.turno,
                            fecha=fecha,
                            origen=Cita.Origen.FIJO,
                        )
                except IntegrityError:
                    pass


def cupos_del_dia(fecha):
    """Lista con los cupos libres de cada turno activo en ese domingo."""
    sincronizar_fijos(fecha)
    ocupados = (
        Cita.objects.filter(fecha=fecha)
        .exclude(estado=Cita.Estado.CANCELADA)
        .values("turno_id", "categoria")
        .annotate(n=Count("id"))
    )
    mapa = {(o["turno_id"], o["categoria"]): o["n"] for o in ocupados}

    bloqueos = list(Bloqueo.objects.filter(fecha=fecha))
    dia_cerrado = any(b.turno_id is None for b in bloqueos)
    turnos_cerrados = {b.turno_id for b in bloqueos if b.turno_id}

    resultado = []
    for turno in Turno.objects.filter(activo=True):
        cerrado = dia_cerrado or turno.id in turnos_cerrados
        resultado.append(
            {
                "turno": turno,
                "bloqueado": cerrado,
                "ninos_libres": 0
                if cerrado
                else max(turno.cupo_ninos - mapa.get((turno.id, "NINO"), 0), 0),
                "adultos_libres": 0
                if cerrado
                else max(turno.cupo_adultos - mapa.get((turno.id, "ADULTO"), 0), 0),
            }
        )
    return resultado


def _reservar_con_cupo(paciente, fecha, turno, origen):
    """Núcleo compartido: bloquea el turno, revisa cupos y crea la cita."""
    with transaction.atomic():
        try:
            turno = Turno.objects.select_for_update().get(pk=turno.pk, activo=True)
        except Turno.DoesNotExist:
            raise ErrorReserva("Ese turno no está disponible.")
        if _bloqueado(fecha, turno):
            raise ErrorReserva("Ese turno está cerrado.")

        sincronizar_fijos(fecha)  # que los habituales ya estén contados
        categoria = paciente.categoria_en(fecha)
        cupo = turno.cupo_ninos if categoria == "NINO" else turno.cupo_adultos
        ocupados = (
            Cita.objects.filter(fecha=fecha, turno=turno, categoria=categoria)
            .exclude(estado=Cita.Estado.CANCELADA)
            .count()
        )
        if ocupados >= cupo:
            quien = "niños" if categoria == "NINO" else "adultos"
            raise ErrorReserva(f"Ya no quedan cupos de {quien} en ese turno.")

        try:
            with transaction.atomic():
                return Cita.objects.create(
                    paciente=paciente, turno=turno, fecha=fecha, origen=origen
                )
        except IntegrityError:
            raise ErrorReserva("Este paciente ya tiene una cita ese día.")


def reservar_cita(usuario, paciente, fecha, turno):
    """Reserva hecha por el tutor desde la web."""
    if paciente.tutor_id != usuario.id:
        raise ErrorReserva("Este paciente no pertenece a tu cuenta.")
    if not paciente.consentimiento_datos:
        raise ErrorReserva("Falta aceptar el consentimiento de datos del paciente.")
    if paciente.tipo == Paciente.Tipo.HABITUAL:
        raise ErrorReserva("Tu turno lo asigna la posta; no puedes elegir horario.")
    if fecha not in proximos_domingos():
        raise ErrorReserva("Esa fecha no está disponible para reservar.")
    ahora = timezone.localtime()
    if fecha == ahora.date() and turno.hora_inicio <= ahora.time():
        raise ErrorReserva("Ese turno ya comenzó.")
    return _reservar_con_cupo(paciente, fecha, turno, Cita.Origen.RESERVA)


def reservar_cita_personal(paciente, fecha, turno):
    """Cita agendada por el personal de la posta (desde el panel)."""
    if fecha.weekday() != 6:
        raise ErrorReserva("Solo se atiende los domingos.")
    if fecha < timezone.localdate():
        raise ErrorReserva("No se puede agendar en una fecha pasada.")
    if paciente.tipo == Paciente.Tipo.HABITUAL:
        raise ErrorReserva(
            "Los pacientes habituales tienen turno fijo: se gestionan desde su turno fijo."
        )
    return _reservar_con_cupo(paciente, fecha, turno, Cita.Origen.PERSONAL)


def cancelar_cita(usuario, cita, es_personal=False):
    """
    Cancela una cita. El tutor solo puede hasta N horas antes; el personal siempre.
    Si es la cita de un habitual, se registra un congelamiento de ese domingo para
    que el sistema no la vuelva a generar.
    """
    if not es_personal and cita.paciente.tutor_id != usuario.id:
        raise ErrorReserva("Esta cita no pertenece a tu cuenta.")
    if cita.estado != Cita.Estado.AGENDADA:
        raise ErrorReserva("Esta cita ya no se puede cancelar.")
    if not es_personal:
        inicio = timezone.make_aware(datetime.combine(cita.fecha, cita.turno.hora_inicio))
        limite = inicio - timedelta(hours=settings.CITAS_HORAS_CANCELACION)
        if timezone.now() > limite:
            raise ErrorReserva(
                f"Solo se puede cancelar hasta {settings.CITAS_HORAS_CANCELACION} horas "
                "antes. Comunícate con la posta."
            )

    with transaction.atomic():
        if cita.origen == Cita.Origen.FIJO:
            fijo = TurnoFijo.objects.filter(
                paciente=cita.paciente, estado=TurnoFijo.Estado.ACTIVO
            ).first()
            if fijo:
                Congelamiento.objects.get_or_create(
                    turno_fijo=fijo,
                    fecha_desde=cita.fecha,
                    fecha_hasta=cita.fecha,
                    defaults={"motivo": "No asistirá (cita cancelada)"},
                )
        cita.estado = Cita.Estado.CANCELADA
        cita.save()