from ..models import Animal, FacebookAccount
from catus_project.sentry import tapar_claves
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta
import json
import re
import logging
import requests
import urllib
import time


#todo esto se enteraba de las cosas con print(), o sea que la salida se la quedaba el cron y
#no quedaba en ningún lado: de una corrida sólo se sabía lo que crasheaba y llegaba a Sentry
logger = logging.getLogger(__name__)


class MediaError(Exception):
    """Instagram marcó el contenedor como fallado: reintentar no lo va a arreglar."""


class GraphError(Exception):
    """Graph contestó con un error.

    El JSON de error que manda (message, code, error_subcode, error_user_msg) queda entero
    en .error, que es lo que lee show_error: el código es lo único estable para distinguir
    un token vencido de un tope de posteos. str() es el mensaje, como en el graph_get de
    antes. Sin JSON (un 502 del proxy, un cuerpo vacío) .error es None y str() dice el status.
    """

    def __init__(self, error=None, status=None, cuerpo=""):

        #Graph repite el token en algunos mensajes ("Malformed access token EAA..."), y este
        #texto termina en el log, en instagram_error y en el mail del equipo
        self.error = None
        if isinstance(error, dict):
            self.error = {clave: tapar_claves(valor) if isinstance(valor, str) else valor for clave, valor in error.items()}
        self.status = status

        if self.error is not None:
            mensaje = self.error.get("message") or str(self.error)
        else:
            mensaje = "Graph contestó {}: {}".format(status, tapar_claves((cuerpo or "sin cuerpo").strip())[:200])

        super().__init__(mensaje)


class ClienteGraph:
    """Lo que se le pide a Graph con un token: sin datos es un GET, con datos un POST.

    Es lo que hacía pyfb (0.6.0, abandonado), al que reemplaza, pero con requests, timeout y
    la versión de Graph de FacebookApiService.GRAPH: pyfb pedía a la v5.0, sin timeout, y
    un error llegaba como HTTPError con el motivo escondido en el cuerpo.
    """

    def __init__(self, token):
        self.token = token

    def request(self, path, **data):

        if data:
            return FacebookApiService.graph_post(path, access_token=self.token, **data)

        return FacebookApiService.graph_get(path, access_token=self.token)


