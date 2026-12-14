# Tests de navegador del selector de recorte

Prueban en un Chromium de verdad las dos mitades del selector con el que se elige qué
parte de la foto sale en el posteo de Instagram:

- `catus/static/js/crop-widget.js`, el selector en sí (`crop.spec.js`,
  `crop-orientaciones.spec.js`);
- el bloque `<script>` de `catus/templates/animal/edit.html`, que es el que lo cablea al
  formset de fotos (`crop-formset.spec.js`).

Y, de ese mismo bloque, la guarda del botón "Guardar Cambios" (`guardar.spec.js`): se
apaga en cuanto sale el formulario, para que un doble clic no cargue dos veces el mismo
animal, y vuelve a andar si algo frenó el envío, si la persona vuelve atrás con el
navegador o, a los 90 segundos, si la navegación se cortó sin cambiar de página. Contra
el doble clic protege esta guarda y no el server: el server busca el duplicado y después
guarda, sin lock, así que frena al segundo envío sólo si llega después de que el primero
se guardó.

Todo con dos perfiles:

- **desktop**: 1280×800, mouse.
- **mobile**: iPhone 13 (390×844), touch de verdad por CDP.

Los dos perfiles corren los mismos 72 tests. No es redundante: el caso que motivó todo
esto —la foto vertical sacada con el celular— sólo aparece en mobile, y el tamaño de
letra de la vista previa y el desborde horizontal sólo se notan con la pantalla angosta.

## Correr

```bash
cd jstests
npm install                 # una sola vez
npx playwright install chromium   # una sola vez, baja el navegador
npm test                    # los dos perfiles
npm run test:mobile         # sólo el celular
npx playwright test --ui    # modo interactivo, para mirar qué pasa
```

Nada de esto toca el sitio: `jstests/` está fuera de `catus/static/`, así que
`collectstatic` no lo copia y no se sirve. `node_modules/` está en `.gitignore`.

## Cómo está armado

- **`server.js`** sirve los estáticos en las **mismas rutas que producción**
  (`/static/js/crop-widget.js`, `/static/vendor/cropper/…`). Los tests cargan el archivo
  de verdad, no una copia que se puede desincronizar. Sin dependencias: `http` y `fs`.
- **`fixtures/harness.html`** monta el widget copiando el cableado de
  `catus/templates/tools/generarimagen.html`: cuatro inputs con el recorte, un botón que
  abre el selector con las dos posiciones (nombre y edad/sexo), y un `onSave` que escribe
  las fracciones en los inputs. **Si ese template cambia cómo llama a
  `CatusCrop.open()`, hay que actualizar el harness**, o los tests van a seguir en verde
  probando un cableado que ya no existe.
