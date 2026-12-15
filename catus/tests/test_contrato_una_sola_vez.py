"""El adoptante acepta el contrato una sola vez.

Después de "Aceptar y descargar contrato" el PDF llega como descarga, así que la página no
cambiaba: el formulario y el botón seguían ahí, y el botón no se apagaba durante el envío.
Cada toque de más era un POST completo: el PDF otra vez, los mails al rescatista, al equipo
y al adoptante reenviados, y el animal marcado como adoptado de nuevo (revisión de la semana
del 2026-11-12).
"""
from unittest import mock

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase

from catus.models import Contrato, ContratoPersona
from catus.tests.factories import make_animal, make_estado_formulario, make_user


class HiloInmediato:
    """Thread que corre en el momento, para poder contar los mails."""

    def __init__(self, target=None, **kwargs):
        self.target = target

    def start(self):
        self.target()


DATOS = {
    "persona_nombre": "Ana Gómez", "persona_dni": "30111222", "persona_fecha_nacimiento": "01/02/1990",
    "persona_ocupacion": "Docente", "persona_email": "ana@ejemplo.test", "persona_celular": "1155554444",
    "persona_direccion": "Calle Falsa 123", "persona_localidad": "CABA",
}


class ContratoUnaSolaVezTest(TestCase):

    def setUp(self):

        self.factory = RequestFactory()
        rescatista = make_user(email="rescatista@catpuccino.test")
        self.animal = make_animal(nombre="Willy", cargado_por=rescatista)
        estado_form = make_estado_formulario(animal=self.animal, hash="form-hash", estado="N")
        adoptante = ContratoPersona.objects.create(persona_email="ana@ejemplo.test")
        self.contrato = Contrato.objects.create(hash="contrato-hash", estado_formulario=estado_form,
                                                gato=self.animal, adoptante=adoptante)

    def aceptar(self, generar=None, **datos):

        from catus.views.contrato import EditPersonaView

        request = self.factory.post("/contrato/contrato-hash/", {**DATOS, **datos})
        request.user = AnonymousUser()

        pdf = ("/contrato/descarga/firmada/", b"%PDF-1.4", "contrato.pdf")
        with mock.patch("catus.views.contrato.generate_contrato_pdf", side_effect=generar, return_value=pdf), \
                mock.patch("catus.views.contrato.send_html_email") as mails, \
                mock.patch("catus.views.contrato.Thread", HiloInmediato):
            response = EditPersonaView.as_view()(request, contrato_hash="contrato-hash")

        return response, mails

    def test_aceptar_dos_veces_manda_los_mails_una_sola_vez(self):

        import json

        response, mails = self.aceptar()
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(json.loads(response.content)["status"], "success")
        self.assertEqual(mails.call_count, 2, "el primer aceptar tiene que avisar al rescatista y al adoptante")

        self.animal.refresh_from_db()
        adoptado_el = self.animal.fecha_adopcion
        self.assertEqual(self.animal.estado, "A")

        response, mails = self.aceptar()
        datos = json.loads(response.content)
        self.assertEqual(datos["status"], "success")
        self.assertEqual(datos["contrato_url"], "/contrato/descarga/firmada/", "el segundo toque tiene que poder bajar el PDF")
        self.assertFalse(mails.called, "un segundo toque volvió a mandar los mails")

        self.animal.refresh_from_db()
        self.assertEqual(self.animal.fecha_adopcion, adoptado_el)

    def test_el_nombre_va_como_texto_en_el_mail(self):
        """Lo escribe quien tiene el link del contrato, y el mail es HTML."""

        _, mails = self.aceptar(persona_nombre="Ana <img src=x>")

        contenidos = " ".join(str(arg) for llamada in mails.call_args_list for arg in llamada.args)
        self.assertIn("Ana &lt;img src=x&gt; ha completado", contenidos)
        self.assertNotIn("<img src=x>", contenidos)

    def test_si_otro_pedido_lo_acepto_en_el_medio_no_se_repiten_los_mails(self):
        """Dos POST simultáneos pasan los dos el primer chequeo: lo acepta uno solo."""

        import json

        def gana_otro_pedido(contrato):
            Contrato.objects.filter(id=contrato.id).update(contrato_aceptado=True)
            return ("/contrato/descarga/firmada/", b"%PDF-1.4", "contrato.pdf")

        response, mails = self.aceptar(generar=gana_otro_pedido)

        self.assertEqual(json.loads(response.content)["status"], "success")
        self.assertFalse(mails.called, "los dos pedidos simultáneos mandaron los mails")


class FechaDelContratoTest(TestCase):
    """El contrato lleva la fecha en que el adoptante lo firma. contrato_fecha se ponía al
    crear el contrato, cuando el rescatista lo abre por primera vez, y esa era la fecha del PDF
    firmado aunque se firmara semanas después (auditoría del 2026-12-14)."""

    setUp = ContratoUnaSolaVezTest.setUp
    aceptar = ContratoUnaSolaVezTest.aceptar

    def aceptar_el(self, cuando):
        """Acepta con el reloj en `cuando` y devuelve la fecha con la que se armó el PDF."""

        from unittest import mock

        fechas = []

        def pdf(contrato):
            fechas.append(contrato.contrato_fecha)
            return ("/contrato/descarga/firmada/", b"%PDF-1.4", "contrato.pdf")

        with mock.patch("django.utils.timezone.now", return_value=cuando):
            self.aceptar(generar=pdf)
        return fechas[-1]

    def test_la_fecha_es_la_de_la_firma_y_no_la_de_cuando_se_abrio(self):

        from datetime import date, datetime, timezone as tz

        Contrato.objects.filter(id=self.contrato.id).update(contrato_fecha=date(2026, 11, 1))

        #el 15/12 a las 23:30 en Argentina ya es 16/12 en UTC: va el día de acá
        en_el_pdf = self.aceptar_el(datetime(2026, 12, 16, 2, 30, tzinfo=tz.utc))

        self.contrato.refresh_from_db()
        self.assertEqual(en_el_pdf, date(2026, 12, 15))
        self.assertEqual(self.contrato.contrato_fecha, date(2026, 12, 15))

    def test_volver_a_bajarlo_otro_dia_no_le_cambia_la_fecha(self):

        from datetime import date, datetime, timezone as tz

        self.aceptar_el(datetime(2026, 12, 15, 15, 0, tzinfo=tz.utc))
        otra_vez = self.aceptar_el(datetime(2026, 12, 20, 15, 0, tzinfo=tz.utc))

        self.contrato.refresh_from_db()
        self.assertEqual(otra_vez, date(2026, 12, 15))
        self.assertEqual(self.contrato.contrato_fecha, date(2026, 12, 15))
