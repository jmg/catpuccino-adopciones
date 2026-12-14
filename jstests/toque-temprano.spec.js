/*
 * Un toque antes de que lleguen los scripts del final de la página no se pierde.
 *
 * Los botones del sitio llaman con onclick="algo()" a funciones que vienen en esos scripts,
 * y en el navegador de Instagram, con mala señal, se vio tardar medio minuto. Mientras tanto
 * "Ya se adoptó" en el panel (accounts/profile.html) y "Mostrar más" en las tarjetas daban
 * "algo is not defined" y no hacían nada: 7 veces en Jentry entre noviembre y diciembre de
 * 2026. Lo arregla el <script id="antes-de-cargar"> del head de base.html, que es el que se
 * carga acá; panel-demorado.js hace de los scripts del final y cada test lo suelta cuando
 * quiere.
 *
 *   cd jstests && npx playwright test toque-temprano.spec.js
 */
const {test, expect} = require("@playwright/test");

const llamadas = (page) => page.evaluate(() => window.llamadas);

async function abrirConLosScriptsDemorados(page) {

    const errores = [];
    page.on("pageerror", (error) => errores.push(error.message));

    let soltar, cortar;
    const espera = new Promise((listo, mal) => { soltar = listo; cortar = mal; });
    espera.catch(() => {});
    await page.route("**/panel-demorado.js", async (route) => {
        try {
            await espera;
            await route.continue();
        } catch (e) {
            await route.abort();
        }
    });

    await page.goto("/harness-toque-temprano.html", {waitUntil: "commit"});
    await expect(page.locator("#ya-se-adopto")).toBeVisible();

    return {
        errores,
        soltar: async () => { soltar(); await page.waitForLoadState("domcontentloaded"); },
        cortar: async () => { cortar(new Error("sin señal")); await page.waitForLoadState("domcontentloaded"); },
    };
}

test("«Ya se adoptó» tocado antes de que llegue el script se hace al llegar, una sola vez", async ({page}) => {

    const pagina = await abrirConLosScriptsDemorados(page);

    // como no pasaba nada, la persona tocó otra vez, y también la patita del mismo animal
    await page.locator("#ya-se-adopto").click();
    await page.locator("#ya-se-adopto").click();
    await page.locator("#pata").click();

    // se nota que el toque llegó
    await expect(page.locator("#ya-se-adopto")).toHaveAttribute("aria-busy", "true");
    await expect(page.locator("#pata")).toHaveAttribute("aria-busy", "true");
    expect(await llamadas(page)).toBeUndefined();

    await pagina.soltar();

    await expect.poll(() => llamadas(page)).toEqual([["marcarAdoptado", "7", "Mora"]]);
    await expect(page.locator("#ya-se-adopto")).not.toHaveAttribute("aria-busy", /.*/);
    await expect(page.locator("#pata")).not.toHaveAttribute("aria-busy", /.*/);
    expect(pagina.errores).toEqual([]);
});

test("dos botones distintos tocados mientras espera se hacen los dos, en orden", async ({page}) => {

    const pagina = await abrirConLosScriptsDemorados(page);

    await page.locator("#ya-se-adopto").click();
    await page.locator("#republicar").click();
    await pagina.soltar();

    await expect.poll(() => llamadas(page)).toEqual([["marcarAdoptado", "7", "Mora"], ["marcarEnAdopcion", "8"]]);
    expect(pagina.errores).toEqual([]);
});

test("«Salir» no se va de la página mientras espera: al cargar pregunta", async ({page}) => {

    const pagina = await abrirConLosScriptsDemorados(page);

    await page.locator("#salir").click();
    expect(page.url()).toContain("/harness-toque-temprano.html");

    await pagina.soltar();

    await expect.poll(() => llamadas(page)).toEqual([["logout"]]);
    // logout() devolvió false: se queda en la página
    expect(page.url()).toContain("/harness-toque-temprano.html");
    expect(pagina.errores).toEqual([]);
});

test("«Mostrar más» abre y cierra la descripción antes de que cargue nada", async ({page}) => {

    const pagina = await abrirConLosScriptsDemorados(page);
    const texto = page.locator(".show-more-text");
    const link = page.locator(".show-more-a");

    await link.click();
    await expect(texto).toHaveClass(/expanded/);
    await expect(link).toHaveText("Mostrar menos");

    await link.click();
    await expect(texto).not.toHaveClass(/expanded/);
    await expect(link).toHaveText("Mostrar más");

    expect(await llamadas(page)).toBeUndefined();
    expect(pagina.errores).toEqual([]);
});

test("si el script no llega, no se hace nada y el toque siguiente da el error de siempre", async ({page}) => {

    const pagina = await abrirConLosScriptsDemorados(page);

    await page.locator("#ya-se-adopto").click();
    await pagina.cortar();

    // ya no espera, y no se hizo nada con lo que faltaba
    await expect(page.locator("#ya-se-adopto")).not.toHaveAttribute("aria-busy", /.*/);
    await page.waitForTimeout(100);
    expect(await llamadas(page)).toBeUndefined();
    expect(pagina.errores).toEqual([]);

    // con la página cargada (a medias) no se intercepta: el error llega a Jentry como antes
    await page.locator("#ya-se-adopto").click();
    await expect.poll(() => pagina.errores.join()).toContain("marcarAdoptado is not defined");
});

test("una función que nunca aparece sigue dando su error, para que Jentry lo vea", async ({page}) => {

    const pagina = await abrirConLosScriptsDemorados(page);

    await page.locator("#roto").click();
    expect(pagina.errores).toEqual([]);

    await pagina.soltar();

    await expect.poll(() => pagina.errores.join()).toContain("noExiste is not defined");
});

test("con la página cargada, un toque va directo", async ({page}) => {

    const pagina = await abrirConLosScriptsDemorados(page);
    await pagina.soltar();
    await page.waitForLoadState("load");

    await page.locator("#ya-se-adopto").click();

    expect(await llamadas(page)).toEqual([["marcarAdoptado", "7", "Mora"]]);
    await expect(page.locator("#ya-se-adopto")).not.toHaveAttribute("aria-busy", /.*/);
    expect(pagina.errores).toEqual([]);
});
