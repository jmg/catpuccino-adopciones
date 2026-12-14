"""Tests de las columnas calculadas del admin de Django.

Son las que arman los listados que el equipo abre todos los días. Si una tira
excepción con una fila, no se rompe esa celda: no abre el listado entero.
"""
from django.contrib.admin.sites import AdminSite
from django.test import TestCase

from catus.admin import AnimalAdmin, EstadoFormularioAdmin
from catus.models import Animal, EstadoFormulario
from catus.tests.factories import make_animal, make_estado_formulario, make_user


class AnimalAdminTest(TestCase):

    def setUp(self):
        self.admin = AnimalAdmin(Animal, AdminSite())

    def test_las_columnas_andan_con_un_animal_normal(self):

        animal = make_animal(cargado_por=make_user(instagram="catpuccino"))

        self.assertIn("catpuccino", self.admin.usuario(animal))
        self.assertIn("Generar Imagen", self.admin.utilidades(animal))

    def test_las_columnas_andan_sin_rescatista(self):
        """Al dar de baja a un rescatista sus animales quedan con cargado_por en NULL."""

        animal = make_animal(cargado_por=None)

        self.assertEqual(self.admin.usuario(animal), " ()")
        self.assertIn("Generar Imagen", self.admin.utilidades(animal))

    def test_sin_rescatista_no_ofrece_acciones_sobre_el_rescatista(self):

        animal = make_animal(cargado_por=None)

        utilidades = self.admin.utilidades(animal)

        self.assertNotIn("settingslogin", utilidades)
        self.assertNotIn("preguntaradopcion", utilidades)

    def test_el_link_de_instagram_sin_publicar(self):

        animal = make_animal(instagram_media_url=None)

        self.assertEqual(self.admin.ig_link(animal), "")


class EstadoFormularioAdminTest(TestCase):

    def setUp(self):
        self.admin = EstadoFormularioAdmin(EstadoFormulario, AdminSite())

    def test_muestra_el_rescatista_del_animal(self):

        animal = make_animal(cargado_por=make_user(instagram="catpuccino"))
        estado = make_estado_formulario(animal=animal)

        self.assertIn("catpuccino", self.admin.animal_cargado_por(estado))

    def test_anda_con_un_formulario_sin_animal(self):
        """Al borrar un animal, los formularios de sus candidatos quedan con gato en NULL."""

        estado = make_estado_formulario(animal=None)

        self.assertEqual(self.admin.animal_cargado_por(estado), "")

    def test_anda_con_un_animal_sin_rescatista(self):

        estado = make_estado_formulario(animal=make_animal(cargado_por=None))

        self.assertEqual(self.admin.animal_cargado_por(estado), "")


class CatusUserAdminTest(TestCase):
    """CatusUser es el modelo de login: el admin no puede escribirle la contraseña."""

    def setUp(self):
        from catus.admin import CatusUserAdmin
        from catus.models import CatusUser

        self.admin = CatusUserAdmin(CatusUser, AdminSite())

    def test_la_contrasena_no_es_editable(self):
        """Un ModelAdmin común la mostraba como texto y la guardaba sin hashear."""

        self.assertIn("password", self.admin.get_readonly_fields(None))

    def test_el_formulario_no_expone_la_contrasena_como_campo(self):

        form = self.admin.get_form(None)

        self.assertNotIn("password", form.base_fields)

    def test_cuenta_los_animales_del_rescatista(self):

        user = make_user(instagram="catpuccino")
        make_animal(cargado_por=user)
        make_animal(cargado_por=user)
        make_animal(cargado_por=make_user(email="otra@catpuccino.test"))

        self.assertEqual(self.admin.animal_count(user), 2)


