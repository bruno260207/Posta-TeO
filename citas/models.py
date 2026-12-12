from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone
from simple_history.models import HistoricalRecords


def calcular_edad(fecha_nacimiento, en_fecha=None):
    en_fecha = en_fecha or timezone.localdate()
    return en_fecha.year - fecha_nacimiento.year - (
        (en_fecha.month, en_fecha.day) < (fecha_nacimiento.month, fecha_nacimiento.day)
    )


class Paciente(models.Model):
    """Quien se atiende (niño o adulto). Pertenece a una cuenta (el tutor)."""

    class TipoDocumento(models.TextChoices):
        DNI = "DNI", "DNI"
        PARTIDA = "PARTIDA", "Partida de nacimiento"
        OTRO = "OTRO", "Otro"

    class Tipo(models.TextChoices):
        NUEVO = "NUEVO", "Nuevo"
        REINGRESANTE = "REINGRESANTE", "Reingresante"
        HABITUAL = "HABITUAL", "Habitual"

    tutor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pacientes",
        null=True,
        blank=True,
        help_text="Cuenta del tutor en la web. Puede quedar vacío si la posta registró al paciente.",
    )
    nombres = models.CharField(max_length=100)
    apellidos = models.CharField(max_length=100)
    tipo_documento = models.CharField(
        max_length=10, choices=TipoDocumento.choices, default=TipoDocumento.DNI
    )
    numero_documento = models.CharField(max_length=20)
    fecha_nacimiento = models.DateField()
    contacto_nombre = models.CharField(
        max_length=150, blank=True, help_text="Padre, madre, apoderado o persona de contacto"
    )
    telefono = models.CharField(max_length=20, blank=True)
    tipo = models.CharField(max_length=15, choices=Tipo.choices, default=Tipo.NUEVO)
    consentimiento_datos = models.BooleanField(default=False)
    fecha_consentimiento = models.DateTimeField(null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    history = HistoricalRecords()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tipo_documento", "numero_documento"], name="documento_unico"
            )
        ]

    def __str__(self):
        return f"{self.apellidos}, {self.nombres} ({self.numero_documento})"

    def categoria_en(self, fecha):
        """'NINO' o 'ADULTO' según la edad que tendrá/tenía en esa fecha."""
        edad = calcular_edad(self.fecha_nacimiento, fecha)
        return "NINO" if edad < settings.CITAS_EDAD_ADULTO else "ADULTO"

    @property
    def contacto(self):
        if self.contacto_nombre:
            return self.contacto_nombre
        if self.tutor_id:
            return self.tutor.get_full_name() or self.tutor.email
        return ""

    def clean(self):
        if self.tipo_documento == self.TipoDocumento.DNI and not (
            self.numero_documento.isdigit() and len(self.numero_documento) == 8
        ):
            raise ValidationError({"numero_documento": "El DNI debe tener 8 dígitos."})

        # ➕ Regla: "habitual" y "turno fijo activo" siempre van juntos
        tiene_fijo = (
            bool(self.pk) and self.turnos_fijos.filter(estado="ACTIVO").exists()
        )
        if self.tipo == self.Tipo.HABITUAL and not tiene_fijo:
            raise ValidationError(
                {"tipo": "Para marcar a alguien como habitual, créale primero un turno fijo."}
            )
        if self.tipo != self.Tipo.HABITUAL and tiene_fijo:
            raise ValidationError(
                {"tipo": "Tiene un turno fijo activo. Para cambiarlo, primero finaliza su turno fijo."}
            )


