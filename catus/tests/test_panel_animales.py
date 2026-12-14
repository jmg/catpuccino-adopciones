"""El panel de animales del equipo (catus/panel.py): todos los animales, con cuántos formularios de
pre-adopción tiene cada uno y cuántas veces se llamó a BuenAdoptante por él, con filtros y orden; y
los formularios en una subtabla paginada aparte.

Muestra nombre, celular y mail de quienes se postularon: lo primero que se mira es quién entra.
"""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from forms_builder.forms.models import FieldEntry, Form

from catus.models import ActividadBuenAdoptante, Animal, AnimalImage
from catus.services import panel_animales
from catus.services.buenadoptante import BuenAdoptanteService
from catus.tests.factories import make_animal, make_estado_formulario, make_field, make_form_entry, make_user

PANEL = reverse("panel:animales")


def subtabla(animal):
    return reverse("panel:formularios", args=[animal.id])


def make_actividad(formulario, intentos=1, tipo="adoption_request", **kwargs):

    kwargs.setdefault("animal", formulario.gato)
    numero = ActividadBuenAdoptante.objects.count()
    return ActividadBuenAdoptante.objects.create(
        estado_formulario=formulario, tipo=tipo, intentos=intentos, external_id="prueba-{}".format(numero), **kwargs)


class ConEquipo(TestCase):

    def setUp(self):
        self.equipo = make_user("equipo@catpuccino.test", is_staff=True, is_superuser=True)
        self.client.force_login(self.equipo)


class QuienEntraTest(TestCase):

    def setUp(self):
        self.animal = make_animal()
        self.urls = [PANEL, subtabla(self.animal)]

    def test_sin_entrar_al_admin_manda_a_su_login(self):

        for url in self.urls:
            respuesta = self.client.get(url)
            self.assertRedirects(respuesta, "{}?next={}".format(reverse("admin:login"), url), fetch_redirect_response=False)

    def test_no_hay_otra_ruta_que_lo_muestre_ni_que_cuente_la_del_admin(self):
        """La URL del admin es secreta. Una ruta pública que pidiera entrar al admin la contaría
        en la redirección, y los links que salen del panel, en el Referer."""

        for url in ("/panel/", "/panel/animales/", "/animales/panel/", "/animales/"):
            respuesta = self.client.get(url)
            self.assertNotIn(reverse("admin:index"), respuesta.get("Location", ""), url)

        self.client.force_login(make_user("equipo@catpuccino.test", is_staff=True, is_superuser=True))
        for url in self.urls:
            self.assertEqual(self.client.get(url)["Referrer-Policy"], "no-referrer")

    def test_el_link_viejo_del_admin_lleva_al_panel(self):

        viejo = reverse("admin:catus_animal_changelist") + "en-adopcion/"

        self.assertRedirects(self.client.get(viejo + "?o=-formularios"), PANEL + "?o=-formularios", fetch_redirect_response=False)

    def test_una_cuenta_de_rescatista_no_alcanza(self):
        """El registro del sitio es abierto: estar logueado no es un permiso."""

        self.client.force_login(make_user())

        for url in self.urls:
            self.assertEqual(self.client.get(url).status_code, 302)

    def test_una_cuenta_del_admin_necesita_ver_los_formularios(self):

        cuenta = make_user("ayuda@catpuccino.test", is_staff=True)
        cuenta.user_permissions.add(Permission.objects.get(codename="view_animal"))
        self.client.force_login(cuenta)

        for url in self.urls:
            self.assertEqual(self.client.get(url).status_code, 403)

        cuenta.user_permissions.add(Permission.objects.get(codename="view_estadoformulario"))

        for url in self.urls:
            self.assertEqual(self.client.get(url).status_code, 200)