class FacebookApiService:

    #Instagram no acepta más de 10 fotos en un carrusel (ni menos de 2)
    MAX_IMAGENES_POR_POST = 10

    #Y rechaza el post entero si el texto pasa de 2200 caracteres o de 30 hashtags (error
    #36004/2207010). Con el posteo automático salen los textos de los rescatistas tal cual
    #los escribieron, y el 2026-11-10 dos de los cinco primeros no salieron por eso.
    #Se apunta a 2150 y no a 2200: Instagram no dice cómo cuenta, y 50 caracteres menos de
    #descripción no se notan; un post rechazado, sí.
    MAX_CARACTERES_TEXTO = 2150
    MAX_HASHTAGS_TEXTO = 30

    #La línea de guiones de tools/generartexto.txt: arriba queda lo del animal (el
    #encabezado y la descripción del rescatista), abajo el link al formulario y los hashtags,
    #que son lo que tiene que salir siempre.
    SEPARADOR_DEL_TEXTO = re.compile(r"\n-{10,}\n")
    HASHTAG = re.compile(r"#(?=\w)")

    @classmethod
    def largo_para_instagram(cls, texto):
        """El largo contando en UTF-16, donde un emoji ocupa 2: del lado seguro."""

        return len(texto.encode("utf-16-le")) // 2

    @classmethod
    def recortar_texto(cls, texto, maximo):
        """Corta el texto en una palabra entera, con "…", para que entre en `maximo`."""

        if cls.largo_para_instagram(texto) <= maximo:
            return texto

        if maximo < 1:
            return ""

        usado, hasta = 0, 0
        for posicion, letra in enumerate(texto):
            ancho = 2 if ord(letra) > 0xFFFF else 1
            if usado + ancho > maximo - 1:
                break
            usado += ancho
            hasta = posicion + 1

        corte = texto[:hasta]

        #hasta el último espacio, si no queda demasiado lejos: una palabra de 200 letras no
        #puede dejar la descripción vacía
        espacio = max(corte.rfind(" "), corte.rfind("\n"))
        if espacio > 0 and len(corte) - espacio < 200:
            corte = corte[:espacio]

        return corte.rstrip() + "…"

    @classmethod
    def ajustar_texto(cls, texto):
        """El texto, dentro de los límites de Instagram.

        Lo que se recorta es siempre la parte del rescatista: los hashtags que sobran se
        quedan como palabras y la descripción se corta al final. El encabezado con el
        nombre (que es como get_post_for encuentra después el post), el link al formulario
        y los hashtags de la organización no se tocan.
        """

        separador = cls.SEPARADOR_DEL_TEXTO.search(texto)
        if separador:
            arriba, abajo = texto[:separador.start()], texto[separador.start():]
        else:
            arriba, abajo = texto, ""

        sobran = len(cls.HASHTAG.findall(texto)) - cls.MAX_HASHTAGS_TEXTO
        if sobran > 0:
            posiciones = [hashtag.start() for hashtag in cls.HASHTAG.finditer(arriba)]
            for posicion in reversed(posiciones[-sobran:]):
                arriba = arriba[:posicion] + arriba[posicion + 1:]

        disponible = cls.MAX_CARACTERES_TEXTO - cls.largo_para_instagram(abajo)
        arriba = cls.recortar_texto(arriba, disponible)

        #si el template cambia y ya no hay separador, o lo de abajo solo no entra, mejor un
        #post sin el final que ningún post
        return cls.recortar_texto(arriba + abajo, cls.MAX_CARACTERES_TEXTO)

    def __init__(self, token=None, account=None):

        if account:
            token = account.facebook_token

        self.facebook = ClienteGraph(token)
        self.account = account

    @classmethod
    def get_expires_in(cls, data):

        if not "expire_in" in data and not "expires_in" in data:
            expire_in = 60 * 24 * 60 * 60
        else:
            expire_in = data.get("expire_in")
            if not expire_in:
                expire_in = data.get("expires_in")

        return expire_in

    @classmethod
    def get_long_lived_token(cls, token):

        #pedía a la v4.0, sin timeout: la versión es la de todo lo demás (GRAPH)
        data = cls.graph_get(
            "oauth/access_token", grant_type="fb_exchange_token", client_id=settings.FACEBOOK_APP_ID,
            client_secret=settings.FACEBOOK_APP_SECRET, fb_exchange_token=token,
        )

        if not "access_token" in data:
            raise Exception(u"{}".format(data))

        expire_in = cls.get_expires_in(data)
        return data["access_token"], expire_in

    @classmethod
    def get_long_lived_token_instagram(cls, token):

        response = cls.pedir(
            requests.get, "https://graph.instagram.com/refresh_access_token",
            params={"grant_type": "ig_refresh_token", "access_token": token},
        )

        data = response.json()
        if "error" in data:
            raise GraphError(data["error"], response.status_code)

        if not "access_token" in data:
            raise Exception(u"{}".format(data))

        expire_in = cls.get_expires_in(data)
        return data["access_token"], expire_in

    #La versión de Graph, una sola para todo lo que se le pide. Antes había tres: la v5.0 de
    #pyfb para publicar, la v4.0 para el token y esta. A una versión que ya no existe Meta
    #la pasa sola a la más vieja que sigue viva.
    GRAPH = "https://graph.facebook.com/v21.0"

    #Ninguna llamada a Graph o a Instagram espera más que esto. Sin timeout, un Graph
    #colgado dejaba colgado al cron o al pedido web que publicaba.
    TIMEOUT = 20

    @classmethod
    def graph_url(cls, path):

        return "{}/{}".format(cls.GRAPH, path.lstrip("/"))

    @classmethod
    def pedir(cls, metodo, url, **opciones):
        """El pedido con requests (metodo es requests.get o requests.post). Si ni siquiera hubo
        respuesta (sin red, timeout), sale el mismo tipo de error pero sin la URL en el texto:
        el de requests la trae entera, con el token en la query string."""

        try:
            return metodo(url, timeout=cls.TIMEOUT, **opciones)
        except requests.RequestException as e:
            tipo = type(e)

        #afuera del except: así el error original no viaja pegado a este (__context__)
        raise tipo("No se pudo hablar con Instagram ({})".format(tipo.__name__))

    @classmethod
    def leer_respuesta(cls, response):
        """Lo que contestó Graph, o GraphError si contestó un error."""

        try:
            data = response.json()
        except ValueError:
            data = None

        if isinstance(data, dict) and data.get("error"):
            raise GraphError(data["error"], response.status_code)

        if response.status_code >= 400 or data is None:
            raise GraphError(None, response.status_code, response.text)

        return data

    @classmethod
    def graph_get(cls, path, **params):
        """GET a Graph. path puede traer su propia query string (?fields=...)."""

        response = cls.pedir(requests.get, cls.graph_url(path), params=params)
        return cls.leer_respuesta(response)

    @classmethod
    def graph_post(cls, path, **data):
        """POST a Graph, con los datos (y el token) en el cuerpo y no en la URL. Lo que no es
        texto (el destinatario de un mensaje) va como JSON, que es como lo lee Graph."""

        datos = {clave: json.dumps(valor) if isinstance(valor, (dict, list)) else valor for clave, valor in data.items()}
        response = cls.pedir(requests.post, cls.graph_url(path), data=datos)
        return cls.leer_respuesta(response)

    @classmethod
    def get_page_token(cls, user_token, page_id):
        """El token de la página de Facebook a la que está vinculado el Instagram.

        Sacado de un token de usuario de larga duración, el de la página no vence. El de
        usuario vence a los 60 días, y así se cortó la publicación en enero de 2026 sin
        que nadie se enterara. Crear el posteo, publicarlo y comentar lo aceptan igual.
        """

        data = cls.graph_get(page_id, fields="access_token", access_token=user_token)

        if not data.get("access_token"):
            raise Exception("Facebook no devolvió el token de la página {}".format(page_id))

        return data["access_token"]

    @classmethod
    def debug_token(cls, token):
        """Lo que Facebook dice del token: si vale, de qué tipo es y cuándo vence.

        Es el "data" de /debug_token. expires_at y data_access_expires_at son timestamps,
        y un expires_at 0 quiere decir que no vence.
        """

        app_token = "{}|{}".format(settings.FACEBOOK_APP_ID, settings.FACEBOOK_APP_SECRET)

        return cls.graph_get("debug_token", input_token=token, access_token=app_token).get("data") or {}

    @classmethod
    def check_instagram(cls, account):
        """Le pregunta a Instagram por la cuenta con el token guardado. Devuelve el
        usuario de Instagram, o lanza si con ese token ya no se puede."""

        data = cls.graph_get(account.business_account_id, fields="username", access_token=account.facebook_token)

        return data.get("username")

    def get_instagram_accounts(self):

        account_names = []
        instagram_account_names = []
        account_data = {}
        accounts = self.facebook.request("me/accounts?fields=instagram_business_account,name,username,about,website,picture")

        for account in accounts["data"]:
            if "instagram_business_account" in account:
                instagram_business_account_id = account["instagram_business_account"]["id"]
                instagram_account_names.append((account["id"], account["name"]))
            else:
                instagram_business_account_id = None
                account_names.append((account["id"], account["name"]))

            account_data[account["id"]] = {
                "full_name": account.get("name"),
                "username": account.get("username"),
                "bio": account.get("about"),
                "website": account.get("website"),
                "profile_picture": account.get("picture", {}).get("data", {}).get("url"),
                "instagram_account_id": instagram_business_account_id,
                "remote_id": instagram_business_account_id,
            }

        return account_names, instagram_account_names, account_data

    #Cuánto vale un reclamo antes de darlo por muerto. Tiene que ser más largo que una
    #publicación entera -un carrusel son once wait_for_media_ready de hasta 20 s cada uno-
    #y es la misma ventana que la primera espera del cron (publish.ESPERA_BASE), que ya se
    #apoyaba en esto mismo para no pisarse con otra corrida.
    VENCIMIENTO_DEL_RECLAMO = timedelta(minutes=30)

    @classmethod
    def marcar_reclamado(cls, animal, ahora):
        """El cron reclama al animal y recién después llama a publish(): que no se lo quite
        a sí mismo.

        Que el reclamo sea de quien llama se anota en el objeto y no en la base a propósito:
        en la base los dos reclamos son la misma marca, y desde ahí no hay con qué
        distinguir "lo tiene la corrida que me está llamando" de "lo tiene otro proceso".
        """

        animal._reclamo_tomado = True
        animal.instagram_ultimo_intento = ahora

    @classmethod
    def reclamar(cls, animal):
        """Test-and-set contra el post duplicado: devuelve (si lo ganó, lo que había antes).

        El reclamo se escribe en instagram_ultimo_intento, que vence, y no en
        instagram_publicado, que es el campo que dice que el post existe. Mientras el
        reclamo esté fresco el animal lo está publicando otro; si el proceso se murió en el
        medio, el reclamo se cae solo y el animal se vuelve a intentar.
        """

        ahora = timezone.now()
        vencido = ahora - cls.VENCIMIENTO_DEL_RECLAMO

        #lo que había antes del reclamo, para poder devolvérselo si no sale ningún post
        previo = Animal.objects.filter(id=animal.id).values_list(
            "instagram_ultimo_intento", flat=True,
        ).first()

        reclamados = Animal.objects.filter(
            Q(instagram_ultimo_intento__isnull=True) | Q(instagram_ultimo_intento__lte=vencido),
            id=animal.id,
            instagram_publicado=False,
        ).update(instagram_ultimo_intento=ahora)

        if reclamados == 1:
            animal.instagram_ultimo_intento = ahora

        return reclamados == 1, previo

    @classmethod
    def soltar_el_reclamo(cls, animal, ultimo_intento):
        """No salió ningún post: el animal tiene que volver a estar disponible ya mismo.

        Se le devuelve la fecha que tenía y no la de este intento, que lo dejaría media
        hora afuera de la cola esperando por una publicación que no existe.
        """

        Animal.objects.filter(id=animal.id).update(instagram_ultimo_intento=ultimo_intento)
        animal.instagram_ultimo_intento = ultimo_intento

    #10 intentos de 2 s son ~20 s por contenedor. Eran 30 de 2 s, o sea hasta un minuto
    #por foto, y un carrusel es un contenedor por foto más uno del carrusel: con 10 fotos
    #la publicación se iba a más de diez minutos, mucho más de lo que aguanta el cron (y de
    #los 30 s que le da el worker a /tools/publish/)
    @classmethod
    def wait_for_media_ready(cls, service, creation_id, max_attempts=10, wait_seconds=2):
        """Espera a que Instagram termine de procesar el contenedor.

        Sólo devuelve True con un FINISHED de Instagram en la mano. Antes, en el último
        intento, un status_code None -o sea "no sé en qué estado quedó"- dormía un segundo
        y devolvía True igual: se publicaba a ciegas algo que Instagram todavía no había
        procesado.
        """

        #se piden los dos campos: con fields=status_code el status nunca venía, así que
        #cuando Instagram contestaba ERROR el motivo se perdía y quedaba "Unknown error"
        url = "{}?fields=status_code,status".format(creation_id)

        ultimo_estado = None
        ultimo_error = None

        for attempt in range(max_attempts):

            try:
                response = service.facebook.request(url)
                ultimo_estado = response.get("status_code")

                if ultimo_estado == "FINISHED":
                    return True

                if ultimo_estado == "ERROR":
                    motivo = response.get("status") or response.get("error_message") or "sin motivo"
                    raise MediaError("Instagram falló el contenedor {}: {}".format(creation_id, motivo))

            except MediaError:
                #Instagram ya dijo que falló: el except de abajo lo tomaba como un error
                #cualquiera y seguía reintentando 30 veces, o sea un minuto por foto
                raise

            except Exception as e:
                #show_error y no str(e): str() es solo el mensaje, y el código de Graph es
                #lo que distingue un token vencido de un tope de posteos alcanzado. Este
                #texto termina en instagram_error y es lo que el equipo lee en
                #/tools/colainstagram/: sin el código, los dos se ven exactamente iguales y
                #no hay con qué decidir qué hacer.
                error_str = cls.show_error(e)
                if "Media ID is not available" in error_str or "does not exist" in error_str.lower():
                    raise Exception("Media container {} is not available: {}".format(creation_id, error_str))

                ultimo_error = error_str
                logger.warning("No se pudo consultar el contenedor %s: %s", creation_id, error_str)

            if attempt < max_attempts - 1:
                time.sleep(wait_seconds)

        #ni FINISHED ni ERROR: no sabemos en qué quedó el contenedor, y publicar sin saberlo
        #es publicar a ciegas. Falla con lo último que contestó Instagram para que se vea.
        detalle = "quedó en estado '{}'".format(ultimo_estado)
        if ultimo_error:
            detalle = "{} (último error: {})".format(detalle, ultimo_error)

        raise Exception(
            "El contenedor {} no llegó a FINISHED después de {} intentos: {}. No se publicó.".format(
                creation_id, max_attempts, detalle,
            )
        )

    @classmethod
    def publish(cls, animal, ig_text):

        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(ig_text)
            ig_text = soup.text
        except:
            pass

        ajustado = cls.ajustar_texto(ig_text)
        if ajustado != ig_text:
            logger.info("El texto del animal %s pasaba los límites de Instagram: se recortó la descripción.", animal.id)
        ig_text = ajustado

        #en local se reemplazaba la imagen por una URL fija de otro sitio, pero se
        #publicaba igual en la cuenta real de la organización: probar la integración
        #desde una máquina de desarrollo dejaba un post de verdad en Instagram
        if settings.ENV == "LOCAL":
            return "ENV=LOCAL: no se publica. Se hubiera publicado '{}' con el texto:\n{}".format(
                animal.nombre, ig_text,
            )

        account = FacebookAccount.objects.all().first()
        if account is None:
            return "No hay ninguna cuenta de Instagram vinculada."

        service = FacebookApiService(account=account)

        #create elements of post
        #lo que se sube es image_for_instagram, que se genera aparte en /tools/makeimages/:
        #una foto agregada después de generarlas no la tiene, y el .url reventaba recién
        #adentro de publish_*, cuando ya habíamos subido contenedores a Instagram
        images = [image for image in animal.get_images() if image.image_for_instagram]
        if not images:
            return "{} no tiene fotos con la imagen de Instagram generada (se generan en /tools/makeimages/).".format(animal.nombre)

        #el truncado estaba escondido en un images[0:10] adentro de publish_multiple_images:
        #con 11 fotos la 11 desaparecía del post y no se enteraba nadie, ni el log ni la
        #pantalla de /tools/publish/, que contestaba "Publicado!" igual
        aviso = ""
        if len(images) > cls.MAX_IMAGENES_POR_POST:
            aviso = " Instagram acepta hasta {} fotos por post: de las {} de {} quedaron afuera las últimas {}.".format(
                cls.MAX_IMAGENES_POR_POST, len(images), animal.nombre, len(images) - cls.MAX_IMAGENES_POR_POST,
            )
            logger.warning("%s tiene %s fotos y sólo se publican %s", animal.nombre, len(images), cls.MAX_IMAGENES_POR_POST)
            images = images[:cls.MAX_IMAGENES_POR_POST]

        #El candado contra el post duplicado vive acá, que es el embudo por el que pasan los
        #dos caminos: el cron y el botón "Publicar" de /tools/publish/. El reclamo del cron
        #sólo se defiende de otra corrida del cron, así que apretar el botón mientras una
        #corrida subía las fotos del mismo animal dejaba dos posts iguales en la cuenta de
        #la organización.
        #El reclamo se marca en instagram_ultimo_intento, que vence, y NO en
        #instagram_publicado: escribir el campo final antes de tocar Graph también alcanzaba
        #para el post duplicado, pero una muerte del proceso en el medio de la subida -el
        #supervisorctl restart de deploy.sh, el corte del worker a los 30 s en
        #/tools/publish/- dejaba al animal publicado=True sin que hubiera salido ningún
        #post. Y así queda afuera de todas las colas, que filtran instagram_publicado=False:
        #no se enteraba nadie nunca, el botón contestaba "ya está publicado" confirmando una
        #publicación que no existe, y update_post_id le terminaba colgando el post de otro
        #animal que se llama igual.
        #No se toca instagram_intentos: ese es del reclamo del cron, y sumarle otro intento
        #le comería a cada animal la mitad de los reintentos y le correría el backoff.
        propio = not getattr(animal, "_reclamo_tomado", False)
        ultimo_intento = None

        if propio:

            ganado, ultimo_intento = cls.reclamar(animal)

            if not ganado:
                logger.warning("No se publica %s: ya está publicado o lo está publicando otro", animal.nombre)
                return "{} ya está publicado o lo está publicando otra corrida.".format(animal.nombre)

        try:
            if len(images) > 1:
                response_data = cls.publish_multiple_images(service, account, images, ig_text)
            else:
                response_data = cls.publish_one_image(service, account, images, ig_text)

        except Exception as e:
            #no salió nada: se suelta el reclamo para que el animal vuelva a la cola. El
            #reclamo del cron no se toca: ese es su intento, es lo que arma el backoff, y el
            #cron ya sabe devolvérselo cuando el fallo no es del animal sino de la cuenta.
            if propio:
                cls.soltar_el_reclamo(animal, ultimo_intento)

            #fallo esperado de la API: va a warning y sin exc_info, porque los eventos ERROR
            #de Sentry se llevan puesta la cookie de sesión
            error = cls.show_error(e)
            logger.warning("No se pudo publicar %s en Instagram: %s", animal.nombre, error)
            return error

        #media_publish contestó, o sea que el post existe: éste es el único momento en el
        #que se puede escribir instagram_publicado, que es lo que dice que hay un post.
        #El post ya está arriba y no se puede deshacer: se guarda antes de pedir el
        #permalink. Cualquier corte entre publicar y guardar (en /tools/publish/ el worker
        #corta a los 30 s) dejaba el animal como no publicado y el cron lo volvía a
        #publicar en la corrida siguiente, duplicando el post.
        #En el mismo save se apagan la marca de listo y la agenda del posteo automático,
        #que quedaban puestas para siempre. En el admin los cuatro checks son editables y
        #destildar "publicado" es el gesto obvio para rehacer un post: con la marca prendida
        #la corrida siguiente del cron lo publicaba DE NUEVO, pisaba instagram_post_id y el
        #post viejo quedaba huérfano, sin forma de recibir después el comentario de
        #adoptado. Y con la agenda vencida todavía puesta el post duplicado volvía por la
        #puerta de al lado: preparar_publicaciones levantaba al animal por esa fecha y le
        #prendía la marca de nuevo.
        animal.instagram_publicado = True
        animal.instagram_listo_para_publicar = False
        animal.instagram_programado_para = None
        animal.instagram_post_id = response_data["id"]
        animal.save(update_fields=[
            "instagram_publicado", "instagram_listo_para_publicar",
            "instagram_programado_para", "instagram_post_id",
        ])

        #el permalink es sólo un link y update_post_id lo puede completar después
        animal.instagram_media_url = cls.get_media_url(service, response_data)["url"]
        animal.save(update_fields=["instagram_media_url"])

        logger.info("Publicado %s en Instagram: %s", animal.nombre, animal.instagram_post_id)

        return "Publicado!{}".format(aviso)

    @classmethod
    def publish_one_image(cls, service, account, images, ig_text):

        image = images[0]

        image_url = "{}{}".format(settings.SSL_HOST, image.image_for_instagram.url)

        url = "{}/media".format(
            account.business_account_id,
        )

        data = {
            "image_url": image_url,
            "caption": ig_text,
            "locale": "en_us",
        }

        creation_response = service.facebook.request(url, **data)
        creation_id = creation_response["id"]

        # Wait for media to be ready before publishing
        cls.wait_for_media_ready(service, creation_id)

        #publish the post
        url = "{}/media_publish".format(
            account.business_account_id,
        )

        data = {
            "creation_id" : creation_id,
            "locale": "en_us",
        }

        response = service.facebook.request(url, **data)

        #devuelve la respuesta de media_publish tal cual: el permalink lo pide publish()
        #después de guardar, para no perder el post si falla el pedido del link
        return response

    @classmethod
    def publish_multiple_images(cls, service, account, images, ig_text):

        elements = []

        for image in images[0:cls.MAX_IMAGENES_POR_POST]:

            image_url = "{}{}".format(settings.SSL_HOST, image.image_for_instagram.url)

            url = "{}/media".format(
                account.business_account_id,
            )

            #sin is_carousel_item el contenedor se crea como posteo suelto: Graph lo acepta
            #igual, pero es una foto sola subida a la cuenta, no un hijo del carrusel
            data = {
                "image_url": image_url,
                "is_carousel_item": "true",
                "locale": "en_us",
            }

            image_creation_response = service.facebook.request(url, **data)
            image_creation_id = image_creation_response["id"]

            # Wait for each image media to be ready
            cls.wait_for_media_ready(service, image_creation_id)

            elements.append(image_creation_id)

        #create container of elements
        url = "{}/media".format(
            account.business_account_id,
        )

        data = {
            "media_type": "CAROUSEL",
            "children": ",".join(elements),
            "caption": ig_text,
            "locale": "en_us",
        }

        container_response = service.facebook.request(url, **data)
        container_creation_id = container_response["id"]

        # Wait for carousel container to be ready
        cls.wait_for_media_ready(service, container_creation_id)

        #publish the post
        url = "{}/media_publish".format(
            account.business_account_id,
        )

        data = {
            "creation_id" : container_creation_id,
            "locale": "en_us",
        }

        response = service.facebook.request(url, **data)

        return response

    @classmethod
    def get_media_url(cls, service, response):

        post_id = response["id"]

        #en este punto el post YA está publicado. Si falla el pedido del permalink no
        #puede propagarse: publish() lo tomaba como que falló todo, no marcaba
        #instagram_publicado, y la corrida siguiente del cron publicaba el animal de
        #nuevo, duplicando el post.
        try:
            permalink = service.facebook.request("{}?fields=permalink".format(post_id))
        except Exception:
            return {"id": post_id, "url": ""}

        return {
            "id": permalink.get("id", post_id),
            "url": permalink.get("permalink", ""),
        }

    @classmethod
    def leer_error_de_graph(cls, e):
        """El JSON de error que mandó Graph (el de GraphError), o None si e no es de Graph."""

        error = getattr(e, "error", None)
        return error if isinstance(error, dict) else None

    @classmethod
    def show_error(cls, e):

        #Con pyfb un 400 de Graph llegaba como HTTPError y esto devolvía la lista de headers
        #HTTP, con el motivo -que viene en el cuerpo- sin leer: token vencido, tope diario de
        #posteos y cuenta mal vinculada se veían los tres igual. GraphError trae el JSON, y
        #el código va adelante, que es lo que lee el cron (publish.CODIGO_DE_GRAPH).
        error = cls.leer_error_de_graph(e)

        if error is not None:

            mensaje = error.get("error_user_msg") or error.get("message") or str(e)

            codigo = error.get("code", "")
            if error.get("error_subcode"):
                codigo = "{}/{}".format(codigo, error["error_subcode"])

            return "Error de Instagram {}: {}".format(codigo, mensaje)

        error_str = str(e)
        if "Media ID is not available" in error_str:
            return "Error: Media ID no está disponible. El contenedor de medios puede no haberse creado correctamente o haber expirado."

        return error_str

    @classmethod
    def update_adoptado_comment(cls, account, animal):

        #el mismo corte que publish(): esto comenta en la cuenta real de la organización y
        #la máquina de desarrollo tiene el token de producción, así que correr
        #update_status_in_ig desde local dejaba comentarios de verdad en posts de verdad
        if settings.ENV == "LOCAL":
            return "ENV=LOCAL: no se comenta. Se hubiera comentado que {} ya fue adoptad{}.".format(
                animal.nombre, "o" if animal.sexo == "M" else "a",
            )

        service = FacebookApiService(account=account)

        if not animal.instagram_post_id:
            return

        update_text = "¡Actualización: Ya fue adoptad{}!".format("o" if animal.sexo == "M" else "a")
        enconded_text = urllib.parse.quote(update_text)

        data = {
            "message": update_text,
        }

        url = "{}/comments".format(animal.instagram_post_id)
        data = service.facebook.request(url, **data)

        animal.instagram_comment_id = data["id"]
        animal.save()

        logger.info("Comentario de adoptado en el post de %s: %s", animal.nombre, animal.instagram_media_url)

        return data

    @classmethod
    def get_all_posts(cls, account, limit=None):

        service = FacebookApiService(account=account)

        url = "{}/media?fields=caption,permalink".format(
            account.business_account_id,
        )

        posts = []

        while True:

            data = service.facebook.request(url)

            if not data["data"]:
                break

            next = data["paging"]["cursors"]["after"]

            posts.extend(data["data"])

            url = "{}/media?fields=caption,permalink&after={}".format(
                account.business_account_id,
                next,
            )

            if limit is not None and len(posts) >= limit:
                break

        if limit is not None:
            return posts[:limit]

        return posts

    @classmethod
    def buscar_post_por_id(cls, posts, post_id):

        for post in posts:
            if str(post.get("id")) == str(post_id):
                return post

        return None

    @classmethod
    def buscar_post_por_nombre(cls, posts, animal):
        """El primer post cuyo caption sea el de este animal, del más nuevo al más viejo."""

        nombre = (animal.nombre or "").strip().lower()
        if not nombre:
            return None

        #el caption arranca con "¡<nombre> en Adopción Responsable!" (tools/generartexto.txt),
        #y los signos son lo único que lo hace específico: sin ellos el post de "Bella Luna"
        #también matchea para "Luna". El match suelto queda de fallback para los posts
        #viejos, escritos a mano antes de la plantilla.
        exacto = "¡{} en adopción responsable!".format(nombre)
        suelto = "{} en adopción responsable".format(nombre)

        for clave in (exacto, suelto):
            for post in posts:
                #hay posts sin caption y ahí post.get("caption", "") devolvía None, no ""
                caption = (post.get("caption") or "").lower()
                if clave in caption:
                    return post

        return None

    @classmethod
    def get_post_for(cls, posts, animal):
        """Le completa al animal el post de Instagram que le corresponde.

        Antes buscaba el nombre adentro del caption, recorría los 50 posts sin cortar en el
        primero que matcheaba -o sea que ganaba el último- y asignaba sin mirar si el animal
        ya tenía instagram_post_id. Dos gatas llamadas Luna alcanzan, y Luna, Mía y Simba se
        repiten todo el tiempo: a la que acababa de publicar se le pisaba el post con el de
        la vieja, y cuando se adoptaba update_status_in_ig comentaba "¡Ya fue adoptada!" en el
        post de la otra, que seguía buscando hogar.
        """

        if animal.instagram_post_id:
            #el que ya publicó bien y sólo se quedó sin permalink: no hay nada que adivinar,
            #su post es el que tiene guardado
            post = cls.buscar_post_por_id(posts, animal.instagram_post_id)
            if post is None:
                logger.info(
                    "El post %s de %s no está entre los últimos posts de la cuenta",
                    animal.instagram_post_id, animal.nombre,
                )
                return None
        else:
            post = cls.buscar_post_por_nombre(posts, animal)
            if post is None:
                logger.info("No se encontró el post de %s en la cuenta", animal.nombre)
                return None

            #el caption es una adivinanza, y un post ya tiene dueño o no lo tiene: si ese
            #post es de otro animal, adivinarlo de nuevo se lo saca. Lo cobraba el animal
            #que quedó publicado=True sin post_id -un proceso muerto en el medio de la
            #subida-, que entra a este cron sin post: se llevaba el de la otra Luna, y
            #cuando después se marcaba adoptado update_status_in_ig comentaba "¡Ya fue
            #adoptada!" en el post de una gata que seguía buscando hogar.
            if Animal.objects.filter(instagram_post_id=post["id"]).exclude(id=animal.id).exists():
                logger.warning(
                    "El post %s ya es de otro animal: no se le asigna a %s",
                    post["id"], animal.nombre,
                )
                return None

            animal.instagram_post_id = post["id"]

        animal.instagram_media_url = post.get("permalink") or ""
        animal.save(update_fields=["instagram_post_id", "instagram_media_url"])

        logger.info("Post %s guardado para %s", post["id"], animal.nombre)

        return post

    @classmethod
    def send_message(cls, account, message):

        #también escribe con la cuenta real de la organización: desde local el mensaje
        #le llegaba de verdad al destinatario
        if settings.ENV == "LOCAL":
            return "ENV=LOCAL: no se manda. Se hubiera mandado:\n{}".format(message)

        url = "/{}/messages".format(
            account.business_account_id,
        )
        service = FacebookApiService(account=account)

        data = {
            "recipient": {"id": "10207259956078476" },
            "message": {"text": message }
        }

        try:
            data = service.facebook.request(url, **data)
        except Exception as e:
            #show_error trae el código y el motivo de Graph
            logger.warning("No se pudo mandar el mensaje por Instagram: %s", cls.show_error(e))


