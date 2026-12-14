import logging

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse, re_path

from catus.models import Animal, AnimalImage, Contrato, ContratoPersona, EstadoFormulario, CatusUser, FacebookAccount, ChatGTPResponse
from forms_builder.forms.admin import FormAdmin
from forms_builder.forms.models import Form, FormEntry, FieldEntry
from django.contrib.auth.models import Group, User
from django.contrib.sites.models import Site

from django.utils.safestring import mark_safe
from catus.services import en_adopcion
from catus.services.instagram_auto import InstagramAutoService
from catus.services.mail import MailService

logger = logging.getLogger(__name__)


class AnimalImageAdmin(admin.StackedInline):

    model = AnimalImage


class AnimalAdmin(admin.ModelAdmin):

    list_display = ["nombre", "usuario", "sexo", "edad", "zona", "fecha_ingreso", "fecha_adopcion", "estado", "instagram_listo_para_publicar", "instagram_publicado", "aprobado", "ig_link", "utilidades"]
    list_editable = ("estado", "instagram_listo_para_publicar", "instagram_publicado", "aprobado")
    search_fields = ["nombre"]
    inlines = [AnimalImageAdmin]
    ordering = ("-fecha_ingreso",)
    actions = ['aprobar_animales']

    def get_urls(self):

        #antes que las del admin, que terminan en un <path:object_id>/ que se queda con todo
        return [
            path("en-adopcion/", self.admin_site.admin_view(self.en_adopcion_view), name="catus_animal_en_adopcion"),
            path("en-adopcion/<int:animal_id>/formularios/", self.admin_site.admin_view(self.formularios_view),
                 name="catus_animal_formularios"),
        ] + super().get_urls()

    def _ve_los_formularios(self, request):
        """Los dos traen datos de quienes se postularon. admin_view ya pidió entrar al admin;
        esto es para una cuenta del equipo con permisos recortados."""

        if not self.has_view_permission(request) or not request.user.has_perm("catus.view_estadoformulario"):
            raise PermissionDenied

    def en_adopcion_view(self, request):
        """El panel: los animales en adopción con cuántos formularios tiene cada uno."""

        self._ve_los_formularios(request)
        orden = en_adopcion.orden_valido(request.GET.get("o"))
        pagina = en_adopcion.pagina_de_animales(request.GET.get("p"), orden)

        return TemplateResponse(request, "admin/catus/animal/en_adopcion.html", {
            **self.admin_site.each_context(request),
            "title": "Animales en adopción",
            "opts": self.opts,
            "orden": orden,
            "columnas": en_adopcion.columnas(orden),
            "opciones": en_adopcion.opciones(),
            "pagina": pagina,
            "paginas": pagina.paginator.get_elided_page_range(pagina.number, on_each_side=2, on_ends=1),
        })

    def formularios_view(self, request, animal_id):
        """La subtabla de un animal, que el panel pide al desplegarlo y al cambiarla de página."""

        self._ve_los_formularios(request)
        animal = get_object_or_404(Animal, id=animal_id)

        return TemplateResponse(request, "admin/catus/animal/_formularios.html", {
            "animal": animal,
            "pagina": en_adopcion.pagina_de_formularios(animal, request.GET.get("p")),
        })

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