class PanelTest(ConEquipo):

    def animales(self, **datos):
        return list(self.client.get(PANEL, datos).context["pagina"])

    def test_todos_del_mas_reciente_al_mas_viejo(self):
        """Pedido del 2026-12-14: Ruffino tenía 432 formularios y no aparecía, porque lo habían
        reservado y el panel mostraba solo los que estaban en adopción."""

        ahora = timezone.now()
        nuevo = make_animal("Nuevo", tipo="P", created_at=ahora)
        #republicarlo reinicia fecha_ingreso, pero no lo hace más nuevo
        viejo = make_animal("Viejo", created_at=ahora - timedelta(days=20), fecha_ingreso=ahora)
        otros = [make_animal("Otro", created_at=ahora - timedelta(days=30 + dias), **datos) for dias, datos in enumerate((
            {"estado": "R"}, {"estado": "A"}, {"estado": "E"}, {"aprobado": False}))]
        sin_fecha = make_animal("Sin fecha")
        Animal.objects.filter(id=sin_fecha.id).update(created_at=None, fecha_ingreso=None)

        self.assertEqual(self.animales(), [nuevo, viejo] + otros + [sin_fecha])

    def test_cuenta_los_formularios_de_preadopcion(self):

        con, sin = make_animal("Con"), make_animal("Sin")
        make_estado_formulario(con, tipo="A")
        make_estado_formulario(con, tipo="AP", estado="B")
        make_estado_formulario(con, tipo="T")

        self.assertEqual({a.id: a.formularios for a in self.animales()}, {con.id: 2, sin.id: 0})

    def test_la_foto_es_la_de_portada(self):

        animal = make_animal()
        AnimalImage.objects.create(animal=animal, image="gallery/segunda.jpeg")
        AnimalImage.objects.create(animal=animal, image="gallery/portada.jpeg", posicion=0)
        make_animal("Sin foto")

        respuesta = self.client.get(PANEL)

        self.assertContains(respuesta, 'src="/gallery/portada.jpeg"')
        self.assertNotContains(respuesta, 'src="/gallery/segunda.jpeg"')
        self.assertContains(respuesta, '<span class="sin-foto">Sin foto</span>', html=True)

    def test_la_foto_abre_todas_las_del_animal(self):
        """Tocar la foto las muestra en grande, la de portada primero. Un animal sin fotos no tiene
        qué abrir, y una fila sin archivo no puede romper la página."""

        animal = make_animal('Toby "el bueno"')
        for nombre, posicion in (("segunda", None), ("portada", 0), ("tercera", None)):
            AnimalImage.objects.create(animal=animal, image="gallery/{}.jpeg".format(nombre), posicion=posicion)
        AnimalImage.objects.create(animal=animal, image="")
        AnimalImage.objects.create(animal=make_animal("Una"), image="gallery/una.jpeg")
        AnimalImage.objects.create(animal=make_animal("Sin archivo"), image="")

        respuesta = self.client.get(PANEL)

        self.assertContains(respuesta, 'data-fotos="/gallery/portada.jpeg /gallery/segunda.jpeg /gallery/tercera.jpeg"')
        self.assertContains(respuesta, 'aria-label="Ver las 3 fotos de Toby &quot;el bueno&quot;"')
        self.assertContains(respuesta, 'aria-label="Ver la foto de Una"')
        self.assertContains(respuesta, 'class="ver-foto"', count=2)

    def test_pagina(self):

        for numero in range(panel_animales.ANIMALES_POR_PAGINA + 1):
            make_animal("Animal {}".format(numero))

        self.assertEqual(len(self.animales()), panel_animales.ANIMALES_POR_PAGINA)
        self.assertEqual([a.nombre for a in self.animales(p=2)], ["Animal 0"])
        #un número que no existe, o que no es un número, no rompe la página
        self.assertEqual([a.nombre for a in self.animales(p=99)], ["Animal 0"])
        self.assertEqual(len(self.animales(p="x")), panel_animales.ANIMALES_POR_PAGINA)

    def test_sin_rescatista_y_sin_animales(self):

        self.assertContains(self.client.get(PANEL), "Ningún animal coincide")
        make_animal(cargado_por=None)
        self.assertEqual(self.client.get(PANEL).status_code, 200)

    def test_las_consultas_no_crecen_con_los_animales(self):

        def consultas():
            with CaptureQueriesContext(connection) as capturadas:
                self.client.get(PANEL)
            return len(capturadas)

        make_estado_formulario(make_animal(cargado_por=make_user("uno@catpuccino.test")))
        con_uno = consultas()
        for numero in range(8):
            animal = make_animal(cargado_por=make_user("r{}@catpuccino.test".format(numero)))
            AnimalImage.objects.create(animal=animal, image="gallery/foto.jpeg")
            make_actividad(make_estado_formulario(animal))

        self.assertEqual(consultas(), con_uno)

    def test_se_llega_desde_el_inicio_y_desde_el_listado_de_animales(self):

        self.assertContains(self.client.get(reverse("admin:index")), PANEL)
        self.assertContains(self.client.get(reverse("admin:catus_animal_changelist")), PANEL)

    def test_el_listado_y_la_edicion_del_admin_siguen_andando(self):

        animal = make_animal()

        self.assertEqual(self.client.get(reverse("admin:catus_animal_change", args=[animal.id])).status_code, 200)


