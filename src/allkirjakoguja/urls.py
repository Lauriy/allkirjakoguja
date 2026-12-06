from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path

from allkirjakoguja import views

urlpatterns = [
    path("", views.home, name="home"),
    path("i18n/", include("django.conf.urls.i18n")),
    path("admin/", admin.site.urls),
    path("o/<str:token>/", views.owner, name="owner"),
    path("o/<str:token>/delete/", views.owner_delete, name="owner_delete"),
    path("d/<uuid:envelope_id>/", views.envelope, name="envelope"),
    path("d/<uuid:envelope_id>/signers/", views.signers, name="signers"),
    path("d/<uuid:envelope_id>/container/", views.download_container, name="download_container"),
    path("d/<uuid:envelope_id>/documents/<str:name>", views.download_document, name="download_document"),
    path("d/<uuid:envelope_id>/upload/", views.upload, name="upload"),
    path("d/<uuid:envelope_id>/web-sign/start/", views.web_sign_start, name="web_sign_start"),
    path("d/<uuid:envelope_id>/web-sign/finish/", views.web_sign_finish, name="web_sign_finish"),
    *staticfiles_urlpatterns(),
]
