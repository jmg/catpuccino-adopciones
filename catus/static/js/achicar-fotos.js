/*
 * Achica en el celular las fotos de un formulario, apenas se eligen: la persona sube unos
 * cientos de KB por foto en vez de varios MB. Con mala señal, subir las originales tardaba
 * minutos y a veces se cortaba.
 *
 * Es una mejora, nunca un requisito: si el navegador no puede, si algo falla o si tarda, queda
 * la foto original y el formulario se manda como siempre. El servidor igual achica lo que le
 * llega (shrink_uploads, services/images.py); el lado y la calidad de acá son los de allá.
 *
 *   AchicarFotos.vigilar(form);             engancha los input file del formulario
 *   AchicarFotos.listas(seguir, espera);    llama a seguir() cuando no queda ninguna en curso,
 *                                           o a los `espera` ms
 */
(function () {
    "use strict";

    var LADO_MAXIMO = 1920;
    var CALIDAD = 0.82;
    // por menos que esto no vale la pena cambiarle el archivo a nadie
    var AHORRO_MINIMO = 0.10;
    // Las de 12 y 24 Mpx, que es lo que sacan los celulares. Las de 48 ocupan ~200 MB al
    // abrirse: si el navegador de Instagram se queda sin memoria recarga la página y se pierde
    // todo lo completado, que es lo único que acá no se puede atajar. Esas salen originales.
    var MAXIMO_PIXELES = 25e6;
    // una foto que no termina de abrirse no puede trabar a las que siguen
    var ESPERA_POR_FOTO = 20000;

    var cola = null;
    var enCurso = 0;
    var esperando = [];
    var puede = null;

    // DataTransfer es la única forma de ponerle un archivo nuevo a un input. Y la foto tiene
    // que salir derecha: el navegador aplica la rotación del EXIF solo si image-orientation
    // arranca en from-image; en los de antes de 2020 saldría acostada, y sin el EXIF el
    // servidor ya no tendría cómo enderezarla.
    function navegadorPuede() {
        try {
            if (!window.Promise || !HTMLCanvasElement.prototype.toBlob) { return false; }
            if (getComputedStyle(document.documentElement).imageOrientation !== "from-image") { return false; }
            var bolsa = new DataTransfer();
            bolsa.items.add(new File(["x"], "x.jpg", {type: "image/jpeg"}));
            var input = document.createElement("input");
            input.type = "file";
            input.files = bolsa.files;
            return input.files.length === 1 && input.files[0].name === "x.jpg";
        } catch (e) {
            return false;
        }
    }

    function abrir(url) {
        return new Promise(function (listo, fallo) {
            var img = new Image();
            img.onload = function () { listo(img); };
            img.onerror = fallo;
            img.src = url;
        });
    }

    // Sin memoria, un canvas no avisa: queda transparente, y como JPEG es una foto negra. Al
    // rescatista le llegaría eso en vez de la casa, sin que nadie se entere.
    function quedoVacia(dibujo, ancho, alto) {
        var primero = null;
        for (var i = 1; i < 8; i++) {
            var fila = dibujo.getImageData(0, Math.floor(alto * i / 8), ancho, 1).data;
            for (var p = 0; p < fila.length; p += 4) {
                if (fila[p + 3] !== 255) { return true; }
                var color = fila[p] * 65536 + fila[p + 1] * 256 + fila[p + 2];
                if (primero === null) { primero = color; }
                // dos colores distintos: hay una foto
                if (color !== primero) { return false; }
            }
        }
        return true;
    }

    // Promesa del archivo achicado, o del mismo si no es un JPEG o no conviene. Los demás
    // pasan como están: PNG (capturas, transparencia), HEIC, videos, PDF.
    function achicar(archivo) {

        if (archivo.type !== "image/jpeg") {
            return Promise.resolve(archivo);
        }

        var url = URL.createObjectURL(archivo);
        var lienzo = document.createElement("canvas");

        function soltar() {
            URL.revokeObjectURL(url);
            // Safari no devuelve la memoria del canvas hasta que queda en cero
            lienzo.width = lienzo.height = 0;
        }

        return abrir(url).then(function (img) {

            var ancho = img.naturalWidth, alto = img.naturalHeight;
            if (!ancho || !alto || ancho * alto > MAXIMO_PIXELES) { return archivo; }

            var escala = Math.min(1, LADO_MAXIMO / Math.max(ancho, alto));
            lienzo.width = Math.max(1, Math.round(ancho * escala));
            lienzo.height = Math.max(1, Math.round(alto * escala));
            var dibujo = lienzo.getContext("2d");
            dibujo.imageSmoothingQuality = "high";
            dibujo.drawImage(img, 0, 0, lienzo.width, lienzo.height);
            if (quedoVacia(dibujo, lienzo.width, lienzo.height)) { return archivo; }

            return new Promise(function (listo) {
                lienzo.toBlob(listo, "image/jpeg", CALIDAD);
            }).then(function (blob) {
                if (!blob || blob.type !== "image/jpeg" || blob.size > archivo.size * (1 - AHORRO_MINIMO)) {
                    return archivo;
                }
                return new File([blob], archivo.name, {type: "image/jpeg", lastModified: archivo.lastModified});
            });
        }).then(function (resultado) {
            soltar();
            return resultado;
        }, function () {
            soltar();
            return archivo;
        });
    }

    function conLimite(promesa, siNo) {
        return new Promise(function (listo) {
            var reloj = setTimeout(function () { listo(siNo); }, ESPERA_POR_FOTO);
            promesa.then(function (valor) {
                clearTimeout(reloj);
                listo(valor);
            });
        });
    }

    function mismos(input, archivos) {
        return input.files.length === archivos.length && archivos.every(function (archivo, i) {
            return input.files[i] === archivo;
        });
    }

    function achicarLasDe(input) {

        var originales = Array.prototype.slice.call(input.files || []);
        var nuevos = [];

        // de a una: abrir varias fotos de 12 Mpx a la vez es lo que deja sin memoria a un celular
        return originales.reduce(function (anterior, archivo) {
            return anterior.then(function () {
                // la cambió o la sacó mientras esperaba su turno
                if (!mismos(input, originales)) { return; }
                return conLimite(achicar(archivo), archivo).then(function (nuevo) { nuevos.push(nuevo); });
            });
        }, Promise.resolve()).then(function () {

            var hayCambios = nuevos.some(function (nuevo, i) { return nuevo !== originales[i]; });
            if (!hayCambios || nuevos.length !== originales.length || !mismos(input, originales)) { return; }

            var bolsa = new DataTransfer();
            nuevos.forEach(function (nuevo) { bolsa.items.add(nuevo); });
            input.files = bolsa.files;
        });
    }

    function terminoUna() {
        enCurso -= 1;
        if (enCurso === 0) {
            esperando.splice(0).forEach(function (seguir) { seguir(); });
        }
    }

    function encolar(input) {
        if (puede === null) { puede = navegadorPuede(); }
        if (!puede || !input.files || !input.files.length) { return; }
        enCurso += 1;
        cola = (cola || Promise.resolve()).then(function () { return achicarLasDe(input); }).then(terminoUna, terminoUna);
    }

    function vigilar(form) {
        if (!form) { return; }
        form.addEventListener("change", function (evento) {
            if (evento.target && evento.target.type === "file") { encolar(evento.target); }
        });
        // las que eligió antes de que cargara esto
        Array.prototype.forEach.call(form.querySelectorAll("input[type=file]"), encolar);
    }

    function listas(seguir, espera) {

        if (enCurso === 0) {
            seguir();
            return;
        }

        var yaSiguio = false;
        function unaVez() {
            if (!yaSiguio) {
                yaSiguio = true;
                clearTimeout(reloj);
                seguir();
            }
        }
        var reloj = setTimeout(unaVez, espera);
        esperando.push(unaVez);
    }

    window.AchicarFotos = {vigilar: vigilar, listas: listas};
})();
