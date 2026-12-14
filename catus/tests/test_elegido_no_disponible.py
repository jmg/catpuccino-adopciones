"""El animal se reserva mientras alguien completa su formulario.

El desplegable del formulario guarda los ids de los animales en adopción y se reescribe
apenas cambia el estado de uno (signals.py). Quien ya tenía la página abierta mandaba un id
que dejó de ser válido y leía "Faltó completar algo o hubo un problema al enviarlo. Volvé al
formulario... y envialo de nuevo": volvía a subir las fotos y se lo rechazaba otra vez. El
13/12/2026 Ruffino pasó a reservado dos veces con cientos de formularios abiertos, y la gente
escribió que el formulario se colgaba.

Corre con ENV=TEST:
    ENV=TEST python manage.py test catus.tests.test_elegido_no_disponible
"""
import json
import os
import re

from django.conf import settings
from django.core import mail
from django.test import TestCase, override_settings

from forms_builder.forms.models import FieldEntry, Form

from catus.models import EstadoFormulario, PasoFormulario
from catus.services.estados import reservar
from catus.test_login_throttle import fake_memcached
from catus.tests.factories import make_animal, make_field, make_user

GENERICO = "Faltó completar algo"
NO_DISPONIBLE = 'id="response-text-no-disponible"'
PERROS = "/pre-adopcion/perros/"
GATOS = "/pre-adopcion/"


@override_settings(ENV="TEST", SEND_MAIL="sitio@catpuccino.test")
class ReservadoMientrasCompletabaTest(TestCase):

    def setUp(self):
        patcher = fake_memcached()
        patcher.start()
        self.addCleanup(patcher.stop)

        self.rescatista = make_user(email="rescatista@catpuccino.test")
        with self.captureOnCommitCallbacks(execute=True):
            self.campos = {
                PERROS: self.crear_formulario("formulario-de-pre-adopcion-para-perros", "Perro a adoptar"),
                GATOS: self.crear_formulario("formulario-de-pre-adopcion", "Gato a adoptar"),
            }
            self.ruffino = make_animal(nombre="Ruffino", tipo="P", cargado_por=self.rescatista)
            self.otro_perro = make_animal(nombre="Toby", tipo="P", cargado_por=self.rescatista)
            self.michi = make_animal(nombre="Michi", tipo="G", cargado_por=self.rescatista)

    def crear_formulario(self, slug, etiqueta):

        form = Form.objects.create(title="Pre adopción", slug=slug, response="Recibido, gracias")
        return {
            #6: desplegable. Las opciones las escribe el signal, como en producción
            "animal": make_field(form, etiqueta, 6, required=True, choices="0"),
            "nombre": make_field(form, "Nombre y Apellido"),
            "email": make_field(form, "Email"),
        }

    def enviar(self, animal, url=PERROS, **cambios):

        campos = self.campos[url]
        datos = {"animal": str(getattr(animal, "id", animal)), "nombre": "Ana Gómez", "email": "ana@ejemplo.test"}
        datos.update(cambios)
        return self.client.post(url, {campos[k].slug: v for k, v in datos.items()}, HTTP_X_FORWARDED_FOR="190.2.3.4", follow=True)

    def reservar(self, animal):

        with self.captureOnCommitCallbacks(execute=True):
            reservar(animal)

    def assertNadaGuardado(self):

        self.assertEqual(EstadoFormulario.objects.count(), 0)
        self.assertEqual(FieldEntry.objects.count(), 0)
        self.assertEqual(mail.outbox, [])

    def test_en_adopcion_se_recibe(self):
        self.assertContains(self.enviar(self.ruffino), "Recibimos tu formulario")
        self.assertEqual(EstadoFormulario.objects.get().gato, self.ruffino)

    def test_reservado_mientras_completaba_dice_que_paso(self):
        self.reservar(self.ruffino)

        response = self.enviar(self.ruffino)

        self.assertContains(response, "<b>Ruffino</b> ya no está en adopción")
        self.assertNotContains(response, GENERICO)
        self.assertNadaGuardado()

    def test_lleva_a_elegir_otro_y_no_a_la_pagina_que_lo_sigue_ofreciendo(self):
        """"Volver al formulario" es history.back(): la página de antes, con el mismo animal."""
        self.reservar(self.ruffino)

        response = self.enviar(self.ruffino)

        self.assertContains(response, 'href="/pre-adopcion/perros/">Elegir otro perro</a>')
        self.assertNotContains(response, 'id="btn-volver"')
        #las respuestas guardadas en el navegador sirven para el otro: no se borran
        self.assertNotContains(response, "clearForm();")

    def test_los_gatos_tambien(self):
        self.reservar(self.michi)

        response = self.enviar(self.michi, url=GATOS)

        self.assertContains(response, "<b>Michi</b> ya no está en adopción")
        self.assertContains(response, 'href="/pre-adopcion/">Elegir otro gato</a>')

    def test_al_volver_a_adopcion_se_recibe(self):
        self.reservar(self.ruffino)
        with self.captureOnCommitCallbacks(execute=True):
            self.ruffino.estado = "D"
            self.ruffino.save()

        self.assertContains(self.enviar(self.ruffino), "Recibimos tu formulario")

    def test_otro_error_sigue_con_el_mensaje_de_siempre(self):
        response = self.enviar(self.ruffino, nombre="")
        self.assertContains(response, GENERICO)
        self.assertNotContains(response, NO_DISPONIBLE)

    def test_con_dos_problemas_gana_el_que_no_puede_arreglar(self):
        self.reservar(self.ruffino)
        response = self.enviar(self.ruffino, nombre="")
        self.assertContains(response, "<b>Ruffino</b> ya no está en adopción")

    def test_uno_sin_aprobar_o_borrado_no_se_nombra(self):
        with self.captureOnCommitCallbacks(execute=True):
            secreto = make_animal(nombre="Secreto", tipo="P", aprobado=False)

        for elegido in (secreto, 987654):
            with self.subTest(elegido=elegido):
                response = self.enviar(elegido)
                self.assertContains(response, "El perro que elegiste ya no está en adopción")
                self.assertNotContains(response, "Secreto")

    def test_un_valor_que_no_es_un_id_no_rompe(self):
        for valor in ("", "abc", "²", "-", "9" * 40):
            with self.subTest(valor=valor):
                self.assertEqual(self.enviar(valor).status_code, 200)
        self.assertNadaGuardado()

    def test_si_lo_desactualizado_es_el_desplegable_no_se_dice_que_ya_no_esta(self):
        """Si alguien renombra el campo, el signal deja de actualizar las opciones: un animal
        nuevo se rechaza aunque siga en adopción, y decir que lo reservaron sería mentira."""
        nuevo = make_animal(nombre="Nuevo", tipo="P")  #sin correr el signal

        response = self.enviar(nuevo)

        self.assertContains(response, GENERICO)
        self.assertNotContains(response, NO_DISPONIBLE)

    def test_el_embudo_lo_cuenta_como_rechazado(self):
        self.reservar(self.ruffino)
        self.enviar(self.ruffino)
        self.assertEqual(PasoFormulario.objects.get(especie="P").paso, "rechazado")

    def test_el_nombre_sale_escapado(self):
        with self.captureOnCommitCallbacks(execute=True):
            malo = make_animal(nombre="<img src=x>", tipo="P", estado="R")
        self.assertNotContains(self.enviar(malo), "<img src=x>")


