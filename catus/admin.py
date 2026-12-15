import logging

from django import forms
from django.contrib import admin
from django.shortcuts import redirect
from django.urls import path, reverse, re_path

from catus.models import Animal, AnimalImage, Contrato, ContratoPersona, EstadoFormulario, CatusUser, FacebookAccount, ChatGTPResponse
from forms_builder.forms.admin import FormAdmin
from forms_builder.forms.models import Form, FormEntry, FieldEntry
from django.contrib.auth.models import Group, User
from django.contrib.sites.models import Site

from django.utils.safestring import mark_safe
from catus.services import estados
from catus.services.instagram_auto import InstagramAutoService
from catus.services.mail import MailService

logger = logging.getLogger(__name__)


class AnimalImageAdmin(admin.StackedInline):

    model = AnimalImage


class FilaDelListadoForm(forms.ModelForm):
    """Cada fila del listado de animales, que se edita ahí mismo.

    "Guardar" manda las 100 filas como se veían al abrir la página, y el listado queda abierto
    un rato largo: mientras tanto el cron publica en Instagram, vence avisos, y un rescatista
    marca una adopción. Por eso cada campo viaja con el valor que se mostró (el input
    "initial-" de Django) y se escribe solo el que la persona cambió en la pantalla. Si ese
    mismo campo además cambió en la base, no se elige por ella: la fila dice qué pasó.
    """

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        #los de list_editable: el id de la fila lo agrega después el formset
        self.editables = list(self.fields)
        for nombre in self.editables:
            self.fields[nombre].show_hidden_initial = True

    def clean(self):

        super().clean()

        for nombre in self.editables:

            if nombre not in self.cleaned_data:
                continue

            campo, entrada = self.fields[nombre], self[nombre]
            actual = self.initial.get(nombre)
            visto = self.data.get(entrada.html_initial_name)

            sin_tocar = visto is not None and nombre not in self.changed_data
            if sin_tocar or not campo.has_changed(actual, entrada.data):
                #fuera de cleaned_data el formulario no lo escribe: queda el valor de la base
                self.cleaned_data.pop(nombre)
                if nombre in self.changed_data:
                    self.changed_data.remove(nombre)
                continue

            if visto is None:
                self.add_error(nombre, "Esta página quedó vieja: recargala y volvé a hacer el cambio.")
            elif campo.has_changed(actual, visto):
                self.add_error(nombre, "Cambió mientras tenías el listado abierto: ahora está en \"{}\". Volvé a dejarlo como lo "
                                       "viste para guardar el resto, o recargá la página.".format(self.como_se_lee(nombre, actual)))

        return self.cleaned_data

    def como_se_lee(self, nombre, valor):

        if isinstance(valor, bool):
            return "sí" if valor else "no"
        return dict(self.fields[nombre].choices).get(valor, valor)


