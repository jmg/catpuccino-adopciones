/*
 * El formulario de pre-adopción en la página que sirve Django: aceptar los requisitos con mala
 * señal, y lo que pasa al tocar "Enviar" cuando el animal ya no está en adopción.
 * Cómo correrlo: README.md, "El formulario de pre-adopción".
 */
const {test, expect} = require("@playwright/test");

const PAGINA = "/pre-adopcion/perros/";
const DISPONIBLE = "**/pre-adopcion/disponible/*";
// los dos que crea formulario-datos.py
const RUFFINO = "1";
const TOBY = "2";
const FOTO = {name: "foto.jpg", mimeType: "image/jpeg", buffer: Buffer.alloc(3000, 1)};

// Los POST del formulario que salieron. Se contestan acá, salvo el test de punta a punta.
async function contarEnvios(page) {
    const envios = [];
    await page.route("**" + PAGINA, function (route) {
        if (route.request().method() !== "POST") {
            return route.continue();
        }
        envios.push(route.request());
        return route.fulfill({status: 200, contentType: "text/html", body: "<h1>enviado</h1>"});
    });
    return envios;
}

async function abrirYCompletar(page, animal) {
    await page.goto(PAGINA + "?id=" + animal);
    await page.getByRole("button", {name: "Aceptar y completar el formulario"}).click();
    await page.fill("#id_nombre_y_apellido", "Ana Gómez");
    await page.fill("#id_email", "ana@ejemplo.test");
    await page.selectOption("[name^='4_tenes']", "No");
    await page.setInputFiles("[name=foto_1]", FOTO);
}

const enviar = (page) => page.locator("#send-form-button").click();

test.describe("aceptar los requisitos", () => {

    const formulario = (page) => page.locator("#adoption-form-container");
    const requisitos = (page) => page.locator("#terms-and-conditions");
    const aceptar = (page) => page.getByRole("button", {name: "Aceptar y completar el formulario"});

    test("muestra el formulario", async ({page}) => {
        await page.goto(PAGINA + "?id=" + RUFFINO);
        await expect(formulario(page)).toBeHidden();
        await aceptar(page).click();
        await expect(formulario(page)).toBeVisible();
        await expect(requisitos(page)).toBeHidden();
    });

    test("anda aunque index.js no llegue nunca", async ({page}) => {
        await page.route("**/static/js/index.js*", (route) => route.abort());
        await page.goto(PAGINA + "?id=" + RUFFINO);
        await aceptar(page).click();
        await expect(formulario(page)).toBeVisible();
        await expect(requisitos(page)).toBeHidden();
    });

    for (const archivo of ["index.js", "jquery.min.js"]) {
        test("anda mientras " + archivo + " todavía está bajando, y sigue así al terminar", async ({page}) => {
            const errores = [];
            page.on("pageerror", (e) => errores.push(e.message));
            let soltar;
            const espera = new Promise((listo) => { soltar = listo; });
            await page.route("**/" + archivo + "*", async (route) => { await espera; await route.continue(); });

            await page.goto(PAGINA + "?id=" + RUFFINO, {waitUntil: "commit"});
            await aceptar(page).click();
            await expect(formulario(page)).toBeVisible();
            await expect(requisitos(page)).toBeHidden();
            expect(errores).toEqual([]);

            soltar();
            await page.waitForLoadState("load");
            await expect(page.locator("#id_perro_a_adoptar")).toHaveValue(RUFFINO);
            await expect(formulario(page)).toBeVisible();
            await expect(requisitos(page)).toBeHidden();
            expect(errores).toEqual([]);
        });
    }

    test("quien ya los aceptó entra directo al formulario", async ({page}) => {
        await page.goto(PAGINA + "?id=" + RUFFINO);
        await aceptar(page).click();
        await page.goto(PAGINA + "?id=" + TOBY);
        await expect(formulario(page)).toBeVisible();
        await expect(requisitos(page)).toBeHidden();
        await page.getByRole("button", {name: "Mostrar requisitos"}).click();
        await expect(requisitos(page)).toBeVisible();
    });
});

