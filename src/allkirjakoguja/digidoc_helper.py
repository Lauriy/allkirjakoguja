# Runs under the system python3 that RIA's libdigidocpp-python bindings are built for, not the app's venv.
# usage: prepare CONTAINER CERT_FILE | finalize CONTAINER SIGNATURE_FILE TSA_URL
import base64
import json
import sys
from pathlib import Path

import digidoc

PROFILE = "time-stamp"


def init(tsa_url: str = "") -> None:
    conf = digidoc.DigiDocConf("")
    conf.setLogLevel(0)  # it logs to stdout, which carries our JSON
    if tsa_url:
        conf.setTSUrl(tsa_url)
    digidoc.Conf.init(conf.transfer())
    digidoc.initialize("allkirjakoguja")


def prepare(container: str, certificate_file: str) -> None:
    init()
    document = digidoc.Container.open(container)
    signer = digidoc.ExternalSigner(Path(certificate_file).read_bytes())
    signer.setProfile(PROFILE)
    signature = document.prepareSignature(signer)
    digest, method = signature.dataToSign(), signature.signatureMethod()
    document.save()
    print(json.dumps({"digest": base64.b64encode(digest).decode(), "method": method}))  # noqa: T201


def finalize(container: str, signature_file: str, tsa_url: str) -> None:
    init(tsa_url)
    document = digidoc.Container.open(container)
    signature = document.signatures()[len(document.signatures()) - 1]
    signer = digidoc.ExternalSigner(signature.signingCertificate())
    signer.setProfile(PROFILE)
    signature.setSignatureValue(Path(signature_file).read_bytes())
    signature.extendSignatureProfile(signer)
    document.save()


if __name__ == "__main__":
    try:
        match sys.argv[1:]:
            case ["prepare", container, certificate_file]:
                prepare(container, certificate_file)
            case ["finalize", container, signature_file, tsa_url]:
                finalize(container, signature_file, tsa_url)
            case _:
                sys.exit("bad arguments")
    except RuntimeError as error:
        sys.exit(str(error))
