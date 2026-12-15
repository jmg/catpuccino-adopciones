"""Hace las copias chicas de las fotos que ya estaban (services/fotos_chicas.py).

Las fotos nuevas las tienen desde que se suben (ImageService.optimize). Sin --aplicar solo
cuenta. Por defecto, las de los animales publicados en adopción o reservados, que son las que
muestran las tarjetas; --todas, las de todos. Se puede cortar y volver a correr: lo que ya
tiene sus copias se saltea.
"""
from django.core.management.base import BaseCommand

from catus.models import AnimalImage
from catus.services import fotos_chicas


class Command(BaseCommand):

    help = "Hace las copias de 400 y 800 px de las fotos para las tarjetas."

    def add_arguments(self, parser):

        parser.add_argument("--aplicar", action="store_true", help="Escribe las copias. Sin esto solo cuenta.")
        parser.add_argument("--todas", action="store_true", help="Las fotos de todos los animales.")

    def handle(self, *args, **options):

        fotos = AnimalImage.objects.exclude(image="").order_by("-id")
        if not options["todas"]:
            fotos = fotos.filter(animal__aprobado=True, animal__estado__in=("D", "R"))

        revisadas = al_dia = a_hacer = hechas = no_abren = 0
        escritos = 0
        for nombre in fotos.values_list("image", flat=True).iterator():
            revisadas += 1
            try:
                faltan = fotos_chicas.faltantes(nombre)
            except Exception:
                #el archivo no está, o no es una imagen que Pillow abra
                no_abren += 1
                continue

            if not faltan:
                al_dia += 1
                continue

            a_hacer += 1
            if options["aplicar"]:
                try:
                    escritos += fotos_chicas.generar(nombre, faltan)
                    hechas += 1
                except Exception:
                    no_abren += 1

        self.stdout.write(
            "Fotos revisadas: {}. Ya tenían sus copias: {}. Les faltaban: {}{}. No se pudieron abrir: {}.".format(
                revisadas, al_dia, a_hacer,
                " (hechas: {}, {} MB escritos)".format(hechas, round(escritos / 2 ** 20, 1)) if options["aplicar"] else "",
                no_abren,
            )
        )
