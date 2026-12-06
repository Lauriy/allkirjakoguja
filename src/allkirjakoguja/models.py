import secrets
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, override

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager


def new_owner_token() -> str:
    return secrets.token_urlsafe(32)


class Envelope(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_token = models.CharField(max_length=64, unique=True, default=new_owner_token, editable=False)
    title = models.CharField(_("title"), max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
    signers: RelatedManager[Signer]

    class Meta:
        ordering = ("-created_at",)

    @override
    def __str__(self) -> str:
        return self.title

    @property
    def path(self) -> Path:
        return Path(settings.DATA_DIR) / "containers" / f"{self.id}.asice"


class Signer(models.Model):
    class Method(models.TextChoices):
        WEB = "web", _("ID-card on this page")
        UPLOAD = "upload", _("uploaded container")

    envelope = models.ForeignKey(Envelope, on_delete=models.CASCADE, related_name="signers")
    name = models.CharField(max_length=200)
    id_code = models.CharField(max_length=30, blank=True)
    signed_at = models.DateTimeField(null=True)
    method = models.CharField(max_length=10, choices=Method.choices)

    class Meta:
        ordering = ("signed_at",)

    @override
    def __str__(self) -> str:
        return self.name
