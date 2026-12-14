//El panel de animales del equipo (templates/panel/animales.html). Sin jQuery ni librerías.
(function () {
  "use strict";

  //---- filtros: elegir uno ya filtra
  var filtros = document.getElementById("filtros");

  filtros.addEventListener("change", function (evento) {
    //el buscador se manda con Enter o la lupa: su "change" salta al tocar cualquier otra cosa
    if (evento.target.name === "q") { return; }
    if (filtros.requestSubmit) { filtros.requestSubmit(); } else { enviar(); }
  });
  filtros.addEventListener("submit", limpiar);

  //lo que quedó en "Todos" no va a la URL, que así se puede leer y pasar
  function limpiar() {
    Array.prototype.forEach.call(filtros.elements, function (campo) {
      if (campo.name && !campo.value.trim()) { campo.disabled = true; }
    });
  }
  function enviar() { limpiar(); filtros.submit(); }

  //al volver con "Atrás" el navegador puede mostrar la página como quedó, con esos campos apagados
  window.addEventListener("pageshow", function () {
    Array.prototype.forEach.call(filtros.elements, function (campo) { campo.disabled = false; });
  });

  //en el celular los desplegables arrancan guardados (el CSS los muestra siempre en la compu)
  var abrir = document.querySelector(".abrir-filtros");
  abrir.addEventListener("click", function () { mostrar(abrir.getAttribute("aria-expanded") !== "true"); });
  function mostrar(si) {
    abrir.setAttribute("aria-expanded", si ? "true" : "false");
    filtros.classList.toggle("guardados", !si);
  }
  mostrar(false);

  //la pestaña elegida puede quedar afuera de la pantalla del celular
  var elegida = document.querySelector(".pestanas [aria-current]");
  if (elegida) { elegida.parentNode.scrollLeft = elegida.offsetLeft - 16; }

  //---- los formularios de cada animal
  var panel = document.querySelector(".panel");
  if (!panel) { return; }

  var RENGLON = "<div class='renglon'></div>";

  //cada pedido anula al anterior: con dos toques seguidos a "Siguiente" vale el último
  var ultimo = new WeakMap();

  function cargar(detalle, pagina) {
    var caja = detalle.querySelector(".caja");
    var pedido = (ultimo.get(detalle) || 0) + 1;
    ultimo.set(detalle, pedido);

    if (!detalle.dataset.cargado) {
      caja.innerHTML = "<p class='solo-lectores'>Cargando los formularios…</p>" + RENGLON + RENGLON + RENGLON;
    }
    caja.setAttribute("aria-busy", "true");

    fetch(detalle.dataset.url + "?p=" + encodeURIComponent(pagina), {credentials: "same-origin"})
      .then(function (respuesta) {
        //se venció la sesión: el admin manda a su login, que acá llegaría como si fuera la tabla
        if (respuesta.redirected) { window.location.reload(); return null; }
        if (!respuesta.ok) { throw new Error("HTTP " + respuesta.status); }
        return respuesta.text();
      })
      .then(function (html) {
        if (html === null || ultimo.get(detalle) !== pedido) { return; }
        var cambioDePagina = detalle.dataset.cargado;
        caja.innerHTML = html;
        caja.removeAttribute("aria-busy");
        detalle.dataset.cargado = "1";
        //el botón que se tocó ya no existe, y la página nueva puede ser más corta
        if (cambioDePagina) {
          var actual = caja.querySelector(".paginas");
          if (actual) { actual.tabIndex = -1; actual.focus({preventScroll: true}); }
          var fila = detalle.previousElementSibling;
          if (fila.getBoundingClientRect().top < 0) { fila.scrollIntoView({block: "start"}); }
        }
      })
      .catch(function () {
        if (ultimo.get(detalle) !== pedido) { return; }
        caja.innerHTML = "<p class='ninguno'>No se pudieron cargar los formularios. Revisá la conexión.</p>" +
          "<button type='button' class='boton reintentar'>Reintentar</button>";
        caja.querySelector(".reintentar").dataset.pagina = pagina;
        caja.removeAttribute("aria-busy");
        delete detalle.dataset.cargado;
      });
  }

  function alternar(fila) {
    var boton = fila.querySelector(".desplegar");
    var detalle = document.getElementById(boton.getAttribute("aria-controls"));
    var abrir = detalle.hidden;
    detalle.hidden = !abrir;
    fila.classList.toggle("abierta", abrir);
    boton.setAttribute("aria-expanded", abrir ? "true" : "false");
    if (abrir && !detalle.dataset.cargado) { cargar(detalle, 1); }
  }

  panel.addEventListener("click", function (evento) {
    var pagina = evento.target.closest("button[data-pagina]");
    if (pagina) { cargar(pagina.closest(".detalle"), pagina.dataset.pagina); return; }

    var fila = evento.target.closest(".fila");
    if (!fila || evento.target.closest("a")) { return; }
    //marcar un texto para copiarlo no es querer desplegar la fila
    if (!evento.target.closest(".desplegar") && String(window.getSelection())) { return; }
    alternar(fila);
  });
})();