- **`fixtures/harness-formset.html`** es el otro lugar donde se usa el selector: el
  formset de fotos de `animal/edit.html`, con N filas, índices armados a mano y filas que
  se agregan después de cargar la página. Acá el JS **no se copia**: ver
  [El JS del formset sale del template, no de una copia](#el-js-del-formset-sale-del-template-no-de-una-copia).
- **`fixtures/harness-guardar.html`** es el `<form>` de `animal/edit.html` con lo mínimo
  para el botón de guardar: el mismo id y clase, los dos botones "Guardar Cambios" y un
  campo obligatorio. El JS tampoco se copia. El POST lo contesta `guardar.spec.js` con un
  204, que deja la página como estaba al enviar: dejarlo colgado sería más parecido a una
  subida lenta, pero con una navegación pendiente Playwright no deja ni evaluar la página.
  Para la navegación que se corta (Detener, Esc) lo corta con `route.abort("aborted")`, el
  `net::ERR_ABORTED` con el que Chromium se queda en la página, y los 90 segundos los
  adelanta con el reloj de Playwright (`page.clock`).
- **`fixtures/harness-vendor.html`** (`vendor.spec.js`) carga jQuery, Bootstrap y los
  plugins como `base.html` y usa un poco de cada uno: la barra (collapse y el desplegable,
  también con el Popper 2 del panel cargado), las pestañas del panel, un modal, un carrusel
  con `interval: false`, el slider de fotos del formulario, alertify y SweetAlert. Es el
  que hay que mirar al subir de versión cualquiera de esas librerías.
- **`template-js.js`** (no es un spec) recorta el JS de `animal/edit.html` para los dos
  harness que lo usan.
- **`vista-previa.js`** (no es un spec) tiene el oráculo de dónde dibuja
  `ImageService.add_nombre_y_edad` la barra del nombre y el renglón de edad y sexo, y
  mide dónde quedaron en la vista previa. Lo usan `crop.spec.js` y `crop-formset.spec.js`.
  Si el server cambia esas coordenadas, hay que cambiarlas ahí.
- **`fixtures/jpeg.js`** arma las fotos en el navegador con canvas y les inserta a mano
  un segmento EXIF APP1 con el `Orientation` que se pida. Así no hay que versionar
  binarios ni depender de Pillow. Van como `data:` URL, que es el camino en el que Cropper
  lee el base64 directo sin XHR: los tests no dependen de la red ni de CORS.

## El JS del formset sale del template, no de una copia

`fixtures/harness-formset.html` **tenía pegado** el bloque `<script>` de
`catus/templates/animal/edit.html`. Se revirtió a mano el arreglo de `updateRemoveAdded`
en el template, se corrió `npx playwright test` y pasaron los 116. Estaban probando el
copy/paste, que nadie había revertido: un test que no se pone en rojo cuando el código se
rompe no está probando ese código.

Ahora el harness pide el JS con un `<script src="/template-js/animal-edit.js">` y quien lo
sirve es `crop-formset.spec.js`, con un `page.route()`. Lo que sirve lo arma
`jsDelTemplate()`, en `template-js.js` (lo usa también `guardar.spec.js`), que:

1. lee `catus/templates/animal/edit.html` del disco,
2. recorta su único `<script>` sin atributos (los demás son `<script src=…>`),
3. reemplaza la sintaxis de Django que hay adentro, y
4. lo devuelve como `text/javascript`.

**Lo único que se sustituye hoy es `{{ csrf_token }}`**, por el string `csrf-de-prueba`.
Es el token que el template manda en el POST de `/animal/validatename/`, que en el harness
no se llama nunca. La lista vive en `RESUELTO_POR_DJANGO`, en `template-js.js`, y si
aparece otra expresión el extractor **corta con un error** en vez de servir JS mal armado:
un `{{ … }}` suelto es un `SyntaxError` que dejaría la página sin enganchar nada y los
tests en rojo sin decir por qué. Si agregás una, agregala también acá para que se sepa qué
se está sustituyendo.

Lo que el harness sí sigue teniendo copiado es el **HTML** alrededor: los ids del formset,
el molde `#empty_form` y dónde cuelga el `<img>` de la foto ya cargada. Si `edit.html`
cambia eso, hay que actualizar el harness. Y como el JS del template arranca llamando a
`tinymce.init()` —tinymce se sirve de `/static/js/tinymce/`, que no está en el repo—, el
harness le deja un doble vacío; sin eso el `ReferenceError` corta el `$(document).ready()`
antes de llegar al formset.

Efecto lateral esperable: abrir `fixtures/harness-formset.html` a mano en el navegador da
una pantalla muerta, sin botones de recorte. El JS lo pone el test.

> **Pendiente, prolijo:** esto le corresponde más a `server.js`, que ya sirve archivos del
> repo. Sería una rama más en `resolver()`: `/template-js/animal-edit.js` → recortar el
> `<script>` de `catus/templates/animal/edit.html`, sustituir `{{ csrf_token }}`, servirlo
> como `.js`. Está del lado del test porque `server.js` lo estaba tocando otro cambio al
> mismo tiempo. Si se muda, **los harness no se enteran**: siguen pidiendo la misma URL, y
> lo que se saca de los specs es el `page.route()`; `template-js.js` pasa a usarlo el server.

## Por qué hace falta EXIF de verdad

El bug que estos tests cuidan sólo aparece con una foto rotada. Cropper corre con
`checkOrientation` (default), y entonces:

1. lee el EXIF por su cuenta,
2. le pone `image-orientation: 0deg !important` al clon para que el navegador **no**
   auto-oriente, y
3. aplica la rotación él, guardándola en `imageData.rotate`.

Resultado: `getData()` devuelve el cuadro medido en el marco **rotado** (el que ve la
persona) mientras que `naturalWidth`/`naturalHeight` siguen siendo los del archivo crudo.
Dividir por el lado equivocado hacía que el rescatista eligiera la cara del gato y se
publicara otra parte. Una foto de 4032×3024 con `Orientation=6` se ve como 3024×4032.

## Lo que cubre, comprobado por mutación

Cada arreglo se revirtió a mano y se confirmó que algún test lo agarra:

| Se rompe esto en `crop-widget.js` | Lo detecta |
|---|---|
| `marcoVisible` ignora la rotación EXIF | 4 tests (los dos perfiles × 2 casos) |
| se saca el `disabled` inicial de "Guardar recorte" | 2 |
| el `font-size` de la vista previa vuelve a ir en `%` | 4 |
| se saca el guard `if (!cropper) return` | 2 |
| la edad vuelve a ubicarse según la posición del nombre | 6 (los dos perfiles × las 2 combinaciones cruzadas, y la fila con posiciones guardadas del formset) |
| la ayuda vuelve a decir "A la derecha ves cómo queda el posteo" | 2 |

Y lo mismo con el JS del formset, que hasta que dejó de ser copia no se podía comprobar:

| Se rompe esto en `animal/edit.html` | Lo detecta |
|---|---|
| `updateRemoveAdded` vuelve a las dos `.prev().remove()` | 4 (los dos perfiles × 2 tests de "borrar una fila recién agregada") |
| `field(index, name)` ignora el índice y apunta siempre a la fila 0 | los 20 |
| el selector vuelve a recibir el nombre fijo arriba y no la posición de la edad | 2 (los dos perfiles × "una foto con posiciones guardadas usa las suyas") |

Y la guarda de "Guardar Cambios" (corrido en desktop):

| Se rompe esto en la guarda de `animal/edit.html` | Lo detecta |
|---|---|
| los botones no se apagan | "un doble clic manda un solo POST" y "volver atrás con el navegador los vuelve a prender" |
| se saca la marca que frena al segundo envío antes de que se apaguen los botones | "dos envíos pegados…" |
| la marca no se levanta cuando otro código frenó el envío | "si otro código frena el envío…" |
| se saca el `pageshow` | "volver atrás con el navegador los vuelve a prender" |
| se saca el `setTimeout` que los prende a los 90 segundos (o se corre el template de antes) | "si la navegación se corta…" |
| los prende a los 5 segundos | "si la navegación se corta…" (a los 10 todavía tienen que estar apagados) |
| los prende enseguida (0 ms) | "un doble clic…", "volver atrás…" y "si la navegación se corta…" |

## Lo que NO cubre

El clamp de `toFractions` (encerrar el cuadro dentro de la foto) **no tiene test**, y no
es un descuido: con `viewMode: 1` Cropper llama a `limitCropBox` y ya mantiene el cuadro
adentro, así que desde la interfaz no hay forma de llegar a ese caso. Es código
defensivo. Si algún día se cambia `viewMode`, ese clamp pasa a ser alcanzable y conviene
escribirle un test.

Tampoco se prueba acá el `{% localize off %}` de los templates: eso es del lado de Django
—es el valor que el server **escribe** en el input— y vive en la suite de Python. Lo que
sí se prueba acá es la otra mitad: que el JS escriba las fracciones con punto y no con
coma.

## La portada

Además del recorte, acá se prueba el JS de la portada (`catus/static/js/index.js` y
`modern-effects.js`), cada uno sobre su harness con el HTML copiado de
`catus/templates/home/index.html` y `adoption/card.html` (si cambian sus ids, clases o
`data-*`, hay que actualizarlos):

- `portada.spec.js` (`harness-portada.html`): los carruseles de las tarjetas y el orden.
- `buscador.spec.js` (`harness-buscador.html`): las zonas sugeridas, escapadas.
- `filtros.spec.js` (`harness-filtros.html`): la búsqueda sin tildes ni mayúsculas y en el
  sexo y la edad, los botones Machos/Hembras y Cachorros/Adultos, la búsqueda en la URL
  (`?buscar=`, `?tipo=`, `?sexo=`, `?edad=`) y el "sin resultados".
- `mostrar-mas.spec.js` (`harness-mostrar-mas.html`, con el CSS del sitio): que las tarjetas
  que aparecen después de "Cargar más" o de una búsqueda tengan su "Mostrar más". Con el
  JS de antes (medir una sola vez, al cargar) fallan los 6 tests de tarjetas que aparecen
  después, en los dos perfiles: la 17 arranca oculta también en la compu, donde el CSS
  oculta recién de la 16 en adelante. `showMore()` no está en `index.js`: es del script del
  head de `base.html`, y el harness lo carga de `/template-js/base.js`.
- `toque-temprano.spec.js` (`harness-toque-temprano.html` y `panel-demorado.js`, que el test
  demora): un toque antes de que lleguen los scripts del final de la página. "Ya se adoptó"
  se hace al llegar, una sola vez aunque se toque varias; "Mostrar más" anda de entrada; si
  el script no llega no se hace nada, y una función que no existe sigue dando su error. El
  script es el `<script id="antes-de-cargar">` de `catus/templates/base.html`, que
  `server.js` recorta del template (`jsDeLaBase()`, en `template-js.js`). Con ese bloque vacío
  fallan 7 de los 11 tests, en cada perfil: los 6 que tocan antes de que llegue el script y
  el de "Mostrar más" de `mostrar-mas.spec.js`.

## El formulario de pre-adopción

`formulario.spec.js` prueba `catus/templates/adoption/preadoption.html` en la página que sirve
Django, no en un harness: casi todo su JS depende de lo que arma el template (los animales, el
tipo de formulario, las cookies). Cubre "Aceptar" con `index.js` o jQuery sin bajar, y lo que
pasa al tocar "Enviar" cuando el animal ya no está en adopción. Con el template de antes fallan
6 de los 16 tests.

También que recargar "Recibimos tu formulario" no lo manda de nuevo ni borra lo que se esté
contestando para otro animal.

`formulario-fotos.spec.js` prueba, en la misma página, que las fotos se achican en el celular
(`catus/static/js/achicar-fotos.js`). Comprobado sacando cada protección:

| Se saca esto | Lo detecta |
|---|---|
| el control de que el navegador endereza las fotos (EXIF) | "en un navegador que no endereza…" |
| el control de foto vacía o de un solo color | "si el navegador no dibuja nada…" y "…la deja toda negra…" |
| el control de que el input sigue teniendo la misma foto | "si cambia la foto mientras se achica…" |
| el ahorro mínimo | "si no se ahorra nada…" |

La foto de prueba es de 2800×2100 y no de 12 Mpx: con un canvas más grande, el WebKit de
Playwright devuelve una foto negra sin avisar.

Necesita un Django con una base vacía, en modo de prueba (SQLite) y **sin mandar mails**:

```bash
export ENV=TEST
python manage.py migrate -v0
python manage.py shell < jstests/formulario-datos.py   # el formulario de perros, Ruffino y Toby
python manage.py runserver 8099                        # con EMAIL_BACKEND "dummy" en settings_local.py
```

Y en otra terminal:

```bash
cd jstests
npx playwright install chromium webkit   # una sola vez
npm run test:formulario                  # DJANGO_URL=... si no está en 127.0.0.1:8099
```

`formulario-server.js` va adelante de Django: sirve `/static/` del disco y pasa el resto. El
perfil `iphone` es WebKit de verdad, porque el navegador de Instagram, de donde llega la
mayoría, es ese motor. En Ubuntu 26.04 el WebKit de la versión fijada no arranca (le faltan
librerías del sistema): anda el de `npm i --no-save @playwright/test@1.65.0`.