class FiltrosTest(ConEquipo):

    def nombres(self, **datos):
        return sorted(a.nombre for a in self.client.get(PANEL, datos).context["pagina"])

    def pestanas(self, **datos):
        return {p["titulo"]: p["cuenta"] for p in self.client.get(PANEL, datos).context["pestanas"]}

    def test_cada_animal_esta_en_una_sola_pestana(self):

        ahora = timezone.now()
        make_animal("Publicado")
        make_animal("Reservado", estado="R")
        make_animal("Adoptado", estado="A", fecha_adopcion=ahora)
        make_animal("Adoptado sin aprobar", estado="A", aprobado=False)
        make_animal("Expirado", estado="E")
        make_animal("Nuevo", aprobado=False)
        make_animal("Nuevo reservado", estado="R", aprobado=False)
        make_animal("Rechazado", estado="E", aprobado=False, no_publicar_el=ahora)
        #se lo volvió a publicar: la fecha queda puesta y no significa nada
        make_animal("Publicado igual", no_publicar_el=ahora)

        esperado = {
            "adopcion": ["Publicado", "Publicado igual"], "reservados": ["Reservado"],
            "adoptados": ["Adoptado", "Adoptado sin aprobar"], "expirados": ["Expirado"],
            "espera": ["Nuevo", "Nuevo reservado"], "no_publicados": ["Rechazado"],
        }
        for estado, nombres in esperado.items():
            with self.subTest(estado=estado):
                self.assertEqual(self.nombres(estado=estado), nombres)

        self.assertEqual(set(esperado), set(panel_animales.SITUACIONES))
        self.assertEqual(self.pestanas(), {"Todos": 9, "En adopción": 2, "Reservados": 1, "Adoptados": 2,
                                           "Expirados": 1, "Esperan aprobación": 2, "No publicados": 1})
        #la pestaña elegida no cambia lo que dicen las otras; los demás filtros, sí
        self.assertEqual(self.pestanas(estado="expirados")["Todos"], 9)
        self.assertEqual(self.pestanas(q="nuevo")["Todos"], 2)

    def test_los_desplegables(self):

        ahora = timezone.now()
        michi = make_animal("Michi", sexo="M", edad="3 meses", instagram_publicado=True, created_at=ahora)
        firulais = make_animal("Firulais", tipo="P", sexo="H", edad="4 años", created_at=ahora - timedelta(days=60))
        make_animal("Camada", sexo="A", edad="un misterio", created_at=ahora - timedelta(days=500))
        make_estado_formulario(michi, tipo="A")
        make_estado_formulario(firulais, tipo="AP", estado="B", fecha_ingreso=ahora - timedelta(days=20))
        make_estado_formulario(firulais, tipo="TP")

        esperado = {
            ("tipo", "G"): ["Camada", "Michi"], ("tipo", "P"): ["Firulais"],
            ("sexo", "M"): ["Camada", "Michi"], ("sexo", "H"): ["Camada", "Firulais"],
            ("edad", "cachorros"): ["Michi"], ("edad", "adultos"): ["Firulais"],
            ("formularios", "con"): ["Firulais", "Michi"], ("formularios", "sin"): ["Camada"],
            ("formularios", "semana"): ["Michi"], ("formularios", "bloqueados"): ["Firulais"],
            ("cargado", "7"): ["Michi"], ("cargado", "30"): ["Michi"], ("cargado", "90"): ["Firulais", "Michi"],
            ("cargado", "365"): ["Firulais", "Michi"], ("ig", "si"): ["Michi"], ("ig", "no"): ["Camada", "Firulais"],
        }
        for (clave, valor), nombres in esperado.items():
            with self.subTest(clave=clave, valor=valor):
                self.assertEqual(self.nombres(**{clave: valor}), nombres)

        self.assertEqual(set(esperado), {(clave, valor) for clave, (_t, valores) in panel_animales.OPCIONES.items() for valor in valores})
        self.assertEqual(self.nombres(tipo="G", formularios="con", edad="cachorros"), ["Michi"])

    def test_el_buscador(self):

        rescatista = make_user("rescates@catpuccino.test", instagram="rescates_ejemplo")
        ruffino = make_animal("Ruffino", tipo="P", zona="Villa Crespo", cargado_por=rescatista)
        make_animal("Mora", zona="Palermo", cargado_por=rescatista)
        make_animal("Toby", zona="Villa Luro")

        for buscar, nombres in (("ruff", ["Ruffino"]), ("villa", ["Ruffino", "Toby"]), ("villa crespo", ["Ruffino"]),
                                ("@rescates_ejemplo", ["Mora", "Ruffino"]), ("rescates@", ["Mora", "Ruffino"]),
                                ("rescates palermo", ["Mora"]), (str(ruffino.id), ["Ruffino"]), ("#{}".format(ruffino.id), ["Ruffino"]),
                                ("  ", ["Mora", "Ruffino", "Toby"]), ("%", []), ("9" * 70, [])):
            with self.subTest(buscar=buscar):
                self.assertEqual(self.nombres(q=buscar), nombres)

    def test_solo_los_de_un_rescatista(self):

        rescatista = make_user("rescates@catpuccino.test", instagram="rescates_ejemplo")
        make_animal("Ruffino", cargado_por=rescatista)
        make_animal("Toby", cargado_por=make_user("otra@catpuccino.test"))

        respuesta = self.client.get(PANEL, {"r": rescatista.id})

        self.assertEqual([a.nombre for a in respuesta.context["pagina"]], ["Ruffino"])
        self.assertContains(respuesta, "De @rescates_ejemplo")
        self.assertContains(self.client.get(PANEL), 'href="?r={}"'.format(rescatista.id))

    def test_lo_que_no_existe_se_ignora(self):

        make_animal("Toby")

        for datos in ({"estado": "D"}, {"tipo": "X"}, {"cargado": "1000000000000"}, {"formularios": "con,sin"},
                      {"r": "x"}, {"r": "²"}, {"r": "9" * 40}, {"r": "999999"}, {"o": "password"}, {"p": "x"}):
            with self.subTest(datos=datos):
                self.assertEqual(self.nombres(**datos), ["Toby"])

    def test_cada_link_conserva_lo_demas_y_vuelve_a_la_primera_pagina(self):

        filtros = panel_animales.Filtros({"estado": "reservados", "tipo": "P", "q": "a&b", "o": "-formularios", "p": "3"})

        self.assertEqual(filtros.url(), "?estado=reservados&q=a%26b&tipo=P&o=-formularios")
        self.assertEqual(filtros.url(estado="", p=2), "?q=a%26b&tipo=P&o=-formularios&p=2")
        self.assertEqual(filtros.sin_filtros(), "?estado=reservados&o=-formularios")
        self.assertEqual(filtros.columnas()["formularios"]["url"], "?estado=reservados&q=a%26b&tipo=P&o=formularios")
        self.assertEqual(panel_animales.Filtros({}).url(), "?")

    def test_lo_buscado_sale_escapado(self):

        respuesta = self.client.get(PANEL, {"q": "\"><script>alert(1)</script>"})

        self.assertNotContains(respuesta, "<script>alert")

    def test_dice_cuantos_llegaron_en_la_semana(self):

        animal = make_animal()
        make_estado_formulario(animal)
        make_estado_formulario(animal, fecha_ingreso=timezone.now() - timedelta(days=8))

        self.assertContains(self.client.get(PANEL), "<small>1 esta semana</small>", html=True)


