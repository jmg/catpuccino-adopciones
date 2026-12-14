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
    if (!fila || evento.target.closest("a, .ver-foto")) { return; }
    //marcar un texto para copiarlo no es querer desplegar la fila
    if (!evento.target.closest(".desplegar") && String(window.getSelection())) { return; }
    alternar(fila);
  });

  //---- las fotos de un animal, en grande
  var visor = document.querySelector(".visor");
  var grande = visor.querySelector("img");
  var cuenta = visor.querySelector(".visor-cuenta");
  var error = visor.querySelector(".visor-error");
  var fotos = [], cual = 0, nombre = "";

  function poner(numero) {
    cual = (numero + fotos.length) % fotos.length;
    error.hidden = true;
    grande.hidden = false;
    //la anterior no se queda puesta mientras baja la nueva
    grande.removeAttribute("src");
    grande.alt = "Foto " + (cual + 1) + " de " + fotos.length + " de " + nombre;
    grande.src = fotos[cual];
    cuenta.textContent = fotos.length > 1 ? (cual + 1) + " de " + fotos.length : "";
    //la que sigue, para que esté lista al pasar
    if (fotos.length > 1) { new Image().src = fotos[(cual + 1) % fotos.length]; }
  }

  grande.addEventListener("error", function () {
    if (!grande.getAttribute("src")) { return; }
    grande.hidden = true;
    error.hidden = false;
  });

  panel.addEventListener("click", function (evento) {
    var boton = evento.target.closest(".ver-foto");
    if (!boton) { return; }
    fotos = boton.dataset.fotos.split(" ");
    nombre = boton.dataset.nombre;
    visor.querySelector("#visor-nombre").textContent = nombre;
    visor.classList.toggle("una-sola", fotos.length === 1);
    poner(0);
    visor.showModal();
  });

  visor.addEventListener("click", function (evento) {
    if (evento.target.closest(".visor-anterior")) { poner(cual - 1); return; }
    if (evento.target.closest(".visor-siguiente")) { poner(cual + 1); return; }
    //afuera de la foto también cierra; sobre la foto no, que se toca sin querer
    if (evento.target.closest(".visor-cerrar") || !evento.target.closest("img, .visor-barra p, .visor-error")) { visor.close(); }
  });

  visor.addEventListener("keydown", function (evento) {
    if (fotos.length < 2) { return; }
    if (evento.key === "ArrowLeft") { poner(cual - 1); }
    if (evento.key === "ArrowRight") { poner(cual + 1); }
  });

  //en el celular, deslizar. Con dos dedos se está agrandando la foto
  var desde = null;
  visor.addEventListener("touchstart", function (evento) {
    desde = evento.touches.length === 1 ? evento.touches[0] : null;
  }, {passive: true});
  visor.addEventListener("touchend", function (evento) {
    if (!desde || fotos.length < 2 || (window.visualViewport && window.visualViewport.scale > 1.05)) { return; }
    var x = evento.changedTouches[0].clientX - desde.clientX, y = evento.changedTouches[0].clientY - desde.clientY;
    desde = null;
    if (Math.abs(x) > 45 && Math.abs(x) > Math.abs(y) * 1.5) { poner(cual + (x < 0 ? 1 : -1)); }
  }, {passive: true});
})();
