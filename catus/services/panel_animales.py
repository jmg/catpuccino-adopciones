"""El panel de animales del equipo (catus/panel.py): todos los del sitio, con su foto, cuántos
formularios de pre-adopción recibió cada uno y cuántos envíos le aceptó BuenAdoptante, con filtros,
buscador y orden; y los formularios de cada uno, paginados aparte.

Lo que muestra cada fila se busca para la página entera, con un número fijo de consultas.
"""
from datetime import timedelta
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Case, CharField, Count, Exists, F, Max, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.timesince import timesince

from forms_builder.forms.models import Field, FieldEntry

from catus.models import ActividadBuenAdoptante, Animal, AnimalImage, CatusUser, EstadoFormulario
from catus.services.buenadoptante import TIPOS_PREADOPCION, suma_de_aceptados, suma_de_reintentos
from catus.services.contacto import link_de_whatsapp, mail_valido

ANIMALES_POR_PAGINA = 20
FORMULARIOS_POR_PAGINA = 10

#en qué está cada animal: el plural para la pestaña y el singular para la fila. Cada uno está en
#una sola (ver _situacion), así las pestañas suman el total
SITUACIONES = {
    "adopcion": ("En adopción", "En adopción"),
    "reservados": ("Reservados", "Reservado"),
    "adoptados": ("Adoptados", "Adoptado"),
    "expirados": ("Expirados", "Expirado"),
    "espera": ("Esperan aprobación", "Espera aprobación"),
    "no_publicados": ("No publicados", "No se publicó"),
}

#los desplegables: {parámetro: (título, {valor: texto})}. Lo que hace cada uno está en _condicion
OPCIONES = {
    "tipo": ("Especie", {"G": "Gatos", "P": "Perros"}),
    "sexo": ("Sexo", {"M": "Machos", "H": "Hembras"}),
    "edad": ("Edad", {"cachorros": "Cachorros", "adultos": "Adultos"}),
    "formularios": ("Formularios", {"con": "Con formularios", "sin": "Sin formularios",
                                    "semana": "Recibió esta semana", "bloqueados": "Con alguien bloqueado"}),
    "cargado": ("Cargado", {"7": "Últimos 7 días", "30": "Últimos 30 días", "90": "Últimos 3 meses",
                            "365": "Último año"}),
    "ig": ("Instagram", {"si": "Publicado", "no": "Sin publicar"}),
}

#por qué se puede ordenar: el valor de ?o=, que con un "-" adelante es de mayor a menor. La
#columna, el título, y los dos sentidos como los dice el desplegable del celular
ORDENES = {
    "nombre": ("nombre", "Animal", "Nombre, de la A a la Z", "Nombre, de la Z a la A"),
    "carga": ("created_at", "Cargado", "Cargados hace más tiempo", "Cargados más recientemente"),
    "formularios": ("formularios", "Formularios", "Menos formularios", "Más formularios"),
    "ultimo": ("ultimo_formulario", "Último formulario", "Último formulario, el más viejo primero",
               "Último formulario, el más nuevo primero"),
    "aceptados": ("aceptados_ba", "Aceptados por BuenAdoptante", "Menos aceptados por BuenAdoptante",
                  "Más aceptados por BuenAdoptante"),
    "reintentos": ("reintentos_ba", "Reintentos", "Menos reintentos a BuenAdoptante",
                   "Más reintentos a BuenAdoptante"),
}
ORDEN_POR_DEFECTO = "-carga"

#lo que se muestra de las respuestas, por la etiqueta de la pregunta (en minúsculas)
NOMBRE, CELULAR, EMAIL = "nombre y apellido", "celular", "email"

#el celular y el mail los escribe cualquiera: uno larguísimo no puede estirar la tabla
MAX_LARGO = 80

#los estados de un formulario que no entran en una etiqueta
ESTADOS_CORTOS = {"P": "En contacto", "B": "Bloqueado"}