class OrdenTest(ConEquipo):

    def setUp(self):

        super().setUp()
        ahora = timezone.now()
        #cada columna da un orden distinto
        self.mora = make_animal("Mora", created_at=ahora - timedelta(days=1))
        self.alma = make_animal("Alma", created_at=ahora - timedelta(days=2))
        self.toby = make_animal("Toby", created_at=ahora - timedelta(days=3))
        for animal, formularios, hace, intentos in ((self.alma, 1, 1, 9), (self.toby, 3, 5, 1)):
            for numero in range(formularios):
                formulario = make_estado_formulario(
                    animal, tipo="A", fecha_ingreso=ahora - timedelta(days=hace + numero))
                make_actividad(formulario, intentos=intentos, estado="OK")

    def nombres(self, orden):
        return [a.nombre for a in self.client.get(PANEL, {"o": orden}).context["pagina"]]

    def test_por_cada_columna_en_los_dos_sentidos(self):

        esperado = {
            "carga": ["Toby", "Alma", "Mora"], "-carga": ["Mora", "Alma", "Toby"],
            "nombre": ["Alma", "Mora", "Toby"], "-nombre": ["Toby", "Mora", "Alma"],
            "formularios": ["Mora", "Alma", "Toby"], "-formularios": ["Toby", "Alma", "Mora"],
            "aceptados": ["Mora", "Alma", "Toby"], "-aceptados": ["Toby", "Alma", "Mora"],
            #Mora y Toby empatan en cero: primero el más nuevo
            "reintentos": ["Mora", "Toby", "Alma"], "-reintentos": ["Alma", "Mora", "Toby"],
            #Mora no tiene formularios: va al final en los dos sentidos
            "ultimo": ["Toby", "Alma", "Mora"], "-ultimo": ["Alma", "Toby", "Mora"],
        }
        for orden, nombres in esperado.items():
            with self.subTest(orden=orden):
                self.assertEqual(self.nombres(orden), nombres)

        self.assertEqual({o.removeprefix("-") for o in esperado}, set(panel_animales.ORDENES))

    def test_las_cuentas_no_se_multiplican_entre_si(self):
        """Contar formularios y sumar envíos con dos joins daba 9 formularios para Toby."""

        make_actividad(self.toby.estadoformulario_set.first(), tipo="adoption", intentos=2, estado="OK")

        toby = self.client.get(PANEL, {"o": "-formularios"}).context["pagina"][0]

        self.assertEqual((toby.nombre, toby.formularios, toby.aceptados_ba, toby.reintentos_ba), ("Toby", 3, 4, 1))

    def test_un_orden_que_no_existe_es_el_de_siempre(self):

        for orden in ("", "-", "--carga", "cargado_por__password", "estado"):
            with self.subTest(orden=orden):
                self.assertEqual(self.nombres(orden), ["Mora", "Alma", "Toby"])

    def test_los_encabezados_dicen_por_cual_se_ordena_y_tocarlo_lo_invierte(self):

        respuesta = self.client.get(PANEL, {"o": "-formularios"})

        self.assertContains(respuesta, '<th scope="col" class="c-formularios" aria-sort="descending"><a href="?o=formularios">')
        self.assertContains(respuesta, '<th scope="col" class="c-ultimo"><a href="?o=-ultimo">Último formulario</a>', html=False)
        self.assertContains(respuesta, '<option value="-formularios" selected>Más formularios</option>', html=True)

    def test_ordena_todos_los_animales_y_no_solo_la_pagina(self):
        """Y con muchos empatados (cero formularios) ninguno se repite ni se pierde al pasar de
        página, que conserva el orden elegido."""

        for numero in range(panel_animales.ANIMALES_POR_PAGINA):
            make_animal("Animal {}".format(numero))

        primera = self.client.get(PANEL, {"o": "-formularios"})
        segunda = self.client.get(PANEL, {"o": "-formularios", "p": 2})

        self.assertEqual([a.nombre for a in primera.context["pagina"]][:2], ["Toby", "Alma"])
        self.assertContains(primera, 'href="?o=-formularios&amp;p=2"')
        ids = [a.id for r in (primera, segunda) for a in r.context["pagina"]]
        self.assertEqual(sorted(ids), sorted(Animal.objects.values_list("id", flat=True)))


