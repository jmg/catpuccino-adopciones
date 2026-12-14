"""El panel "Animales en adopción" del admin (AnimalAdmin.en_adopcion_view): los publicados, del
más reciente al más viejo o por lo que se elija, y los formularios de pre-adopción de cada uno.

Lo que muestra cada fila se busca para la página entera, con un número fijo de consultas.
"""
from django.core.paginator import Paginator
from django.db.models import Count, F, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce

from forms_builder.forms.models import Field, FieldEntry

from catus.models import ActividadBuenAdoptante, Animal, AnimalImage, EstadoFormulario
from catus.services.buenadoptante import TIPOS_PREADOPCION, suma_de_llamadas
from catus.services.contacto import link_de_whatsapp, mail_valido

ANIMALES_POR_PAGINA = 20
FORMULARIOS_POR_PAGINA = 10

#por qué se puede ordenar: el valor de ?o=, que con un "-" adelante es de mayor a menor. La
#columna, el título, y los dos sentidos como los dice el desplegable del celular
ORDENES = {
    "nombre": ("nombre", "Animal", "Nombre, de la A a la Z", "Nombre, de la Z a la A"),
    "carga": ("created_at", "Cargado", "Cargados hace más tiempo", "Cargados más recientemente"),
    "formularios": ("formularios", "Formularios", "Menos formularios", "Más formularios"),
    "ultimo": ("ultimo_formulario", "Último formulario", "Último formulario, el más viejo primero",
               "Último formulario, el más nuevo primero"),
    "llamadas": ("llamadas_ba", "Llamadas a BuenAdoptante", "Menos llamadas a BuenAdoptante",
                 "Más llamadas a BuenAdoptante"),
}
ORDEN_POR_DEFECTO = "-carga"

#lo que se muestra de las respuestas, por la etiqueta de la pregunta (en minúsculas)
NOMBRE, CELULAR, EMAIL = "nombre y apellido", "celular", "email"

#el celular y el mail los escribe cualquiera: uno larguísimo no puede estirar la tabla
MAX_LARGO = 80


def orden_valido(orden):
    """El ?o= si es uno de ORDENES, o el de siempre: lo más nuevo arriba."""

    orden = orden or ""
    return orden if orden.removeprefix("-") in ORDENES else ORDEN_POR_DEFECTO


def columnas(orden):
    """Los encabezados: {clave: {titulo, sentido, siguiente}}. `siguiente` es el ?o= de tocarlo:
    el sentido contrario si ya se ordena por esa, y si no el que más se busca (los números y
    las fechas, de mayor a menor)."""

    actual, descendente = orden.removeprefix("-"), orden.startswith("-")

    encabezados = {}
    for clave, (_columna, titulo, _asc, _desc) in ORDENES.items():
        if clave == actual:
            sentido = "descending" if descendente else "ascending"
            siguiente = clave if descendente else "-" + clave
        else:
            sentido = ""
            siguiente = clave if clave == "nombre" else "-" + clave
        encabezados[clave] = {"titulo": titulo, "sentido": sentido, "siguiente": siguiente}
    return encabezados


def opciones():
    """[(?o=, texto)] del desplegable del celular, donde no hay encabezados para tocar."""

    lista = []
    for clave, (_columna, _titulo, ascendente, descendente) in ORDENES.items():
        pares = [("-" + clave, descendente), (clave, ascendente)]
        lista += reversed(pares) if clave == "nombre" else pares
    #el de siempre, primero
    return sorted(lista, key=lambda opcion: opcion[0] != ORDEN_POR_DEFECTO)


def _de_cada_animal(filas, campo, cuenta):
    """Una cuenta sobre las filas de otra tabla que apuntan a cada animal. Con subconsultas y no
    con joins: dos joins juntos multiplican las filas y las cuentas dan de más."""

    return Subquery(filas.filter(**{campo: OuterRef("pk")}).order_by().values(campo)
                    .annotate(cuenta=cuenta).values("cuenta"))