#dónde busca el buscador, además del número de animal
BUSCA_EN = ("nombre", "zona", "cargado_por__instagram", "cargado_por__email", "cargado_por__first_name",
            "cargado_por__last_name", "cargado_por__handle")


class Filtros:
    """Lo que se eligió en la página, leído de la URL. Lo que no existe se ignora, y url() arma
    el link de cada pestaña, encabezado o página conservando el resto."""

    def __init__(self, datos):

        self.buscar = (datos.get("q") or "").strip()[:MAX_LARGO]
        self.estado = datos.get("estado") if datos.get("estado") in SITUACIONES else ""
        self.orden = self._orden(datos.get("o"))
        self.elegidos = {clave: datos.get(clave) for clave, (_titulo, valores) in OPCIONES.items()
                         if datos.get(clave) in valores}
        rescatista = datos.get("r") or ""
        #los dígitos raros ("²") pasan isdigit() y no int(); y un número enorme no entra en la columna
        valido = rescatista.isascii() and rescatista.isdigit() and len(rescatista) <= 9
        self.rescatista = CatusUser.objects.filter(id=rescatista).first() if valido else None

    def _orden(self, orden):

        orden = orden or ""
        return orden if orden.removeprefix("-") in ORDENES else ORDEN_POR_DEFECTO

    def activos(self):
        """Cuántos hay puestos, sin contar la pestaña ni el orden."""

        return len(self.elegidos) + bool(self.buscar) + bool(self.rescatista)

    def url(self, **cambios):
        """El ?… con esos cambios. Cambiar cualquier cosa vuelve a la primera página."""

        datos = {
            "estado": self.estado, "q": self.buscar, **self.elegidos,
            "r": self.rescatista.id if self.rescatista else "",
            "o": self.orden if self.orden != ORDEN_POR_DEFECTO else "", **cambios,
        }
        return "?" + urlencode({clave: valor for clave, valor in datos.items() if valor})

    def sin_filtros(self):

        return self.url(q="", r="", **dict.fromkeys(OPCIONES, ""))

    def url_sin_rescatista(self):

        return self.url(r="")

    def desplegables(self):
        """[(parámetro, título, [(valor, texto)], el elegido)]"""

        return [(clave, titulo, list(valores.items()), self.elegidos.get(clave, ""))
                for clave, (titulo, valores) in OPCIONES.items()]

    def columnas(self):
        """Los encabezados: {clave: {titulo, sentido, url}}. Tocar el que ya ordena lo invierte;
        los otros arrancan por lo que más se busca (los números y las fechas, de mayor a menor)."""

        actual, descendente = self.orden.removeprefix("-"), self.orden.startswith("-")

        encabezados = {}
        for clave, (_columna, titulo, _asc, _desc) in ORDENES.items():
            if clave == actual:
                sentido = "descending" if descendente else "ascending"
                siguiente = clave if descendente else "-" + clave
            else:
                sentido = ""
                siguiente = clave if clave == "nombre" else "-" + clave
            encabezados[clave] = {"titulo": titulo, "sentido": sentido, "url": self.url(o=siguiente)}
        return encabezados

    def ordenes(self):
        """[(?o=, texto)] del desplegable del celular, donde no hay encabezados para tocar."""

        lista = []
        for clave, (_columna, _titulo, ascendente, descendente) in ORDENES.items():
            pares = [("-" + clave, descendente), (clave, ascendente)]
            lista += reversed(pares) if clave == "nombre" else pares
        #el de siempre, primero
        return sorted(lista, key=lambda opcion: opcion[0] != ORDEN_POR_DEFECTO)

    def pestanas(self, cuentas):
        """Todos y cada situación, con cuántos animales da con los demás filtros puestos."""

        todas = [{"titulo": "Todos", "cuenta": sum(cuentas.values()), "url": self.url(estado=""),
                  "elegida": not self.estado}]
        return todas + [
            {"titulo": plural, "cuenta": cuentas.get(clave, 0), "url": self.url(estado=clave),
             "elegida": self.estado == clave}
            for clave, (plural, _singular) in SITUACIONES.items()
        ]


