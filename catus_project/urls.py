"""catus URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/3.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path, re_path

from django_conventions import UrlsManager
import catus.views as app_root
import forms_builder.forms.urls
from django.conf.urls.static import static
from django.conf import settings
from django.contrib.auth import logout, views as auth_views
from django.shortcuts import redirect
from catus.auth import PasswordResetView
from catus.forms import UserLoginForm


def logout_view(request):
    # The "Salir" links are plain GETs, which Django 5.0's LogoutView refuses.
    logout(request)
    return redirect(settings.LOGOUT_REDIRECT_URL)

urlpatterns = [
    #antes que el admin, que se queda con todo lo que empieza con su URL
    path(settings.ADMIN_URL + "animales/", include("catus.panel")),
]

UrlsManager(urlpatterns, app_root)

urlpatterns += [
    path(settings.ADMIN_URL, admin.site.urls),
    re_path(r'^forms/', include(forms_builder.forms.urls)),

    path('accounts/login/', auth_views.LoginView.as_view(authentication_form=UserLoginForm), name='login'),
    # Its own form, from when Django's (2.0) mailed the address typed (CVE-2019-19844),
    # and a limit per connection and per address (catus/auth.py).
    path('accounts/password_reset/', PasswordResetView.as_view()),
    # The site's own pages. Not Django's default template names: the admin uses those.
    path('accounts/password_change/', auth_views.PasswordChangeView.as_view(
        template_name="registration/cambiar_contrasena.html")),
    path('accounts/password_change/done/', auth_views.PasswordChangeDoneView.as_view(
        template_name="registration/contrasena_cambiada.html")),
    path('accounts/logout/', logout_view, name='logout'),
    path('accounts/', include('django.contrib.auth.urls')),

] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

admin.autodiscover()

admin.site.site_header = "Catpuccino Adopciones Admin"
admin.site.site_title = "Catpuccino Adopciones Admin"
admin.site.index_title = "Catpuccino Adopciones Admin"