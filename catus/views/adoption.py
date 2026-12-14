import hashlib
import html
import json
import logging
import random
import re
import secrets
import uuid
from forms_builder.forms import fields as campos_forms_builder
from forms_builder.forms.forms import FormForForm
from forms_builder.forms.models import Form, FieldEntry

from catus.models import Animal, CatusUser, EstadoFormulario
from catus.signals import ANIMAL_FIELD_LABELS
from catus.utils import send_html_email
from catus.services.adoption import AdoptionService
from catus.services.buenadoptante import CALIFICACIONES, BuenAdoptanteService
from catus.services.images import FotoDemasiadoGrande, MENSAJE_FOTO_GRANDE, shrink_uploads
from catus.services import embudo, postulacion, throttle
from catus.services.contacto import contacto
from catus.views.contrato import mail_del_adoptante

from django.template import Context
from django.conf import settings
from django.http import HttpResponseNotAllowed, JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from catus.views.home import BaseView

# Anyone can post these forms, without an account or a captcha. The heaviest asks
# for six photos (the dogs' form; the cats' for three), and a phone photo weighs
# several MB; the view shrinks them only after they arrive. nginx.conf (catpuccino
# repo) cuts at a little more than this, so this is what a real visitor reads.
FORM_MAX_BYTES = 40 * 1024 * 1024
FORM_MAX_PER_HOUR = 10          # per address: someone can apply for several animals
RECEIPTS_MAX_PER_DAY = 5        # per mailbox: the receipt goes to whatever was typed
HONEYPOT_FIELD = "sitio_web"    # hidden from people, see preadoption.html

#la página de "formulario enviado" (FormularioEnviadoView) y la cookie firmada que le dice cuál
URL_ENVIADO = "/pre-adopcion/enviado/"
COOKIE_ENVIADO = "formulario-enviado"
#lo mismo que el aviso "Ya completaste este formulario" de preadoption.html
COOKIE_ENVIADO_SEGUNDOS = 14 * 24 * 60 * 60
logger = logging.getLogger(__name__)

#BuenAdoptante rechaza la consulta entera si el nombre es una sola palabra, un mail o un
#teléfono (full_name_required): ese formulario no se revisaba ni se registraba. Pasaba en 1
#de cada 25. preadoption.html hace el mismo control antes de enviar (esNombreYApellido).
MENSAJE_NOMBRE = "Poné tu nombre y apellido, por ejemplo: Ana Pérez."


def es_nombre_y_apellido(texto):
    """Al menos dos palabras con letras, y que no sea un mail."""

    texto = texto or ""
    palabras = [p for p in texto.split() if re.search(r"[^\W\d_]", p)]
    return len(palabras) >= 2 and "@" not in texto


class ListView(BaseView):

    url = r"^adopciones/$"

    def render_to_response(self, context):

        context["animals"] = Animal.get_all_for_adoption(sort="{}nombre".format(random.choice(["", "-"])))
        context["perros_en_adopcion"] = bool([animal for animal in context["animals"] if animal.tipo == "P"])

        return BaseView.render_to_response(self, context)


def _id_de_animal(texto):
    """El id que mandó el navegador, o None si no es uno ("0" es la opción "otro")."""

    try:
        return int(texto) or None
    except (TypeError, ValueError):
        return None


@method_decorator(never_cache, name="dispatch")
class AnimalDisponibleView(BaseView):
    """Si un animal sigue en adopción. Lo pregunta preadoption.html al tocar "Enviar", antes
    de subir las fotos: entre que alguien abre el formulario y lo manda pasan varios minutos,
    y en ese rato el animal se puede reservar.

    Es abierta como el formulario. Solo lee, y no nombra a un animal sin aprobar: los ids son
    correlativos. JsonResponse y no json_response(): el nombre lo escribe el rescatista, y
    json_response() contesta text/html."""

    url = r"^pre-adopcion/disponible/$"

    def get(self, *args, **kwargs):

        animal_id = _id_de_animal(self.request.GET.get("id"))
        animal = Animal.objects.filter(id=animal_id, aprobado=True).first() if animal_id else None
        disponible = animal is not None and animal.estado == "D"
        return JsonResponse({
            "disponible": disponible,
            "nombre": animal.nombre if animal is not None and not disponible else None,
        })

    def post(self, *args, **kwargs):
        return HttpResponseNotAllowed(["GET"])