def _situacion():
    """En qué está el animal, para filtrar, contar y mostrar con la misma cuenta. Un expirado que
    el equipo decidió no publicar es otra cosa (Animal.no_se_publico), y uno sin aprobar todavía
    no está en adopción ni reservado."""

    return Case(
        When(estado="A", then=Value("adoptados")),
        When(estado="E", aprobado=False, no_publicar_el__isnull=False, then=Value("no_publicados")),
        When(estado="E", then=Value("expirados")),
        When(aprobado=False, then=Value("espera")),
        When(estado="R", then=Value("reservados")),
        default=Value("adopcion"), output_field=CharField(),
    )


def _preadopcion(**filtros):
    return EstadoFormulario.objects.filter(tipo__in=TIPOS_PREADOPCION, **filtros)


def _condicion(clave, valor):
    """Lo que hace cada opción de los desplegables."""

    ahora = timezone.now()

    if clave == "tipo":
        return Q(tipo=valor)
    if clave == "sexo":
        #una camada con los dos cuenta para los dos, como en la portada
        return Q(sexo__in=(valor, "A"))
    if clave == "edad":
        return Q(edad_en_meses__lt=12) if valor == "cachorros" else Q(edad_en_meses__gte=12)
    if clave == "cargado":
        return Q(created_at__gte=ahora - timedelta(days=int(valor)))
    if clave == "ig":
        return Q(instagram_publicado=valor == "si")

    suyos = {
        "semana": _preadopcion(fecha_ingreso__gte=ahora - timedelta(days=7)),
        "bloqueados": _preadopcion(estado="B"),
    }.get(valor, _preadopcion())
    tiene = Exists(suyos.filter(gato=OuterRef("pk")))
    return ~tiene if valor == "sin" else Q(tiene)


def _filtrados(filtros):
    """Los animales con todos los filtros puestos menos la pestaña."""

    animales = Animal.objects.annotate(situacion=_situacion())

    for palabra in filtros.buscar.split():
        palabra = palabra.lstrip("@#") or palabra
        encuentra = Q()
        for campo in BUSCA_EN:
            encuentra |= Q(**{campo + "__icontains": palabra})
        if palabra.isascii() and palabra.isdigit() and len(palabra) <= 9:
            encuentra |= Q(id=int(palabra))
        animales = animales.filter(encuentra)

    for clave, valor in filtros.elegidos.items():
        animales = animales.filter(_condicion(clave, valor))

    if filtros.rescatista:
        animales = animales.filter(cargado_por=filtros.rescatista)

    return animales


def _de_cada_animal(filas, campo, cuenta):
    """Una cuenta sobre las filas de otra tabla que apuntan a cada animal. Con subconsultas y no
    con joins: dos joins juntos multiplican las filas y las cuentas dan de más."""

    return Subquery(filas.filter(**{campo: OuterRef("pk")}).order_by().values(campo)
                    .annotate(cuenta=cuenta).values("cuenta"))


def cuentas_por_situacion(filtros):
    """{situación: cuántos animales}, sin mirar la pestaña elegida."""

    return dict(_filtrados(filtros).order_by().values_list("situacion").annotate(Count("id")))


