from datetime import date, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase

from . import servicios
from .models import Congelamiento, Paciente, Turno, TurnoFijo

User = get_user_model()


class ReservasTest(TestCase):
    def setUp(self):
        self.turno = Turno.objects.create(
            orden=1, hora_inicio=time(9, 0), hora_fin=time(9, 40)
        )
        self.fecha = servicios.proximos_domingos()[1]
        self.tutor = User.objects.create_user("tutor", "tutor@example.com", "clave12345")
        self.contador = 0

    def paciente(self, edad=8, tipo=Paciente.Tipo.NUEVO, tutor=None):
        self.contador += 1
        return Paciente.objects.create(
            tutor=tutor or self.tutor,
            nombres=f"Paciente{self.contador}",
            apellidos="Prueba",
            numero_documento=str(10000000 + self.contador),
            fecha_nacimiento=date(self.fecha.year - edad - 1, 6, 15),
            tipo=tipo,
            consentimiento_datos=True,
        )

    def reservar(self, paciente):
        return servicios.reservar_cita(self.tutor, paciente, self.fecha, self.turno)

    def test_el_cupo_de_ninos_se_llena_en_4(self):
        for _ in range(4):
            self.reservar(self.paciente())
        with self.assertRaises(servicios.ErrorReserva):
            self.reservar(self.paciente())

    def test_el_cupo_de_adulto_es_independiente(self):
        for _ in range(4):
            self.reservar(self.paciente())
        self.reservar(self.paciente(edad=30))
        with self.assertRaises(servicios.ErrorReserva):
            self.reservar(self.paciente(edad=31))

    def test_un_paciente_no_puede_tener_dos_citas_el_mismo_dia(self):
        p = self.paciente()
        self.reservar(p)
        otro = Turno.objects.create(orden=2, hora_inicio=time(9, 40), hora_fin=time(10, 20))
        with self.assertRaises(servicios.ErrorReserva):
            servicios.reservar_cita(self.tutor, p, self.fecha, otro)

    def test_el_habitual_no_puede_elegir_horario(self):
        p = self.paciente(tipo=Paciente.Tipo.HABITUAL)
        with self.assertRaises(servicios.ErrorReserva):
            self.reservar(p)

    def test_un_tutor_no_puede_reservar_para_pacientes_ajenos(self):
        otro_tutor = User.objects.create_user("otro", "otro@example.com", "clave12345")
        p = self.paciente(tutor=otro_tutor)
        with self.assertRaises(servicios.ErrorReserva):
            self.reservar(p)

    def test_cancelar_libera_el_cupo(self):
        cita = self.reservar(self.paciente())
        servicios.cancelar_cita(self.tutor, cita)
        self.assertEqual(servicios.cupos_del_dia(self.fecha)[0]["ninos_libres"], 4)

    def test_habitual_ocupa_cupo_y_congelar_lo_libera(self):
        p = self.paciente(tipo=Paciente.Tipo.HABITUAL)
        fijo = TurnoFijo.objects.create(
            paciente=p, turno=self.turno, fecha_inicio=self.fecha - timedelta(days=30)
        )
        self.assertEqual(servicios.cupos_del_dia(self.fecha)[0]["ninos_libres"], 3)
        Congelamiento.objects.create(
            turno_fijo=fijo, fecha_desde=self.fecha, fecha_hasta=self.fecha
        )
        self.assertEqual(servicios.cupos_del_dia(self.fecha)[0]["ninos_libres"], 4)

    def test_turno_fijo_cambia_el_tipo_del_paciente(self):
        p = self.paciente()
        fijo = TurnoFijo.objects.create(
            paciente=p, turno=self.turno, fecha_inicio=self.fecha
        )
        p.refresh_from_db()
        self.assertEqual(p.tipo, Paciente.Tipo.HABITUAL)

        fijo.estado = TurnoFijo.Estado.FINALIZADO
        fijo.save()
        p.refresh_from_db()
        self.assertEqual(p.tipo, Paciente.Tipo.REINGRESANTE)