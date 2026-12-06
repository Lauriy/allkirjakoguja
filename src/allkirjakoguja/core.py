import base64
import binascii
import io
import re
import secrets
import tempfile
import time
import zipfile
import zlib
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Protocol
from xml.sax.saxutils import quoteattr, unescape
lazy from uuid import UUID

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from cryptography import x509
from cryptography.x509.oid import NameOID
from django.conf import settings
from django.db import transaction

from allkirjakoguja.models import Envelope, Signer

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

MIMETYPE = "application/vnd.etsi.asic-e+zip"
MANIFEST = "META-INF/manifest.xml"
SIGNATURE_FILE = re.compile(r"^META-INF/[^/]*signatures[^/]*\.xml$")
SIGNATURE_VALUE = re.compile(rb"<(?:\w+:)?SignatureValue[^>]*>([^<]+)<")
CERTIFICATE = re.compile(rb"<(?:\w+:)?X509Certificate[^>]*>([^<]+)<")  # the first one is the signer's
MAX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_DOCUMENTS = 10
MAX_DOCUMENTS_SIZE = 20 * 1024 * 1024  # anyone can start a collection, so keep it small
PENDING_TTL = 600
MANIFEST_ENTRY = re.compile(rb"<(?:\w+:)?file-entry\b[^>]*>")
MANIFEST_ATTRIBUTE = re.compile(rb"(?:\w+:)?(full-path|media-type)\s*=\s*\"([^\"]*)\"")
TOKEN = re.compile(r"^[\w-]{16,64}$")
# signature method URI fragment -> Web eID (cryptoAlgorithm, paddingScheme, hashFunction)
WEB_EID_ALGORITHMS = {
    f"{crypto}-sha{bits}": (name, padding, f"SHA-{bits}")
    for crypto, name, padding in (("ecdsa", "ECC", "NONE"), ("rsa", "RSA", "PKCS1.5"))
    for bits in (256, 384, 512)
} | {f"sha{bits}-rsa-MGF1": ("RSA", "PSS", f"SHA-{bits}") for bits in (256, 384, 512)}


class Problem(StrEnum):
    NOT_A_CONTAINER = "not_a_container"
    BAD_DOCUMENTS = "bad_documents"
    DOCUMENTS_CHANGED = "documents_changed"
    NO_NEW_SIGNATURES = "no_new_signatures"
    INVALID_SIGNATURE = "invalid_signature"
    ALREADY_SIGNED = "already_signed"
    UNSUPPORTED_CARD = "unsupported_card"
    SIGNING_FAILED = "signing_failed"
    SIGNING_EXPIRED = "signing_expired"


class SigningError(Exception):
    def __init__(self, problem: Problem, detail: str = "") -> None:
        super().__init__(f"{problem}: {detail}" if detail else problem)
        self.problem = problem
        self.detail = detail


@dataclass(frozen=True)
class SignatureInfo:
    name: str
    id_code: str
    signed_at: datetime | None
    valid: bool
    detail: str = ""


class Engine(Protocol):
    def validate(self, container: Path) -> list[SignatureInfo]: ...
    def prepare(self, container: Path, certificate: bytes) -> tuple[bytes, str]: ...
    def finalize(self, container: Path, signature_value: bytes) -> None: ...


@dataclass(frozen=True)
class Document:
    name: str
    content: bytes
    mime_type: str


@dataclass(frozen=True)
class Parts:
    data_files: dict[str, bytes]
    signatures: dict[str, bytes]
    manifest: bytes


@dataclass(frozen=True)
class Challenge:
    token: str
    digest: bytes
    hash_function: str


# --- container format -------------------------------------------------------


def _unzip(blob: bytes) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            if sum(info.file_size for info in infos) > MAX_UNCOMPRESSED:
                return {}
            return {info.filename: archive.read(info) for info in infos}
    except zipfile.BadZipFile, zlib.error, EOFError, ValueError, KeyError:
        return {}


def read_container(blob: bytes) -> Parts:
    files = _unzip(blob)
    if next(iter(files), None) != "mimetype" or files["mimetype"].strip() != MIMETYPE.encode() or MANIFEST not in files:
        raise SigningError(Problem.NOT_A_CONTAINER)
    return Parts(
        data_files={
            name: data for name, data in files.items() if name != "mimetype" and not name.startswith("META-INF/")
        },
        signatures={name: data for name, data in files.items() if SIGNATURE_FILE.match(name)},
        manifest=files[MANIFEST],
    )


