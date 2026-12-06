import base64
import io
import json
lazy from uuid import UUID

from django.contrib import messages
from django.http import FileResponse, Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from allkirjakoguja import core
from allkirjakoguja.engine import default_engine
from allkirjakoguja.models import Envelope, Signer

PROBLEMS = {
    core.Problem.NOT_A_CONTAINER: gettext_lazy("This is not a signature container (.asice)."),
    core.Problem.BAD_DOCUMENTS: gettext_lazy("Add 1–10 documents, up to 20 MB in total, with different file names."),
    core.Problem.DOCUMENTS_CHANGED: gettext_lazy(
        "This is not the container from this page. Download the container here, sign it in DigiDoc4 without "
        "adding or changing files, and upload it."
    ),
    core.Problem.NO_NEW_SIGNATURES: gettext_lazy("The container has no new signatures."),
    core.Problem.INVALID_SIGNATURE: gettext_lazy("The signature is not valid: %(detail)s"),
    core.Problem.ALREADY_SIGNED: gettext_lazy("%(detail)s has already signed."),
    core.Problem.UNSUPPORTED_CARD: gettext_lazy("This card can not be used for signing: %(detail)s"),
    core.Problem.SIGNING_FAILED: gettext_lazy("Signing failed: %(detail)s"),
    core.Problem.SIGNING_EXPIRED: gettext_lazy("Signing took too long, please try again."),
}
WEB_EID_MESSAGES = {
    "working": gettext_lazy("Follow the instructions of the ID-card software…"),
    "done": gettext_lazy("Signed, thank you!"),
    "ERR_WEBEID_EXTENSION_UNAVAILABLE": gettext_lazy(
        "The Web eID browser extension is missing or disabled. Install the ID-card software from id.ee."
    ),
    "ERR_WEBEID_NATIVE_UNAVAILABLE": gettext_lazy("The ID-card software is not installed or is outdated."),
    "ERR_WEBEID_USER_CANCELLED": gettext_lazy("Signing was cancelled."),
    "ERR_WEBEID_USER_TIMEOUT": gettext_lazy("Signing timed out."),
    "ERR_WEBEID_ACTION_TIMEOUT": gettext_lazy("Signing timed out."),
    "ERR_WEBEID_CONTEXT_INSECURE": gettext_lazy("Signing needs a secure (https) connection."),
    "ERR_WEBEID_NATIVE_FATAL": gettext_lazy("Is the ID-card in the reader?"),
    "ERR_WEBEID_UNKNOWN_ERROR": gettext_lazy("Something went wrong, please try again."),
}


def _problem(error: core.SigningError) -> str:
    return str(PROBLEMS[error.problem]) % {"detail": error.detail[:300]}


def _envelope(envelope_id: UUID) -> Envelope:
    return get_object_or_404(Envelope, pk=envelope_id)


