/*
 * Las fotos del formulario de pre-adopción se achican en el celular antes de enviarse
 * (catus/static/js/achicar-fotos.js). Cómo correrlo: README.md, "El formulario de pre-adopción".
 */
const {test, expect} = require("@playwright/test");
const path = require("path");

const PAGINA = "/pre-adopcion/perros/";
const MB = 1024 * 1024;

// Una foto como la de un celular: sale de fixtures/jpeg.js (cuatro colores y una franja negra
// arriba) y pesa lo que se pida, con relleno después del final del JPEG. No es de 4032×3024
// porque con ese tamaño el canvas del WebKit de Playwright queda vacío y da una foto negra.
async function fotoDeCelular(page, {ancho = 2800, alto = 2100, orientacion = 1, peso = 4 * MB} = {}) {
    await page.addScriptTag({path: path.join(__dirname, "fixtures", "jpeg.js")});
    const url = await page.evaluate(([w, h, o]) => CatusFixtures.foto(w, h, o), [ancho, alto, orientacion]);
    const jpeg = Buffer.from(url.split(",")[1], "base64");
    return Buffer.concat([jpeg, Buffer.alloc(Math.max(0, peso - jpeg.length))]);
}

const archivo = (buffer, name = "IMG_1234.jpg", mimeType = "image/jpeg") => ({name, mimeType, buffer});

async function abrir(page) {
    await page.goto(PAGINA + "?id=2");
    await page.getByRole("button", {name: "Aceptar y completar el formulario"}).click();
    await page.fill("#id_nombre_y_apellido", "Ana Gómez");
    await page.fill("#id_email", "ana@ejemplo.test");
    await page.selectOption("[name^='4_tenes']", "No");
}

const elegir = (page, foto, campo = "foto_1") => page.setInputFiles("[name=" + campo + "]", foto);
const enviar = (page) => page.locator("#send-form-button").click();
const terminaron = (page, espera = 60000) => page.evaluate((ms) => new Promise((listo) => AchicarFotos.listas(listo, ms)), espera);

// Lo que se mandaría: el archivo que tiene el input, abierto sin aplicarle la rotación del EXIF.
// Los colores son los de las cuatro esquinas, en el orden en que los ve quien abre el archivo.
function loQueSale(page, campo = "foto_1") {
    return page.locator("[name=" + campo + "]").evaluate(async (input) => {
        const f = input.files[0];
        if (!f) { return null; }
        const bytes = new Uint8Array(await f.arrayBuffer());
        const salida = {nombre: f.name, tipo: f.type, peso: f.size, primeros: Array.from(bytes.slice(0, 3))};
        salida.exif = new TextDecoder("latin1").decode(bytes.slice(0, 4096)).includes("Exif\0\0");
        const img = new Image();
        const abrio = await new Promise((r) => { img.onload = () => r(true); img.onerror = () => r(false); img.src = URL.createObjectURL(f); });
        if (!abrio) { return salida; }
        Object.assign(salida, {ancho: img.naturalWidth, alto: img.naturalHeight});
        const c = document.createElement("canvas"); c.width = 100; c.height = 100;
        const x = c.getContext("2d"); x.drawImage(img, 0, 0, 100, 100);
        salida.esquinas = [[20, 20], [80, 20], [20, 80], [80, 80]].map(([a, b]) => {
            const [r, g, v] = x.getImageData(a, b, 1, 1).data;
            return g > 170 && r > 200 ? "amarillo" : r > 150 ? "rojo" : g > 150 ? "verde" : v > 150 ? "azul" : [r, g, v].join();
        });
        return salida;
    });
}

async function contarEnvios(page) {
    const envios = [];
    await page.route("**" + PAGINA + "*", function (route) {
        if (route.request().method() !== "POST") { return route.continue(); }
        envios.push(Date.now());
        return route.fulfill({contentType: "text/html", body: "<h1>enviado</h1>"});
    });
    return envios;
}

// El navegador no termina nunca de achicar (o tarda `ms`).
const trabarElAchicado = (page, ms) => page.evaluate((demora) => {
    const original = HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob = function (...args) {
        if (demora) { setTimeout(() => original.apply(this, args), demora); }
    };
}, ms);

test("una foto grande sale de 1920 y liviana, con su nombre", async ({page}) => {
    await abrir(page);
    await elegir(page, archivo(await fotoDeCelular(page)));
    await terminaron(page);
    const sale = await loQueSale(page);
    expect(sale).toMatchObject({nombre: "IMG_1234.jpg", tipo: "image/jpeg", ancho: 1920, alto: 1440, primeros: [0xff, 0xd8, 0xff]});
    expect(sale.esquinas).toEqual(["rojo", "verde", "azul", "amarillo"]);
    expect(sale.peso).toBeLessThan(MB);
});