class Turno(models.Model):
    """Los 6 bloques de 40 min de un domingo. El admin puede editarlos."""

    orden = models.PositiveSmallIntegerField(unique=True)
    hora_inicio = models.TimeField()
    hora_fin = models.TimeField()
    cupo_ninos = models.PositiveSmallIntegerField(default=5)
    cupo_adultos = models.PositiveSmallIntegerField(default=1)
    activo = models.BooleanField(default=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["orden"]

    def __str__(self):
        return f"{self.hora_inicio:%H:%M} - {self.hora_fin:%H:%M}"


class TurnoFijo(models.Model):
    """Turno asignado por la posta a un paciente habitual (todos los domingos)."""

    class Estado(models.TextChoices):
        ACTIVO = "ACTIVO", "Activo"
        FINALIZADO = "FINALIZADO", "Finalizado"

    paciente = models.ForeignKey(
        Paciente, on_delete=models.PROTECT, related_name="turnos_fijos"
    )
    turno = models.ForeignKey(Turno, on_delete=models.PROTECT)
    estado = models.CharField(
        max_length=12, choices=Estado.choices, default=Estado.ACTIVO
    )
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField(null=True, blank=True)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "turno fijo"
        verbose_name_plural = "turnos fijos"
        constraints = [
            models.UniqueConstraint(
                fields=["paciente"],
                condition=Q(estado="ACTIVO"),
                name="un_turno_fijo_activo_por_paciente",
            )
        ]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # Crear un turno fijo activo vuelve habitual al paciente;
        # finalizarlo lo pasa a reingresante.
        nuevo = (
            Paciente.Tipo.HABITUAL
            if self.estado == self.Estado.ACTIVO
            else Paciente.Tipo.REINGRESANTE
        )
        if self.paciente.tipo != nuevo:
            self.paciente.tipo = nuevo
            self.paciente.save(update_fields=["tipo"])

    def __str__(self):
        return f"{self.paciente} -> {self.turno} ({self.estado})"


class Congelamiento(models.Model):
    """Pausa del tratamiento: un domingo puntual o un periodo."""

    turno_fijo = models.ForeignKey(
        TurnoFijo, on_delete=models.CASCADE, related_name="congelamientos"
    )
    fecha_desde = models.DateField()
    fecha_hasta = models.DateField(
        null=True, blank=True, help_text="Vacío = hasta que se descongele"
    )
    motivo = models.CharField(max_length=200, blank=True)

    history = HistoricalRecords()

    def clean(self):
        if self.fecha_hasta and self.fecha_hasta < self.fecha_desde:
            raise ValidationError("La fecha final no puede ser anterior a la inicial.")

    def __str__(self):
        return f"{self.turno_fijo.paciente}: {self.fecha_desde} a {self.fecha_hasta or '...'}"


class Bloqueo(models.Model):
    """Domingo (o turno) cerrado: feriado, capacitación, imprevisto."""

    fecha = models.DateField()
    turno = models.ForeignKey(
        Turno,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        help_text="Vacío = se bloquea todo el domingo",
    )
    motivo = models.CharField(max_length=200, blank=True)

    history = HistoricalRecords()

    def clean(self):
        if self.fecha and self.fecha.weekday() != 6:
            raise ValidationError("La fecha debe ser un domingo.")

    def __str__(self):
        return f"{self.fecha} - {self.turno or 'todo el día'}"


class Cita(models.Model):
    class Estado(models.TextChoices):
        AGENDADA = "AGENDADA", "Agendada"
        CANCELADA = "CANCELADA", "Cancelada"
        ASISTIO = "ASISTIO", "Asistió"
        NO_ASISTIO = "NO_ASISTIO", "No asistió"

    class Origen(models.TextChoices):
        RESERVA = "RESERVA", "Reserva del tutor"
        FIJO = "FIJO", "Turno fijo (habitual)"
        PERSONAL = "PERSONAL", "Agendada por la posta"

    paciente = models.ForeignKey(
        Paciente, on_delete=models.PROTECT, related_name="citas"
    )
    turno = models.ForeignKey(Turno, on_delete=models.PROTECT)
    fecha = models.DateField()
    estado = models.CharField(
        max_length=12, choices=Estado.choices, default=Estado.AGENDADA
    )
    origen = models.CharField(
        max_length=10, choices=Origen.choices, default=Origen.RESERVA
    )
    categoria = models.CharField(max_length=6, editable=False)  # NINO o ADULTO
    creada_en = models.DateTimeField(auto_now_add=True)

    history = HistoricalRecords()

    class Meta:
        constraints = [
            # Un paciente no puede tener dos citas activas el mismo día
            models.UniqueConstraint(
                fields=["paciente", "fecha"],
                condition=~Q(estado="CANCELADA"),
                name="una_cita_activa_por_paciente_y_dia",
            )
        ]
        indexes = [models.Index(fields=["fecha", "turno"])]

    def __str__(self):
        return f"{self.fecha} {self.turno} - {self.paciente}"

    def clean(self):
        if self.fecha and self.fecha.weekday() != 6:
            raise ValidationError("Las citas solo pueden ser los domingos.")

    def save(self, *args, **kwargs):
        self.categoria = self.paciente.categoria_en(self.fecha)
        super().save(*args, **kwargs)