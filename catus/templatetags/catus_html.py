"""Filtros de template propios."""
from django import template
from django.utils.safestring import mark_safe

from catus.services.html_seguro import sanitizar_html

register = template.Library()


@register.filter(name="html_seguro")
def html_seguro(valor):
    """Muestra texto enriquecido escrito por un usuario sin dejar pasar scripts.

    Reemplaza a |safe en la descripción del animal y en la del perfil: son campos
    con formato (negritas, listas, links) pero los escribe cualquiera que se
    registre, y se ven en páginas públicas.
    """

    return mark_safe(sanitizar_html(valor))


@register.filter(name="texto_para_meta")
def texto_para_meta(valor):
    """Texto enriquecido como una línea de texto plano de hasta ~160 caracteres, para una
    meta description. Sin |striptags: dejaba "&amp;" escrito en el resumen. El resultado no
    es seguro, el template lo escapa como a cualquier texto."""
    from catus.services.ficha import texto_para_meta as resumir

    return resumir(valor)


@register.filter(name="sizes_de_tarjeta")
def sizes_de_tarjeta(cols):
    """El atributo sizes de las fotos de la tarjeta según las columnas de la lista
    (services/fotos_chicas.py)."""
    from catus.services.fotos_chicas import sizes

    return sizes(cols)


@register.filter(name="srcset_de_tarjeta")
def srcset_de_tarjeta(imagen, cols):
    """Las copias chicas de una foto (AnimalImage) para la tarjeta, o "" si no tiene
    (services/fotos_chicas.py)."""
    from catus.services.fotos_chicas import srcset

    return srcset(imagen.image.name if imagen.image else "", cols)
