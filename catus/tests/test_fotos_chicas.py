"""Las copias chicas de las fotos para las tarjetas (services/fotos_chicas.py).

Abrir la portada en la compu bajaba unos 5 MB: cada tarjeta, un cuadrado de unos 330 px, traía
la foto guardada entera, de 1200 a 2600 px (auditoría del 2026-12-14). Lo que no puede pasar:
ofrecer una copia que no existe (el srcset no vuelve al src y la foto se ve rota), copiar mal
rotada una foto vieja con EXIF, o que una copia que no sale haga fallar la carga de un animal.
"""
import os
import shutil
import tempfile
from io import BytesIO, StringIO
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from PIL import Image

from catus.services import fotos_chicas
from catus.services.images import ImageService
from catus.tests.factories import make_animal, make_animal_image, make_user


class FotosChicasTestCase(TestCase):

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def tamano(self, relativa):
        with Image.open(os.path.join(self.media, relativa)) as foto:
            return foto.size

    def existe(self, relativa):
        return os.path.exists(os.path.join(self.media, relativa))


class GenerarTest(FotosChicasTestCase):

    def test_copias_de_400_y_800_de_lado_corto(self):

        vertical = make_animal_image(size=(1200, 1600)).image.name
        apaisada = make_animal_image(size=(2000, 1000)).image.name

        fotos_chicas.generar(vertical)
        fotos_chicas.generar(apaisada)

        self.assertEqual(self.tamano(fotos_chicas.ruta(vertical, 400)), (400, 533))
        self.assertEqual(self.tamano(fotos_chicas.ruta(vertical, 800)), (800, 1067))
        #la tarjeta es un cuadrado: en una apaisada lo llena el alto
        self.assertEqual(self.tamano(fotos_chicas.ruta(apaisada, 400)), (800, 400))
        self.assertTrue(fotos_chicas.ruta(vertical, 400).startswith("gallery/chicas/"))

    def test_una_foto_chica_no_se_agranda(self):

        chica = make_animal_image(size=(600, 900)).image.name
        mini = make_animal_image(size=(300, 300)).image.name

        fotos_chicas.generar(chica)
        fotos_chicas.generar(mini)

        self.assertTrue(self.existe(fotos_chicas.ruta(chica, 400)))
        self.assertFalse(self.existe(fotos_chicas.ruta(chica, 800)))
        self.assertFalse(self.existe(fotos_chicas.ruta(mini, 400)))
        self.assertEqual(fotos_chicas.srcset(mini, 4), "")

    def test_una_foto_vieja_con_rotacion_en_el_exif_sale_derecha(self):
        """El navegador rota la original según el EXIF: la copia tiene que verse igual."""

        exif = Image.Exif()
        exif[0x0112] = 6  # rotar 90°
        crudo = BytesIO()
        Image.new("RGB", (1600, 1200), (90, 90, 90)).save(crudo, format="JPEG", exif=exif)
        imagen = make_animal_image()
        imagen.image.save("vieja.jpg", SimpleUploadedFile("vieja.jpg", crudo.getvalue()), save=True)

        fotos_chicas.generar(imagen.image.name)

        self.assertEqual(self.tamano(fotos_chicas.ruta(imagen.image.name, 400)), (400, 533))


class SrcsetTest(FotosChicasTestCase):

    def test_ofrece_solo_las_copias_que_existen_y_al_final_la_original(self):

        nombre = make_animal_image(size=(1200, 1600)).image.name
        self.assertEqual(fotos_chicas.srcset(nombre), "", "sin copias, la tarjeta usa la original")

        fotos_chicas.generar(nombre)
        chica, mediana = fotos_chicas.ruta(nombre, 400), fotos_chicas.ruta(nombre, 800)
        self.assertEqual(fotos_chicas.srcset(nombre, 6), "/{} 400w, /{} 800w, /{} 1200w".format(chica, mediana, nombre))
        self.assertEqual(fotos_chicas.srcset(nombre, ""), "/{} 400w, /{} 800w, /{} 1200w".format(chica, mediana, nombre))
        #en la portada la de 800 alcanza: con la original, el celular la elegía igual
        self.assertEqual(fotos_chicas.srcset(nombre, 4), "/{} 400w, /{} 800w".format(chica, mediana))

        os.remove(os.path.join(self.media, mediana))
        self.assertEqual(fotos_chicas.srcset(nombre, 4), "/{} 400w, /{} 800w".format(chica, nombre),
                         "una copia que falta no se ofrece, y la portada no se queda con la de 400")

    def test_sizes_segun_las_columnas(self):

        self.assertIn("330px", fotos_chicas.sizes(4))
        self.assertIn("50vw", fotos_chicas.sizes("6"))
        self.assertEqual(fotos_chicas.sizes(12), "(min-width: 1320px) 1290px, 100vw")
        self.assertEqual(fotos_chicas.sizes(""), fotos_chicas.SIZES_SIN_COLUMNAS)