def write_container(parts: Parts) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", MIMETYPE, zipfile.ZIP_STORED)
        for name, data in parts.data_files.items():
            archive.writestr(name, data)
        archive.writestr(MANIFEST, parts.manifest)
        for name, data in parts.signatures.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def build_manifest(entries: Iterable[tuple[str, str]]) -> bytes:
    files = "".join(
        f"<manifest:file-entry manifest:full-path={quoteattr(name)} manifest:media-type={quoteattr(mime)}/>"
        for name, mime in entries
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
        f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{MIMETYPE}"/>{files}</manifest:manifest>'
    ).encode()


def clean_file_name(name: str) -> str:
    cleaned = PurePosixPath(PureWindowsPath(name).name).name.strip()
    if not cleaned or cleaned == "mimetype" or cleaned.startswith("."):
        raise SigningError(Problem.BAD_DOCUMENTS, name)
    return cleaned


def new_container(documents: Sequence[Document]) -> bytes:
    names = [clean_file_name(document.name) for document in documents]
    too_big = len(names) > MAX_DOCUMENTS or sum(len(document.content) for document in documents) > MAX_DOCUMENTS_SIZE
    if not names or too_big or len(set(names)) != len(names):
        raise SigningError(Problem.BAD_DOCUMENTS)
    return write_container(
        Parts(
            data_files={name: document.content for name, document in zip(names, documents, strict=True)},
            signatures={},
            manifest=build_manifest(
                (name, document.mime_type) for name, document in zip(names, documents, strict=True)
            ),
        )
    )


def _signature_key(blob: bytes) -> bytes:
    match = SIGNATURE_VALUE.search(blob)
    return b"".join(match.group(1).split()) if match else blob


def media_types(manifest: bytes) -> dict[str, str]:
    entries = (dict(MANIFEST_ATTRIBUTE.findall(entry)) for entry in MANIFEST_ENTRY.findall(manifest))
    return {
        unescape(entry[b"full-path"].decode()): unescape(entry.get(b"media-type", b"").decode())
        for entry in entries
        if b"full-path" in entry and entry[b"full-path"] != b"/"
    }


def new_signatures(current: Parts, incoming: Parts) -> list[bytes]:
    # signatures also cover each file's media type, so a container rebuilt from the same files is a different one
    if incoming.data_files != current.data_files or media_types(incoming.manifest) != media_types(current.manifest):
        raise SigningError(Problem.DOCUMENTS_CHANGED)
    known = {_signature_key(blob) for blob in current.signatures.values()}
    unique = {_signature_key(blob): blob for blob in incoming.signatures.values()}
    fresh = [blob for key, blob in unique.items() if key not in known]
    if not fresh:
        raise SigningError(Problem.NO_NEW_SIGNATURES)
    return fresh


def with_signatures(parts: Parts, blobs: Iterable[bytes]) -> bytes:
    signatures = dict(parts.signatures)
    number = 0
    for blob in blobs:
        while (name := f"META-INF/signatures{number}.xml") in signatures:
            number += 1
        signatures[name] = blob
    return write_container(replace(parts, signatures=signatures))


# --- digidoc-tool output ----------------------------------------------------


def parse_signer(signed_by: str) -> tuple[str, str]:
    match [part.strip() for part in signed_by.split(",")]:
        case [surname, given_names, id_code]:
            return f"{given_names} {surname}".title(), id_code.removeprefix("PNOEE-")
        case [surname, given_names]:  # Smart-ID certificates' CN has no ID code
            return f"{given_names} {surname}".title(), ""
        case _:
            return signed_by, ""


def signer_identity(signature: bytes) -> tuple[str, str] | None:
    if not (match := CERTIFICATE.search(signature)):
        return None
    try:
        subject = x509.load_der_x509_certificate(base64.b64decode(b"".join(match.group(1).split()))).subject
    except ValueError, binascii.Error:
        return None
    given, surname, serial = (
        next((str(a.value) for a in subject.get_attributes_for_oid(oid)), "")
        for oid in (NameOID.GIVEN_NAME, NameOID.SURNAME, NameOID.SERIAL_NUMBER)
    )
    if not (given and surname):
        return None
    return f"{given} {surname}".title(), serial.removeprefix("PNOEE-")


def parse_tool_output(output: str) -> list[SignatureInfo]:
    blocks = re.split(r"^\s*Signature \d+ \(.*\):\s*$", output, flags=re.MULTILINE)[1:]
    infos = []
    for block in blocks:
        fields = dict(re.findall(r"^\s{4}([A-Za-z ]+): ?(.*)$", block, flags=re.MULTILINE))
        name, id_code = parse_signer(fields.get("Signed by", ""))
        moment = fields.get("TS time") or fields.get("Signing time") or ""
        infos.append(
            SignatureInfo(
                name=name,
                id_code=id_code,
                signed_at=datetime.fromisoformat(moment) if moment else None,
                valid=fields.get("Validation", "").startswith("OK"),
                detail=re.split(r"^\s{4}[A-Za-z ]+:", block.partition("Exception:")[2], flags=re.MULTILINE)[0].strip(),
            )
        )
    return infos


