import base64
import re
from datetime import UTC, datetime
lazy from pathlib import Path

import pytest
lazy from django.conf import LazySettings

from allkirjakoguja import core

ECDSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256"
ECC_SHA256 = {"cryptoAlgorithm": "ECC", "paddingScheme": "NONE", "hashFunction": "SHA-256"}


def fake_signature(id_code: str, value: bytes = b"") -> bytes:
    encoded = base64.b64encode(value or id_code.encode()).decode()
    signature = f"<ds:SignatureValue>{encoded}</ds:SignatureValue><by>DOE,JOHN,{id_code}</by>"
    return f"<ds:Signature>{signature}</ds:Signature>".encode()


class FakeEngine:
    def __init__(self, *, valid: bool = True) -> None:
        self.valid = valid
        self.certificates: dict[Path, bytes] = {}

    def validate(self, container: Path) -> list[core.SignatureInfo]:
        infos = []
        for blob in core.read_container(container.read_bytes()).signatures.values():
            match = re.search(rb"<by>(.*)</by>", blob)
            name, id_code = core.parse_signer(match.group(1).decode() if match else "")
            infos.append(core.SignatureInfo(name, id_code, datetime(2026, 12, 6, tzinfo=UTC), self.valid, "broken"))
        return infos

    def prepare(self, container: Path, certificate: bytes) -> tuple[bytes, str]:
        self.certificates[container] = certificate
        return b"\x01" * 32, ECDSA_SHA256

    def finalize(self, container: Path, signature_value: bytes) -> None:
        parts = core.read_container(container.read_bytes())
        signature = fake_signature(self.certificates[container].decode(), signature_value)
        container.write_bytes(core.with_signatures(parts, [signature]))


@pytest.fixture(autouse=True)
def data_dir(settings: LazySettings, tmp_path: Path) -> Path:
    settings.DATA_DIR = tmp_path
    return tmp_path


@pytest.fixture
def engine() -> FakeEngine:
    return FakeEngine()


@pytest.fixture
def documents() -> list[core.Document]:
    return [
        core.Document("leping.pdf", b"%PDF-1.7 fake", "application/pdf"),
        core.Document("lisa.txt", b"hi", "text/plain"),
    ]
