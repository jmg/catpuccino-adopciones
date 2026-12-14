// Lo que en el sitio llega con los scripts del final de la página: en el panel
// (accounts/profile.html), marcarAdoptado abre el diálogo de "¿Quién lo adoptó?". Acá cada
// función anota que la llamaron, para que toque-temprano.spec.js cuente cuántas veces.
window.llamadas = [];

function marcarAdoptado(animalId, nombre) {
    llamadas.push(["marcarAdoptado", animalId, nombre]);
}

function marcarEnAdopcion(animalId) {
    llamadas.push(["marcarEnAdopcion", animalId]);
}

function logout() {
    llamadas.push(["logout"]);
    return false;
}
