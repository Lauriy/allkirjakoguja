import base64
import io
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from allkirjakoguja import core
from allkirjakoguja.models import Envelope, Signer
from tests.conftest import FakeEngine, fake_signature

TOOL_OUTPUT = """Container file: x.asice
Documents (1):
  Document (application/pdf): leping.pdf (3 bytes)
Signatures (2):
  Signature 0 (BES/time-stamp):
    ID: S0
    Validation: OK
    Signed by: MÖLDER,HUGO MARTIN,38910239121
    Signing time: 2026-12-06T10:00:00Z
    TS time: 2026-12-06T10:00:01Z
  Signature 1 (BES/time-stamp):
    ID: S1
    Validation: FAILED (Invalid)
    Exception:
Signature verification failed
    Signed by: TAMM,MARI-LIIS,PNOEE-48001010000
    Signing time: 2026-12-06T11:00:00Z
    TS time:\x20
Container is invalid
"""


def _container(*documents: core.Document) -> bytes:
    return core.new_container(documents or [core.Document("a.txt", b"a", "text/plain")])


def test_new_container_is_asice(documents: list[core.Document]) -> None:
    blob = core.new_container(documents)
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        first = archive.infolist()[0]
        assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)
        manifest = archive.read(core.MANIFEST).decode()
    assert 'manifest:full-path="leping.pdf" manifest:media-type="application/pdf"' in manifest
    assert core.read_container(blob).data_files == {"leping.pdf": b"%PDF-1.7 fake", "lisa.txt": b"hi"}


@pytest.mark.parametrize(("name", "cleaned"), [("C:\\x\\leping.pdf", "leping.pdf"), ("../../a b.txt", "a b.txt")])
def test_clean_file_name(name: str, cleaned: str) -> None:
    assert core.clean_file_name(name) == cleaned


@pytest.mark.parametrize(
    "names", [[], ["a.txt", "dir/a.txt"], ["mimetype"], [".hidden"], [f"{n}.txt" for n in range(11)]]
)
def test_new_container_rejects_bad_names(names: list[str]) -> None:
    with pytest.raises(core.SigningError) as error:
        core.new_container([core.Document(name, b"x", "text/plain") for name in names])
    assert error.value.problem == core.Problem.BAD_DOCUMENTS


@pytest.mark.parametrize("blob", [b"", b"not a zip", _container()[:50]])
def test_read_container_rejects_garbage(blob: bytes) -> None:
    with pytest.raises(core.SigningError):
        core.read_container(blob)


def test_read_container_requires_mimetype_first() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("a.txt", "a")
        archive.writestr("mimetype", core.MIMETYPE)
        archive.writestr(core.MANIFEST, "<x/>")
    with pytest.raises(core.SigningError):
        core.read_container(buffer.getvalue())


def test_new_signatures_skips_known_ones_even_if_reformatted() -> None:
    current = core.read_container(core.with_signatures(core.read_container(_container()), [fake_signature("1")]))
    reformatted = fake_signature("1").replace(b"<ds:SignatureValue>", b"<ds:SignatureValue>\n  ")
    incoming = replace(current, signatures={"a": reformatted, "b": fake_signature("2"), "c": fake_signature("2")})
    assert core.new_signatures(current, incoming) == [fake_signature("2")]


def test_new_signatures_rejects_changed_documents_and_nothing_new() -> None:
    current = core.read_container(_container())
    with pytest.raises(core.SigningError) as changed:
        core.new_signatures(current, replace(current, data_files={"a.txt": b"evil"}))
    with pytest.raises(core.SigningError) as nothing:
        core.new_signatures(current, current)
    assert (changed.value.problem, nothing.value.problem) == (
        core.Problem.DOCUMENTS_CHANGED,
        core.Problem.NO_NEW_SIGNATURES,
    )


def test_with_signatures_avoids_name_collisions() -> None:
    parts = replace(core.read_container(_container()), signatures={"META-INF/signatures0.xml": b"x"})
    merged = core.read_container(core.with_signatures(parts, [b"y", b"z"]))
    assert merged.signatures == {
        "META-INF/signatures0.xml": b"x",
        "META-INF/signatures1.xml": b"y",
        "META-INF/signatures2.xml": b"z",
    }


def test_parse_tool_output() -> None:
    first, second = core.parse_tool_output(TOOL_OUTPUT)
    assert (first.name, first.id_code, first.valid) == ("Hugo Martin Mölder", "38910239121", True)
    assert first.signed_at is not None
    assert first.signed_at.isoformat() == "2026-12-06T10:00:01+00:00"
    assert (second.name, second.id_code, second.valid) == ("Mari-Liis Tamm", "48001010000", False)
    assert second.signed_at is not None
    assert second.detail == "Signature verification failed"


def test_parse_signer_falls_back_to_raw() -> None:
    assert core.parse_signer("Some Company") == ("Some Company", "")


@pytest.fixture
def envelope(documents: list[core.Document]) -> Envelope:
    return core.create_envelope("Leping", documents)


def _signed_upload(envelope: Envelope, *id_codes: str) -> bytes:
    parts = core.read_container(envelope.path.read_bytes())
    return core.with_signatures(parts, [fake_signature(code) for code in id_codes])