class AnimalAdmin(admin.ModelAdmin):

    list_display = ["nombre", "usuario", "sexo", "edad", "zona", "fecha_ingreso", "fecha_adopcion", "estado", "instagram_listo_para_publicar", "instagram_publicado", "aprobado", "ig_link", "utilidades"]
    list_editable = ("estado", "instagram_listo_para_publicar", "instagram_publicado", "aprobado")
    search_fields = ["nombre"]
    inlines = [AnimalImageAdmin]
    ordering = ("-fecha_ingreso",)
    actions = ['aprobar_animales']

    def get_urls(self):

        #el panel de animales estuvo acá un día antes de tener su página (catus/panel.py)
        return [
            path("en-adopcion/", lambda request: redirect(
                reverse("panel:animales") + ("?" + request.GET.urlencode() if request.GET else ""))),
        ] + super().get_urls()

    def get_changelist_form(self, request, **kwargs):

        return super().get_changelist_form(request, **{"form": FilaDelListadoForm, **kwargs})

    def usuario(self, obj):

        return "{} ({})".format(obj.cargado_por.email if obj.cargado_por else "", obj.cargado_por.get_instagram() if obj.cargado_por else "")

    def ig_link(self, obj):

        if not obj.instagram_media_url:
            return ""

        return mark_safe("<a target='_blank' href='{}'>IG link</a>".format(obj.instagram_media_url))

    def utilidades(self, obj):

        links = "<a target='_blank' href='/tools/generarimagen/{}/'>Generar Imagen</a>".format(obj.id)

        #al dar de baja a un rescatista sus animales quedan con cargado_por en NULL
        #(SET_NULL). Este link estaba fuera del if y tumbaba el listado entero.
        if obj.cargado_por is not None:
            links += " | <a target='_blank' href='/user/settingslogin/?user_id={}'>Login as user</a>".format(obj.cargado_por.id)
            links += " | <a target='_blank' href='/tools/preguntaradopcion/?user_id={}'>Preguntar Adopción</a>".format(obj.cargado_por.id)

        #Al que no está aprobado, el link a la cola del equipo, que es donde se aprueba (o
        #se decide no publicarlo). Antes era un link que aprobaba con un GET: lo disparaba
        #cualquier cosa que lo abriera. Desde acá también se aprueba con la acción en lote o
        #el tilde del listado.
        if not obj.aprobado:
            links += " | <a target='_blank' href='/tools/animalespendientes/#animal-{}' style='color: green; font-weight: bold;'>Revisar en la cola</a>".format(obj.id)

        return mark_safe(links)

    def save_model(self, request, obj, form, change):
        """El otro camino del admin: los tildes del listado y del formulario.

        La acción en lote no es la única forma de aprobar desde acá: `aprobado` está en
        list_editable, así que se aprueba (y se desaprueba) con un tilde en el listado,
        y por ahí no pasaba nada del posteo automático.

        Se mira el cambio y no el valor: agendar cada vez que se guarda un animal ya
        aprobado le devolvería la agenda a uno que el equipo canceló a propósito.
        """

        cambiados = getattr(form, "changed_data", [])

        #El tilde también es una persona aprobando, y es de las formas más usadas. Se
        #anota antes de guardar para que salga en el mismo save. Desaprobar limpia la
        #marca: retirar la aprobación es retirar la mirada, y si quedara puesta ese animal
        #le seguiría contando como historial al rescatista sin estar aprobado.
        if "aprobado" in cambiados:
            obj.aprobado_por_persona = obj.aprobado
            #aprobarlo es publicarlo ahora, salvo que en el formulario del animal también
            #haya puesto la fecha a mano
            if obj.aprobado and "fecha_ingreso" not in cambiados:
                estados.publicar_desde_ahora(obj)

        super().save_model(request, obj, form, change)

        if "aprobado" in cambiados:

            if obj.aprobado:
                InstagramAutoService().agendar(obj)
            else:
                #desaprobar es la forma de frenar una publicación que ya estaba en camino
                InstagramAutoService().cancelar(obj)

        #Destildar "listo para publicar" era el freno de mano del flujo viejo: ese tilde
        #era lo único que decidía si un animal salía. Con el posteo automático dejó de
        #frenar nada, porque la agenda vencida seguía puesta: preparar_publicaciones
        #levantaba al animal por la agenda, le volvía a prender la marca y el posteo que el
        #equipo creía frenado salía igual unos minutos después. cancelar() apaga la marca y
        #la agenda juntas, que es lo que el gesto quería decir.
        #Sólo cuando se apaga: marcar listo a mano es adelantar el posteo, no cancelarlo, y
        #borrarle la agenda ahí lo sacaría de la cola en vez de meterlo.
        if "instagram_listo_para_publicar" in cambiados and not obj.instagram_listo_para_publicar:
            InstagramAutoService().cancelar(obj)

    def aprobar_animales(self, request, queryset):
        """
        Acción personalizada para aprobar animales seleccionados
        """
        animales_aprobados = 0
        sin_aviso = 0
        mail_service = MailService()

        for animal in queryset:
            if animal.aprobado:
                continue

            animal.aprobado = True
            estados.publicar_desde_ahora(animal)

            #acá aprueba una persona del equipo, y eso es lo que cuenta el cron
            #automatic_approve para dar el "historial": contar cualquier animal aprobado
            #dejó de significar "lo miró alguien" cuando la revisión automática empezó a
            #aprobar sola.
            animal.aprobado_por_persona = True
            animal.espera_a_una_persona = False
            animal.save()
            animales_aprobados += 1

            #aprobar es lo que agenda el posteo en Instagram. El servicio se traga sus
            #propios errores, así que un problema acá no deja la tanda a medio aprobar.
            InstagramAutoService().agendar(animal)

            #un problema mandando un mail no puede dejar la tanda a medio aprobar
            try:
                mail_service.send_mail_aprobacion(animal)
            except Exception:
                sin_aviso += 1
                logger.exception("No se pudo avisar de la aprobación de %s", animal.nombre)

        if animales_aprobados == 1:
            message = "1 animal fue aprobado."
        else:
            message = "{} animales fueron aprobados.".format(animales_aprobados)

        if sin_aviso:
            message += " {} quedaron sin aviso por mail (mirá el log).".format(sin_aviso)

        self.message_user(request, message)

    aprobar_animales.short_description = "Aprobar animales seleccionados"