def pagina_de_animales(numero, orden=ORDEN_POR_DEFECTO):
    """Una página de los animales que se ven en el sitio, con `foto`, `formularios`,
    `ultimo_formulario` y `llamadas_ba` en cada uno. Un número de página que no existe da la más
    cercana. `orden` sale de orden_valido()."""

    preadopcion = EstadoFormulario.objects.filter(tipo__in=TIPOS_PREADOPCION)
    columna = F(ORDENES[orden.removeprefix("-")][0])

    animales = (
        Animal.objects.filter(aprobado=True, estado="D").select_related("cargado_por")
        .annotate(
            formularios=Coalesce(_de_cada_animal(preadopcion, "gato", Count("id")), 0),
            ultimo_formulario=_de_cada_animal(preadopcion, "gato", Max("fecha_ingreso")),
            llamadas_ba=Coalesce(_de_cada_animal(ActividadBuenAdoptante.objects, "animal", suma_de_llamadas()), 0),
        )
        #los que no tienen el dato van siempre al final, y los empates (muchos con cero
        #formularios) por lo más nuevo: sin un desempate fijo, uno podía salir en dos páginas
        .order_by(columna.desc(nulls_last=True) if orden.startswith("-") else columna.asc(nulls_last=True),
                  "-created_at", "-id")
    )
    pagina = Paginator(animales, ANIMALES_POR_PAGINA).get_page(numero)
    pagina.object_list = list(pagina.object_list)

    fotos = _primera_foto([animal.id for animal in pagina.object_list])
    for animal in pagina.object_list:
        animal.foto = fotos.get(animal.id)

    return pagina


def _primera_foto(ids):
    """{id del animal: su foto de portada}, en el orden de Animal.get_images."""

    fotos = {}
    for foto in (AnimalImage.objects.filter(animal__in=ids)
                 .order_by(F("posicion").asc(nulls_last=True), "id")):
        fotos.setdefault(foto.animal_id, foto)
    return fotos


def pagina_de_formularios(animal, numero):
    """Una página de los formularios de pre-adopción de un animal, del más nuevo al más viejo,
    con `persona`, `celular`, `whatsapp`, `mail` y `llamadas_ba` en cada uno."""

    formularios = (EstadoFormulario.objects.filter(gato=animal, tipo__in=TIPOS_PREADOPCION)
                   .order_by(F("fecha_ingreso").desc(nulls_last=True), "-id"))
    pagina = Paginator(formularios, FORMULARIOS_POR_PAGINA).get_page(numero)
    pagina.object_list = list(pagina.object_list)

    respuestas = _respuestas(pagina.object_list)
    #con un mismo formulario se puede adoptar más de un animal: acá van solo las de este, que
    #son las que suma su fila
    pedidos = dict(ActividadBuenAdoptante.objects
                   .filter(estado_formulario__in=[f.id for f in pagina.object_list], animal=animal)
                   .values_list("estado_formulario_id").annotate(n=suma_de_llamadas()))

    for formulario in pagina.object_list:
        respuesta = respuestas.get(formulario.form_entry_id, {})
        celular = respuesta.get(CELULAR, "")
        formulario.persona = (formulario.persona_nombre or respuesta.get(NOMBRE) or "Sin nombre")[:MAX_LARGO]
        formulario.celular = celular[:MAX_LARGO]
        formulario.whatsapp = link_de_whatsapp(celular)
        formulario.mail = mail_valido(respuesta.get(EMAIL))
        formulario.llamadas_ba = pedidos.get(formulario.id, 0)

    return pagina


def _respuestas(formularios):
    """{id del FormEntry: {etiqueta: respuesta}} de las tres preguntas que se muestran."""

    entradas = [f.form_entry_id for f in formularios if f.form_entry_id]
    if not entradas:
        return {}

    etiquetas = {pk: label.strip().lower() for pk, label in Field.objects.filter(
        Q(label__iexact=NOMBRE) | Q(label__iexact=CELULAR) | Q(label__iexact=EMAIL)).values_list("id", "label")}

    respuestas = {}
    for entry_id, field_id, valor in (FieldEntry.objects.filter(entry_id__in=entradas, field_id__in=list(etiquetas))
                                      .order_by("id").values_list("entry_id", "field_id", "value")):
        if valor and valor.strip():
            respuestas.setdefault(entry_id, {}).setdefault(etiquetas[field_id], valor.strip())
    return respuestas