class EnviosABuenAdoptanteTest(ConEquipo):
    """Los aceptados y los reintentos, por separado: con Ruffino el panel sumaba todo en "2197
    llamadas" y parecía que se había mandado cinco veces cada uno de sus 432 formularios."""

    def cuentas(self, fila):

        return fila.aceptados_ba, fila.reintentos_ba

    def test_separa_lo_que_entro_de_lo_que_hubo_que_repetir(self):

        animal, otro = make_animal("Uno"), make_animal("Otro")
        formulario = make_estado_formulario(animal)
        #entró a la cuarta, entró a la primera, y una adopción que entró a la segunda
        make_actividad(formulario, intentos=4, estado="OK")
        make_actividad(make_estado_formulario(animal), intentos=1, estado="OK")
        make_actividad(formulario, intentos=2, tipo="adoption", estado="OK")
        #todavía no entró: no está aceptado, pero ya se reintentó dos veces
        make_actividad(make_estado_formulario(animal), intentos=3, error="Timeout")
        #anotada y sin mandar
        make_actividad(formulario, intentos=0, tipo="adoption")

        respuesta = self.client.get(PANEL)

        self.assertEqual({a.id: self.cuentas(a) for a in respuesta.context["pagina"]}, {animal.id: (3, 6), otro.id: (0, 0)})
        self.assertContains(respuesta, '<td class="c-aceptados" data-titulo="Aceptados por BuenAdoptante">3</td>', html=True)
        self.assertContains(respuesta, '<td class="c-reintentos" data-titulo="Reintentos a BuenAdoptante">6</td>', html=True)
        self.assertNotContains(respuesta, "Llamadas")

    def test_no_cuenta_el_envio_que_no_se_pudo_armar(self):
        """Sin nombre o sin ningún contacto el envío se rechaza acá, antes de llamar, pero
        enviar() ya le había sumado el intento."""

        #sin respuestas no hay nombre ni contacto: lo rechaza enviar(), sin salir a la red
        formulario = make_estado_formulario(make_animal())
        rechazada = make_actividad(formulario, intentos=0)
        with mock.patch.object(BuenAdoptanteService, "_llamar") as llamar:
            self.assertFalse(BuenAdoptanteService().enviar(rechazada))
        llamar.assert_not_called()
        rechazada.refresh_from_db()
        self.assertEqual((rechazada.intentos, rechazada.estado), (1, "E"))

        for intentos, reintentos in ((1, 0), (2, 0), (4, 2)):
            with self.subTest(intentos=intentos):
                ActividadBuenAdoptante.objects.filter(id=rechazada.id).update(intentos=intentos)

                self.assertEqual([self.cuentas(a) for a in self.client.get(PANEL).context["pagina"]], [(0, reintentos)])
                self.assertEqual([self.cuentas(f) for f in self.client.get(subtabla(formulario.gato)).context["pagina"]], [(0, reintentos)])

    def test_la_subtabla_cuenta_solo_las_de_ese_animal(self):
        """Con un mismo formulario se puede adoptar más de un animal: la subtabla tiene que
        sumar lo mismo que la fila."""

        animal = make_animal()
        formulario = make_estado_formulario(animal)
        make_actividad(formulario, intentos=2, estado="OK")
        make_actividad(formulario, intentos=4, tipo="adoption", animal=make_animal("Hermano"), estado="OK")

        pagina = self.client.get(subtabla(animal)).context["pagina"]

        self.assertEqual([self.cuentas(f) for f in pagina], [(1, 1)])


