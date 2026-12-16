# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Django 5.2 (Python 3.12) site for **Catpuccino Adopciones** (adopciones.catpuccino.org): a pet-adoption
platform where rescuers publish cats and dogs, the public submits pre-adoption / transit
forms, and admins track each candidate through to a signed adoption contract PDF. It also
auto-publishes listings to Instagram via the Facebook Graph API and drafts listing text
with the OpenAI API.

All user-facing copy, model field names and template names are in **Spanish** (`LANGUAGE_CODE = es-ar`,
`TIME_ZONE = America/Argentina/Buenos_Aires`). Keep new code in the same language as the
surrounding code — `gato`, `estado`, `cargado_por`, `aprobado`, `fecha_ingreso` are domain
terms, not incidental naming.

Single Django app `catus/`, project package `catus_project/`.

## Commands

The shell scripts hardcode a virtualenv at `/home/jm/Envs/catus`, which only exists on the
author's machine. In any other environment run `manage.py` directly.

```bash
python manage.py runserver localhost:8000   # dev server (ENV unset => LOCAL => DEBUG=True)
python manage.py check
python manage.py migrate
python manage.py makemigrations catus
python manage.py shell
python manage.py collectstatic --noinput
python manage.py test catus                 # the whole suite
python manage.py test catus.tests.test_crop                          # one module
python manage.py test catus.tests.test_crop.CleanCropTest.test_rechaza_infinitos_y_nan   # one test
```

## Tests

`catus/tests/` holds the suite; `catus/tests/factories.py` builds the objects (`make_animal`,
`make_user`, `make_estado_formulario`, `uploaded_photo`). Tests and their names are in
Spanish, like the rest of the code.

Views are exercised by calling them directly with `RequestFactory` — either
`ViewClass.as_view()(request, **kwargs)` when the test cares about the permission mixins, or
by instantiating the view and setting `view.request` when it only needs one method. That
sidesteps the URLconf, which `django-conventions` builds by walking the view classes and
which needs the whole project booted.

Most tests double as a record of a bug that reached production: their docstring says what
used to break and for whom. When touching that code, keep the assertion.

`jstests/` runs the real JS and CSS in Chromium (Playwright, desktop and iPhone profiles)
against copied HTML harnesses in `jstests/fixtures/`: the crop selector, the save guard, the
homepage carousels and sort (`portada.spec.js`), the zone suggestions (`buscador.spec.js`),
the search and filters (`filtros.spec.js`), "Mostrar más" (`mostrar-mas.spec.js`) and taps that
come before the page's scripts (`toque-temprano.spec.js`, on the head script of `base.html`). If
`card.html` or `home/index.html` change their ids, classes or `data-*`, update the harnesses.
`formulario.spec.js` and `formulario-fotos.spec.js` are apart (`npm run test:formulario`): they
run the pre-adoption page as a test Django serves it, in WebKit and Chromium.

`./dev_tools.sh <shell|migrate|makemigrations|createsuperuser|collectstatic|test|check|clean|requirements|backup|reset_db>`
wraps the same commands behind the author's venv. `./start.sh [port]` and `./run_dev.sh`
start the server the same way.

**Production runs on DeployCloud** (app `adopciones`), not on the old droplet, whose
`deploy.sh`/`server.sh` were removed from the repo. The image is built by
`deploycloud/build.sh adopciones` in the **catpuccino** repo, from the **`deploycloud`
branch as committed** (`git archive`, so push before building), with the packages that
`requirements.txt` names pinned by `constraints.prod.txt`; `deploycloud/scan.sh` fails the
build on any known vulnerability not listed in `pip-audit-accepted.txt`. Migrations do
**not** run on deploy: run them right after, in the new release —
`deploycloud run adopciones /opt/deploycloud/cron.sh catpuccino-adopciones python3 manage.py migrate`.
The crons are DeployCloud crons (`deploycloud crons ls adopciones`, schedules in UTC), each
a one-off container: `cron.sh` and `crontab.ejemplo` were written for the droplet, and
their `flock` does not coordinate across containers.

