"""¿Este animal ya lo publicó otra cuenta?

Lo motivó un caso de producción (2026-12-13). Ruffino (1621) lo publicó su rescatista a
las 11:48. A las 20:57 se registró otra cuenta y a las 21:00 cargó al mismo perro (1622)
con "Obtener datos desde Instagram": el mismo nombre, el texto del posteo y, de foto, una
captura de pantalla del posteo. La revisión automática vio un perro, la aprobó sola, y en
dos horas la copia juntó 166 formularios: los datos de los postulantes le llegaron por mail
a esa cuenta y la rescatista no los iba a ver nunca. DuplicadosService no lo podía ver:
compara sólo contra los animales de la misma cuenta, y las fotos byte a byte.

Son dos pasos, y el caro sólo corre si el barato encuentra algo:

1. Candidatos, sin IA (candidato()): animales de OTRA cuenta, del mismo tipo, en adopción
   o reservados, cargados ANTES que este en los últimos DIAS, con el mismo nombre (o casi:
   Rufino/Ruffino) o con buena parte del texto igual. Contra los 123 animales cargados en
   los 60 días anteriores al caso, sólo 2 tenían un candidato (uno era la copia de
   Ruffino): la llamada extra casi nunca se hace. "Antes" es lo que hace que la marca caiga
   en la copia y no en el original cuando su dueño lo edita.
2. La IA mira las fotos de los dos, con la misma revisión barata de ModeracionService
   (512 px, detail low). Con la de Ruffino contestó misma foto, captura de pantalla y mismo
   animal. Dos fichas de hermanos de camada dieron "no" y "no_se", y gatos parecidos de
   cuentas distintas, "no". Mandarlas grandes (detail high) costó ocho veces más y anduvo
   peor: no reconoció la foto adentro de la captura.

Como en el resto de la revisión, el modelo describe y el código decide (decidir()): misma
foto, o mismo animal "si", marca la publicación para revisar. Al modelo se le mandan sólo
las fotos, sin los nombres ni los textos: la decisión sale de lo que ve, y los dos textos
coinciden siempre (por eso son candidatos), así que mandarlos sólo lo empujaba a decir que
sí, y le daba a quien copia un lugar donde escribirle instrucciones. "no_se" no marca: los
hermanos se parecen muchísimo, y marcar de más le frena la publicación a alguien que
rescató un animal.

Una coincidencia no impide nada. Deja el animal en 'R', así no se auto-aprueba, no recibe
formularios hasta que lo apruebe una persona y no sale en Instagram, y al equipo le llega
el mail de siempre con el motivo y el link del otro. Dos cuentas pueden publicar al mismo
animal de buena fe (el rescatista y el hogar de tránsito): lo decide una persona. Al que
lo cargó no se le dice nada de la otra cuenta: el motivo sólo se ve en las pantallas y los
mails del equipo.

La marca no se va sola: si el dueño de la copia la edita (cambia la foto, el nombre o el
texto) y la nueva revisión da OK, la marca queda (ModeracionService.revisar_y_guardar). La
saca una persona del equipo al aprobarla, y desde ahí no se vuelve a buscar.

Lo que orquesta la llamada (cupos, errores, el veredicto 'E' si la comparación falla) está
en ModeracionService.revisar(); acá viven la búsqueda, el pedido y la política.
"""
import re
import unicodedata
from datetime import timedelta
from difflib import SequenceMatcher

from django.conf import settings
from django.db.models.functions import Substr
from django.utils import timezone

from catus.models import Animal
from catus.services.duplicados import normalizar


PROMPT = """Comparás fotos de dos publicaciones de adopción de un refugio de animales de Argentina.
NO decidís nada: solo describís lo que ves.

Te paso fotos de una publicación NUEVA y de una publicación ANTERIOR, cada foto precedida
por su etiqueta. Describí ÚNICAMENTE lo que se ve en las fotos.

Respondé únicamente un objeto JSON, sin markdown, con esta forma:
{"nueva": "...", "anterior": "...", "misma_foto": false, "captura_de_pantalla": false, "mismo_animal": "no_se", "marcas_que_coinciden": "...", "diferencias": "..."}

- "nueva" y "anterior": el animal de cada publicación en una frase: especie, color, manchas y
  cualquier marca que lo distinga.
- "misma_foto": true si alguna foto NUEVA es la misma fotografía que alguna ANTERIOR, aunque
  esté recortada, achicada, con otro marco o texto encima, o adentro de una captura de pantalla.
- "captura_de_pantalla": true si alguna foto NUEVA es una captura de la pantalla de un celular
  o de una red social (se ven botones, íconos, la hora, comentarios).
- "mismo_animal": "si" solo si se ve que es el mismo individuo por marcas que coinciden
  (manchas o dibujos en el mismo lugar, una oreja o un ojo particular). "no" si se ve que es
  otro animal. "no_se" si se parecen pero no se puede asegurar. Mismo color, misma raza o mismo
  tamaño NO alcanzan: los hermanos de camada se parecen muchísimo.
- "marcas_que_coinciden" y "diferencias": qué viste, en pocas palabras."""


