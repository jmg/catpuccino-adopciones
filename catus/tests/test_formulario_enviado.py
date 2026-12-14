"""La página que ve el adoptante después de mandar el formulario de pre-adopción.

En producción esa página (la de "formulario enviado" y la de error, en gatos y en
perros) se renderizaba sin form_max_bytes: el script quedaba como "if (total > )", el
navegador lo descartaba entero con un SyntaxError y nunca corría el clearForm(). Las
respuestas del adoptante, que el formulario va guardando en el localStorage, quedaban
en el navegador y volvían a llenar el formulario en la próxima visita.
"""
import re
from unittest import mock

from django.contrib.auth.models import AnonymousUser
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings

from forms_builder.forms.models import Form

from catus.models import EstadoFormulario, PasoFormulario
from catus.test_login_throttle import fake_memcached
from catus.tests.factories import make_animal, make_field, make_user
from catus.views import adoption

LIMITE = re.compile(r"if \(total > (\S*?)\) \{")


class FormulariosDePreadopcion:

    def setUp(self):
        patcher = fake_memcached()
        patcher.start()
        self.addCleanup(patcher.stop)

        rescatista = make_user(email="rescatista@catpuccino.test")
        self.gato = make_animal(nombre="Michi", tipo="G", cargado_por=rescatista)
        self.perro = make_animal(nombre="Firulais", tipo="P", cargado_por=rescatista)

        self.forms = {
            "/pre-adopcion/": self.crear_formulario("formulario-de-pre-adopcion", "gato", self.gato),
            "/pre-adopcion/perros/": self.crear_formulario("formulario-de-pre-adopcion-para-perros", "perro", self.perro),
        }

    def crear_formulario(self, slug, especie, animal):

        form = Form.objects.create(title="Pre adopción", slug=slug, response="Recibido, gracias")
        #como en forms.sql: la primera respuesta es el id del animal elegido
        campos = {
            "animal": make_field(form, "Nombre del {} a adoptar".format(especie)),
            "nombre": make_field(form, "Nombre y Apellido"),
            "email": make_field(form, "Email"),
        }
        return {"form": form, "campos": campos, "animal": animal}

    def enviar(self, url, sin_nombre=False, follow=True, **extra):

        datos = self.forms[url]
        campos = datos["campos"]
        post = {
            campos["animal"].slug: str(datos["animal"].id),
            campos["email"].slug: "ana@ejemplo.test",
        }
        if not sin_nombre:
            post[campos["nombre"].slug] = "Ana Gómez"
        post.update(extra)

        return self.client.post("{}?id={}".format(url, datos["animal"].id), post,
                                HTTP_X_FORWARDED_FOR="190.2.3.4", follow=follow)

    def assertScriptValido(self, response):
        """El límite que escribe el template es un número: sin él, el script no compila."""

        self.assertEqual(response.status_code, 200)
        pagina = response.content.decode()

        self.assertNotIn("total > )", pagina)
        limite = LIMITE.search(pagina)
        self.assertIsNotNone(limite, "no está el chequeo del peso de los adjuntos")
        self.assertEqual(int(limite.group(1)), adoption.FORM_MAX_BYTES)
        self.assertIn('form.elements["{}"]'.format(adoption.HONEYPOT_FIELD), pagina)
        return pagina


@override_settings(ENV="TEST", SEND_MAIL="sitio@catpuccino.test")
class PaginaDeFormularioEnviadoTest(FormulariosDePreadopcion, TestCase):

    def test_envio_exitoso_borra_las_respuestas_guardadas(self):

        for url in self.forms:
            with self.subTest(url=url):
                pagina = self.assertScriptValido(self.enviar(url))

                self.assertIn("Recibido, gracias", pagina)
                self.assertIn("clearForm();", pagina)
                self.assertNotIn("formToLocalStorage();", pagina)

        self.assertEqual(EstadoFormulario.objects.count(), 2)

    def test_la_pagina_de_enviado_dice_para_que_animal_fue(self):
        """Era una caja verde con el logo: no decía qué se había mandado ni para quién, y
        el único botón era un "Volver" que no decía a dónde."""

        for url, nombre in (("/pre-adopcion/", "Michi"), ("/pre-adopcion/perros/", "Firulais")):
            with self.subTest(url=url):
                pagina = self.enviar(url).content.decode()

                self.assertIn("Recibimos tu formulario", pagina)
                self.assertIn("para adoptar a <b>{}</b>".format(nombre), pagina)
                self.assertIn("Ver más animales en adopción", pagina)
                self.assertNotIn('id="btn-volver"', pagina)

    def test_la_pagina_de_error_lleva_de_vuelta_al_formulario(self):
        """Las respuestas quedan guardadas en el navegador: lo que sirve es volver al
        formulario, no a la portada."""

        pagina = self.enviar("/pre-adopcion/", sin_nombre=True).content.decode()

        self.assertIn("No pudimos recibir tu formulario", pagina)
        self.assertIn("Volver al formulario", pagina)
        self.assertIn('onclick="history.back();"', pagina)

    def test_envio_con_errores_conserva_las_respuestas_para_reintentar(self):

        for url in self.forms:
            with self.subTest(url=url):
                pagina = self.assertScriptValido(self.enviar(url, sin_nombre=True))

                self.assertIn("response-text-error", pagina)
                self.assertNotIn("clearForm();", pagina)

        self.assertEqual(EstadoFormulario.objects.count(), 0)

    def test_adjuntos_demasiado_pesados(self):

        for url in self.forms:
            with self.subTest(url=url):
                foto = SimpleUploadedFile("foto.jpg", b"x" * 5000, content_type="image/jpeg")
                with mock.patch.object(adoption, "FORM_MAX_BYTES", 1000):
                    response = self.enviar(url, foto=foto)

                self.assertContains(response, "pesan demasiado")
                self.assertNotIn("total > )", response.content.decode())
                self.assertRegex(response.content.decode(), r"if \(total > 1000\) \{")

    def test_el_honeypot_tambien_recibe_un_script_valido(self):

        for url in self.forms:
            with self.subTest(url=url):
                pagina = self.assertScriptValido(self.enviar(url, **{adoption.HONEYPOT_FIELD: "https://spam.example"}))

                self.assertIn("Recibido, gracias", pagina)

        self.assertEqual(EstadoFormulario.objects.count(), 0)