# --- services ---------------------------------------------------------------


def _store(path: Path, blob: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(blob)
    temporary.replace(path)


def _pending_path(token: str) -> Path:
    if not TOKEN.match(token):
        raise SigningError(Problem.SIGNING_EXPIRED)
    return Path(settings.DATA_DIR) / "pending" / f"{token}.asice"


def _validate_new(current: Parts, blobs: list[bytes], engine: Engine) -> list[SignatureInfo]:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "check.asice"
        path.write_bytes(with_signatures(replace(current, signatures={}), blobs))
        infos = engine.validate(path)
    invalid = next((info for info in infos if not info.valid), None)
    if invalid or len(infos) != len(blobs):
        raise SigningError(Problem.INVALID_SIGNATURE, invalid.detail if invalid else "")
    return [  # libdigidocpp lists them in container order, i.e. the order of blobs
        replace(info, name=identity[0], id_code=identity[1]) if (identity := signer_identity(blob)) else info
        for blob, info in zip(blobs, infos, strict=True)
    ]


def group_name(envelope_id: UUID) -> str:
    return f"envelope-{envelope_id}"


def broadcast_signature_added(envelope_id: UUID) -> None:
    if layer := get_channel_layer():
        async_to_sync(layer.group_send)(group_name(envelope_id), {"type": "signature.added"})


def documents(envelope: Envelope) -> dict[str, bytes]:
    return read_container(envelope.path.read_bytes()).data_files


def create_envelope(title: str, docs: Sequence[Document]) -> Envelope:
    blob = new_container(docs)
    envelope = Envelope.objects.create(title=title)
    _store(envelope.path, blob)
    return envelope


def delete_envelope(envelope: Envelope) -> None:
    envelope.path.unlink(missing_ok=True)
    envelope.delete()


def add_signatures(envelope_id: UUID, incoming: bytes, engine: Engine, method: Signer.Method) -> list[Signer]:
    incoming_parts = read_container(incoming)
    with transaction.atomic():
        envelope = Envelope.objects.select_for_update().get(pk=envelope_id)
        current = read_container(envelope.path.read_bytes())
        blobs = new_signatures(current, incoming_parts)
        infos = _validate_new(current, blobs, engine)
        signed = set(envelope.signers.exclude(id_code="").values_list("id_code", flat=True))
        for info in infos:
            if info.id_code in signed:
                raise SigningError(Problem.ALREADY_SIGNED, info.name)
            signed.add(info.id_code or info.name)
        signers = Signer.objects.bulk_create(
            Signer(envelope=envelope, name=info.name, id_code=info.id_code, signed_at=info.signed_at, method=method)
            for info in infos
        )
        _store(envelope.path, with_signatures(current, blobs))
        transaction.on_commit(lambda: broadcast_signature_added(envelope.pk))
    return signers


def start_web_signing(
    envelope: Envelope, certificate: bytes, supported: Sequence[tuple[str, str, str]], engine: Engine
) -> Challenge:
    pending = Path(settings.DATA_DIR) / "pending"
    for stale in pending.glob("*.asice"):
        if time.time() - stale.stat().st_mtime > PENDING_TTL:
            stale.unlink(missing_ok=True)
    current = read_container(envelope.path.read_bytes())
    token = secrets.token_urlsafe(24)
    path = _pending_path(token)
    _store(path, with_signatures(replace(current, signatures={}), []))
    try:
        digest, method = engine.prepare(path, certificate)
    except RuntimeError as error:
        path.unlink(missing_ok=True)
        raise SigningError(Problem.UNSUPPORTED_CARD, str(error)) from error
    algorithm = WEB_EID_ALGORITHMS.get(method.rpartition("#")[2])
    if algorithm is None or algorithm not in supported:
        path.unlink(missing_ok=True)
        raise SigningError(Problem.UNSUPPORTED_CARD, method)
    return Challenge(token=token, digest=digest, hash_function=algorithm[2])


def finish_web_signing(envelope: Envelope, token: str, signature_value: bytes, engine: Engine) -> list[Signer]:
    path = _pending_path(token)
    if not path.exists() or time.time() - path.stat().st_mtime > PENDING_TTL:
        raise SigningError(Problem.SIGNING_EXPIRED)
    try:
        engine.finalize(path, signature_value)
        blob = path.read_bytes()
    except RuntimeError as error:
        raise SigningError(Problem.SIGNING_FAILED, str(error)) from error
    finally:
        path.unlink(missing_ok=True)
    return add_signatures(envelope.pk, blob, engine, Signer.Method.WEB)