class SubtablaTest(ConEquipo):

    def setUp(self):
        super().setUp()
        self.animal = make_animal()
        self.form = Form.objects.create(title="Pre Adopción")
        self.campos = {etiqueta: make_field(self.form, etiqueta) for etiqueta in ("Nombre y Apellido", "Celular", "Email")}

    def formulario(self, nombre="Ana Pérez", celular="11 5555-4444", mail="ana@ejemplo.test", **kwargs):

        entry = make_form_entry(self.form)
        for etiqueta, valor in (("Nombre y Apellido", nombre), ("Celular", celular), ("Email", mail)):
            FieldEntry.objects.create(entry=entry, field_id=self.campos[etiqueta].id, value=valor)
        return make_estado_formulario(kwargs.pop("animal", self.animal), form_entry=entry, **kwargs)

    def test_muestra_a_quien_se_postulo_y_el_link_al_formulario(self):

        self.formulario(hash="abc-123", estado="P")
        self.formulario(nombre="De otro animal", animal=make_animal("Otro"))

        respuesta = self.client.get(subtabla(self.animal))

        self.assertContains(respuesta, "Ana Pérez")
        self.assertContains(respuesta, "https://wa.me/5491155554444")
        self.assertContains(respuesta, "mailto:ana@ejemplo.test")
        self.assertContains(respuesta, "/formularios/abc-123/")
        self.assertContains(respuesta, 'title="En proceso de contacto con el candidato">En contacto</span>')
        self.assertNotContains(respuesta, "De otro animal")

    def test_lo_que_escribio_la_persona_sale_escapado_y_no_llega_a_un_link(self):

        self.formulario(nombre="<script>alert(1)</script>", celular="javascript:alert(2)", mail="\"><img src=x>@a")

        html = self.client.get(subtabla(self.animal)).content.decode()

        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("href=\"javascript", html)
        self.assertIn("&lt;script&gt;", html)

    def test_del_mas_nuevo_al_mas_viejo_y_paginada(self):

        ahora = timezone.now()
        total = panel_animales.FORMULARIOS_POR_PAGINA + 2
        for dias in range(total):
            self.formulario(nombre="Persona {}".format(dias), fecha_ingreso=ahora - timedelta(days=dias))

        primera = self.client.get(subtabla(self.animal))
        segunda = self.client.get(subtabla(self.animal), {"p": 2})

        self.assertEqual([f.persona for f in primera.context["pagina"]],
                         ["Persona {}".format(n) for n in range(panel_animales.FORMULARIOS_POR_PAGINA)])
        self.assertEqual([f.persona for f in segunda.context["pagina"]], ["Persona 10", "Persona 11"])
        self.assertContains(primera, 'data-pagina="2"')
        self.assertContains(segunda, "11 a 12 de 12")

    def test_anda_con_formularios_incompletos(self):
        """Los viejos pueden no tener respuestas, fecha ni nombre."""

        make_estado_formulario(self.animal, form_entry=None, fecha_ingreso=None)

        respuesta = self.client.get(subtabla(self.animal))

        self.assertContains(respuesta, "Sin nombre")
        self.assertContains(respuesta, "Sin fecha")

    def test_sin_formularios_lo_dice_y_un_animal_que_no_existe_es_404(self):

        self.assertContains(self.client.get(subtabla(self.animal)), "Todavía no recibió formularios")
        self.assertEqual(self.client.get(reverse("panel:formularios", args=[999999])).status_code, 404)

    def test_las_consultas_no_crecen_con_los_formularios(self):

        def consultas():
            with CaptureQueriesContext(connection) as capturadas:
                self.client.get(subtabla(self.animal))
            return len(capturadas)

        self.formulario()
        con_uno = consultas()
        for numero in range(7):
            make_actividad(self.formulario(nombre="Persona {}".format(numero)))

        self.assertEqual(consultas(), con_uno)