class AlSubirTest(FotosChicasTestCase):

    def test_optimize_hace_las_copias_con_el_nombre_nuevo_y_borra_las_viejas(self):

        imagen = make_animal_image(size=(1600, 2400))
        viejo = imagen.image.name
        fotos_chicas.generar(viejo)

        ImageService().optimize(imagen.image, max_width=1200)

        self.assertNotEqual(imagen.image.name, viejo)
        self.assertTrue(self.existe(fotos_chicas.ruta(imagen.image.name, 400)))
        self.assertTrue(self.existe(fotos_chicas.ruta(imagen.image.name, 800)))
        self.assertFalse(self.existe(fotos_chicas.ruta(viejo, 400)))

    def test_si_las_copias_no_salen_la_foto_se_guarda_igual(self):

        imagen = make_animal_image(size=(1600, 2400))

        with mock.patch("catus.services.fotos_chicas.generar", side_effect=OSError("disco lleno")):
            ImageService().optimize(imagen.image, max_width=1200)

        self.assertTrue(self.existe(imagen.image.name))
        self.assertEqual(fotos_chicas.srcset(imagen.image.name, 4), "")


class TarjetaTest(FotosChicasTestCase):

    def test_la_portada_ofrece_las_copias_que_hay(self):

        rescatista = make_user()
        con = make_animal(nombre="ConCopias", cargado_por=rescatista)
        sin = make_animal(nombre="SinCopias", cargado_por=rescatista)
        make_animal(nombre="Tercero", cargado_por=rescatista)
        foto_con = make_animal_image(animal=con, size=(1200, 1600))
        foto_sin = make_animal_image(animal=sin, size=(1200, 1600))
        fotos_chicas.generar(foto_con.image.name)

        html = self.client.get("/").content.decode()

        self.assertIn('srcset="/{} 400w, /{} 800w"'.format(fotos_chicas.ruta(foto_con.image.name, 400),
                                                            fotos_chicas.ruta(foto_con.image.name, 800)), html)
        self.assertIn('sizes="{}"'.format(fotos_chicas.SIZES[4]), html)
        self.assertIn('src="/{}" alt="SinCopias"'.format(foto_sin.image.name), html)
        self.assertEqual(html.count("srcset="), 1)

    def test_la_lista_de_todos_los_animales_anda_sin_columnas(self):
        """/adopciones/ (adoption/list.html) no pasa `cols`, y la tarjeta lo usaba como argumento
        de un filtro: ahí una variable que no está no queda vacía, corta la página. Dio error 500
        desde la #1159 (15/12) hasta el arreglo del 16/12, y la linkean el mail de acuse del
        formulario y el de «ya tiene familia». Sin columnas, la tarjeta es ancha y la original
        sigue siendo la última opción."""

        animal = make_animal(nombre="EnLaLista", cargado_por=make_user())
        foto = make_animal_image(animal=animal, size=(1200, 1600))
        fotos_chicas.generar(foto.image.name)

        respuesta = self.client.get("/adopciones/")

        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        self.assertIn('srcset="/{} 400w, /{} 800w, /{} 1200w"'.format(
            fotos_chicas.ruta(foto.image.name, 400), fotos_chicas.ruta(foto.image.name, 800), foto.image.name), html)
        self.assertIn('sizes="{}"'.format(fotos_chicas.SIZES_SIN_COLUMNAS), html)


class ComandoTest(FotosChicasTestCase):

    def correr(self, *args):
        salida = StringIO()
        call_command("fotos_chicas", *args, stdout=salida)
        return salida.getvalue()

    def test_sin_aplicar_solo_cuenta_y_despues_no_repite(self):

        publicada = make_animal_image(animal=make_animal(nombre="Publicado"), size=(1200, 1600))
        sin_aprobar = make_animal_image(animal=make_animal(nombre="Esperando", aprobado=False), size=(1200, 1600))

        self.assertIn("Les faltaban: 1.", self.correr())
        self.assertFalse(self.existe(fotos_chicas.ruta(publicada.image.name, 400)))

        self.assertIn("Les faltaban: 1 (hechas: 1", self.correr("--aplicar"))
        self.assertTrue(self.existe(fotos_chicas.ruta(publicada.image.name, 800)))
        self.assertFalse(self.existe(fotos_chicas.ruta(sin_aprobar.image.name, 400)))

        self.assertIn("Ya tenían sus copias: 1. Les faltaban: 0", self.correr("--aplicar"))

    def test_un_archivo_que_no_esta_no_corta_la_corrida(self):

        perdida = make_animal_image(animal=make_animal(nombre="Perdida"), size=(1200, 1600))
        os.remove(os.path.join(self.media, perdida.image.name))
        make_animal_image(animal=make_animal(nombre="Bien"), size=(1200, 1600))

        self.assertIn("No se pudieron abrir: 1.", self.correr("--aplicar"))