def pagina_de_animales(filtros, numero):
    """Una página de animales, con `fotos`, `situacion_texto`, `formularios`, `nuevos` (los de la
    última semana), `ultimo_formulario`, `ultimo_hace`, `aceptados_ba` y `reintentos_ba` en cada
    uno. Un número de página que no existe da la más cercana."""

    columna = F(ORDENES[filtros.orden.removeprefix("-")][0])

    animales = _filtrados(filtros)
    if filtros.estado:
        animales = animales.filter(situacion=filtros.estado)

    animales = (
        animales.select_related("cargado_por")
        .annotate(
            formularios=Coalesce(_de_cada_animal(_preadopcion(), "gato", Count("id")), 0),
            ultimo_formulario=_de_cada_animal(_preadopcion(), "gato", Max("fecha_ingreso")),
            aceptados_ba=Coalesce(_de_cada_animal(ActividadBuenAdoptante.objects, "animal", suma_de_aceptados()), 0),
            reintentos_ba=Coalesce(_de_cada_animal(ActividadBuenAdoptante.objects, "animal", suma_de_reintentos()), 0),
        )
        #los que no tienen el dato van siempre al final, y los empates (muchos con cero
        #formularios) por lo más nuevo: sin un desempate fijo, uno podía salir en dos páginas
        .order_by(columna.desc(nulls_last=True) if filtros.orden.startswith("-") else columna.asc(nulls_last=True),
                  "-created_at", "-id")
    )
    pagina = Paginator(animales, ANIMALES_POR_PAGINA).get_page(numero)
    pagina.object_list = list(pagina.object_list)

    ids = [animal.id for animal in pagina.object_list]
    fotos = _fotos(ids)
    nuevos = dict(_preadopcion(gato__in=ids, fecha_ingreso__gte=timezone.now() - timedelta(days=7))
                  .values_list("gato").annotate(Count("id")))
    for animal in pagina.object_list:
        animal.fotos = fotos.get(animal.id, [])
        animal.nuevos = nuevos.get(animal.id, 0)
        animal.situacion_texto = SITUACIONES[animal.situacion][1]
        animal.ultimo_hace = hace(animal.ultimo_formulario)

    return pagina


def hace(fecha):
    """"hace 2 horas", con una sola unidad; "recién" si no pasó ni un minuto."""

    if fecha is None:
        return ""
    if timezone.now() - fecha < timedelta(minutes=1):
        return "recién"
    return "hace " + timesince(fecha, depth=1)


def _fotos(ids):
    """{id del animal: sus fotos}, la de portada primero, en el orden de Animal.get_images."""

    fotos = {}
    for foto in (AnimalImage.objects.filter(animal__in=ids)
                 .order_by(F("posicion").asc(nulls_last=True), "id")):
        #una fila sin archivo no tiene url, y pedírsela haría fallar la página entera
        if foto.image:
            fotos.setdefault(foto.animal_id, []).append(foto)
    return fotos


def pagina_de_formularios(animal, numero):
    """Una página de los formularios de pre-adopción de un animal, del más nuevo al más viejo,
    con `persona`, `celular`, `whatsapp`, `mail`, `hace`, `estado_texto`, `aceptados_ba` y
    `reintentos_ba` en cada uno."""

    formularios = (_preadopcion(gato=animal)
                   .order_by(F("fecha_ingreso").desc(nulls_last=True), "-id"))
    pagina = Paginator(formularios, FORMULARIOS_POR_PAGINA).get_page(numero)
    pagina.object_list = list(pagina.object_list)

    respuestas = _respuestas(pagina.object_list)
    #con un mismo formulario se puede adoptar más de un animal: acá van solo las de este, que
    #son las que suma su fila
    envios = {formulario: cuentas for formulario, *cuentas in
              ActividadBuenAdoptante.objects
              .filter(estado_formulario__in=[f.id for f in pagina.object_list], animal=animal)
              .values_list("estado_formulario_id").annotate(a=suma_de_aceptados(), r=suma_de_reintentos())}

    for formulario in pagina.object_list:
        respuesta = respuestas.get(formulario.form_entry_id, {})
        celular = respuesta.get(CELULAR, "")
        formulario.persona = (formulario.persona_nombre or respuesta.get(NOMBRE) or "Sin nombre")[:MAX_LARGO]
        formulario.celular = celular[:MAX_LARGO]
        formulario.whatsapp = link_de_whatsapp(celular)
        formulario.mail = mail_valido(respuesta.get(EMAIL))
        formulario.hace = hace(formulario.fecha_ingreso)
        formulario.estado_texto = ESTADOS_CORTOS.get(formulario.estado) or formulario.get_estado_display()
        formulario.aceptados_ba, formulario.reintentos_ba = envios.get(formulario.id, (0, 0))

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
