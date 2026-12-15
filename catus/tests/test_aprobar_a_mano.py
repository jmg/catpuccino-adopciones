"""Aprobar a un animal le arranca el mes (services/estados.py::publicar_desde_ahora).

expirar_animales saca del sitio a los que tienen fecha_ingreso de hace más de 30 días, y
fecha_ingreso era el día de la carga. La IA, al aprobar, la pasaba a ahora; una persona del
equipo no: un animal que había esperado un mes en la cola vencía a la mañana siguiente de
aprobarlo (auditoría del 2026-12-14). Se prueban los tres caminos de una persona: el botón de
la cola, la acción del admin y el tilde del listado.
"""
from datetime import timedelta
from io import StringIO

from django.contrib.admin.sites import AdminSite
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.management import call_command
from django.forms import modelform_factory
from django.test import RequestFactory, TestCase
from django.utils import timezone

from catus.admin import AnimalAdmin
from catus.models import Animal
from catus.tests.factories import make_animal, make_user
from catus.views.animal import AprobarView


def hace(dias):
    return timezone.now() - timedelta(days=dias)


class AprobarAManoTest(TestCase):

    def setUp(self):
        self.factory = RequestFactory()
        self.admin = AnimalAdmin(Animal, AdminSite())
        self.equipo = make_user(email="equipo@catpuccino.test", is_superuser=True, is_staff=True)
        #cargado hace 40 días y todavía en la cola
        self.animal = make_animal(nombre="Willy", aprobado=False, cargado_por=make_user(), fecha_ingreso=hace(40))

    def request(self, datos=None):
        request = self.factory.post("/", datos or {})
        request.user = self.equipo
        request.session = {}
        request._messages = FallbackStorage(request)
        return request

    def desde_la_cola(self):
        AprobarView.as_view()(self.request({"id": self.animal.id}))

    def con_la_accion_del_admin(self):
        self.admin.aprobar_animales(self.request(), Animal.objects.filter(id=self.animal.id))

    def con_el_tilde_del_listado(self, **datos):
        campos = ["aprobado"] + [campo for campo in datos if campo != "aprobado"]
        form = modelform_factory(Animal, fields=campos)({"aprobado": "on", **datos}, instance=self.animal)
        self.assertTrue(form.is_valid(), form.errors)
        self.admin.save_model(self.request(), form.save(commit=False), form, change=True)

    def test_aprobado_a_mano_no_vence_al_dia_siguiente(self):

        for camino in (self.desde_la_cola, self.con_la_accion_del_admin, self.con_el_tilde_del_listado):
            Animal.objects.filter(id=self.animal.id).update(aprobado=False, estado="D", fecha_ingreso=hace(40))
            self.animal.refresh_from_db()

            camino()
            call_command("expirar_animales", stdout=StringIO(), stderr=StringIO())

            self.animal.refresh_from_db()
            self.assertTrue(self.animal.aprobado, camino.__name__)
            self.assertGreater(self.animal.fecha_ingreso, hace(1), camino.__name__)
            self.assertEqual(self.animal.estado, "D", "{}: lo expiró al día siguiente".format(camino.__name__))

    def test_destildar_o_guardar_un_aprobado_no_le_cambia_el_mes(self):
        """Solo el paso de no aprobado a aprobado: guardar otra cosa de uno ya publicado no
        lo renueva, ni sacarle la aprobación."""

        Animal.objects.filter(id=self.animal.id).update(aprobado=True)
        self.animal.refresh_from_db()
        publicado = self.animal.fecha_ingreso

        self.desde_la_cola()
        self.con_la_accion_del_admin()
        form = modelform_factory(Animal, fields=["aprobado"])({}, instance=self.animal)
        self.assertTrue(form.is_valid(), form.errors)
        self.admin.save_model(self.request(), form.save(commit=False), form, change=True)

        self.animal.refresh_from_db()
        self.assertFalse(self.animal.aprobado)
        self.assertEqual(self.animal.fecha_ingreso, publicado)

    def test_si_en_el_admin_tambien_puso_la_fecha_queda_la_suya(self):

        suya = hace(5).replace(microsecond=0)

        self.con_el_tilde_del_listado(fecha_ingreso=timezone.localtime(suya).strftime("%Y-%m-%d %H:%M:%S"))

        self.animal.refresh_from_db()
        self.assertEqual(self.animal.fecha_ingreso, suya)