@override_settings(ENV="TEST", SEND_MAIL="sitio@catpuccino.test")
class RecargarFormularioEnviadoTest(FormulariosDePreadopcion, TestCase):
    """"Recibimos tu formulario" era la respuesta al POST: recargarla lo mandaba otra vez. El
    13/12/2026 una persona recargó, las fotos viajaron vacías y leyó "No pudimos recibir tu
    formulario" 46 segundos después de que el suyo entrara. Con el navegador de verdad, en
    jstests/formulario.spec.js."""

    ENVIO = re.compile(r'var envio = "(\w+)";')

    def test_el_envio_redirige_sin_nada_privado_en_la_direccion(self):

        for url in self.forms:
            with self.subTest(url=url):
                response = self.enviar(url, follow=False)

                self.assertRedirects(response, "/pre-adopcion/enviado/", fetch_redirect_response=False)
                cookie = response.cookies[adoption.COOKIE_ENVIADO]
                self.assertTrue(cookie["httponly"])
                self.assertEqual((cookie["samesite"], cookie["path"]), ("Lax", "/pre-adopcion/enviado/"))

    def test_la_cookie_viaja_solo_por_https_como_la_de_la_sesion(self):

        with override_settings(SESSION_COOKIE_SECURE=True):
            response = self.enviar("/pre-adopcion/", follow=False)
        self.assertTrue(response.cookies[adoption.COOKIE_ENVIADO]["secure"])

    def test_recargar_muestra_lo_mismo_y_no_manda_nada(self):

        for url, nombre in (("/pre-adopcion/", "Michi"), ("/pre-adopcion/perros/", "Firulais")):
            with self.subTest(url=url):
                primera = self.enviar(url).content.decode()
                formularios, mails = EstadoFormulario.objects.count(), len(mail.outbox)

                for _ in range(3):
                    response = self.client.get("/pre-adopcion/enviado/")
                    pagina = self.assertScriptValido(response)
                    self.assertIn("para adoptar a <b>{}</b>".format(nombre), pagina)
                    self.assertIn("Recibido, gracias", pagina)
                    self.assertIn("Postularme a otro animal", pagina)
                    self.assertIn("no-store", response["Cache-Control"])
                    #el mismo envío: el script no vuelve a borrar lo que haya en el navegador
                    self.assertEqual(self.ENVIO.search(pagina).group(1), self.ENVIO.search(primera).group(1))

                self.assertEqual(EstadoFormulario.objects.count(), formularios)
                self.assertEqual(len(mail.outbox), mails)

        self.assertEqual({p.especie: p.n for p in PasoFormulario.objects.filter(paso="enviado")}, {"G": 1, "P": 1})
        self.assertFalse(PasoFormulario.objects.exclude(paso="enviado").exists())

    def test_cada_envio_borra_las_respuestas_del_suyo(self):

        envios = {self.ENVIO.search(self.enviar("/pre-adopcion/").content.decode()).group(1) for _ in range(2)}
        self.assertEqual(len(envios), 2)

    def test_sin_un_envio_va_a_la_portada(self):
        """Ni "Recibimos" ni "No pudimos": no hay ningún envío del que hablar."""

        self.assertRedirects(self.client.get("/pre-adopcion/enviado/"), "/", fetch_redirect_response=False)

        self.enviar("/pre-adopcion/")
        self.client.cookies[adoption.COOKIE_ENVIADO] = "gato.1.abc:otra:firma"
        self.assertRedirects(self.client.get("/pre-adopcion/enviado/"), "/", fetch_redirect_response=False)

    def test_si_el_formulario_ya_no_existe_sigue_diciendo_que_llego(self):

        self.enviar("/pre-adopcion/")
        EstadoFormulario.objects.all().delete()

        pagina = self.client.get("/pre-adopcion/enviado/").content.decode()
        self.assertIn("Recibimos tu formulario", pagina)
        self.assertNotIn("Postularme a otro animal", pagina)

    def test_un_bot_recibe_la_misma_respuesta_que_una_persona(self):

        bot = self.enviar("/pre-adopcion/", follow=False, **{adoption.HONEYPOT_FIELD: "https://spam.example"})
        persona = self.enviar("/pre-adopcion/", follow=False)

        self.assertEqual((bot.status_code, bot["Location"]), (persona.status_code, persona["Location"]))
        self.assertEqual(set(bot.cookies), set(persona.cookies))

    def test_solo_se_lee(self):

        self.assertEqual(self.client.post("/pre-adopcion/enviado/").status_code, 405)


class TemplateSinLimiteTest(TestCase):
    """Si alguna vista nueva se olvida del límite, el script tiene que seguir compilando."""

    def test_sin_form_max_bytes_el_chequeo_queda_desactivado_y_no_rompe(self):

        request = RequestFactory().post("/pre-adopcion/")
        request.user = AnonymousUser()

        pagina = render_to_string(
            "adoption/preadoption.html",
            {"is_post": True, "success": True, "form": None},
            request=request,
        )

        self.assertNotIn("total > )", pagina)
        self.assertEqual(LIMITE.search(pagina).group(1), "Infinity")
        self.assertIn("clearForm();", pagina)