class PreAdoptionView(BaseView):

    url = r"^pre-adopcion/$"
    form_type = "preadoption"
    animal_type = "gato"

    #Buscar el formulario por posición (Form.objects.all()[0]) depende del orden en
    #que se hayan creado: borrar uno desplaza al resto y esta página puede terminar
    #mostrando otro formulario, o directamente caerse. El slug es estable.
    form_slug = "formulario-de-pre-adopcion"
    form_index = 0

    def render_to_response(self, context):

        animals = []
        tipo = "P" if self.animal_type == "perro" else "G"

        user_id = self.request.GET.get("user_id")
        extra_filters = {}
        if user_id:
            try:
                extra_filters["cargado_por"] = CatusUser.objects.get(id=user_id)
            except:
                pass

        animals_objs = Animal.get_all_for_adoption(sort="nombre", tipo=tipo, extra_filters=extra_filters)
        for animal in animals_objs:
            animals.append({"name": str(animal), "id": animal.id})

        animals = json.dumps(animals)
        context["animals"] = animals
        context.update(self._script_context())

        form = self._get_form()
        animal_id = self.request.GET.get("id")

        context["form_for_form"] = FormForForm(form, Context(context), None, None)
        context["form"] = form
        context["is_post"] = False

        context["hidden_terms_cookie"] = "hidden-terms-{}".format(self.form_type)
        context["accepted_terms_cookie"] = "accepted-terms-{}-{}".format(self.form_type, self.animal_type)
        context["form_type"] = self.form_type
        context["animal_type"] = self.animal_type
        context["is_user"] = True if user_id else False
        #la persona tiene que saber, antes de mandarlo, que el formulario se comparte
        context["comparte_con_buenadoptante"] = self.form_type == "preadoption" and BuenAdoptanteService().activo()
        #prepareSubmit controla el nombre antes de enviar, para no perder las fotos adjuntas
        context["campo_nombre"] = self._campo_nombre(context["form_for_form"])
        context["mensaje_nombre"] = MENSAJE_NOMBRE

        if self.form_type == "preadoption":

            if self.animal_type == "gato":
                context["post_url"] = "/pre-adopcion/"
            elif self.animal_type == "perro":
                context["post_url"] = "/pre-adopcion/perros/"

        elif self.form_type == "transit":

            if self.animal_type == "gato":
                context["post_url"] = "/transito/"
            elif self.animal_type == "perro":
                context["post_url"] = "/transito/perros/"

        if animal_id:
            #Solo animales aprobados: los ids son correlativos y antes cualquiera veía nombre y
            #foto de uno sin aprobar. Y solo uno en adopción encabeza el formulario: si ya no
            #lo está, se avisa arriba en vez de dejar que se entere al final, al enviar.
            animal = Animal.objects.filter(id=animal_id, aprobado=True).first() if animal_id.isdigit() else None
            if animal is not None and animal.tipo != tipo and self.form_type == "preadoption":
                #el link de un perro en el formulario de gatos (o al revés): al que corresponde
                destino = "/pre-adopcion/perros/" if animal.tipo == "P" else "/pre-adopcion/"
                return self.redirect("{}?id={}".format(destino, animal.id))
            if animal is not None and animal.estado == "D":
                context["animal"] = animal
            elif animal is not None:
                context["animal_no_disponible"] = animal

        return BaseView.render_to_response(self, context)

    def _script_context(self):
        """Lo que el <script> de preadoption.html escribe tal cual dentro del JS.

        Tiene que estar en todas las respuestas, también en las del envío ("formulario
        enviado" y las de error): ahí faltaba form_max_bytes, el script quedaba como
        "if (total > )" y el navegador lo descartaba entero. Con él se perdía el
        clearForm(), y las respuestas del adoptante (datos personales) seguían en el
        localStorage y volvían a llenar el formulario en la próxima visita.
        """

        return {
            "honeypot_field": HONEYPOT_FIELD,
            "form_max_bytes": FORM_MAX_BYTES,
            "form_max_mb": FORM_MAX_BYTES // (1024 * 1024),
        }

    def _post_response(self, context):
        """La respuesta a un envío que no se guardó: dice por qué, en la misma página."""

        context.update(self._script_context())
        self._contar("rechazado")
        return BaseView.render_to_response(self, context)

    def _contar(self, paso):
        """El embudo (services/embudo.py): cómo terminó el envío."""

        if self.form_type == "preadoption":
            embudo.contar(self.animal_type, paso)

    def _redirigir_a_enviado(self, estado=None):
        """La respuesta a un envío que ya se guardó: redirigir, para que recargar la página no
        lo mande de nuevo.

        Antes "Recibimos tu formulario" era la respuesta al POST. Recargarla, o que el celular
        la recargue solo al volver de otra aplicación, repetía el envío: entraba dos veces, o
        llegaba con las fotos vacías y la persona leía "No pudimos recibir tu formulario" con
        el suyo ya guardado (13/12/2026).

        Cuál fue viaja en una cookie firmada y no en la dirección: la página tiene el link
        privado para postularse a otro (services/postulacion.py), y las direcciones quedan en
        el historial y en los logs. Quien llega hasta acá acepta cookies: sin la del CSRF el
        envío no pasa. Sin estado es un bot (honeypot), que tiene que ver lo mismo que todos.
        """

        respuesta = redirect(URL_ENVIADO)
        respuesta.set_signed_cookie(
            COOKIE_ENVIADO,
            #el último dato distingue un envío de otro, para preadoption.html (clearForm)
            "{}.{}.{}".format(self.animal_type, estado.id if estado is not None else 0, secrets.token_hex(8)),
            salt=COOKIE_ENVIADO, max_age=COOKIE_ENVIADO_SEGUNDOS, path=URL_ENVIADO,
            secure=settings.SESSION_COOKIE_SECURE, httponly=True, samesite="Lax",
        )
        return respuesta

    def _get_form(self):

        form = Form.objects.filter(slug=self.form_slug).first()
        if form is not None:
            return form

        #si el slug cambió en el admin no dejamos la página pública sin formulario:
        #caemos al comportamiento de antes y avisamos por el log
        logger.error(
            "No hay ningún formulario con slug '%s'; usando el de la posición %s.",
            self.form_slug, self.form_index,
        )

        forms = Form.objects.all()[self.form_index:self.form_index + 1]
        return forms[0] if forms else None

    def _campo_nombre(self, form_for_form):
        """La clave de "Nombre y Apellido" en el formulario de pre-adopción, o None. Se busca
        por etiqueta, como la busca BuenAdoptanteService: si la cambian en el admin, no se
        controla (y tampoco se manda)."""

        if self.form_type != "preadoption" or form_for_form is None:
            return None
        for clave, campo in form_for_form.fields.items():
            if "nombre y apellido" in (campo.label or "").lower():
                return clave
        return None

    def _elegido_que_ya_no_esta(self, form_for_form):
        """Si el envío se rechaza porque el animal elegido ya no está en adopción, el contexto
        para decirlo; si no, None.

        Las opciones del desplegable se reescriben apenas cambia el estado de un animal
        (signals.py), así que quien ya tenía el formulario abierto manda uno que dejó de ser
        válido. El 13/12/2026 Ruffino pasó a reservado con cientos de formularios abiertos y
        más de 40 personas leyeron "Faltó completar algo, envialo de nuevo": volvían a subir
        las fotos para que se rechazara otra vez."""

        if self.form_type != "preadoption":
            return None

        tipo = "P" if self.animal_type == "perro" else "G"
        clave = next((clave for clave, campo in form_for_form.fields.items()
                      if campo.label == ANIMAL_FIELD_LABELS[tipo]), None)
        if clave is None or clave not in form_for_form.errors:
            return None

        animal_id = _id_de_animal(form_for_form.data.get(clave))
        if animal_id is None:
            return None

        animal = Animal.objects.filter(id=animal_id, aprobado=True).first()
        if animal is not None and animal.estado == "D" and animal.tipo == tipo:
            #sigue en adopción: lo que está desactualizado es el desplegable, no el animal
            return None

        return {
            "elegido_no_disponible": True,
            #sin nombre si lo borraron o no está aprobado: no se nombra a uno sin aprobar
            "elegido_nombre": animal.nombre if animal is not None else None,
            "animal_type": self.animal_type,
            "url_formulario": "/pre-adopcion/perros/" if tipo == "P" else "/pre-adopcion/",
        }

    def _rejected(self):
        """Why this post is not even read, or None. The size comes first, so that a
        file that is too big does not use up the visitor's attempts."""
        files = self.request.FILES
        if sum(upload.size for key in files for upload in files.getlist(key)) > FORM_MAX_BYTES:
            return "Los archivos adjuntos pesan demasiado: el máximo es de {} MB en total. Probá con menos fotos o con fotos más livianas.".format(FORM_MAX_BYTES // (1024 * 1024))

        who = throttle.client_ip(self.request)
        if who and throttle.hit("adoption-form", who, 60 * 60) > FORM_MAX_PER_HOUR:
            return "Recibimos demasiados formularios desde tu conexión. Por favor probá de nuevo en una hora."

        return None

    def post(self, *a, **k):

        form = self._get_form()

        # To a bot it looks like any other submission: nothing is stored or mailed.
        if self.request.POST.get(HONEYPOT_FIELD):
            return self._redirigir_a_enviado()

        rejected = self._rejected()
        if rejected:
            return self._post_response({"form": form, "is_post": True, "success": False, "errors": rejected})

        post = getattr(self.request, "POST", None)
        # Phone photos are shrunk before they are stored; see shrink_uploads. Only the
        # form's own file fields: anything else in the POST is not even opened.
        # (FormForForm names each input after its field's slug.)
        claves = {campo.slug for campo in form.fields.all()
                  if campo.field_type == campos_forms_builder.FILE}
        try:
            files = shrink_uploads(getattr(self.request, "FILES", None), claves)
        except FotoDemasiadoGrande:
            return self._post_response({"form": form, "is_post": True, "success": False, "errors": MENSAJE_FOTO_GRANDE})

        animal_id = self.request.GET.get("id")

        context = {"request": self.request }

        form_for_form = FormForForm(form, Context(context), post, files)

        response_context = {}
        response_context["form_for_form"] = form_for_form
        response_context["form"] = form
        response_context["is_post"] = True

        if form_for_form.errors:
            response_context["errors"] = form_for_form.errors
            response_context["success"] = False
            response_context.update(self._elegido_que_ya_no_esta(form_for_form) or {})
            return self._post_response(response_context)

        #lo mismo que controla el navegador; esto es para quien llega sin ese JS
        campo_nombre = self._campo_nombre(form_for_form)
        if campo_nombre and not es_nombre_y_apellido(form_for_form.cleaned_data.get(campo_nombre)):
            response_context["errors"] = MENSAJE_NOMBRE
            response_context["success"] = False
            return self._post_response(response_context)

        form_entry = form_for_form.save()

        if self.form_type == "preadoption":
            animal = AdoptionService().get_animal_obj(form_entry)
            animal_name = AdoptionService().get_animal(form_entry)
        else:
            animal = None
            animal_name = None

        try:
            persona_nombre = AdoptionService().get_form_attr(form_entry, "Nombre y Apellido")
        except:
            persona_nombre = None

        if self.form_type == "preadoption":
            if self.animal_type == "perro":
                tipo = "AP"
            else:
                tipo = "A"
        else:
            if self.animal_type == "perro":
                tipo = "TP"
            else:
                tipo = "T"

        estado = EstadoFormulario(
            form_entry=form_entry,
            persona_nombre=persona_nombre,
            hash=str(uuid.uuid4()),
            gato=animal,
            tipo=tipo,
            fecha_ingreso=timezone.now(),
        )
        estado.save()

        #BuenAdoptante, antes de que el formulario le llegue a nadie: con 1★ o 2★ se frena.
        #Si no contesta, el formulario pasa como siempre y el cron lo manda después.
        if self.form_type == "preadoption":
            actividad = BuenAdoptanteService().registrar_solicitud(estado)
            if actividad is not None and actividad.bloqueo:
                estado.estado = "B"
                estado.save(update_fields=["estado"])
                self.avisar_bloqueo(estado, actividad, animal_name)
                self._contar("frenado")
                return self._redirigir_a_enviado(estado)
            #si BuenAdoptante ya la conocía, aviso aparte para seguir cómo matchea
            BuenAdoptanteService().avisar_coincidencia(actividad)

        self.send_email(form_entry, form_for_form, animal_name, estado)
        self._contar("enviado")
        return self._redirigir_a_enviado(estado)

    def avisar_bloqueo(self, estado, actividad, animal_name):
        """Al equipo, no al rescatista: el formulario frenado lo revisa el equipo. Lleva el
        mismo detalle que el aviso de coincidencia, y va también a quien recibe esos avisos
        (BUENADOPTANTE_AVISAR_COINCIDENCIAS_A): para un formulario frenado es el único."""

        #get_animal devuelve el Animal o, si no lo encuentra, el nombre que se escribió
        animal_name = str(animal_name) if animal_name else "sin animal"
        servicio = BuenAdoptanteService()
        calificacion = CALIFICACIONES.get(actividad.nivel, "sin dato")
        subject = "Formulario frenado por BuenAdoptante ({}): {}".format(calificacion, animal_name)
        content = servicio.contenido_aviso(
            actividad, estado.persona_nombre or "Sin nombre", animal_name, calificacion,
            "Se frenó: el rescatista no lo recibió. Si te parece un error, en el formulario pasalo a "
            "\"No asignado\" (así aparece en el panel del rescatista) y mandale el link.")
        try:
            send_html_email(subject, content, settings.SEND_MAIL, servicio.destinatarios_coincidencias(ademas=[settings.SEND_MAIL]))
        except Exception as e:
            logger.warning("No se pudo avisar del formulario frenado %s: %s", estado.id, type(e).__name__)

    def find_form_same_person(self, form_entry, persona_nombre, tipo):

        same_person = FieldEntry.objects.filter(value=persona_nombre)
        if same_person:
            same_person = same_person[0]
            estado = EstadoFormulario.objects.filter(form_entry=same_person.entry, tipo=tipo)
            if estado:
                return estado[0]

    def _get_form_fields(self, form_entry):

        return [x for x in form_entry.fields.all()[1:]]

    def _get_email_template(self):

        return "email/form.html"

    def set_animal_name_otro(self, form_entry, value):

        #sobre las respuestas que ya leyó el servicio (dos consultas, no una por pregunta),
        #y cambiando esos mismos objetos: lo que se lea después en este envío ve el valor nuevo
        for form_field, field in AdoptionService().respuestas(form_entry):

            if field is not None and "Nombre del gato a adoptar" in field.label:
                form_field.value = value
                form_field.save(update_fields=["value"])

    #los datos de contacto van juntos, en una ficha, arriba de las respuestas del mail
    DATOS_DE_LA_PERSONA = ("Nombre y Apellido", "Edad", "Profesión", "Celular", "Email", "Direccion",
                           "Partido", "Localidad", "Facebook", "Instagram")

    def _datos_del_mail(self, fields, animal=None):
        """Las respuestas del formulario ordenadas para email/form.html: la ficha de la
        persona, el resto de las respuestas, y las fotos aparte (se ven en el mail en vez de
        un link largo). Con photos_raw los archivos llegan como URL del sitio.

        "animal" es un Animal o, con la opción "otro", el nombre que escribió la persona."""

        ficha, respuestas = [], []
        for etiqueta, valor in fields:
            etiqueta = (etiqueta or "").strip()
            if etiqueta in self.DATOS_DE_LA_PERSONA:
                ficha.append((etiqueta, valor))
                continue
            es_archivo = isinstance(valor, str) and valor.startswith(("https://{}/".format(settings.HOST), "http://{}/".format(settings.HOST)))
            es_foto = es_archivo and re.search(r"\.(jpe?g|png|gif|webp|heic|heif)$", valor.lower()) is not None
            respuestas.append({"pregunta": etiqueta, "valor": valor, "foto": es_foto, "archivo": es_archivo})

        nombre = " ".join(str(next((valor for etiqueta, valor in ficha if etiqueta == "Nombre y Apellido"), "") or "").split())
        nombre_animal = (getattr(animal, "nombre", None) or (str(animal) if animal else "")).strip()

        if self.form_type == "transit":
            antetitulo = "Nuevo formulario de tránsito"
            titulo = "{} se ofrece como tránsito".format(nombre) if nombre else "Alguien se ofrece como tránsito"
        else:
            antetitulo = "Nuevo formulario de pre-adopción"
            if nombre and nombre_animal:
                titulo = "{} quiere adoptar a {}".format(nombre, nombre_animal)
            elif nombre_animal:
                titulo = "Alguien quiere adoptar a {}".format(nombre_animal)
            else:
                titulo = "{} completó un formulario".format(nombre) if nombre else "Llegó un formulario nuevo"

        #los botones de WhatsApp y llamada, como arriba de /formularios/<hash>/: el rescatista
        #trabaja desde el mail y casi nunca entra al sitio
        datos = {etiqueta.lower(): valor for etiqueta, valor in ficha}
        links = contacto(datos.get("celular"), datos.get("email"))

        return {"ficha": ficha, "respuestas": respuestas, "nombre": nombre, "nombre_animal": nombre_animal,
                "antetitulo": antetitulo, "titulo": titulo, "contacto": links}

    def send_email(self, form_entry, form_for_form, animal, estado):

        if self.form_type == "preadoption":

            subject = "Nuevo formulario de pre-adopción para: {}".format(animal)
            self.set_animal_name_otro(form_entry, str(animal))

        elif self.form_type == "transit":

            if self.animal_type == "perro":
                subject = "Nuevo formulario de tránsito - Perros"
            else:
                subject = "Nuevo formulario de tránsito - Gatos"

        form_fields = self._get_form_fields(form_entry)
        fields = AdoptionService().get_formatted_fields(form_fields, photos_raw=True)

        email_context = dict(self._datos_del_mail(fields, animal), animal=animal, tipo=self.form_type,
                             form_hash=estado.hash, settings=settings,
                             url_formulario="https://{}/formularios/{}/".format(settings.HOST, estado.hash),
                             #el formulario que la persona completó para otro animal, si este es una copia
                             copiado_de=estado.copiado_de)
        content = self.render(self._get_email_template(), email_context)

        to_emails = ["catpuccino.ok@gmail.com"]

        #"animal" no siempre es un Animal: con la opción "otro" es el nombre que la
        #persona escribió a mano, y hay animales viejos sin rescatista asociado
        rescatista = getattr(animal, "cargado_por", None)
        if rescatista is not None and rescatista.email:
            to_emails.append(rescatista.email)

        #el formulario ya quedó guardado: si el mail falla, avisamos por el log pero
        #no le mostramos un error a quien acaba de completarlo (volvería a mandarlo)
        #"Responder" le escribe al candidato. Antes el Reply-To eran los mismos destinatarios:
        #el rescatista se contestaba a sí mismo y al equipo, nunca a quien se postuló.
        responder_a = mail_del_adoptante(estado)
        try:
            send_html_email(subject, content, settings.SEND_MAIL, list(set(to_emails)),
                            reply_to=[responder_a] if responder_a else None)
        except Exception as e:
            logger.warning("No se pudo avisar del formulario %s: %s", estado.id, type(e).__name__)

        # The receipt goes to the one address the candidate gave, if it is an address:
        # on the cats' form that field is free text. And since nothing proves it is
        # theirs, one mailbox gets only a few, or this would mail anyone on demand.
        email = mail_del_adoptante(estado)

        if not email:
            return

        mailbox = hashlib.sha256(email.lower().encode()).hexdigest()
        if throttle.hit("adoption-receipt", mailbox, 24 * 60 * 60) > RECEIPTS_MAX_PER_DAY:
            return

        link_postularme = postulacion.link(estado)
        email_context = {
            "animal": animal,
            "tipo": self.form_type,
            "settings": settings,
            "url_postularme": "https://{}{}".format(settings.HOST, link_postularme) if link_postularme else None,
            "maximo_por_dia": postulacion.MAX_POR_DIA,
        }

        subject = "Catpuccino Adopciones - Formulario Recibido"
        content = self.render("email/received.html", email_context)

        try:
            send_html_email(subject, content, settings.SEND_MAIL, email)
        except Exception as e:
            #sin el mail ni el hash: Sentry adjunta el log, y el hash abre el formulario
            logger.warning("No se pudo confirmarle el formulario %s: %s", estado.id, type(e).__name__)


class PreAdoptionPerrosView(PreAdoptionView):

    url = r"^pre-adopcion/perros/$"
    form_type = "preadoption"
    animal_type = "perro"
    template_name = "adoption/preadoption.html"

    form_slug = "formulario-de-pre-adopcion-para-perros"
    form_index = 3


@method_decorator(never_cache, name="dispatch")
class FormularioEnviadoView(BaseView):
    """"Recibimos tu formulario", o que no se pudo si BuenAdoptante lo frenó. Acá redirige
    PreAdoptionView.post (ver _redirigir_a_enviado): solo lee, así que se puede recargar.

    Sin la cookie (venció, o alguien escribió la dirección) va a la portada: no hay ningún
    envío del que hablar, y no se puede decir que llegó ni que falló."""

    url = r"^pre-adopcion/enviado/$"
    template_name = "adoption/preadoption.html"

    def get(self, request, *args, **kwargs):

        cookie = request.get_signed_cookie(
            COOKIE_ENVIADO, default=None, salt=COOKIE_ENVIADO, max_age=COOKIE_ENVIADO_SEGUNDOS)
        if cookie is None:
            return redirect("/")

        animal_type, estado_id, envio = cookie.split(".")
        estado = EstadoFormulario.objects.filter(id=estado_id).select_related("gato", "copiado_de").first()
        bloqueado = estado is not None and estado.estado == "B"

        vista = PreAdoptionPerrosView() if animal_type == "perro" else PreAdoptionView()
        context = {
            "form": vista._get_form(),
            "is_post": True,
            "success": not bloqueado,
            "bloqueado": bloqueado,
            "animal_type": animal_type,
            "envio": envio,
        }
        if not bloqueado:
            #a qué animal fue, y para postularse a otro con las mismas respuestas
            context["animal_enviado"] = estado.gato if estado is not None else None
            context["link_postularme"] = postulacion.link(estado)
        context.update(vista._script_context())
        return self.render_to_response(context)

    def post(self, *args, **kwargs):
        return HttpResponseNotAllowed(["GET"])