class FormAdmin(FormAdmin):

    list_display = ("title", "utilidades")
    list_editable = ()

    def utilidades(self, obj):

        links = "<a href='/admin/forms/form/{}/entries/show/'>Ver todos los formularios</a> | <a href='/admin/forms/form/{}/entries/export/'>Exportar formularios a Excel</a>".format(obj.id, obj.id)
        return mark_safe(links)


class CatusUserAdmin(admin.ModelAdmin):

    list_display = ("email", "handle", "get_instagram", "automatic_approve", "no_preguntar_adoptado", "animal_count", "login")
    list_editable = ("automatic_approve", "no_preguntar_adoptado")

    #este es el modelo de login, y al ser un ModelAdmin común el campo password salía
    #editable como texto: lo que se escribiera ahí se guardaba tal cual, sin hashear,
    #y esa persona después no podía entrar. Se cambia con "Cambiar contraseña" del
    #propio perfil o con manage.py changepassword.
    readonly_fields = ("password", "last_login", "date_joined")

    def animal_count(self, obj):

        return Animal.objects.filter(cargado_por=obj).count()

    def get_instagram(self, obj):

        return obj.get_instagram()

    def login(self, obj):

        return mark_safe("<a target='_blank' href='/user/settingslogin/?user_id={}'>Login</a>".format(obj.id))


class ChatGTPResponseAdmin(admin.ModelAdmin):

    list_display = ("created_at", "ig_url_for_chatgpt", "chatgpt_response")
    list_editable = ()


class EstadoFormularioAdmin(admin.ModelAdmin):

    list_display = ("fecha_ingreso", "estado", "persona_nombre", "gato", "animal_cargado_por", "tipo")
    search_fields = ["persona_nombre", "gato__nombre"]

    def animal_cargado_por(self, obj):

        #al borrar un animal, los formularios de sus candidatos quedan con gato en
        #NULL (SET_NULL) y este listado dejaba de abrirse
        if obj.gato is None or obj.gato.cargado_por is None:
            return ""

        return obj.gato.cargado_por.get_instagram()


class FieldEntryAdmin(admin.ModelAdmin):

    list_display = ("entry", "field_id", "value")


#admin.site.unregister(User)
admin.site.unregister(Group)
admin.site.unregister(Form)

admin.site.register(Animal, AnimalAdmin)
admin.site.register(Form, FormAdmin)
admin.site.register(FormEntry)
admin.site.register(FieldEntry, FieldEntryAdmin)
admin.site.register(EstadoFormulario, EstadoFormularioAdmin)
admin.site.register(CatusUser, CatusUserAdmin)
admin.site.register(AnimalImage)
admin.site.register(FacebookAccount)

admin.site.register(Contrato)
admin.site.register(ContratoPersona)
admin.site.register(ChatGTPResponse, ChatGTPResponseAdmin)