test.describe("al enviar", () => {

    test("pregunta por el animal elegido y, si sigue en adopción, lo envía una sola vez", async ({page}) => {
        const envios = await contarEnvios(page);
        const preguntas = [];
        page.on("request", (r) => { if (r.url().includes("/disponible/")) { preguntas.push(r.url()); } });
        await abrirYCompletar(page, RUFFINO);
        await enviar(page);
        await expect(page.getByText("enviado")).toBeVisible();
        expect(preguntas).toHaveLength(1);
        expect(preguntas[0]).toContain("id=" + RUFFINO);
        expect(envios).toHaveLength(1);
    });

    test("si lo reservaron no sube nada, y se puede mandar para otro sin volver a empezar", async ({page}) => {
        const envios = await contarEnvios(page);
        await abrirYCompletar(page, RUFFINO);
        await page.route(DISPONIBLE, (route) => route.request().url().includes("id=" + RUFFINO)
            ? route.fulfill({json: {disponible: false, nombre: "Ruffino"}}) : route.continue());
        await enviar(page);

        await expect(page.getByText("Ruffino ya no está en adopción")).toBeVisible();
        await expect(page.getByText("Ruffino ya no está en adopción")).toBeInViewport();
        expect(envios).toHaveLength(0);
        await expect(page.locator("#wait-message")).toBeHidden();
        await expect(page.locator("#send-form-button")).toBeEnabled();
        await expect(page.locator("#send-form-button")).toContainText("Enviar formulario");

        // ya no lo ofrece, y lo demás sigue como estaba
        const select = page.locator("#id_perro_a_adoptar");
        await expect(select).toHaveValue("");
        await expect(select.locator("option[value='" + RUFFINO + "']")).toHaveCount(0);
        await expect(page.locator("#id_nombre_y_apellido")).toHaveValue("Ana Gómez");
        expect(await page.locator("[name=foto_1]").evaluate((i) => i.files.length)).toBe(1);

        // sin elegir otro no sale
        await enviar(page);
        expect(envios).toHaveLength(0);

        await select.selectOption(TOBY);
        await expect(page.getByText("Ruffino ya no está en adopción")).toHaveCount(0);
        await enviar(page);
        await expect(page.getByText("enviado")).toBeVisible();
        expect(envios).toHaveLength(1);
    });

    const FALLAS = {
        "no contesta": () => {},
        "da error": (route) => route.fulfill({status: 500, body: "x"}),
        "se corta": (route) => route.abort(),
        "contesta otra cosa": (route) => route.fulfill({contentType: "text/html", body: "<html>"}),
        "contesta null": (route) => route.fulfill({json: null}),
    };
    for (const [caso, contestar] of Object.entries(FALLAS)) {
        test("si la pregunta " + caso + ", se envía igual", async ({page}) => {
            const envios = await contarEnvios(page);
            await abrirYCompletar(page, RUFFINO);
            await page.route(DISPONIBLE, contestar);
            await enviar(page);
            await expect(page.getByText("enviado")).toBeVisible({timeout: 8000});
            expect(envios).toHaveLength(1);
        });
    }

    test("con la opción \"otro animal\" (0) no pregunta nada y lo envía", async ({page}) => {
        const envios = await contarEnvios(page);
        await abrirYCompletar(page, RUFFINO);
        await page.route(DISPONIBLE, (route) => route.fulfill({json: {disponible: false, nombre: null}}));
        await page.locator("#id_perro_a_adoptar").evaluate((s) => { s.add(new Option("Otro", "0")); s.value = "0"; });
        await enviar(page);
        await expect(page.getByText("enviado")).toBeVisible();
        expect(envios).toHaveLength(1);
    });

    test("un doble toque no lo manda dos veces", async ({page}) => {
        const envios = await contarEnvios(page);
        await abrirYCompletar(page, RUFFINO);
        await page.route(DISPONIBLE, async (route) => { await new Promise((s) => setTimeout(s, 400)); await route.continue(); });
        await page.locator("#send-form-button").evaluate((b) => { b.click(); b.click(); });
        await expect(page.getByText("enviado")).toBeVisible();
        expect(envios).toHaveLength(1);
    });

    test("de punta a punta: Django lo recibe", async ({page}) => {
        await abrirYCompletar(page, TOBY);
        await enviar(page);
        await expect(page.getByText("Recibimos tu formulario")).toBeVisible({timeout: 20000});
        await expect(page.locator(".envio-titulo")).toContainText("Toby");
    });

    // El 13/12/2026 una persona recargó "Recibimos tu formulario": el navegador lo mandó otra
    // vez, sin las fotos, y la página le contestó "No pudimos recibir tu formulario".
    test("recargar \"Recibimos tu formulario\" no lo manda otra vez", async ({page}) => {
        const envios = [];
        page.on("request", (r) => { if (r.method() === "POST" && r.url().includes(PAGINA)) { envios.push(r.url()); } });
        page.on("dialog", (d) => d.accept());
        await abrirYCompletar(page, TOBY);
        await enviar(page);
        await expect(page.locator(".envio-titulo")).toContainText("Toby", {timeout: 20000});
        const postularme = page.getByRole("link", {name: "Postularme a otro animal"});
        await expect(postularme).toBeVisible();

        for (let i = 0; i < 2; i++) {
            await page.reload();
            await expect(page.locator(".envio-titulo")).toContainText("Recibimos tu formulario");
            await expect(page.locator(".envio-titulo")).toContainText("Toby");
            await expect(postularme).toBeVisible();
        }
        expect(envios).toHaveLength(1);
    });

    test("esa página borra las respuestas una vez, y recargarla no toca las del próximo formulario", async ({page, context}) => {
        const nombre = (p) => p.locator("#id_nombre_y_apellido");
        await abrirYCompletar(page, TOBY);
        await nombre(page).press("End");  // con el keyup queda guardada en el navegador
        await enviar(page);
        await expect(page.locator(".envio-titulo")).toContainText("Toby", {timeout: 20000});

        const otra = await context.newPage();
        await otra.goto(PAGINA + "?id=" + RUFFINO);
        await expect(nombre(otra)).toHaveValue("");
        await expect(otra.locator("#aviso-postularme")).toBeVisible();
        await nombre(otra).pressSequentially("Ana Pérez");

        await page.reload();
        await expect(page.locator(".envio-titulo")).toContainText("Toby");
        await otra.reload();
        await expect(nombre(otra)).toHaveValue("Ana Pérez");
    });

    test("volver atrás no deja el botón trabado en \"Enviando los datos...\"", async ({page}) => {
        await contarEnvios(page);
        await abrirYCompletar(page, RUFFINO);
        await enviar(page);
        await expect(page.getByText("enviado")).toBeVisible();
        await page.goBack();
        // el navegador de prueba no siempre guarda la página: se simula la vuelta
        await page.evaluate(() => {
            showLoader();
            window.dispatchEvent(new PageTransitionEvent("pageshow", {persisted: true}));
        });
        await expect(page.locator("#send-form-button")).toBeEnabled();
        await expect(page.locator("#send-form-button")).toContainText("Enviar formulario");
        await expect(page.locator("#wait-message")).toBeHidden();
    });
});