class AprobarAnimalesTest(TestCase):
    """La acción en lote del listado de animales."""

    def setUp(self):
        from catus.admin import AnimalAdmin

        self.admin = AnimalAdmin(Animal, AdminSite())
        self.request = None

    def aprobar(self, queryset):

        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory

        request = RequestFactory().post("/")
        request.session = {}
        request._messages = FallbackStorage(request)

        self.admin.aprobar_animales(request, queryset)

    def test_aprueba_los_seleccionados(self):

        make_animal(nombre="Uno", aprobado=False, cargado_por=make_user())

        self.aprobar(Animal.objects.all())

        self.assertTrue(Animal.objects.get(nombre="Uno").aprobado)

    def test_un_fallo_del_mail_no_corta_la_tanda(self):
        """Antes el mail de aviso explotaba y los siguientes quedaban sin aprobar.

        El mail se rompe a mano porque en LOCAL/TEST send_mail_aprobacion corta
        antes de salir a la red: sin el mock, el test pasaba igual sin el
        try/except del admin y no protegía nada.
        """

        from unittest import mock

        from catus.services.mail import MailService

        make_animal(nombre="Huérfano", aprobado=False, cargado_por=None)
        make_animal(nombre="Con dueño", aprobado=False, cargado_por=make_user())

        with mock.patch.object(MailService, "send_mail_aprobacion", side_effect=Exception("sendgrid caído")):
            self.aprobar(Animal.objects.all())

        self.assertTrue(Animal.objects.get(nombre="Huérfano").aprobado, "se perdió la aprobación porque falló el mail")
        self.assertTrue(Animal.objects.get(nombre="Con dueño").aprobado, "se perdió la aprobación porque falló el mail")

    def test_no_reprocesa_los_ya_aprobados(self):

        make_animal(nombre="Ya estaba", aprobado=True, cargado_por=make_user())

        self.aprobar(Animal.objects.all())

        self.assertTrue(Animal.objects.get(nombre="Ya estaba").aprobado)


