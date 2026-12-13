/*
 * El servidor de formulario.spec.js: los estáticos salen de catus/static, como con nginx, y
 * todo lo demás lo contesta un Django de verdad (DJANGO_URL) con la base de prueba. A
 * diferencia de los harness de fixtures/, la página del formulario no se copia ni se recorta:
 * su <script> tiene demasiada sintaxis de Django, y lo que se prueba es cuándo carga cada cosa.
 *
 * Django corre con ENV=TEST: solo acepta el host del sitio y marca las cookies Secure, que un
 * navegador no guarda por http. Por eso se reescriben el Host, el Origin y el Set-Cookie.
 */
const http = require("http");
const fs = require("fs");
const path = require("path");

const ESTATICOS = path.join(__dirname, "..", "catus", "static");
const DJANGO = new URL(process.env.DJANGO_URL || "http://127.0.0.1:8099");
const SITIO = "adopciones.catpuccino.org";
const TIPOS = {".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml", ".woff2": "font/woff2"};

http.createServer(function (req, res) {

    const ruta = decodeURIComponent(req.url.split("?")[0]);

    if (ruta.startsWith("/static/")) {
        const archivo = path.join(ESTATICOS, ruta.slice("/static/".length));
        if (!archivo.startsWith(ESTATICOS + path.sep) || !fs.existsSync(archivo) || !fs.statSync(archivo).isFile()) {
            res.writeHead(404).end();
            return;
        }
        res.writeHead(200, {"Content-Type": TIPOS[path.extname(archivo)] || "application/octet-stream"});
        fs.createReadStream(archivo).pipe(res);
        return;
    }

    const headers = Object.assign({}, req.headers, {host: SITIO, "x-forwarded-proto": "https"});
    if (headers.origin) {
        headers.origin = "https://" + SITIO;
    }
    if (headers.referer) {
        headers.referer = headers.referer.replace(/^http:\/\/[^/]+/, "https://" + SITIO);
    }

    const pedido = http.request({hostname: DJANGO.hostname, port: DJANGO.port, path: req.url, method: req.method, headers: headers}, function (r) {
        const salida = Object.assign({}, r.headers);
        delete salida["strict-transport-security"];
        if (salida["set-cookie"]) {
            salida["set-cookie"] = salida["set-cookie"].map(function (c) { return c.replace(/;\s*Secure/i, ""); });
        }
        res.writeHead(r.statusCode, salida);
        r.pipe(res);
    });
    pedido.on("error", function (e) { res.writeHead(502).end("Django no contesta en " + DJANGO.href + ": " + e.message); });
    req.pipe(pedido);
}).listen(Number(process.env.PORT) || 4183);
