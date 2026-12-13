"""Los datos de formulario.spec.js: el formulario de perros con las preguntas que toca el JS
de preadoption.html, y los animales. Corre adentro del Django de prueba (ver README.md):

    python manage.py shell < jstests/formulario-datos.py
"""
from django.utils import timezone
from forms_builder.forms.models import Field, Form
from catus.models import Animal, EstadoFormulario

assert not EstadoFormulario.objects.exists() and not Form.objects.exists(), "esto no es una base vacía"

TEXTO, MAIL, DESPLEGABLE, ARCHIVO = 1, 3, 6, 9
form = Form.objects.create(title="FORMULARIO DE PRE ADOPCIÓN", slug="formulario-de-pre-adopcion-para-perros",
                           intro="<h4>REQUISITOS</h4><ul><li>Ser mayor de 21.</li></ul>" + "<p>Requisito.</p>" * 25,
                           response="Recibido, gracias", button_text="Enviar formulario")
for label, tipo, extra in (
    ("Perro a adoptar", DESPLEGABLE, {"required": True, "choices": "0"}),
    ("Nombre y Apellido", TEXTO, {"required": True}),
    ("Email", MAIL, {"required": True}),
    ("4. ¿Tenés balcón, terraza, patio o jardín? (Sí / No)", DESPLEGABLE, {"required": True, "choices": "Si,No"}),
    ("Fotos protección 1", ARCHIVO, {"required": False}),
    ("Fotos protección 2", ARCHIVO, {"required": False}),
    ("Foto 1", ARCHIVO, {"required": False}),
    ("Foto 2", ARCHIVO, {"required": False}),
):
    print(Field.objects.create(form=form, label=label, field_type=tipo, **extra).slug)

for nombre in ("Ruffino", "Toby"):
    print(nombre, Animal.objects.create(nombre=nombre, tipo="P", estado="D", aprobado=True, fecha_ingreso=timezone.now()).id)