@pytest.mark.django_db(transaction=True)
def test_add_signatures_merges_and_broadcasts(
    envelope: Envelope, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    broadcast = Mock()
    monkeypatch.setattr(core, "broadcast_signature_added", broadcast)
    first, second = _signed_upload(envelope, "1"), _signed_upload(envelope, "2")  # signed in parallel

    core.add_signatures(envelope.pk, first, engine, Signer.Method.UPLOAD)
    core.add_signatures(envelope.pk, second, engine, Signer.Method.UPLOAD)

    assert len(core.read_container(envelope.path.read_bytes()).signatures) == 2
    assert list(envelope.signers.values_list("id_code", "name")) == [("1", "John Doe"), ("2", "John Doe")]
    assert broadcast.call_count == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("engine", "already", "problem"),
    [
        (FakeEngine(valid=False), (), core.Problem.INVALID_SIGNATURE),
        (FakeEngine(), ("1",), core.Problem.ALREADY_SIGNED),
    ],
)
def test_add_signatures_rejects(
    envelope: Envelope, engine: FakeEngine, already: tuple[str, ...], problem: core.Problem
) -> None:
    for code in already:
        core.add_signatures(envelope.pk, _signed_upload(envelope, code), engine, Signer.Method.UPLOAD)
    before = envelope.path.read_bytes()
    second_signature = core.with_signatures(core.read_container(before), [fake_signature("1", b"second")])
    with pytest.raises(core.SigningError) as error:
        core.add_signatures(envelope.pk, second_signature, engine, Signer.Method.UPLOAD)
    assert error.value.problem == problem
    assert envelope.path.read_bytes() == before
    assert envelope.signers.count() == len(already)


@pytest.mark.django_db
def test_web_signing(envelope: Envelope, engine: FakeEngine) -> None:
    supported = [("ECC", "NONE", "SHA-256")]
    challenge = core.start_web_signing(envelope, b"38001010000", supported, engine)
    assert (challenge.digest, challenge.hash_function) == (b"\x01" * 32, "SHA-256")

    signers = core.finish_web_signing(envelope, challenge.token, b"signature", engine)

    assert [(s.id_code, s.method) for s in signers] == [("38001010000", Signer.Method.WEB)]
    assert not list((core.settings.DATA_DIR / "pending").iterdir())
    with pytest.raises(core.SigningError) as again:
        core.finish_web_signing(envelope, challenge.token, b"signature", engine)
    assert again.value.problem == core.Problem.SIGNING_EXPIRED


@pytest.mark.django_db
def test_web_signing_rejects_unsupported_algorithm(envelope: Envelope, engine: FakeEngine, data_dir: Path) -> None:
    with pytest.raises(core.SigningError) as error:
        core.start_web_signing(envelope, b"1", [("RSA", "PKCS1.5", "SHA-256")], engine)
    assert error.value.problem == core.Problem.UNSUPPORTED_CARD
    assert not list((data_dir / "pending").iterdir())


@pytest.mark.parametrize("token", ["", "../../etc/passwd", "short"])
def test_pending_tokens_are_validated(token: str) -> None:
    with pytest.raises(core.SigningError):
        core.finish_web_signing(Mock(), token, b"", FakeEngine())


def test_parse_signer_smart_id_name_without_code() -> None:
    assert core.parse_signer("ELIAS,LAURI") == ("Lauri Elias", "")


def test_signer_identity_comes_from_the_certificate() -> None:
    certificate = base64.b64encode((Path(__file__).with_name("data") / "47101010033.der").read_bytes())
    signature = b"<ds:KeyInfo><ds:X509Data><ds:X509Certificate>\n" + certificate + b"\n</ds:X509Certificate>"
    assert core.signer_identity(signature) == ("Mari-Liis Männik", "47101010033")
    assert core.signer_identity(b"<ds:X509Certificate>bm90IGEgY2VydA==</ds:X509Certificate>") is None
    assert core.signer_identity(b"<nothing/>") is None


@pytest.mark.django_db
def test_add_signatures_rejects_same_person_twice_in_one_upload(envelope: Envelope, engine: FakeEngine) -> None:
    parts = core.read_container(envelope.path.read_bytes())
    twice = core.with_signatures(parts, [fake_signature("1"), fake_signature("1", b"again")])
    with pytest.raises(core.SigningError) as error:
        core.add_signatures(envelope.pk, twice, engine, Signer.Method.UPLOAD)
    assert error.value.problem == core.Problem.ALREADY_SIGNED


def test_new_container_limits_total_size() -> None:
    with pytest.raises(core.SigningError):
        core.new_container([core.Document("big.bin", b"x" * (core.MAX_DOCUMENTS_SIZE + 1), "application/octet-stream")])


def test_media_types() -> None:
    manifest = core.build_manifest([("a &amp; b.txt", "text/plain"), ("c.pdf", "application/pdf")])
    assert core.media_types(manifest) == {"a &amp; b.txt": "text/plain", "c.pdf": "application/pdf"}
    reordered = b'<m:manifest><m:file-entry m:media-type="x/y" m:full-path="a.txt" /></m:manifest>'
    assert core.media_types(reordered) == {"a.txt": "x/y"}


def test_new_signatures_rejects_a_container_rebuilt_from_the_same_files() -> None:
    current = core.read_container(_container(core.Document("proov.txt", b"x", "text/plain")))
    rebuilt = core.read_container(_container(core.Document("proov.txt", b"x", "application/octet-stream")))
    incoming = replace(rebuilt, signatures={"META-INF/signatures0.xml": fake_signature("1")})
    with pytest.raises(core.SigningError) as error:
        core.new_signatures(current, incoming)
    assert error.value.problem == core.Problem.DOCUMENTS_CHANGED