class ListadoEditableTest(TestCase):
    """El listado de animales se edita ahí mismo, y "Guardar" manda todas las filas como se
    veían al abrirlo. Lo que cambió mientras tanto (un posteo, una adopción) no se pisa."""

    def setUp(self):

        from django.urls import reverse

        self.client.force_login(make_user(email="equipo@catpuccino.test", is_staff=True, is_superuser=True))
        self.url = reverse("admin:catus_animal_changelist")
        self.animal = make_animal(nombre="Ruffino", aprobado=True, cargado_por=make_user())
        self.otro = make_animal(nombre="Willy", aprobado=True, cargado_por=make_user(email="otra@catpuccino.test"))

    def abrir(self):
        """Los campos de la página tal como los mandaría el navegador sin tocar nada."""

        from html.parser import HTMLParser

        class Campos(HTMLParser):

            def __init__(self):
                super().__init__()
                self.datos, self.select = {}, None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                nombre = attrs.get("name", "")
                if tag == "select":
                    self.select = nombre
                elif tag == "option" and "selected" in attrs and self.select:
                    self.datos[self.select] = attrs.get("value", "")
                elif tag == "input" and "form-" in nombre:
                    if attrs.get("type") != "checkbox" or "checked" in attrs:
                        self.datos[nombre] = attrs.get("value", "on")

        campos = Campos()
        campos.feed(self.client.get(self.url).content.decode())
        campos.datos["_save"] = "Guardar"
        campos.datos.pop("action", None)
        return campos.datos

    def fila(self, datos, animal):

        return next(clave[:-len("-id")] for clave, valor in datos.items()
                    if clave.startswith("form-") and clave.endswith("-id") and valor == str(animal.id))

    def test_guardar_no_pisa_lo_que_nadie_toco_en_la_pantalla(self):

        datos = self.abrir()
        Animal.objects.filter(id=self.animal.id).update(estado="A", instagram_publicado=True)
        datos[self.fila(datos, self.otro) + "-estado"] = "R"

        respuesta = self.client.post(self.url, datos)

        self.assertEqual(respuesta.status_code, 302)
        self.animal.refresh_from_db()
        self.otro.refresh_from_db()
        self.assertEqual((self.animal.estado, self.animal.instagram_publicado), ("A", True))
        self.assertEqual(self.otro.estado, "R")

    def test_en_la_misma_fila_escribe_solo_el_campo_que_se_cambio(self):

        datos = self.abrir()
        Animal.objects.filter(id=self.animal.id).update(estado="A")
        del datos[self.fila(datos, self.animal) + "-aprobado"]

        self.assertEqual(self.client.post(self.url, datos).status_code, 302)

        self.animal.refresh_from_db()
        self.assertEqual((self.animal.estado, self.animal.aprobado), ("A", False))

    def test_si_cambio_el_mismo_campo_lo_dice_y_no_guarda(self):

        datos = self.abrir()
        Animal.objects.filter(id=self.animal.id).update(estado="A")
        datos[self.fila(datos, self.animal) + "-estado"] = "R"

        respuesta = self.client.post(self.url, datos)

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Cambió mientras tenías el listado abierto: ahora está en &quot;Adoptado&quot;")
        self.animal.refresh_from_db()
        self.assertEqual(self.animal.estado, "A")

        #como dice el aviso: dejándolo como se veía, el resto se guarda
        datos[self.fila(datos, self.animal) + "-estado"] = "D"
        datos[self.fila(datos, self.otro) + "-estado"] = "R"
        self.assertEqual(self.client.post(self.url, datos).status_code, 302)
        self.animal.refresh_from_db()
        self.otro.refresh_from_db()
        self.assertEqual((self.animal.estado, self.otro.estado), ("A", "R"))

    def test_si_los_dos_hicieron_el_mismo_cambio_no_hay_nada_que_avisar(self):

        datos = self.abrir()
        Animal.objects.filter(id=self.animal.id).update(estado="A")
        datos[self.fila(datos, self.animal) + "-estado"] = "A"

        self.assertEqual(self.client.post(self.url, datos).status_code, 302)

    def test_una_pagina_vieja_sin_los_valores_que_mostro_no_pisa(self):
        """La que estaba abierta durante el deploy."""

        datos = {clave: valor for clave, valor in self.abrir().items() if not clave.startswith("initial-")}
        self.assertEqual(self.client.post(self.url, datos).status_code, 302)

        Animal.objects.filter(id=self.animal.id).update(instagram_publicado=True)
        respuesta = self.client.post(self.url, datos)

        self.assertContains(respuesta, "Esta página quedó vieja")
        self.animal.refresh_from_db()
        self.assertTrue(self.animal.instagram_publicado)

    def test_se_guarda_con_el_listado_mas_largo_que_muestra_el_admin(self):
        """"Mostrar todo" llega a 200 filas: son más campos que los 1000 que acepta Django."""

        Animal.objects.bulk_create([
            Animal(nombre="Animal {}".format(i), aprobado=True, instagram_publicado=True,
                   instagram_listo_para_publicar=True) for i in range(198)])
        self.url += "?all="
        datos = self.abrir()
        self.assertEqual(datos["form-TOTAL_FORMS"], "200")
        datos[self.fila(datos, self.otro) + "-estado"] = "R"
        datos["_selected_action"] = list(Animal.objects.values_list("id", flat=True))

        self.assertEqual(self.client.post(self.url, datos).status_code, 302)

        self.otro.refresh_from_db()
        self.assertEqual(self.otro.estado, "R")

    def test_aprobar_con_el_tilde_sigue_contando_como_una_persona(self):

        nuevo = make_animal(nombre="Nuevo", aprobado=False, cargado_por=make_user(email="nueva@catpuccino.test"))
        datos = self.abrir()
        datos[self.fila(datos, nuevo) + "-aprobado"] = "on"

        self.assertEqual(self.client.post(self.url, datos).status_code, 302)

        nuevo.refresh_from_db()
        self.assertTrue(nuevo.aprobado)
        self.assertTrue(nuevo.aprobado_por_persona)
