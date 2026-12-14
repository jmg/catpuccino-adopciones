"""Cambiar la contraseña estando adentro, con las páginas del sitio.

Tienen que ser propias: las que trae Django (registration/password_change_form.html) son del
admin, con links a su dirección, que es secreta.
"""
from django.contrib.auth import authenticate
from django.test import TestCase
from django.urls import reverse

from catus.tests.factories import make_user


class CambiarContrasenaTest(TestCase):

    URL = "/accounts/password_change/"

    def setUp(self):

        self.user = make_user(email="rescatista@catpuccino.test")
        self.user.set_password("la-de-antes-123")
        self.user.save()
        self.client.force_login(self.user)

    def test_son_paginas_del_sitio(self):

        for url in (self.URL, self.URL + "done/", "/accounts/password_reset/", "/accounts/password_reset/done/",
                    "/accounts/reset/done/", "/accounts/reset/x/y/"):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, "acceso-titulo")
                self.assertNotContains(respuesta, reverse("admin:index"))

    def test_la_cambia(self):

        respuesta = self.client.post(self.URL, {
            "old_password": "la-de-antes-123", "new_password1": "una-nueva-456", "new_password2": "una-nueva-456"}, follow=True)

        self.assertContains(respuesta, "Ya cambiaste tu contraseña")
        self.assertEqual(authenticate(username="rescatista@catpuccino.test", password="una-nueva-456"), self.user)
        #y sigue adentro
        self.assertEqual(self.client.get(self.URL).status_code, 200)

    def test_con_la_de_ahora_mal_escrita_no_cambia_nada(self):

        respuesta = self.client.post(self.URL, {
            "old_password": "otra", "new_password1": "una-nueva-456", "new_password2": "una-nueva-456"})

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Cambiá tu contraseña")
        self.assertIsNone(authenticate(username="rescatista@catpuccino.test", password="una-nueva-456"))

    def test_sin_cuenta_va_al_login(self):

        self.client.logout()

        self.assertRedirects(self.client.get(self.URL), "/accounts/login/?next=" + self.URL)
