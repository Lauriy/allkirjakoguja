from django.contrib import admin

from allkirjakoguja.models import Envelope, Signer


class SignerInline(admin.TabularInline[Signer, Envelope]):
    model = Signer
    extra = 0


@admin.register(Envelope)
class EnvelopeAdmin(admin.ModelAdmin[Envelope]):
    list_display = ("title", "created_at")
    readonly_fields = ("owner_token",)  # to recover a lost management link: /o/<token>/
    inlines = (SignerInline,)
