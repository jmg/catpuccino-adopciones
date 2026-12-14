"""El panel de animales del equipo: fuera del Django admin, con su propio diseño, pero con su
misma puerta. Los datos los arma services/panel_animales.py.

Cuelga de ADMIN_URL (catus_project/urls.py), y no de catus/views, a propósito. django-conventions
le daría una ruta que cualquiera puede adivinar, y al no tener sesión manda al login del admin:
alcanzaba con probarla para enterarse de la URL del admin, que es secreta.
"""
from functools import wraps

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path

from catus.models import Animal, EstadoFormulario
from catus.services import panel_animales

app_name = "panel"


def _con_la_llave_del_admin(vista):
    """admin_view pide entrar al admin (y no deja guardar la página en caché). Los permisos son
    para una cuenta del equipo que los tenga recortados: acá hay datos de quienes se postularon."""

    @wraps(vista)
    def con_permiso(request, *args, **kwargs):
        if not all(admin.site.get_model_admin(modelo).has_view_permission(request) for modelo in (Animal, EstadoFormulario)):
            raise PermissionDenied
        respuesta = vista(request, *args, **kwargs)
        #la URL de esta página es secreta: los links que salen de acá (la ficha pública, el sitio,
        #Instagram) no tienen que contarla
        respuesta["Referrer-Policy"] = "no-referrer"
        return respuesta

    return admin.site.admin_view(con_permiso)


@_con_la_llave_del_admin
def animales(request):

    filtros = panel_animales.Filtros(request.GET)
    pagina = panel_animales.pagina_de_animales(filtros, request.GET.get("p"))
    for animal in pagina:
        animal.url_rescatista = filtros.url(r=animal.cargado_por_id)
    numeros = pagina.paginator.get_elided_page_range(pagina.number, on_each_side=2, on_ends=1)

    return TemplateResponse(request, "panel/animales.html", {
        "filtros": filtros,
        "pestanas": filtros.pestanas(panel_animales.cuentas_por_situacion(filtros)),
        "pagina": pagina,
        "paginas": [(numero, filtros.url(p=numero) if isinstance(numero, int) else "") for numero in numeros],
        "url_anterior": filtros.url(p=pagina.number - 1),
        "url_siguiente": filtros.url(p=pagina.number + 1),
    })


@_con_la_llave_del_admin
def formularios(request, animal_id):
    """Los formularios de un animal, que la página pide al desplegarlo y al cambiar de página."""

    animal = get_object_or_404(Animal, id=animal_id)
    pagina = panel_animales.pagina_de_formularios(animal, request.GET.get("p"))

    return TemplateResponse(request, "panel/_formularios.html", {
        "animal": animal,
        "pagina": pagina,
        "paginas": pagina.paginator.get_elided_page_range(pagina.number, on_each_side=1, on_ends=1),
    })


urlpatterns = [
    path("", animales, name="animales"),
    path("<int:animal_id>/formularios/", formularios, name="formularios"),
]