// Sin el EXIF, que se pierde al achicar, la rotación tiene que quedar en los píxeles: si no,
// el rescatista ve la foto acostada y el servidor ya no tiene cómo saberlo.
const ORIENTACIONES = {
    3: {ancho: 1920, alto: 1440, esquinas: ["amarillo", "azul", "verde", "rojo"]},
    6: {ancho: 1440, alto: 1920, esquinas: ["azul", "rojo", "amarillo", "verde"]},
    8: {ancho: 1440, alto: 1920, esquinas: ["verde", "amarillo", "rojo", "azul"]},
};
for (const [orientacion, esperado] of Object.entries(ORIENTACIONES)) {
    test("una foto sacada con el celular girado (EXIF " + orientacion + ") sale derecha", async ({page}) => {
        await abrir(page);
        await elegir(page, archivo(await fotoDeCelular(page, {orientacion: Number(orientacion)})));
        await terminaron(page);
        expect(await loQueSale(page)).toMatchObject({...esperado, exif: false});
    });
}

test("lo que no es un JPEG sale igual", async ({page}) => {
    await abrir(page);
    const jpeg = await fotoDeCelular(page, {peso: 0});
    for (const [nombre, tipo] of [["captura.png", "image/png"], ["IMG_1.HEIC", "image/heic"], ["patio.mov", "video/quicktime"], ["dni.pdf", "application/pdf"], ["sin-tipo", ""]]) {
        await elegir(page, archivo(Buffer.concat([jpeg, Buffer.alloc(MB)]), nombre, tipo));
        await terminaron(page);
        expect(await loQueSale(page)).toMatchObject({nombre: nombre, peso: jpeg.length + MB});
    }
});

test("si no se ahorra nada, queda la original", async ({page}) => {
    await abrir(page);
    const chica = await fotoDeCelular(page, {ancho: 800, alto: 600, orientacion: 6, peso: 0});
    await page.evaluate(() => {
        HTMLCanvasElement.prototype.toBlob = function (listo, tipo) { listo(new Blob([new Uint8Array(9 * 1048576)], {type: tipo})); };
    });
    await elegir(page, archivo(chica));
    await terminaron(page);
    expect(await loQueSale(page)).toMatchObject({peso: chica.length, exif: true});
});

test("una foto de más de 25 Mpx sale original, sin dibujarla", async ({page}) => {
    await abrir(page);
    const foto = await fotoDeCelular(page);
    const dibujos = await page.evaluateHandle(() => {
        const cuenta = {n: 0}, tamano = (n) => ({get: () => n, configurable: true});
        window.tamanosOriginales = ["naturalWidth", "naturalHeight"].map((k) => [k, Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, k)]);
        Object.defineProperty(HTMLImageElement.prototype, "naturalWidth", tamano(8064));
        Object.defineProperty(HTMLImageElement.prototype, "naturalHeight", tamano(6048));
        const original = CanvasRenderingContext2D.prototype.drawImage;
        CanvasRenderingContext2D.prototype.drawImage = function (...a) { cuenta.n++; return original.apply(this, a); };
        return cuenta;
    });
    await elegir(page, archivo(foto));
    await terminaron(page);
    expect(await dibujos.evaluate((c) => c.n)).toBe(0);
    await page.evaluate(() => tamanosOriginales.forEach(([k, d]) => Object.defineProperty(HTMLImageElement.prototype, k, d)));
    expect(await loQueSale(page)).toMatchObject({peso: foto.length});
});

// Lo que hace un celular sin memoria: el canvas queda transparente y el JPEG sale negro.
for (const [caso, dibujar] of [["no dibuja nada", "() => {}"], ["la deja toda negra", "function () { this.fillStyle = '#000'; this.fillRect(0, 0, 9999, 9999); }"]]) {
    test("si el navegador " + caso + ", queda la original", async ({page}) => {
        await abrir(page);
        const foto = await fotoDeCelular(page, {orientacion: 6});
        await page.evaluate((f) => {
            window.drawImageOriginal = CanvasRenderingContext2D.prototype.drawImage;
            CanvasRenderingContext2D.prototype.drawImage = (0, eval)("(" + f + ")");
        }, dibujar);
        await elegir(page, archivo(foto));
        await terminaron(page);
        await page.evaluate(() => { CanvasRenderingContext2D.prototype.drawImage = window.drawImageOriginal; });
        expect(await loQueSale(page)).toMatchObject({peso: foto.length, exif: true});
    });
}

test("una foto que no se puede abrir no frena el envío", async ({page}) => {
    const envios = await contarEnvios(page);
    await abrir(page);
    await elegir(page, archivo(Buffer.alloc(5000, 7)));
    await terminaron(page);
    expect(await loQueSale(page)).toMatchObject({peso: 5000});
    await enviar(page);
    await expect(page.getByText("enviado")).toBeVisible();
    expect(envios).toHaveLength(1);
});