class AnimalDisponibleTest(TestCase):
    """/pre-adopcion/disponible/: lo que pregunta el formulario antes de subir las fotos."""

    URL = "/pre-adopcion/disponible/"

    def preguntar(self, id_):

        response = self.client.get(self.URL, {"id": id_})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertIn("no-store", response["Cache-Control"])
        return json.loads(response.content)

    def test_en_adopcion(self):
        self.assertEqual(self.preguntar(make_animal().id), {"disponible": True, "nombre": None})

    def test_reservado_adoptado_o_expirado(self):
        for estado in ("R", "A", "E"):
            with self.subTest(estado=estado):
                animal = make_animal(nombre="Ruffino", tipo="P", estado=estado)
                self.assertEqual(self.preguntar(animal.id), {"disponible": False, "nombre": "Ruffino"})

    def test_uno_sin_aprobar_no_se_nombra(self):
        animal = make_animal(nombre="Secreto", aprobado=False)
        self.assertEqual(self.preguntar(animal.id), {"disponible": False, "nombre": None})

    def test_lo_que_no_es_un_id_no_rompe(self):
        for valor in ("", "0", "abc", "²", "-1", "9" * 40):
            with self.subTest(valor=valor):
                self.assertEqual(self.preguntar(valor), {"disponible": False, "nombre": None})

    def test_solo_get(self):
        self.assertEqual(self.client.post(self.URL).status_code, 405)


class PaginaDelFormularioTest(TestCase):
    """Lo que se puede cuidar sin un navegador; el resto, en jstests/formulario.spec.js."""

    def setUp(self):
        for slug in ("formulario-de-pre-adopcion", "formulario-de-pre-adopcion-para-perros"):
            Form.objects.create(title="Pre adopción", slug=slug, intro="<p>Requisitos</p>")

    def test_aceptar_no_depende_de_lo_que_carga_al_final(self):
        """setCookie estaba solo en index.js, lo último de la página: tocar "Aceptar" antes
        de que llegara cortaba la función antes de mostrar el formulario."""
        for url in (GATOS, PERROS):
            with self.subTest(url=url):
                pagina = self.client.get(url).content.decode()

                self.assertNotRegex(pagina, r"\b[sg]etCookie\(")
                self.assertLess(pagina.index("function guardarCookie("), pagina.index('onclick="aceptarRequisitos()"'))
                self.assertLess(pagina.index("function aceptarRequisitos("), pagina.index('onclick="aceptarRequisitos()"'))
                self.assertEqual(pagina.count("function aceptarRequisitos("), 1)

    def test_pregunta_antes_de_enviar(self):
        pagina = self.client.get(PERROS).content.decode()
        self.assertIn('url: "/pre-adopcion/disponible/"', pagina)
        #prepareSubmit y lo que sigue nunca dejan salir el envío por su cuenta: termina en la
        #pregunta (el orden, en un navegador de verdad, lo prueba jstests/formulario.spec.js)
        antes_de_preguntar = pagina[pagina.index("function prepareSubmit("):pagina.index("function enviarFormulario(")]
        self.assertIn("seguirSiEstaDisponible(form);", antes_de_preguntar)
        self.assertNotIn("return true", antes_de_preguntar)
        self.assertNotIn("enviarFormulario(", antes_de_preguntar)

    def test_achica_las_fotos_en_el_celular(self):
        pagina = self.client.get(PERROS).content.decode()
        archivo = re.search(r'src="/static/js/(achicar-fotos\.js)\?v=\d+"', pagina)
        self.assertIsNotNone(archivo)
        self.assertTrue(os.path.exists(os.path.join(settings.BASE_DIR, "catus", "static", "js", archivo.group(1))))
        self.assertIn('AchicarFotos.vigilar(document.getElementById("adoption-form"))', pagina)
