import base64
import json
import subprocess
import tempfile
from functools import cache
from pathlib import Path

from django.conf import settings

from allkirjakoguja.core import Engine, SignatureInfo, parse_tool_output

HELPER = Path(__file__).with_name("digidoc_helper.py")
TIMEOUT = 120


def _run(*args: str) -> str:
    result = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT, check=False)  # noqa: S603
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


class DigidocEngine:
    def __init__(self, tool: str, python: str, tsa_url: str) -> None:
        self.tool = tool
        self.python = python
        self.tsa_url = tsa_url

    def validate(self, container: Path) -> list[SignatureInfo]:
        result = subprocess.run(  # noqa: S603
            [self.tool, "open", "--nocolor", "--loglevel=0", "--warnings=ignore", str(container)],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
        return parse_tool_output(result.stdout)

    def prepare(self, container: Path, certificate: bytes) -> tuple[bytes, str]:
        with tempfile.NamedTemporaryFile(suffix=".der", delete_on_close=False) as file:
            file.write(certificate)
            file.close()
            output = json.loads(_run(self.python, "-I", str(HELPER), "prepare", str(container), file.name))
        return base64.b64decode(output["digest"]), str(output["method"])

    def finalize(self, container: Path, signature_value: bytes) -> None:
        with tempfile.NamedTemporaryFile(suffix=".sig", delete_on_close=False) as file:
            file.write(signature_value)
            file.close()
            _run(self.python, "-I", str(HELPER), "finalize", str(container), file.name, self.tsa_url)


@cache
def default_engine() -> Engine:
    return DigidocEngine(settings.DIGIDOC_TOOL, settings.DIGIDOC_PYTHON, settings.TSA_URL)
