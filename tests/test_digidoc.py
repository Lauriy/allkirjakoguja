import shutil
from pathlib import Path

import pytest

from allkirjakoguja import core
from allkirjakoguja.engine import DigidocEngine

pytestmark = [
    pytest.mark.digidoc,
    pytest.mark.skipif(shutil.which("digidoc-tool") is None, reason="libdigidocpp is installed on the server only"),
]
TEST_CERTIFICATE = Path(__file__).with_name("data") / "47101010033.der"  # libdigidocpp's test certificate


@pytest.fixture
def real_engine() -> DigidocEngine:
    return DigidocEngine("digidoc-tool", "/usr/bin/python3", "http://timestamp.sectigo.com/qualified")


@pytest.fixture
def container(tmp_path: Path, documents: list[core.Document]) -> Path:
    path = tmp_path / "c.asice"
    path.write_bytes(core.new_container(documents))
    return path


def test_our_container_opens_in_libdigidocpp(real_engine: DigidocEngine, container: Path) -> None:
    assert real_engine.validate(container) == []


def test_prepare_web_signature(real_engine: DigidocEngine, container: Path) -> None:
    digest, method = real_engine.prepare(container, TEST_CERTIFICATE.read_bytes())
    assert len(digest) == 32
    assert method.endswith("#rsa-sha256")
    assert len(core.read_container(container.read_bytes()).signatures) == 1


def test_finalize_reports_errors(real_engine: DigidocEngine, container: Path) -> None:
    real_engine.prepare(container, TEST_CERTIFICATE.read_bytes())
    with pytest.raises(RuntimeError, match="issuer"):
        real_engine.finalize(container, b"\x00" * 256)