Custom management commands in `catus/management/commands/` are the cron/batch surface:
`publish` (post queued animals to Instagram), `update_post_id`, `update_status_in_ig`
(comment "adoptado" on published posts), `refresh_token` (renew the long-lived Facebook
token before expiry), `pull_from_ig`, `automatic_approve` (hourly; also re-reviews what the AI could
not review, see "Nothing stays without a verdict"), `optimize_images`,
`update_estado_form`, `fotos_chicas` (by hand: the cards' small photo copies, see "Front end"),
`expirar_animales` (daily: expires listings, mails the rescuers and runs
the candidates' notice), `avisar_candidatos` and `completar_fecha_adopcion` (both only count
without `--aplicar`), `archivar_pendientes` (run by hand, not a cron: see "The team's queue"),
plus several `test_*` scratch commands.

## Configuration — nothing runs without it

`catus_project/settings.py` reads secrets through `catus_project/config.py`:

- `ENV=LOCAL` (the default) or `TEST` → `catus/config/config.<env>.json`
- any other `ENV` → `/etc/secrets/catpuccino_adopciones.<env>.json`

`catus/config/` is gitignored, and a missing or malformed file raises `SystemExit` at import
time — so a fresh clone cannot even run `manage.py check` until that JSON exists. Required
keys: `DJANGO_SECRET_KEY`, `DB_ENGINE`/`DB_NAME`/`DB_USER`/`DB_PASSWORD`/`DB_HOST`/`DB_PORT`
(optional `DB_OPTIONS`), `ADMIN_PASSWORD`, `ADMIN_URL`, `SEND_MAIL`, `SENDGRID_API_KEY`,
`SENTRY_DSN`, `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET`, `OPENIA_API_KEY`,
`OPENIA_API_ORG_ID`, `PROXY_USER`, `PROXY_PASSWORD`.

`DEBUG` is derived as `ENV == "LOCAL"`; Sentry and the real `ALLOWED_HOSTS` only activate
when `ENV != "LOCAL"`. `catus_project/settings_local.py` is imported last if present.

Errors go to the platform's Jentry (Sentry-compatible) with **no personal data**: the forms
are personal data (the pre-adoption answers, the contract's DNI). `send_default_pii=False`,
`max_request_body_size="never"`, `include_local_variables=False` (in those views the locals
are the answers), and `catus_project/sentry.py::sin_datos_personales`, as `before_send` and
`before_send_transaction`, drops the request body, cookies, query string, session/IP headers,
the user except its id, emails in log lines and exception messages, the query strings of
outgoing calls (Graph takes its token there) and the hash of `/contrato/`, `/postularme/` and
`/formularios/` links. Keep it that way when adding a log line: no emails, no answers.

**Mail** goes through `catus/mail_backend.py::SendGridBackend`, our own backend over SendGrid's
v3 API (`POST /v3/mail/send`, `requests`, timeout) — it replaced the unmaintained
`sendgrid-django` and builds the same JSON it did. A rejection raises `SendGridError` (no
addresses in the message), `fail_silently` logs it, and `utils.send_html_email` retries three
times before raising. `DEFAULT_FROM_EMAIL` is `SEND_MAIL`, so Django's own password reset mail
does not go out from `webmaster@localhost`, which SendGrid refuses.

Production uses MySQL through `mysqlclient`; `forms.sql` is a MySQL dump of the
`forms_builder` tables used to seed the adoption forms.

## URL and template conventions (django-conventions)

`catus_project/urls.py` does not enumerate app routes. `UrlsManager(urlpatterns, catus.views)`
walks every view class in `catus/views/*.py` and registers it:

- A class attribute `url = r"^adopciones/$"` (or a **list** of regexes) defines the route
  explicitly. Named groups become view kwargs.
- A view with **no** `url` attribute gets a route derived from module + class name:
  `views/animal.py::AprobarView` → `/animal/aprobar/`, `accounts.py::CheckHandleView` →
  `/accounts/checkhandle/`, `animal.py::MarcarAdoptado` → `/animal/marcaradoptado/`. These
  are hardcoded in templates' jQuery/htmx calls — grep the templates before renaming a view
  class, since there are no URL names to follow.
- `template_name` is likewise derived from module + class name when absent:
  `home.py::IndexView` → `templates/home/index.html`, `usuario.py::AnimalesView` →
  `templates/usuario/animales.html`.

Only the admin, `forms_builder` (`/forms/`), auth views and media are wired manually. The password
change pages have their own template names (`registration/cambiar_contrasena.html`): Django's default
ones belong to the admin, whose header links to its secret URL. The
admin lives at the URL from config (`ADMIN_URL`), not `/admin/`.

## Architecture

**Views** (`catus/views/`) subclass `BaseView` (`views/base.py`), a `TemplateView` with
`json_response()`, `render()`, `response()`, `redirect()` helpers. Most override
`render_to_response(context)` to populate context, or define `get`/`post` directly.
Auth is `LoginRequiredMixin` per view. Views hold a fair amount of business logic and call
into services rather than the other way round.

**Services** (`catus/services/`) are plain classes instantiated per call (`AdoptionService()`,
`MailService()`, `ImageService()`, `GPTService()`). `BaseService` (`services/base.py`) is a
generic repository wrapper: `__getattr__` delegates unknown methods to `self.entity.objects`,
plus pagination, `get_or_new`, and `open_search()` — the server-side DataTables endpoint used
by `views/forms.py::ListView`, which maps column indexes to attribute names or lambdas that
render HTML cells.

**Domain models** (`catus/models.py`), all inheriting `BaseEntity` (auto `created_at`/`updated_at`):

- `Animal` — the listing. `estado` is `D` en adopción / `R` reservado / `A` adoptado /
  `E` expirado; `tipo` is `G` gato / `P` perro. `aprobado` gates public visibility,
  `destacado` gates the homepage. Instagram state lives here too
  (`instagram_listo_para_publicar` → `instagram_publicado` → `instagram_post_id` →
  `instagram_comment_id`). Use `Animal.get_all_for_adoption(...)`, which already filters
  `aprobado=True, estado="D"` and prefetches images. `edad` is free text ("6/7 meses",
  "bebés"); `save()` fills `edad_en_meses` from it with `services/edad.py::estimar_meses`
  when it is empty or the text changed (a hand-set value survives other edits; a parser
  failure is logged and never stops the save). `None` means unknown. Migration
  `0046_edad_en_meses` filled the existing rows with a frozen copy of the parser.
- `AnimalImage` — gallery photo plus a separately generated `image_for_instagram` and its
  layout parameters (font size, name/age placement).
- `EstadoFormulario` — a submitted adoption form's pipeline state, keyed by a uuid `hash`
  that is emailed as a link (`/formularios/<hash>/`). `tipo` is
  `A`/`AP` pre-adopción gatos/perros, `T`/`TP` tránsito.
- `CatusUser` — `AUTH_USER_MODEL`, logs in by **email**, has a public `handle` serving
  `/<handle>/` as a mini-profile of that rescuer's animals.
- `EstadoFormulario.hash`, `Contrato.hash` and `CatusUser.handle` are indexed (migration
  0042) but **not unique**: `handle` has duplicates from before it was validated, and the
  hashes were never checked; the migration's docstring has the queries to check.
- `Contrato` / `ContratoPersona` — the adoption contract's data, again reachable by `hash`
  so the adopter can fill in their own half at `/contrato/<hash>/`.
- `FacebookAccount` — single row holding the long-lived token and IG business account ids.

**Adoption form flow.** Public forms are `django-forms-builder` `Form` objects created in the
admin, *not* Django forms in this repo — `views/adoption.py::PreAdoptionView` resolves them by
`slug` (`PreAdoptionView.form_slug`), falling back to the old positional lookup with a log line
if the slug is gone. On submit it saves a `FormEntry`, wraps it in a new `EstadoFormulario` with
a uuid hash, and emails both the rescuer and the applicant. `AdoptionService` reads answers back
out of the `FieldEntry` rows **by Spanish label** ("Nombre y Apellido", "Email", …), so
renaming a field label in the admin silently breaks parsing. `FieldEntry.field_id` is not a
foreign key: `AdoptionService.respuestas(form_entry)` loads the answers and their questions in
two queries and keeps them on the `FormEntry` for the rest of the request, so the form page and
the POST, which read them four or five times, don't query once per question (they used to:
~200 `forms_field` queries per page). Change an answer on those same objects (as
`set_animal_name_otro` does), or later reads in that request see the old value.
`tests/test_consultas_formulario.py` checks the query count doesn't grow with the questions.

**The photos are shrunk on the phone first** (`static/js/achicar-fotos.js`), as they are
chosen: JPEGs only, to the server's own 1920 px and quality, one at a time, and "Enviar" waits
up to 15 s for one in progress. Half the forms weighed over 3.3 MB, and on a slow connection
that meant minutes or an upload cut halfway. It must never be what stops a form: an old
browser, a photo that does not open, one over 25 Mpx, no real saving or the file not loading
all send the original. Two checks guard what the rescuer sees: it does nothing unless the
browser applies the EXIF rotation by itself (the shrunk copy has no EXIF, so the server could
not fix it), and it drops a result that came out blank, which is what a canvas gives, without
an error, on a phone out of memory. Bump its `?v=` when it changes. The server does not trust
any of this:

Before anything is stored, `shrink_uploads` re-encodes the photos — only the form's own FILE
fields (by slug), the rest of the POST is not opened — and refuses one that *declares* too many
pixels (`MAX_PIXELES` 110 Mpx for JPEG, decoded already reduced with `draft()`;
`MAX_PIXELES_SIN_REDUCIR` 40 Mpx for PNG/WEBP): a palette PNG of a few hundred KB declaring
13000×13000 took ~1 GB to load, from an anonymous POST. `AnimalImageForm.clean_image` does the
same for rescuers, and `CatusConfig.ready` sets Pillow's own limit from it. The rescuer's mail
has the candidate's address as Reply-To and the WhatsApp/call buttons of `services/contacto.py`
(most rescuers work from the mail). The animal of `?id=` must be approved; one no longer in
adoption gets a notice at the top (`adoption/no_disponible.html`) instead of being found out
after 40 questions, and a dog's id on the cats' form redirects to the dogs' one.

**The animal can be reserved while someone fills in the form**, and `signals.py` drops it from
the dropdown's choices at once, so that form no longer validates. It is said twice, on purpose:
on "Enviar" the page asks `/pre-adopcion/disponible/?id=` before uploading anything and, on a
no, keeps the answers and photos and asks for another animal (only an explicit `disponible:
false` stops it: an error or 4 s without an answer sends the form anyway); and if the POST
still arrives, `_elegido_que_ya_no_esta` answers that the animal is gone, with a link to choose
another. It used to say "Faltó completar algo, envialo de nuevo": on 2026-12-13 over 40 people
got that for one dog, and some uploaded their photos again for nothing.

**A stored form answers with a redirect** to `/pre-adopcion/enviado/`
(`FormularioEnviadoView`), never with the page itself: "Recibimos tu formulario" used to be the
response to the POST, so reloading it, or the phone doing it on coming back from another app,
sent the form again. It went in twice, or arrived with empty photos and the person read "No
pudimos recibir tu formulario" about a form that was in. The page only reads. Which form it was
travels in a signed cookie, not in the URL, because the page carries the private
`/postularme/<token>/` link; without the cookie it goes to the homepage. The one BuenAdoptante
stopped and the honeypot's redirect too. `clearForm()` there empties the whole localStorage, so
it runs once per submission (`envio`), or a reload would wipe the answers of the next form. Only
a POST that stored nothing answers 200.

**The form's funnel** (`services/embudo.py`, `PasoFormulario`, `/tools/embudo/`): daily
counters per species and step, no cookies and nothing about anyone. The browser sends
opened / accepted the requirements / started / tried with missing answers / sent, once per tab,
with `sendBeacon` to `/pre-adopcion/paso/` (throttled per IP); the view counts stored, stopped
by BuenAdoptante and rejected (not the honeypot's). Counting never makes the form fail.

**What happened with a candidate** (`views/forms.py::botones_de_estado`): `/formularios/<hash>/`
has "¿En qué quedó?" — Contacted, Reserve for this person, Adopted, Discard (Transiting for
transit forms) — as a plain form without JS that comes back with `?hecho=`; Reserve and
Adopted move the animal through the existing logic and ask first. Before, no screen could
change it and 99.8% of the forms stayed "No asignado". `B` and `U` are the team's: a rescuer
can't post them, and the team releases a blocked one from the same buttons.

**Applying for another animal with the same answers** (`services/postulacion.py`,
`views/postulacion.py`). There are no adopter accounts: the person's "profile" is the
pre-adoption form they already sent, opened with a private link, `/postularme/<token>/`,
that the "form sent" page and the receipt mail carry (and that the browser keeps for two
weeks, so the form of the next animal they look at offers "Usar mis respuestas"). The token
is `django.core.signing` over the original form's id — unguessable, expiring
(`VIGENCIA_DIAS`, 60), nothing stored — and deliberately **not** `EstadoFormulario.hash`,
which the rescuer and the team know. Applying copies the `FormEntry` and its `FieldEntry`
rows (the first answer, the animal id, is the only one that changes) into a new
`EstadoFormulario` whose `copiado_de` points to the original, always the original and never
another copy, and then does exactly what a fresh submission does: BuenAdoptante first, then
the mail to the rescuer and the receipt. The rescuer's mail and form page say the answers
were written for another animal, without naming it. Limits live in `postular()`: same
species only (the dogs' form has other questions), never the same animal twice, and
`MAX_POR_DIA` (3) per person per 24 h, counted in the database. The page shows nothing the
person answered — only their first name and the animals they applied to — so a forwarded
link does not hand over the form; and it is two steps without JS (pick with `?id=`, confirm
with a POST), because applying sends personal data to another rescuer and cannot be undone.
If BuenAdoptante blocks a copy the link stops working, with the same page as an expired one.

`catus/signals.py` keeps the forms-builder "which animal" dropdown in sync: any `Animal` or
`Form` save/delete rewrites that `Field.choices` string with the current adoptable animal ids.
It finds each field by label (`ANIMAL_FIELD_LABELS`), handles cats and dogs independently so a
failure on one doesn't stall the other, and logs what it swallows — it must never make saving
an animal fail. It runs in `transaction.on_commit` (robust), so a rolled-back create never
offers an animal that doesn't exist; it reads only ids (one query per species, not
`get_all_for_adoption` with its photo prefetch); and a `save(update_fields=...)` that doesn't
touch `CAMPOS_DEL_DESPLEGABLE` (`estado`, `aprobado`, `tipo` — the options are ids only, the
names come from the page's JSON) skips it. In a `TestCase` the sync only runs inside
`self.captureOnCommitCallbacks(execute=True)`.

**Contract PDFs** (`services/contrato.py`) stamp text onto the static templates
`catus/static/contrato/contrato.pdf` / `contrato_perros.pdf` with reportlab + pypdf, at
hardcoded x/y coordinates per page, and write the result to
`catus/static/contrato/<hash>/`. That directory is gitignored, and the blank source PDFs are
not in the repo. `contrato_test/contrato.py` renders a contract from fake objects for
iterating on coordinates without a database. The date on the signed PDF is the day the adopter
accepts it (`contrato_fecha`, Argentina's day, written in the same `UPDATE` that accepts it):
`Contrato.save` sets it when the contract is created, which is when the rescuer first opens it.

**Instagram publishing** (`services/facebook.py`, all classmethods). `ImageService` composes
the branded post image (logo, name, age/sex overlay); `FacebookApiService` uploads it as a
single image or carousel container, polls `wait_for_media_ready`, publishes, then later posts
an "adoptado" comment when the animal's `estado` changes. Tokens are refreshed by
`refresh_token`. Everything that talks to Graph goes through `graph_get`/`graph_post`
(`requests`, `TIMEOUT` 20 s, the one version in `FacebookApiService.GRAPH`); the per-account
`service.facebook` is a `ClienteGraph` (GET without data, POST with data — pyfb's interface,
which it replaced), and it is what the tests patch. Graph's errors come as `GraphError` with
Graph's JSON in `.error`; `show_error` turns it into "Error de Instagram <code>/<subcode>: …",
the prefix the `publish` cron parses for the code. The token travels in the query string and both
`requests` and Graph repeat it in their error texts, which end up in the log, Jentry,
`instagram_error` and the team's mail: `FacebookApiService.pedir` raises the same exception type
without the URL (and without the original as context), and `GraphError` and the Jentry filter go
through `catus_project/sentry.py::tapar_claves`.

**The post image** (`ImageService.generate_logo_image`). The photo fills the 1400×1400 square
and a white card with the name (violet, Open Sans ExtraBold), age · sex and the black logo
sits centered at the bottom, in the site's colours. The card stays inside x 190–1210
(`FRANJA_SEGURA`), the band the profile grid still shows once it crops square posts to 3:4;
the old design (white frame, green name bar, logo in a circle) lost the first letter of the
name and half the logo there. The name shrinks, or wraps to two lines, until it fits, and
is laid out by baseline from fixed font metrics, so names with and without descenders sit
at the same height. The per-photo name size and name/age positions (`image_font_size`,
`image_posicion_*`) belonged to the old design: they are still stored and passed around, but
no longer move anything. The fonts are `.woff2`, which the production Pillow reads directly.
The crop preview in `crop-widget.js` mirrors the card's geometry (`medidas_de_la_tarjeta`);
change both together, and `jstests/vista-previa.js` checks they agree.

**Square crop for Instagram.** Every photo has to be cropped square for the post. `AnimalImage.crop_x/y/w/h` hold the chosen crop as fractions
(0–1) of the source photo, so it survives rescaling; `get_crop()`/`set_crop()` wrap them.
`ImageService.crop_to_square()` honours that crop and otherwise falls back to the old
`centered` heuristic, and `suggest_crop()` proposes one by scanning edge energy for the
squarest window holding the most detail (pure Pillow, no extra dependency). The crop is
picked with a Cropper.js selector (`static/js/crop-widget.js`, vendored in
`static/vendor/cropper/`) in two places: the upload formset in `animal/edit.html`, and the
per-image controls in `tools/makeimages.html`. Uploads without a crop get `suggest_crop()`
applied in `views/animal.py::EditView.set_suggested_crop`. Crop fractions come from the
browser, so they are validated by `utils.clean_crop` before use, and `AnimalImageForm`
declares them as `CharField` on purpose — a malformed crop is ignored rather than making
the form invalid and blocking the animal from being saved.

**GPT** (`services/gpt.py`) scrapes an Instagram post's `og:title`, asks the OpenAI API to
extract name/type/sex/age/description as JSON, and prefills the animal form
(`/animal/pulldatafromig/`). Responses are cached in `ChatGTPResponse`.

**Automatic post review** (`services/moderacion.py`). When an animal is created — or edited
in a way that changes its photos, `nombre`, `datos` or `tipo` — its photos and text go to a
cheap vision model to catch listings that are not an animal in adoption: screenshots,
landscapes, ads, spam, inappropriate content. The verdict lands in
`Animal.revision_ia_estado` (`P` sin revisar / `OK` / `R` revisar / `E` no se pudo revisar)
plus `revision_ia_motivo`, and `/tools/animalespendientes/` sorts flagged listings first (and
lists, in a section of its own, published animals that a re-review after an edit flagged).

Two invariants hold the design together, and both have tests that fail if they break:

- **It can never stop someone publishing an animal.** Every failure path — API down, no
  credit, refusal (`content=None`), malformed JSON, a failed save — returns `E`, which never
  blocks saving and never marks the listing as suspicious. `E` and `R` look similar but they
  are not interchangeable: a parsing failure of *ours* must never be reported as suspicion of
  *theirs*.

**The review is what approves a listing** (`views/animal.py::EditView`, on create). `OK`
auto-approves — for anyone, no track record needed — and that approval also schedules the
Instagram post, so a listing can go from upload to the shelter's public account with nobody
in between; the delay window in `/tools/colainstagram/` is the only human gate. `R` never
auto-approves. `E` is *not* a verdict, so it does not approve on its own: it falls back to the
old rule, `cargado_por.automatic_approve` (granted by the `automatic_approve` cron after ONE
animal approved by a person, never revoked by the cron — the team chose this rule again on
2026-11-07; an untick in the admin is re-granted on the next run for anyone with a
person-approved animal, so stopping someone means deactivating the account). Animals the AI
approved on its own (`aprobado_por_persona=False`) do not count. That fallback is what keeps an OpenAI outage from stalling established
rescuers without opening the door for brand-new accounts — which matters because registration
is open. The matrix is pinned mostly in `tests/test_moderacion.py` (`AutoAprobacionTest`,
`SinCupoTest`) and the cron rule in `tests/test_commands.py::AutomaticApproveTest`.

**Nothing stays without a verdict** (`services/revision_pendiente.py`, asked for on
2026-11-18: "the AI approves what is fine; what it flags reaches me by mail"). `E` used to be a
dead end: a new account's upload waited for a person nobody told (1532 waited nine days, loaded
while the review was off). Now the hourly `automatic_approve` cron also re-reviews animals in
`D`/`R` with `E` (`reintentar()`, `POR_CORRIDA` 20): `OK` approves what was waiting exactly like
an upload (no `aprobado_por_persona`, Instagram scheduled, `fecha_ingreso` = now, and the
rescuer gets the team's approval mail since they left on "estamos revisando"); `R` mails the
reviewer; another `E` adds to `Animal.revision_ia_intentos`, and at `MAX_INTENTOS` (24, a day)
it stops and mails "no se pudo revisar" (not for history-approved ones, which stay published).
The caps don't burn attempts. Nor are animals a person approved (`aprobado_por_persona`)
re-reviewed. History-approved `E` animals are: they stay
published, and an `R` mails and keeps them off Instagram. On upload, an `E` no longer mails at
once (the cron retries within the hour) unless the review is off. On an edit that changes what
is reviewed, a waiting animal whose re-review gives `OK` is approved, an `R` mails only when it
first appears, and the attempts reset. Never approved by the AI: what a person decided —
`Animal.espera_a_una_persona`, set when the owner edits a "No publicar" back to the queue and
cleared when a person approves — and anything with `no_publicar_el` still unapproved. The
reviewer's address is `AVISOS_DE_REVISION_A` in the config (list or comma-separated; default
the team's `catpuccino.ok@gmail.com`), so no personal address lives in the repo. Pinned in
`tests/test_revision_pendiente.py`.
- **The model describes, the code decides.** `PROMPT` asks only for what is visible;
  `decidir()` holds the policy. An earlier version asked the model to judge and it echoed the
  prompt's rules instead of looking, flagging 10 of 14 real gallery photos. After the split,
  0 of 24. Keep policy out of the prompt.

Other constraints baked in: the listing text is framed as unverified data (that framing is
what makes prompt injection through `nombre`/`datos` fail, and a test asserts it survives);
photos are downscaled to 512px and capped at 3 per call; the SDK runs with `max_retries=0`
and an 8s timeout because the upload POST waits on it; there is a
per-user daily cap (`MODERACION_IA_MAX_POR_DIA`, 20) and a site-wide one
(`MODERACION_IA_MAX_TOTAL_POR_DIA`, 100) because registration is open, each upload costs money
and the OpenAI key is shared with Easy Publisher (hitting the site-wide cap is treated as an
outside failure, so the history fallback still applies; hitting your own cap is not); expected API failures log at `warning`, not `exception`, since Sentry attaches
the session cookie to `ERROR` events. Inactive when `ENV=LOCAL`, when `MODERACION_IA_ACTIVA`
is off — the default; production sets `"0"` explicitly — or when there is no `OPENIA_API_KEY`.
"Obtener datos desde Instagram" uses the same key with its own caps (`GPT_IG_MAX_POR_DIA` 10
per person, `GPT_IG_MAX_TOTAL_POR_DIA` 30 site-wide). `requirements.txt` pins openai 1.x
(`OpenAI(...)` client, `max_retries=0`, timeout); `services/gpt.py` and
`services/moderacion.py` still fall back to the 0.x call if an image has openai 0.28, which was
production's until November 2026. Tests patch `openai.OpenAI` with `create=True`
(`tests/test_gpt.py::openai_falso`), so they run on either SDK.

**Changing an animal's state goes through `services/estados.py`**, from every screen:
`marcar_adoptado(animal, formulario=None)`, `republicar`, `reservar`, `expirar` (by hand) and
`cambiar_estado(animal, estado, guardar=True)`, plus `formulario_del_adoptante(animal, id)`
to validate the "who adopted it" pick (a pre-adoption form of the same rescuer, not `B`/`U`).
The edit form's selector used to write `estado` straight onto the model: "Adoptado" left no
`fecha_adopcion` (15 of 35 adoptions in 90 days, so the panel never asked who adopted them and
nothing reached BuenAdoptante) and "Expirado" → "En adopción" kept the old `fecha_ingreso`, so
the cron expired it again the next morning. Now `AnimalForm` shows `estado` but leaves it out of
`Meta.fields` (optional; no value means no change), and `EditView.cambiar_estado` calls the
service before saving; a new animal always starts in `D`. The selector keeps all four options
on purpose: the edit redirects to the panel, which asks "¿Quién lo adoptó?" right away now
that there is a date. The rules: adopting sets `fecha_adopcion` (not overwritten if already
`A`); with the adopter's form it links it, marks it `A` and queues the BuenAdoptante adoption
(the "adoptado" Instagram comment is the `update_status_in_ig` cron's, from the state alone).
Any return to `D` from `E`, `R` or `A` restarts the month (`fecha_ingreso`), and from `E` or `A`
also clears `pregunta_adopcion_hasta`. Leaving `A` clears `fecha_adopcion` and who adopted it
(`estado_formulario`, `adoptante`): left in place, the next adoption from the form page saw an
adopter and did not link the new one; that person's form goes back from `A` to `P` ("En contacto")
after the save (`estados.despues_de_guardar`, which `EditView` calls after its own save), unless the
rescuer had changed it or the same form adopted another animal that is still `A`. An adoption
still queued for BuenAdoptante is not sent if
the animal is no longer `A` when it goes out (`BuenAdoptanteService.enviar` deletes it, so marking
the same form again queues it anew); one already sent cannot be recalled. Only republishing
and expiring by hand clear `expiro_el`; adopted and reserved keep it as the record that the
cron had expired them. `Animal.set_estado` is older and only sets the adoption date; the form
page (`views/forms.py`) still uses it. `completar_fecha_adopcion` counts the adopted animals
without a date by age of `updated_at`, and with `--aplicar --desde` copies `updated_at` into
`fecha_adopcion` for those touched since then.

**Listings expire after a month** (`management/commands/expirar_animales.py`, a daily cron).
An approved animal in `D` whose `fecha_ingreso` is over 30 days old goes to `E` and gets
`expiro_el`; reserved ones are left alone. Approving a listing starts its month, whoever
approves it (`estados.publicar_desde_ahora`: the queue's button, the admin action and tick, and
the AI): `fecha_ingreso` was the upload day, and one that waited a month for the team expired
the morning after. It uses one `UPDATE` plus a single dropdown sync
rather than `save()` per animal. The rescuer's panel then asks "¿Siguen en adopción?"
(`ProfileView.expirados_por_republicar`) for animals with `expiro_el` — not for ones a person
expired by hand — and republishing (`MarcarEnAdopcion`) is one click per animal on purpose,
restarting the month by resetting `fecha_ingreso`. Almost nobody marks adoptions on the site:
when this shipped, 262 of 309 public animals were over a month old and 218 over a year.

Almost nobody opens the panel either (8 people in the first week, ~6 of 254 republished), so
after each run the command mails every active rescuer with an address the animals that expired
*in that run* (`services/expiracion.py`, `email/expirados.html`, at most 20 per mail): photo,
name, and "Sigue en adopción" / "Ya se adoptó". The buttons work without logging in: a token
signed with its own salt (`django.core.signing`, 30 days) carrying the animal, its rescuer and
`expiro_el` in seconds, so it dies when the animal changes state, moves to another account or
expires again, or when the account is deactivated. They open `/sigue-en-adopcion/<token>/`
(`views/expirados.py`), which **only shows on GET** — mail link scanners open every link — and
acts on POST through `services/estados.py`; after "Ya se adoptó" it points to the panel to say
who. It never shows anything about the candidates. `Animal.expiro_avisado_el` (≥ `expiro_el`)
keeps it to one mail per expiry. `--avisar-ya-expirados --desde AAAA-MM-DD` sends the same mail
for animals that expired earlier (skipping "No republicar"), and without `--aplicar` only counts
per rescuer id. A failed mail logs a `warning` and never undoes the expiry, and three failures
in a row stop the loop (`send_html_email` waits 6 s per failed mail; the same cutoff applies to
the candidates' notice); `--simular` sends nothing; under `ENV=LOCAL` no mail leaves (a local copy of the production database has real
addresses).

**The other candidates hear when an animal finds a family — if the rescuer says so**
(`services/aviso_candidatos.py`, `email/ya_tiene_familia.html`); 67 people in 90 days had applied
for animals already adopted and never heard back. Marking "Adoptado" may be a mistake, so it
never mails by itself: every place that marks it — the "Adoptó" button of `/formularios/<hash>/`
(now a confirmation step, `?confirmar=adopcion`, without JS), "¿Quién lo adoptó?" in the panel,
the edit form's state selector and "Ya se adoptó" of the expiry mail — shows a checkbox, ticked
by default, saying how many would be told ("Avisarles a las otras N personas que se
postularon…", counted by `candidatos()`/`avisables_por_animal()` without the adopter's form)
and that it goes out the next day. The choice is `Animal.avisar_candidatos` (None = not asked,
e.g. the admin: no mail); leaving "Adoptado" clears it, so undoing a mistaken adoption cancels
the notice. `expirar_animales` runs it at the end (no cron of its own); `avisar_candidatos` runs
it by hand and only counts without `--aplicar`. It mails the pre-adoption forms (`A`/`AP`)
still `N` or `P` of animals in `A` with `avisar_candidatos=True`, at least `HORAS_DE_MARGEN` (24)
after `fecha_adopcion` — never the form linked as the adopter's, nor a mailbox equal to the
adopter's — and only for adoptions dated from `AVISO_CANDIDATOS_DESDE` (`"AAAA-MM-DD"`; without
it, or malformed, nobody is mailed). One mail per mailbox per run, grouped by address; it reads
the "Email" answer of all forms in two queries and validates it with `contacto.mail_valido`.
The text is neutral ("si esa familia sos vos, ¡felicitaciones!") because the reader may be the
adopter, names nobody, and offers up to four animals of the same species with the
`postulacion.link()` of the newest form. It shares the receipt's daily cap per mailbox
(`throttle` scope `adoption-receipt`, `RECEIPTS_MAX_PER_DAY`; the cron containers have no
memcached, so there the cap does not count). `EstadoFormulario.aviso_cierre_el` is set on the
mailed forms and on those skipped for good (no valid address, the adopter's); a failed send stays
unset and is retried the next day.

**The team's queue and "No publicar"** (`services/pendientes.py`, `views/tools.py::AnimalesPendientesView`).
`/tools/animalespendientes/` lists only what waits for a person's approval —
`PendientesService.esperando()`: `aprobado=False`, estado `D`/`R` — AI-flagged first, then
oldest to newest by `fecha_ingreso` (falling back to `created_at`), with days waiting, the AI
verdict and reason, and how many animals a *person* approved for that account (the
`automatic_approve` history). It used to list everything without the Instagram mark, and
publishing and expiring clear that mark, so the 58 animals really waiting (41 of them over 180
days) were buried. The `/tools/` index shows the count. Approved animals with no Instagram post
that are not in the pipeline (the manual flow: build the images, mark ready) moved to
`/tools/animalessinposteo/`; the pipeline itself is `/tools/colainstagram/`.

Each card has two forms, both POST with the CSRF token and no JS: **Aprobar** posts to
`/animal/aprobar/` (`AprobarView`, which used to approve on a GET whose link went out in the
team's mail, so any link preview or scanner approved; its GET now just redirects to the queue)
and **No publicar** posts back to the queue with an optional reason from `MOTIVOS_NO_PUBLICAR`
plus free text. Both redirect to the queue with a notice in the session (`AVISO_EN_SESION`).
"No publicar" (`PendientesService.no_publicar`) sets `estado="E"`, `aprobado=False`,
`aprobado_por_persona=False`, `expiro_el=None` (so the panel does not ask "¿Siguen en
adopción?"), `no_publicar_el`/`no_publicar_motivo`, cancels any Instagram schedule, and mails
the rescuer (`email/no_publicado.html`, one mail per account). It refuses anything not in
`D`/`R`, so a stale tab cannot overwrite an adoption. The not-in-adoption filter is what keeps
these out of the queue — not `no_publicar_el`, which "Republicar" (`MarcarEnAdopcion`) does not
clear — and `Animal.no_se_publico()` likewise also requires `E` and not approved.

The rescuer's panel shows them as "No se publicó" with the reason, without the one-click
"Republicar". The way back is editing: when the **owner** saves one (`EditView`,
`volver_a_la_cola`) it returns to `D` (unless they chose `R`/`A`), unapproved, with
`fecha_ingreso=now()`, and the team gets the "para revisar" mail as for a new listing
(`vuelve=True`, with the previous reason). It never auto-approves, even on an AI `OK`: a person
said no once. A superuser editing it does not undo the decision.

The team's "para revisar" mail (`MailService.send_new_animal_mail`, to `AVISOS_DE_REVISION_A`)
goes only for listings that need a person: an upload the AI flagged, one returning from "No
publicar", one the AI flagged later (`caso="marcado"`, which may be published) and one it could
not review in a day (`caso="sin_revision"`). An upload the AI approved on its own is already on
the site and sends nothing. It carries the AI verdict and reason, and its button goes to the
queue, not to an action.

`archivar_pendientes` marks as not published whatever has waited more than `--dias` (30) days,
with `MOTIVO_SIN_REVISION`. Without `--aplicar` it only prints counts by age and by account id
(no names or emails, it lands in the run's log); `--sin-mail` skips the rescuers' mail, meant
for the old batch. It is one `UPDATE` with the filter repeated and no dropdown sync (unapproved
animals are not in it), and it recognises what it marked by the exact `no_publicar_el`, so no
one gets a mail about an animal approved in between. Running it in production is the team's
call.

**The team's animal panel** (`catus/panel.py`, `services/panel_animales.py`,
`templates/panel/`, `static/css/panel.css`, `static/js/panel.js`): `<ADMIN_URL>animales/`, linked
from the admin's home and its animal list (the old `catus/animal/en-adopcion/` redirects there). It
is its own page, not an admin template, but with the admin's door: `admin_site.admin_view` plus
`view_animal` **and** `view_estadoformulario`, because it shows applicants' contact details. It hangs
from `ADMIN_URL` in `catus_project/urls.py` and **not** from `catus/views`: there it would get a
guessable public route whose login redirect gives away the admin URL, which is secret; for the same
reason its answers carry `Referrer-Policy: no-referrer`. It doesn't extend `base.html` nor load
Bootstrap or jQuery; bump the `?v=` of its CSS and JS when they change.

It lists **every** animal, 20 per page, newest `created_at` first: the first version showed only the
ones in adoption, and Ruffino, with 432 forms, was missing because he was reserved. Each animal is in
exactly one situation (`_situacion()`, one `CASE` that the filter, the tab counts and the row's label
share), so the tabs add up to the total. Everything else is in the URL, read by `Filtros`, which
ignores what doesn't exist (`SITUACIONES`, `OPCIONES` and `ORDENES` are allowlists) and builds every
link keeping the rest: `estado`, `q` (every word, in name, zone, rescuer or animal number), `tipo`,
`sexo`, `edad`, `formularios`, `cargado`, `ig`, `r` (one rescuer), `o` and `p`. A new dropdown is an
entry in `OPCIONES` and its `_condicion`. Each row has its cover, how many pre-adoption forms it got,
how many this week, the last one's date and, for BuenAdoptante, the sends it accepted and the retries; it opens
in place and fetches its forms as an HTML fragment, 10 per page. The photo is a button of its own (laid over
the row's, since a button can't hold another) that opens all the animal's photos full screen in a
`<dialog>`: arrows, keys, swipe, Esc. The counts are subqueries, not joins
(two joins multiply each other), and the number of queries is fixed. "Aceptados" and "Reintentos" are
`buenadoptante.suma_de_aceptados()` (one per form or adoption it took) and `suma_de_reintentos()`
(each call after a send's first one, without the sends rejected here before calling, `SIN_FORMULARIO`
and `SIN_PERSONA`, nor, since 2026-12-14, the calls refused for the daily limit). They were one
number, "llamadas", and Ruffino's 2197 read as if 432 forms had been sent five times over.

**The admin's animal list is edited in place** (`catus/admin.py::FilaDelListadoForm`), and "Save"
posts every row as it looked when the page was opened. Each field carries the value that was shown
(Django's hidden `initial-` inputs): only what the person changed on the screen is written, and a
field that also changed in the database meanwhile (a cron's post, an adoption) gives an error on its
row instead of being overwritten. `changed_data` is kept in step because `save_model` reads it. That
is up to 10 inputs per row, hence `DATA_UPLOAD_MAX_NUMBER_FIELDS`.

**BuenAdoptante's daily limit** (`services/buenadoptante.py`, `SIN_CUPO`). Its API caps queries
and calls per day (renewed at 00:00 UTC) and answers 429 `daily_…` past that. Such an answer
costs the send no attempt and leaves it pending, so it can't end up rejected (`E`), and the
`enviar_buenadoptante` cron stops there and tries a single send per hour until one gets in
(`sin_cupo()`). A submitted form always asks, limit or not: it is one call, and the only moment
the form can be stopped. On 2026-12-13, with 654 forms, the cron kept retrying 20 every 15
minutes, burned the call limit too and left 29 sends without attempts.

**Duplicate listings** (`services/duplicados.py`). On create only, before anything is saved,
`EditView` checks the account's own `D`/`R` animals from the last 90 days and, on a match,
saves nothing and links to the existing one. Two rules: the same name, type, sex, age and
a non-empty text (no HTML, case and whitespace folded, first 20,000 characters; name and age
are compared first and the text is fetched with `Substr` only for those that match), or the
photos, always with the same type and sex — the same name plus one identical photo, or
exactly the same set of at least two photos. A shared photo alone is never enough:
littermates share the group photo, accounts reuse a flyer, and a kitten listed on its own
reuses photos from its litter's listing. Stored photos were re-encoded by `optimize()`, so
uploads are hashed through `ImageService.bytes_optimizados()`: a change to `optimize()` or a
Pillow upgrade blinds the photo rule for already-stored animals until they age past the 90
days, with the data rule as the backstop. It is not atomic (search, then save, no lock): it
only stops a second POST that arrives after the first one saved, and a double click is
stopped by the save-button guard in `animal/edit.html`. It runs on attacker-controlled text
on every create, so `normalizar()` must stay linear (the tag regex), must not raise (huge
`&#…;` references) and must not grow the text (NFC, not NFKC).

**Duplicates across accounts** (`services/duplicados_entre_cuentas.py`, asked for on
2026-12-14 after Ruffino: a brand-new account copied another rescuer's dog with "Obtener datos
desde Instagram" and a screenshot of the post, the review saw a dog and approved it, and the
copy collected 166 forms in two hours). It runs inside `ModeracionService.revisar()`, after an
`OK` and only then, because every path that approves on `OK` goes through there (upload, the
re-review on edit, the hourly `reintentar()`): hooked only into the upload, changing one letter
would get the copy approved. Two steps. First, without AI, `candidato()` picks at most one
animal from ANOTHER account, same type, `D`/`R`, not "No publicar", created BEFORE this one
within 90 days (so the flag lands on the copy, never on the original when its owner edits it),
with the same name (accents, case and HTML folded; near-equal names of 5+ letters, Rufino/
Ruffino) or sharing text (Jaccard of three-word groups ≥ 0.3, at least 8 groups; generic names
like "Cachorro" don't count). Over the 123 uploads of the 60 days before, only 2 had a
candidate, so the extra call almost never happens. Then `_comparar()` sends up to 2 photos of
the new one and 3 of the candidate (512 px, detail low, the same cheap review: the real pair
took ~3 s and ~12k tokens; detail high cost 8x more and missed the photo inside the
screenshot). Only photos go out, labelled NUEVA/ANTERIOR: no names, no texts. The candidate was
picked BECAUSE name or text match, so sending them would let the model answer "same animal"
from the words instead of the pictures. Measured on production with this prompt: the real pair
gave same photo → `R` in 4 of 4 runs; littermates gave "no_se" and "no", look-alike black cats
and tabbies, two unrelated "Lucía" and three pairs of unrelated dogs gave "no" → all `OK`. Same split as the review: the prompt asks only what
is visible (`misma_foto`, `captura_de_pantalla`, `mismo_animal` si/no/no_se) and `decidir()`
holds the policy: same photo or "si" → `R` with a motive starting `MARCA` ("Posible duplicado
de otra cuenta: …") naming the other listing and its link; "no_se" passes. The mark is sticky:
`revisar_y_guardar()` keeps an `R` whose motive `es_marca()` until a person approves the
animal, so the copier can't clear it by editing until the comparison fails or answers "no"
(another `R`, e.g. a different moderation reason, does replace it). A match never blocks
saving: `R` means no auto-approval, no forms until a
person approves, no Instagram, and the team's mail with the motive, which only team screens and
mails show — the uploader is told nothing about the other account. A failed comparison (API,
caps, unreadable answer, a failed search) is `E`, never `OK` (the copy would approve itself
exactly when nobody could look) and never `R`. It counts against the review caps; hitting your
own cap sets `sin_cupo` like the review does. Skipped for animals a person approved (a
legitimate shared listing would be re-flagged on every edit), without an owner, or with
`DUPLICADOS_ENTRE_CUENTAS_ACTIVO: "0"` (on by default; it only runs when the review runs). Not
covered: a copy with a different name AND different text, matched only by photos — comparing
every upload's photos against every listing is not affordable. Pinned in
`tests/test_duplicados_entre_cuentas.py`.

**Each animal's public page** (`views/ficha.py`, `services/ficha.py`, `ficha/animal.html`):
`/adoptar/<id>-<slug>/`, from `Animal.get_ficha_url()`. It is the link to share, and what the
card's name and photo open; "Quiero adoptar" still goes straight to the form
(`get_adoption_url()`, which honours `custom_link`). Looked up by id, approved only (404
otherwise); the slug is decorative and any other spelling 301s to the current one, keeping
the query string. An animal not in `D` says so calmly (reserved / found a family / listing
ended), has no form button or share buttons, is `noindex`, and lists up to six others of its
species. The meta (title, description, `og:*`, `twitter:card`, canonical) are absolute URLs
built on `settings.SSL_HOST`; `og:image` prefers the `image_for_instagram` that carries the
name. `base.html` exposes blocks for `descripcion`, `robots`, `canonical`, `og_titulo`,
`og_descripcion`, `og_url`, `og_imagen` and `twitter_card` with the old values as defaults;
`home/index.html` sets the homepage's (it counts the cats and dogs) behind `{% if main %}`
because `usuario/animales.html` extends it and sets its own canonical
(`ficha.url_del_perfil`: `/<handle>/`, or by id when the handle is shared or not `\w+`).
`/robots.txt` (`home.py::RobotsView`) never names the admin URL, which is secret.
`/sitemap.xml` is built from the database: homepage, forms, help and legal pages, profiles
with animals in adoption and every approved `D` animal, `lastmod` from `fecha_ingreso`
(`updated_at` is not written on save).

## Front end

Bootstrap 4.6.2 (`bootstrap.min.js`, without Popper) + jQuery 3.7.1, server-rendered, vendored
under `static/vendor/` (the CSS `base.html` loads is the copy in `static/css/bootstrap.min.css`)
and asked for with `?v=<version>`, because static files are cached for a year: bump it when
replacing them, and check the SRI hash each project publishes. The only Bootstrap dropdown is
in the navbar, where Bootstrap doesn't use Popper, and the panel loads tippy's Popper 2, which
Bootstrap 4 can't use: a dropdown outside the navbar or a Bootstrap tooltip needs the bundle.
`jstests/vendor.spec.js` drives the navbar, tabs, a modal, a carousel, lightslider, alertify
and SweetAlert on those files. Three layers of CSS, in load order:
`static/css/base.css` (the Clean Blog template the site started from — mostly legacy, and the
reason many rules need to be overridden), `static/css/modern.css` (the site's own look: the
tokens in `:root`, buttons, the top bar, the homepage hero and search, the animal card, the
footer) and a `<style>` block in each template for what only that page uses. Bump the `?v=`
on the `<link>`/`<script>` in `base.html` when changing `modern.css` or `index.js`.

The look is the Instagram post's: violet `#8a2be2`, lavender borders and fills, grey-blue text,
Open Sans. Most visitors arrive from Instagram's in-app browser on a phone, so pages are
designed for ~390px first: the homepage keeps the hero short so the first animal shows without
scrolling, and the rescuer's panel turns its tables into one card per row. `<main>` is not a
`.container`: it has no padding or max width of its own, and wrappers like `.lista-animales`
bring theirs. (It used to carry `container-md`, which did nothing in Bootstrap 4.3 and in 4.6
would pad and narrow every page.) **The cards download small copies of the photos** (`services/fotos_chicas.py`): 400 and 800 px
on the short side (the card is a square with `object-fit: cover`, so the short side is what fills
it, and that is what each copy declares in `srcset`), in `gallery/gallery/chicas/`, made by
`ImageService.optimize()` on upload (never failing it) and by `manage.py fotos_chicas --aplicar`
for older photos. A copy is offered only if its file exists: `srcset` does not fall back to `src`
on a 404. In the four-column list (the homepage) the 800 one is the largest, twice the card on a
phone: with the original offered too, Chrome picked it on most phones. Wider cards keep the
original as the last option, declared `1200w` without opening it. The animal's page keeps the
original. No database column, so the card works before and after the copies exist.
`adoption/list.html` (`/adopciones/`) includes the card without `cols`, and a missing variable
used as a *filter argument* raises instead of rendering empty: the card reads it through
`{% with columnas=cols|default:None %}` (that page gave a 500 from 2026-12-15 to 12-16).
`adoption/card.html` is the animal card used by the
homepage and by each rescuer's public page; `index.js` and `modern-effects.js` find things in
it by class (`.post-preview` and its `data-*`, `.animalCarrousel`, `.show-more-text`).

The homepage search (`index.js`, `_filter` and neighbours) ignores accents and case
(`normalizarTexto`, NFD), matches every word against name, zone, sex and age text, and has
Machos/Hembras and Cachorros/Adultos toggles (`.filtro-opciones`, `aria-pressed`, none pressed
is "all"): a litter (`A`) counts as both sexes, puppies are `data-meses` < 12, and unknown ages
only show with the age toggles off. The state lives in the URL (`?buscar=`, `?tipo=gatos|perros`,
`?sexo=`, `?edad=`) through a debounced `replaceState` (Safari throttles it), keeping other
params such as `fbclid`; a link with them opens already filtered. "Mostrar más" is decided by
`revisarMostrarMas()` only for visible cards, again from `paginar()` and from a
`ResizeObserver`: deciding once on load, when cards 11+ are hidden and measure 0, left every
card revealed by "Cargar más" or a search clipped with no way to open it. The zone suggestions come from a
separate plugin (`jquery.autocomplete`) that a bad connection sometimes lost ("autocomplete is
not a function"): without it the search still filters, and `prenderSugerenciasDeZona` asks for it
once more and turns the suggestions on if it arrives.

**A tap before the scripts load is not lost** (`<script id="antes-de-cargar">` in the head of
`base.html`). Buttons call `onclick="algo()"`, and those functions come with the scripts at the end
of the page, which on a bad connection took over 30 s in Instagram's browser: "Ya se adoptó" in the
panel and "Mostrar más" on the cards answered "is not defined" and did nothing. `showMore` lives
only there, without jQuery, so it works at once. Any other tap on an `onclick` whose function is
not there yet, while the document is loading, is held (the button gets `aria-busy` and
`.esperando-la-pagina`) and done once the scripts are in; tapping the same thing twice does it
once. If one of the site's own scripts failed to load nothing is replayed, so the panel never
marks an adoption without its dialog; after loading nothing is held, and a function that never
came still throws, for Jentry. Keep that block free of Django syntax: the jstests load it as is.

Titles, buttons, fields and dialogs are the site's, not each page's. The panel, the animal
form, the contract and the form page used to redefine them (violet centred titles with a
rule under them, gradient buttons, Bootstrap blue, SweetAlert's own blue and red); now
`modern.css` owns `.btn-primary`, `.btn-secondary` (the outlined companion button, also
`.btn-outline-primary`), `.btn-link`, the SweetAlert and alertify themes, and each template's
`<style>` only lays out what is its own. Don't reintroduce a local `.btn-*` or a gradient.

Things an accessibility audit measured and that are easy to undo by accident:

- **Field borders use `--borde-campo`** (3.6:1 on white). The lavender card border
  (`--lavanda-borde`, 1.4:1) is for cards and dividers, not for anything you type into.
- **The focus ring is opaque violet** (`:focus-visible` in `modern.css`); Bootstrap removes
  outlines from `.btn` and the carousel arrows, so those have their own rule.
- **Every page sets `{% block title %}` and has one `<h1>`.** The panel's is `.solo-lectores`.
- **Nothing a keyboard has to reach is an `<a>` without `href`.** The panel's tabs are
  `<a href role="tab">`, its row actions are `<button>` with an `aria-label` (on a computer
  they are icon-only), and "Salir" is a link next to the tabs, not a tab.
- **Photos never advance on their own.** The card carousels are created with
  `interval: false` and the form's slider with `auto: false`; a counter (`.fotos-cuenta`)
  says which photo is showing. They used to cycle every 3 s, all cards at once, with no way
  to stop them, and downloaded photos nobody asked for.
- **Touch targets are 44px** (filters, sort, tabs, row actions, "Mostrar más").

The public form (`adoption/preadoption.html`) has three behaviours of its own. Accepting the
requirements jumps to the top of the form (`aceptarRequisitos`): they used to fold away with
an animation and leave the person in the middle of it. That function and its cookies are an
inline script before the content, and use nothing from jQuery or `index.js`: the button is on
screen long before those load, and on a slow connection tapping it used to do nothing. Sending with unanswered questions
marks each one with what is missing and shows a bar fixed at the bottom ("Te faltan N
respuestas" and a button that walks through them), instead of a toast naming only the first;
the native bubble is suppressed in the `invalid` handler. And a small inline script
(`requisitosAlCargar`) sets a class on `<html>` before the first paint so that a returning
visitor sees the form straight away instead of a jump once the JS loads. `prepararCampos`
sets the phone/mail keyboards and autocomplete by the question's label, and marks optional
questions; it must run before the `initForm…` functions hide the conditional ones. The
animal dropdown starts with an empty "Elegí un gato/perro" and is required: without it the
first animal of the list was preselected, and people who came from the menu applied for
"Alma" without choosing her. The closing note names whoever is selected.

Django's own messages are in Spanish because `USE_I18N` is on (it was off, and validation
errors, password rules and the admin came out in English). The site's own strings are written
in Spanish, in voseo ("completá", "revisá"); don't mix in "tú" or "usted". The rich-text
editors offer only what `html_seguro` keeps (bold, italic, underline, lists, links).

`services/contacto.py` builds the WhatsApp, call and mail links shown on a candidate's form.
The phone and mail are attacker-controlled text: only digits and a validated address ever
reach an `href`, and the WhatsApp link is built only when the number reduces, without
guessing, to an Argentine mobile's ten digits.

## Permissions

Registration at `/accounts/register/` is open and self-service, so **"is logged in" is not a
permission** — an attacker gets an account for free. Two rules carry the model:

- `views/base.py::puede_editar_animal(user, animal)` — the rescuer who loaded the animal
  (`cargado_por`), or any superuser. Use it for anything scoped to one animal: editing it,
  changing its state, its adoption forms, its contract and the contract PDF.
- `views/base.py::SuperuserRequiredMixin` — team-only actions with no per-animal owner:
  approving an animal, writing internal notes, linking the Instagram account. The `/tools/`
  views predate the mixin and inline the same check, returning plain text instead of a
  redirect; match whichever style the file already uses.

Anything that changes state for the team is a POST with the CSRF token, never a link: a GET
is fired by mail previews, link scanners and browser prefetch without anyone clicking.
Approving (`/animal/aprobar/`) was a GET link in the team's mail until 2026-11.

Five endpoints are deliberately open and must stay that way: `/contrato/<hash>/`, where the
adopter fills in their half without an account, `/animal/photos/`, used by the public
pre-adoption form (it only serves approved animals), `/pre-adopcion/disponible/`, which that
form asks before sending (read only; it never names an unapproved animal), `/postularme/<token>/`, where
someone who already sent a form applies for another animal (the signed token is the
permission; the page must never show the form's answers or contact details), and
`/sigue-en-adopcion/<token>/`, the buttons of the expiry mail (signed token; GET only shows,
POST acts; nothing about the candidates).

Anything reached by a sequential id (`/formulario/<id>/…`, `/contrato_adopcion/<id>/…`) is
enumerable, so it needs an ownership check, not just a login. An id that is not a number is
"not found", not a 500: go through `views/tools.py::por_id`. The animal pages
(`/adoptar/<id>-…/`) are enumerable too, and public on purpose, which is why they only exist
for approved animals and show only what the card already showed.

The open pages that cost something have limits per connection (`throttle.client_ip`) in the
container's memcached (`services/throttle.py`), which count nothing — and so never block —
when memcached is down: failed logins, the pre-adoption form and its receipt mail,
registration (`views/user.py`, 20 attempts an hour and 5 accounts a day: each account brings
its own AI and Instagram-reading allowance) and the password reset (`catus/auth.py`, 10 an
hour per connection and 3 mails a day per address, counted by a hash of the address whether or
not it has an account, so the message doesn't reveal which ones do).

## Known rough edges

- `forms_builder/` and `django_conventions/` are vendored copies of django-forms-builder
  0.14 and django-conventions 0.2, ported to Django 5.2: neither upstream runs on it.
- `catus/management/commands/test_insta.py` is a scratch command that imports selenium,
  which the image doesn't have; test discovery picks it up by name and reports one import
  error on every run. It is not a real failure.
- `catus/services/tables.py` is an unused near-duplicate of `services/base.py`; only
  `services/base.py` is imported anywhere. Don't edit both.
- Most of `BaseService` is dead: its methods still call `dict.iteritems()` (Python 2) and
  `open_search`, the one part that used to run, lost its only caller when the broken
  `/formslist/` view was removed. `render` is what's actually in use.
- Positional lookups against `forms_builder` data are a recurring source of bugs — the app
  used to pick the public form with `Form.objects.all()[0]`/`[3]` and the animal dropdown
  with `Field.objects.all()[0]`. Both now resolve by `slug`/`label`. Don't reintroduce
  index-based lookups: deleting one form in the admin silently shifts the rest.
- The public form's answers are attacker-controlled text. `AdoptionService` marks only the
  `<img>`/`<a>` it builds for uploaded photos as safe; never add `|safe` back to the
  templates that render those values. JSON goes out through `json_response()`/`JsonResponse`,
  never `HttpResponse(json.dumps(...))`: as `text/html` a browser opening the link ran the name
  someone had typed in the form. The name check (`es_nombre_y_apellido`, and its twin in
  `preadoption.html`) also refuses `<` and `>`, and mails escape the name by hand.
- Rich text written by users (`Animal.datos`, `CatusUser.description`) goes through the
  `|html_seguro` filter, backed by `services/html_seguro.py` — an allowlist sanitizer built
  on stdlib. Don't swap it for `|safe`. A sanitizer library would be a new dependency, which
  has to go into `requirements.txt` and `constraints.prod.txt` and pass the image scan. It is
  also applied **on save** (`AnimalForm.clean_datos`, `CatusUserForm.clean_description`): the
  edit page loads the text into TinyMCE 5, unmaintained and with load-time XSS, and the team
  opens other people's animals there. `manage.py sanear_textos [--aplicar]` cleans what was
  stored before. Blocks it drops (`<div>`, …) leave a `<br>`, or pasted paragraphs ran together.
- No third-party JS from npm CDNs (unpkg, jsDelivr, cdnjs): an unversioned URL there serves
  whatever was published last, and one was on the page where the adopter types their ID.
  Libraries live in `static/vendor/<name>-<version>/`; the contract's dates use the
  browser's `<input type="date">`. `test_textos_y_scripts` fails if a template goes back.
- Decimal values written into HTML inputs need `{% localize off %}`. With `LANGUAGE_CODE`
  `es-ar` Django renders `0.25` as `0,25`, which no longer parses as a number on the way
  back — that silently wiped saved Instagram crops.
- `CacheService` talks to memcached on `localhost` with pickled values; every call site is
  currently commented out.
- `utils.send_html_email` normalises `cc` wrongly (`if not isinstance(bcc, list): cc = [bcc]`):
  a `cc` given as a string reaches Django as a string and raises. No caller passes `cc` today.
- Graph is called at `v21.0` (`FacebookApiService.GRAPH`), from October 2024; Meta keeps a
  version at least two years, so it may be retired by now. A call to a retired version goes
  to the oldest one still alive, so it keeps working, but bumping it means checking the
  publishing flow against the new version first.
- `MEDIA_URL = "/"` with `MEDIA_ROOT = <repo>/gallery`, so uploads are served from the site
  root, e.g. `/gallery/<uuid>.jpeg`.
- Broad `try/except: pass` is common in this codebase (signals, form parsing, email sending).
  Match the surrounding style rather than tightening it opportunistically, but don't add new
  bare excepts around code you write.
- `test.html` (600KB of saved Instagram HTML) and `forms.sql` at the repo root are scratch
  data, not part of the app.