#las formas en que el modelo dice que sí cuando no manda exactamente "si"
SI = {"si", "sí", "yes", "true"}

#cómo empieza el motivo de una marca de duplicado: es lo que la hace quedarse (es_marca)
MARCA = "Posible duplicado de otra cuenta"


def es_marca(motivo):
    """Si el motivo de una revisión es una marca de duplicado entre cuentas."""

    return isinstance(motivo, str) and motivo.startswith(MARCA)


class DuplicadosEntreCuentasService():

    #lo mismo que mira DuplicadosService para la misma cuenta
    DIAS = 90
    ESTADOS = ("D", "R")

    #los candidatos se buscan en cada alta y en cada re-revisión: una consulta, con tope.
    #En producción entran unos 60 animales por mes, así que 90 días son unos 200.
    MAX_ANIMALES = 500

    #del texto se compara el principio, de los dos lados, y ya recortado en la base
    MAX_CARACTERES_TEXTO = 3000

    #parte del texto en común: grupos de tres palabras seguidas que están en los dos,
    #sobre los que están en alguno (Jaccard). La copia de Ruffino dio 0,52 contra el
    #original, y ningún otro par de los 123 animales de la medición llegó a 0,3.
    UMBRAL_TEXTO = 0.3

    #con menos grupos que esto el texto es una línea ("Gatito en adopción, zona sur"),
    #que la comparten muchos sin ser el mismo animal
    MIN_GRUPOS_TEXTO = 8

    #nombres casi iguales (Rufino/Ruffino da 0,93). Sólo con nombres de 5 letras o más: en
    #los cortos una letra cambia el nombre (Lola/Lula)
    UMBRAL_NOMBRE = 0.85
    MIN_LARGO_NOMBRE_PARECIDO = 5

    #los nombres que no nombran a nadie no sirven para buscar
    NOMBRES_GENERICOS = {
        "gato", "gata", "gatito", "gatita", "gatitos", "gatitas", "michi", "michis",
        "perro", "perra", "perrito", "perrita", "perritos", "perritas", "cachorro",
        "cachorra", "cachorros", "cachorras", "sin nombre", "sinnombre", "bebe", "bebes",
    }

    #fotos por publicación que se mandan: las de la nueva y las del candidato
    MAX_FOTOS_NUEVA = 2
    MAX_FOTOS_ANTERIOR = 3

    def esta_activo(self):
        """Además de la revisión automática, que es la que lo llama: con
        "DUPLICADOS_ENTRE_CUENTAS_ACTIVO": "0" en la config se apaga sólo esto."""

        return bool(getattr(settings, "DUPLICADOS_ENTRE_CUENTAS_ACTIVO", True))

    def hay_que_mirar(self, animal):
        """Si a este animal le corresponde buscarle un original de otra cuenta.

        No, si una persona ya lo aprobó: decidió que estaba bien, y si es una publicación
        compartida de buena fe, cada edición del dueño lo volvía a marcar y a sacar de
        Instagram. Tampoco sin dueño (lo cargó el admin) ni sin fecha de alta.
        """

        return (
            self.esta_activo()
            and animal.cargado_por_id is not None
            and animal.created_at is not None
            and not animal.aprobado_por_persona
        )

    def candidato(self, animal):
        """El animal de otra cuenta que más se parece a este por nombre o texto, o None.

        Uno solo: la llamada se espera de forma sincrónica en el POST del alta, que corta a
        los 30 s, y en la medición nunca hubo más de uno.
        """

        if not self.hay_que_mirar(animal):
            return None

        desde = animal.created_at - timedelta(days=self.DIAS)

        otros = (
            Animal.objects
            .filter(
                tipo=animal.tipo, estado__in=self.ESTADOS,
                created_at__gte=desde, created_at__lt=animal.created_at,
                no_publicar_el__isnull=True,
            )
            .exclude(cargado_por_id=animal.cargado_por_id)
            .exclude(cargado_por__isnull=True)
            .exclude(id=animal.id)
            .annotate(_texto=Substr("datos", 1, self.MAX_CARACTERES_TEXTO))
            .only("id", "nombre", "tipo", "cargado_por_id", "created_at")
            .order_by("-created_at")[:self.MAX_ANIMALES]
        )

        nombre = self.clave_del_nombre(animal.nombre)
        grupos = self.grupos_de_palabras((animal.datos or "")[:self.MAX_CARACTERES_TEXTO])

        mejor, mejor_puntaje = None, 0.0

        for otro in otros:

            puntaje = self.parecido(nombre, grupos, otro)
            if puntaje > mejor_puntaje:
                mejor, mejor_puntaje = otro, puntaje

        return mejor

    def parecido(self, nombre, grupos, otro):
        """0 si no es candidato. Si lo es, un número para elegir al más parecido: el
        nombre igual pesa más que el casi igual, y el texto en común suma."""

        texto = self.jaccard(grupos, self.grupos_de_palabras(getattr(otro, "_texto", "") or ""))
        por_texto = texto >= self.UMBRAL_TEXTO

        puntaje_nombre = 0.0
        otro_nombre = self.clave_del_nombre(otro.nombre)

        if nombre and otro_nombre:
            if nombre == otro_nombre:
                puntaje_nombre = 2.0
            elif (
                min(len(nombre), len(otro_nombre)) >= self.MIN_LARGO_NOMBRE_PARECIDO
                and SequenceMatcher(None, nombre, otro_nombre).ratio() >= self.UMBRAL_NOMBRE
            ):
                puntaje_nombre = 1.0

        if not puntaje_nombre and not por_texto:
            return 0.0

        return puntaje_nombre + texto

    def clave_del_nombre(self, nombre):
        """El nombre para comparar: sin HTML, mayúsculas, tildes ni signos. "" si no
        identifica a nadie (vacío, muy corto o genérico)."""

        clave = self.sin_tildes(normalizar((nombre or "")[:80]))
        clave = " ".join(re.sub(r"[^a-z0-9 ]", " ", clave).split())

        if len(clave) < 3 or clave in self.NOMBRES_GENERICOS:
            return ""

        return clave

    def grupos_de_palabras(self, texto):
        """Los grupos de tres palabras seguidas del texto, para medir cuánto comparten
        dos textos aunque uno tenga una línea de más o los saltos de línea cambiados."""

        palabras = re.findall(r"[a-z0-9]+", self.sin_tildes(normalizar(texto)))
        grupos = {tuple(palabras[i:i + 3]) for i in range(len(palabras) - 2)}

        return grupos if len(grupos) >= self.MIN_GRUPOS_TEXTO else set()

    def jaccard(self, a, b):

        if not a or not b:
            return 0.0

        return len(a & b) / len(a | b)

    def sin_tildes(self, texto):

        descompuesto = unicodedata.normalize("NFKD", texto or "")
        return "".join(c for c in descompuesto if not unicodedata.combining(c))

    def describir(self, animal, otro):
        """El texto del pedido. Sin los nombres ni los textos de las publicaciones (ver el
        docstring del módulo): sólo qué son las fotos."""

        tipo = "gatos" if animal.tipo == "G" else "perros"

        return (
            "Fotos de dos publicaciones de adopción de {}: primero las de la NUEVA y después "
            "las de la ANTERIOR, cada una con su etiqueta. Mirá las fotos y describí lo que hay "
            "en ellas."
        ).format(tipo)

    def mensajes(self, descripcion, fotos_nueva, fotos_anterior):

        contenido = [{"type": "text", "text": descripcion}]

        for etiqueta, fotos in (("NUEVA", fotos_nueva), ("ANTERIOR", fotos_anterior)):
            for numero, foto in enumerate(fotos, 1):
                contenido.append({"type": "text", "text": "{} foto {}".format(etiqueta, numero)})
                contenido.append({"type": "image_url", "image_url": {"url": foto, "detail": "low"}})

        return [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": contenido},
        ]

    def entendible(self, datos):
        """Si la respuesta trae lo que decide. Si no, es una falla nuestra de lectura y
        tiene que terminar en 'no se pudo revisar', nunca en una marca."""

        return isinstance(datos, dict) and ("misma_foto" in datos or "mismo_animal" in datos)

    def decidir(self, animal, otro, datos):
        """(estado, motivo) si es el mismo animal que `otro`, o None si no hay nada que marcar."""

        misma_foto = self.es_verdadero(datos.get("misma_foto"))
        mismo = str(datos.get("mismo_animal") or "").strip().lower() in SI

        if not misma_foto and not mismo:
            return None

        visto = datos.get("marcas_que_coinciden")
        visto = " ".join(visto.split())[:200] if isinstance(visto, str) else ""

        if misma_foto:
            como = "tiene la misma foto"
        else:
            como = "parece el mismo animal"

        if self.es_verdadero(datos.get("captura_de_pantalla")):
            como += " (la foto nueva es una captura de pantalla)"

        motivo = "{}: {} que «{}» (#{}), {}{}.".format(
            MARCA, como, " ".join((otro.nombre or "").split())[:60], otro.id,
            getattr(settings, "SSL_HOST", ""), otro.get_ficha_url(),
        )
        if visto:
            motivo = "{} {}".format(motivo, visto)

        return Animal.REVISION_REVISAR, motivo

    def es_verdadero(self, valor):

        if isinstance(valor, str):
            return valor.strip().lower() in ("true", "1", "si", "sí", "yes")

        return valor is True
