import base64
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
lazy from django.test import Client

from allkirjakoguja import core, views
from allkirjakoguja.models import Envelope
from tests.conftest import ECC_SHA256, FakeEngine, fake_signature

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fake_engine(engine: FakeEngine, monkeypatch: pytest.MonkeyPatch) -> FakeEngine:
    monkeypatch.setattr(views, "default_engine", lambda: engine)
    monkeypatch.setattr(core, "broadcast_signature_added", lambda _envelope_id: None)
    return engine


@pytest.fixture
def envelope(documents: list[core.Document]) -> Envelope:
    return core.create_envelope("Leping", documents)


def test_anyone_can_start_a_collection_and_manage_it_via_the_owner_link(client: Client) -> None:
    response = client.post(
        "/", {"title": "Koosolek", "documents": [SimpleUploadedFile("a.pdf", b"%PDF", "application/pdf")]}
    )
    envelope = Envelope.objects.get()
    assert response.headers["Location"] == reverse("owner", args=[envelope.owner_token])
    assert core.documents(envelope) == {"a.pdf": b"%PDF"}

    owner_page = client.get(response.headers["Location"]).text
    assert f"/d/{envelope.pk}/" in owner_page
    assert envelope.owner_token in owner_page


def test_signer_page_does_not_reveal_the_owner_link(client: Client, envelope: Envelope) -> None:
    page = client.get(reverse("envelope", args=[envelope.pk])).text
    assert envelope.owner_token not in page
    assert "/o/" not in page


def test_unknown_owner_token_is_404(client: Client) -> None:
    assert client.get(reverse("owner", args=["nope"])).status_code == 404


def test_owner_deletes_only_with_confirmation(client: Client, envelope: Envelope) -> None:
    url = reverse("owner_delete", args=[envelope.owner_token])
    client.post(url)
    assert Envelope.objects.exists()
    client.post(url, {"confirm": "yes"})
    assert not Envelope.objects.exists()
    assert not envelope.path.exists()


@pytest.mark.parametrize(("language", "text"), [("et", "Allkirjad"), ("ru", "Подписи"), ("en", "Signatures")])
def test_envelope_page_is_translated(client: Client, envelope: Envelope, language: str, text: str) -> None:
    response = client.get(reverse("envelope", args=[envelope.pk]), headers={"accept-language": language})
    assert text in response.text
    assert "leping.pdf" in response.text


def test_document_download(client: Client, envelope: Envelope) -> None:
    response = client.get(reverse("download_document", args=[envelope.pk, "lisa.txt"]))
    assert response.getvalue() == b"hi"
    assert "attachment" in response.headers["Content-Disposition"]
    assert client.get(reverse("download_document", args=[envelope.pk, "nope.txt"])).status_code == 404


def test_upload_signed_container(client: Client, envelope: Envelope) -> None:
    container = core.with_signatures(core.read_container(envelope.path.read_bytes()), [fake_signature("1")])
    url = reverse("upload", args=[envelope.pk])

    english = {"accept-language": "en"}
    first = client.post(url, {"container": SimpleUploadedFile("x.asice", container)}, headers=english, follow=True)
    second = client.post(url, {"container": SimpleUploadedFile("x.asice", container)}, headers=english, follow=True)

    assert "Signed, thank you! John Doe" in first.text
    assert "The container has no new signatures." in second.text
    assert envelope.signers.count() == 1


def test_web_sign_flow(client: Client, envelope: Envelope) -> None:
    certificate = base64.b64encode(b"38001010000").decode()
    start = client.post(
        reverse("web_sign_start", args=[envelope.pk]),
        {"certificate": certificate, "supportedSignatureAlgorithms": [ECC_SHA256]},
        content_type="application/json",
    )
    assert start.json() == {"hash": base64.b64encode(b"\x01" * 32).decode(), "hashFunction": "SHA-256"}

    finish = client.post(
        reverse("web_sign_finish", args=[envelope.pk]),
        {"signature": base64.b64encode(b"sig").decode()},
        content_type="application/json",
    )
    assert finish.json() == {"signed": ["John Doe"]}


@pytest.mark.parametrize(
    "body", ["not json", "[]", json.dumps({"certificate": "%%%", "supportedSignatureAlgorithms": []})]
)
def test_web_sign_start_rejects_bad_input(client: Client, envelope: Envelope, body: str) -> None:
    response = client.post(reverse("web_sign_start", args=[envelope.pk]), body, content_type="application/json")
    assert response.status_code == 400


def test_web_sign_finish_without_start(client: Client, envelope: Envelope) -> None:
    response = client.post(
        reverse("web_sign_finish", args=[envelope.pk]), {"signature": "c2ln"}, content_type="application/json"
    )
    assert response.status_code == 400