def home(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        title = request.POST.get("title", "").strip()
        files = request.FILES.getlist("documents")
        try:
            envelope = core.create_envelope(
                title or _("Documents"),
                [core.Document(f.name or "", f.read(), f.content_type or "application/octet-stream") for f in files],
            )
        except core.SigningError as error:
            messages.error(request, _problem(error))
        else:
            messages.success(request, _("Collection created. Save this page's address: it is the only way back here."))
            return redirect("owner", envelope.owner_token)
    return TemplateResponse(request, "home.html")


def owner(request: HttpRequest, token: str) -> HttpResponse:
    envelope = get_object_or_404(Envelope, owner_token=token)
    return TemplateResponse(
        request,
        "owner.html",
        {
            "envelope": envelope,
            "documents": list(core.documents(envelope)),
            "signers": envelope.signers.all(),
            "owner_url": request.build_absolute_uri(),
            "signer_url": request.build_absolute_uri(reverse("envelope", args=[envelope.pk])),
        },
    )


@require_POST
def owner_delete(request: HttpRequest, token: str) -> HttpResponse:
    envelope = get_object_or_404(Envelope, owner_token=token)
    if request.POST.get("confirm") != "yes":
        messages.error(request, _("Tick the box to confirm deleting."))
        return redirect("owner", token)
    core.delete_envelope(envelope)
    messages.success(request, _("The collection and its documents were deleted."))
    return redirect("home")


def envelope(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    envelope = _envelope(envelope_id)
    return TemplateResponse(
        request,
        "envelope.html",
        {
            "envelope": envelope,
            "documents": list(core.documents(envelope)),
            "signers": envelope.signers.all(),
            "web_eid_messages": {key: str(value) for key, value in WEB_EID_MESSAGES.items()},
        },
    )


def signers(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    return TemplateResponse(request, "_signers.html", {"signers": _envelope(envelope_id).signers.all()})


def download_container(_request: HttpRequest, envelope_id: UUID) -> FileResponse:
    envelope = _envelope(envelope_id)
    return FileResponse(
        envelope.path.open("rb"),
        as_attachment=True,
        filename=f"{slugify(envelope.title) or 'dokumendid'}.asice",
        content_type=core.MIMETYPE,
    )


def download_document(_request: HttpRequest, envelope_id: UUID, name: str) -> FileResponse:
    data = core.documents(_envelope(envelope_id)).get(name)
    if data is None:
        raise Http404
    return FileResponse(io.BytesIO(data), as_attachment=True, filename=name)


@require_POST
def upload(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    envelope = _envelope(envelope_id)
    if (file := request.FILES.get("container")) is None:
        messages.error(request, _("Choose the signed container file."))
        return redirect("envelope", envelope.pk)
    try:
        added = core.add_signatures(envelope.pk, file.read(), default_engine(), Signer.Method.UPLOAD)
    except core.SigningError as error:
        messages.error(request, _problem(error))
    else:
        messages.success(request, _("Signed, thank you!") + " " + ", ".join(s.name for s in added))
    return redirect("envelope", envelope.pk)


def _json(request: HttpRequest) -> dict[str, object]:
    try:
        payload: object = json.loads(request.body)
    except ValueError:
        return {}
    return {str(key): value for key, value in payload.items()} if isinstance(payload, dict) else {}


def _bad_request() -> JsonResponse:
    return JsonResponse({"error": str(WEB_EID_MESSAGES["ERR_WEBEID_UNKNOWN_ERROR"])}, status=400)


@require_POST
def web_sign_start(request: HttpRequest, envelope_id: UUID) -> JsonResponse:
    envelope = _envelope(envelope_id)
    payload = _json(request)
    certificate, algorithms = payload.get("certificate"), payload.get("supportedSignatureAlgorithms")
    if not isinstance(certificate, str) or not isinstance(algorithms, list):
        return _bad_request()
    try:
        supported = [(a["cryptoAlgorithm"], a["paddingScheme"], a["hashFunction"]) for a in algorithms]
        challenge = core.start_web_signing(
            envelope, base64.b64decode(certificate, validate=True), supported, default_engine()
        )
    except KeyError, TypeError, ValueError:
        return _bad_request()
    except core.SigningError as error:
        return JsonResponse({"error": _problem(error)}, status=400)
    request.session[f"pending-{envelope.pk}"] = challenge.token
    return JsonResponse({"hash": base64.b64encode(challenge.digest).decode(), "hashFunction": challenge.hash_function})


@require_POST
def web_sign_finish(request: HttpRequest, envelope_id: UUID) -> JsonResponse:
    envelope = _envelope(envelope_id)
    token = request.session.pop(f"pending-{envelope.pk}", "")
    signature = _json(request).get("signature")
    if not isinstance(signature, str):
        return _bad_request()
    try:
        added = core.finish_web_signing(envelope, token, base64.b64decode(signature, validate=True), default_engine())
    except ValueError:
        return _bad_request()
    except core.SigningError as error:
        return JsonResponse({"error": _problem(error)}, status=400)
    return JsonResponse({"signed": [s.name for s in added]})
