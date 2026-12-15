"""Copias chicas de las fotos, para las tarjetas (adoption/card.html).

La tarjeta muestra la foto en un cuadrado de unos 330 px en la compu y del ancho de la pantalla
en el celular, y se bajaba la foto guardada entera: 1200 a 2600 px, unos 160 KB cada una. Abrir
la portada en la compu eran unos 5 MB (auditoría del 2026-12-14). Ahora cada foto tiene copias
de 400 y 800 px de lado corto en gallery/gallery/chicas/, y la tarjeta se las ofrece al navegador
con srcset, que elige según el ancho de la tarjeta y la densidad de la pantalla.

- Lado corto, no ancho: la tarjeta es un cuadrado con object-fit: cover, así que el lado que
  llena el cuadrado es el corto. Por eso cada copia se declara en el srcset con su lado corto
  (`400w`): es lo que el navegador necesita para calcular la densidad. En una foto vertical es
  su ancho de verdad; en una apaisada, su alto.
- En la lista de cuatro columnas (la portada) la de 800 es la más grande: la tarjeta mide unos
  330 px en la compu y unos 380 en el celular, así que 800 es el doble de la pantalla. Con la
  original como opción, Chrome la elegía en los celulares de densidad 2,6 o más (casi todos), y
  el celular seguía bajando lo mismo. Medido sobre las 10 primeras fichas de producción el
  2026-12-15: 1615 KB con la original, 1111 con la de 800; en la compu, 2102 KB contra 443 con
  la de 400.
- En las tarjetas anchas (un rescatista con uno o dos animales, adoption/list.html) la
  original sigue siendo la última opción. Su lado corto no se sabe sin abrirla, y abrir 400
  fotos por visita sale caro: se declara 1200w, el lado corto al que optimize() deja las fotos
  (ImageService.LADO_CUADRADO_IG). Si solo existe la de 400 es que la original tiene 800 o
  menos: se declara 800w, y se ofrece también en la portada, que si no quedaría en 400.
- Una copia que falta no se ofrece: un srcset no vuelve al src cuando una opción da 404, y la
  foto se vería rota. Las fotos viejas sin copias siguen bajando la original.
- Generarlas nunca hace fallar la carga de un animal (ImageService.optimize). Las que ya
  estaban se generan con `manage.py fotos_chicas --aplicar`.
- La ficha del animal (/adoptar/…) sigue mostrando la original: ahí la foto se agranda.
"""
import logging
import os

from django.conf import settings
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

#lado corto de cada copia
TAMANOS = (400, 800)

#lo que se declara para la original en el srcset (ver arriba)
LADO_DE_LA_ORIGINAL = 1200

CALIDAD = 70

#el ancho de la tarjeta según cuántas columnas tiene la lista (utils.get_context_columns) y
#modern.css: .lista-animales de hasta 1320 px con 16 de margen, col-md-{cols}, y col-xl-3 con 4.
#Sin columnas es adoption/list.html, dentro de un col-lg-8 de un .container.
SIZES = {
    4: "(min-width: 1200px) 330px, (min-width: 768px) 34vw, 100vw",
    6: "(min-width: 1320px) 650px, (min-width: 768px) 50vw, 100vw",
    12: "(min-width: 1320px) 1290px, 100vw",
}
SIZES_SIN_COLUMNAS = "(min-width: 1200px) 730px, (min-width: 992px) 620px, 100vw"


def ruta(nombre, tamano):
    """gallery/<uuid>.jpeg -> gallery/chicas/<uuid>-400.jpeg (relativo a MEDIA_ROOT)."""

    carpeta, archivo = os.path.split(nombre)
    base = os.path.splitext(archivo)[0]
    return os.path.join(carpeta, "chicas", "{}-{}.jpeg".format(base, tamano))


def _absoluta(relativa):
    return os.path.join(settings.MEDIA_ROOT, relativa)


def _url(relativa):
    return settings.MEDIA_URL + relativa.replace(os.sep, "/")


def faltantes(nombre):
    """Los tamaños que esa foto debería tener y no tiene todavía. Abre la foto."""

    with Image.open(_absoluta(nombre)) as foto:
        lado_corto = min(ImageOps.exif_transpose(foto).size)
    return [t for t in TAMANOS if t < lado_corto and not os.path.exists(_absoluta(ruta(nombre, t)))]


def generar(nombre, tamanos=TAMANOS):
    """Escribe las copias que correspondan (las menores que su lado corto). Devuelve los bytes
    escritos. Puede levantar: quien la llama decide si eso lo frena."""

    escritos = 0
    with Image.open(_absoluta(nombre)) as abierta:
        #las fotos viejas, de antes de optimize(), pueden traer la rotación en el EXIF: el
        #navegador la aplica al mostrar la original, así que la copia tiene que venir rotada
        foto = ImageOps.exif_transpose(abierta).convert("RGB")

    for tamano in tamanos:
        ancho, alto = foto.size
        lado_corto = min(ancho, alto)
        if tamano >= lado_corto:
            continue
        escala = tamano / float(lado_corto)
        chica = foto.resize((max(1, round(ancho * escala)), max(1, round(alto * escala))), Image.LANCZOS)

        destino = _absoluta(ruta(nombre, tamano))
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        temporal = destino + ".tmp"
        chica.save(temporal, format="JPEG", quality=CALIDAD, optimize=True, progressive=True)
        #nunca un archivo a medio escribir con el nombre que la tarjeta ofrece
        os.replace(temporal, destino)
        escritos += os.path.getsize(destino)

    return escritos


def generar_sin_fallar(nombre):
    """Para la carga de un animal: si no se pudo, la tarjeta usa la original."""

    try:
        generar(nombre)
    except Exception as error:
        logger.warning("No se pudieron hacer las copias chicas de una foto: %s", type(error).__name__)


def borrar(nombre):

    for tamano in TAMANOS:
        try:
            os.remove(_absoluta(ruta(nombre, tamano)))
        except OSError:
            pass


def _columnas(cols):
    try:
        return int(cols)
    except (TypeError, ValueError):
        return None


def srcset(nombre, cols=None):
    """El srcset de la tarjeta, con las copias que existen, o "" si no hay ninguna. `cols`, las
    columnas de la lista (None en adoption/list.html)."""

    if not nombre:
        return ""

    opciones = [(tamano, ruta(nombre, tamano)) for tamano in TAMANOS]
    hay = [(tamano, relativa) for tamano, relativa in opciones if os.path.exists(_absoluta(relativa))]
    if not hay:
        return ""

    partes = ["{} {}w".format(_url(relativa), tamano) for tamano, relativa in hay]
    tiene_la_mayor = hay[-1][0] == TAMANOS[-1]
    if not (tiene_la_mayor and _columnas(cols) == 4):
        partes.append("{} {}w".format(_url(nombre), LADO_DE_LA_ORIGINAL if tiene_la_mayor else TAMANOS[-1]))
    return ", ".join(partes)


def sizes(cols):
    """El atributo sizes de la tarjeta según las columnas de la lista."""

    columnas = _columnas(cols)
    if columnas is None:
        return SIZES_SIN_COLUMNAS
    return SIZES.get(columnas, SIZES[4])
