const {defineConfig, devices} = require("@playwright/test");

const PORT = Number(process.env.PORT) || 4183;

/*
 * Los formulario*.spec.js, aparte de los demás porque necesitan un Django andando (README.md, "El
 * formulario de pre-adopción"). iphone es WebKit y no Chromium con pantalla de iPhone: la
 * mayoría llega desde el navegador de Instagram, que en iOS es ese motor.
 */
module.exports = defineConfig({
    testDir: __dirname,
    testMatch: "formulario*.spec.js",
    workers: 2,
    forbidOnly: !!process.env.CI,
    reporter: [["list"]],
    use: {baseURL: "http://127.0.0.1:" + PORT, screenshot: "only-on-failure"},
    projects: [
        {name: "iphone", use: {...devices["iPhone 13"]}},
        {name: "android", use: {...devices["Pixel 7"]}},
    ],
    webServer: {
        command: "node formulario-server.js",
        url: "http://127.0.0.1:" + PORT + "/static/js/index.js",
        cwd: __dirname,
        env: {PORT: String(PORT)},
        reuseExistingServer: !process.env.CI,
    },
});