test("en un navegador que no endereza las fotos no toca nada", async ({page}) => {
    await page.addInitScript(() => {
        const original = window.getComputedStyle;
        window.getComputedStyle = function (el, ...resto) {
            const estilo = original.call(window, el, ...resto);
            return el === document.documentElement ? new Proxy(estilo, {get: (o, k) => k === "imageOrientation" ? undefined : (typeof o[k] === "function" ? o[k].bind(o) : o[k])}) : estilo;
        };
    });
    await abrir(page);
    const foto = await fotoDeCelular(page, {orientacion: 6});
    await elegir(page, archivo(foto));
    await terminaron(page);
    expect(await loQueSale(page)).toMatchObject({peso: foto.length, exif: true});
});

test("si cambia la foto mientras se achica, queda la última; si la saca, no vuelve", async ({page}) => {
    await abrir(page);
    const foto = await fotoDeCelular(page);
    await trabarElAchicado(page, 700);
    await elegir(page, archivo(foto, "primera.jpg"));
    await page.waitForTimeout(200);
    await elegir(page, archivo(foto, "segunda.jpg"));
    await terminaron(page);
    expect(await loQueSale(page)).toMatchObject({nombre: "segunda.jpg", ancho: 1920});

    await elegir(page, archivo(foto, "tercera.jpg"));
    await page.waitForTimeout(200);
    await elegir(page, []);
    await terminaron(page);
    expect(await loQueSale(page)).toBeNull();
});

test("al enviar espera a la que se está achicando", async ({page}) => {
    const envios = await contarEnvios(page);
    await abrir(page);
    const foto = await fotoDeCelular(page);
    await trabarElAchicado(page, 1500);
    await elegir(page, archivo(foto));
    await enviar(page);
    await expect(page.locator("#send-form-button")).toContainText("Enviando los datos");
    expect(envios).toHaveLength(0);
    await expect(page.getByText("enviado")).toBeVisible({timeout: 15000});
    expect(envios).toHaveLength(1);
});

test("si nunca termina de achicarse, a los 15 segundos sale la original", async ({page}) => {
    test.setTimeout(60000);
    const envios = await contarEnvios(page);
    await abrir(page);
    const foto = await fotoDeCelular(page);
    await trabarElAchicado(page, 0);
    await elegir(page, archivo(foto));
    expect(await loQueSale(page)).toMatchObject({peso: foto.length});
    const desde = Date.now();
    await enviar(page);
    await expect(page.getByText("enviado")).toBeVisible({timeout: 25000});
    expect(envios).toHaveLength(1);
    expect(envios[0] - desde).toBeGreaterThan(14000);
});

test("sin achicar-fotos.js el formulario se envía igual", async ({page}) => {
    const envios = await contarEnvios(page);
    await page.route("**/achicar-fotos.js*", (route) => route.abort());
    await abrir(page);
    await elegir(page, archivo(await fotoDeCelular(page)));
    await enviar(page);
    await expect(page.getByText("enviado")).toBeVisible();
    expect(envios).toHaveLength(1);
});

test("el límite de 40 MB se mide con las fotos achicadas", async ({page}) => {
    const avisos = [];
    page.on("dialog", (d) => { avisos.push(d.message()); d.accept(); });
    const envios = await contarEnvios(page);
    await abrir(page);
    const foto = await fotoDeCelular(page, {peso: 22 * MB});
    await elegir(page, archivo(foto), "foto_1");
    await elegir(page, archivo(foto), "foto_2");
    await enviar(page);
    await expect(page.getByText("enviado")).toBeVisible({timeout: 15000});
    expect(envios).toHaveLength(1);
    expect(avisos).toEqual([]);
});

test("si igual pesan demasiado lo dice, y el botón vuelve a andar", async ({page}) => {
    const avisos = [];
    page.on("dialog", (d) => { avisos.push(d.message()); d.accept(); });
    const envios = await contarEnvios(page);
    await abrir(page);
    const video = archivo(Buffer.alloc(22 * MB), "patio.mp4", "video/mp4");
    await elegir(page, video, "foto_1");
    await elegir(page, video, "foto_2");
    await enviar(page);
    await expect.poll(() => avisos.length).toBe(1);
    expect(avisos[0]).toContain("40 MB");
    expect(envios).toHaveLength(0);
    await expect(page.locator("#send-form-button")).toBeEnabled();
    await expect(page.locator("#send-form-button")).toContainText("Enviar formulario");
    await elegir(page, [], "foto_2");
    await enviar(page);
    await expect(page.getByText("enviado")).toBeVisible();
});

test("de punta a punta: Django recibe la foto achicada", async ({page}) => {
    await abrir(page);
    await elegir(page, archivo(await fotoDeCelular(page, {orientacion: 6}), "vertical-" + test.info().project.name + ".jpg"));
    await enviar(page);
    await expect(page.getByText("Recibimos tu formulario")).toBeVisible({timeout: 20000});
});
