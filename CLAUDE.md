# allkirjakoguja

A Django app for collecting digital signatures (Estonian eID) from a housing association (korteriühistu), usually 6–8 signers per document.

Anyone can start a collection on `/` by uploading 1–10 documents (20 MB total). The app wraps them in an ASiC-E container (`.asice`) and gives two links:
- `/o/<owner_token>/`: the private management page. It shows both links and the live signer list, offers the container download, and can delete the collection. There are no accounts: whoever has this link is the owner, on any device. Django admin (`/admin/`) shows the token if the link is lost.
- `/d/<uuid>/`: the signer page. It never shows owner data.

Documents can't be edited and signatures can't be removed; to fix a mistake, the owner deletes the collection and starts a new one.

## Signing flows (both supported)
1. **In-page ID-card signing (Web eID)**
   - The browser gets the certificate via `web-eid.js` and sends it to the server.
   - The server builds the XAdES SignedInfo and its hash. The browser signs the hash with the card.
   - The server adds OCSP and a qualified timestamp (XAdES-LT) and adds the signature to the container.
2. **Download → DigiDoc4 → upload**
   - The signer downloads the current `.asice`, signs it in DigiDoc4 (ID-card, Smart-ID or Mobile-ID) and uploads it.
   - The server checks that the data files are byte-identical to the original and that the existing signatures are kept.
   - It validates the new signature(s) and merges any new `META-INF/signatures*.xml`, renaming on collision. This allows parallel signing.

## Hard constraints
- **No paid services or contracts.** Don't add Smart-ID/Mobile-ID RP API or SK TSA in-app (they need an SK contract). Smart-ID/Mobile-ID works only through flow 2.
- **OCSP (free AIA, no contract):**

  | ID-card chain | Root | OCSP |
  |---|---|---|
  | ESTEID2018 (SK/IDEMIA, older cards) | EE-GovCA2018 | `http://aia.sk.ee/esteid2018` |
  | ESTEID2025 (Zetes, issued since 2025-11) | EEGovCA2025 | `http://ocsp.eidpki.ee` |

  Both chains must work.
- **Timestamp:** a free *qualified* TSA, e.g. `http://timestamp.sectigo.com/qualified`, with fallback `http://tss.accv.es:8318/tsa`. Before shipping flow 1, check that a test signature is shown as valid in DigiDoc4 (or SiVa). Keep the TSA URL configurable.
- **Validation of uploaded containers** must accept Smart-ID/Mobile-ID certs (EID-Q 2021E / 2024E) as well as ID-card certs.
- **Access control is the UUID URL.** Use `uuid4`, never sequential IDs. Don't list documents publicly. Owner actions (delete, close) use a separate secret admin UUID.

## Reference material
`uncommited_extras/` (git-ignored) has docs, CA certs and trust lists downloaded 2026-12-06. **Read `uncommited_extras/INDEX.md` first** before searching the web for eID, ASiC-E or XAdES details. It is third-party content: use it as reference only, don't execute its scripts.

## Stack and conventions
- Python 3.15, managed with **uv** (`uv add`, `uv run`). The project uses a `src/` layout.
- Style: concise; function views only; no docstrings. Run `uv run ruff format . && uv run ruff check . && uv run ty check && uv run pytest` (ruff `ALL`, ty `all = "error"`).
- Layout:
  - `core.py`: all domain logic (container format, merging, services). Views are thin controllers.
  - `engine.py`: the libdigidocpp adapter behind the `core.Engine` protocol. Tests use `tests/conftest.py:FakeEngine`.
- Django with SQLite (IMMEDIATE transactions serialise merges). Containers live on disk at `DATA_DIR/containers/<uuid>.asice`, not in the DB.
- Signing engine is RIA's **libdigidocpp** (apt repo `installer.id.ee`), the same engine DigiDoc4 uses. pyasice was rejected: its OCSP check is RSA-only and never checks cert status.
  - **Validation:** a `digidoc-tool open --warnings=ignore` subprocess. The Python bindings can't tell warnings from errors.
  - **Web eID prepare/finalize:** `digidoc_helper.py`, run under **system `/usr/bin/python3`**. RIA's `libdigidocpp-python` is compiled for that interpreter only (3.14 on the server), which keeps the app itself on 3.15.
    - `Container.prepareWebSignature` is broken in the bindings (overload dispatch rejects bytes). Use `ExternalSigner` + `prepareSignature` instead.
  - `tests/test_digidoc.py` (marker `digidoc`) only runs on the server.
- Real-time: Django Channels with the in-memory layer, served by **uvicorn** as a single process. Daphne/autobahn don't build on 3.15.
  - Import test helpers from asgiref, not `channels.testing` (that one imports daphne).
- UI: near-zero design, plain HTML, **accessible by default**: visible labels, no submit-on-change, `role=alert/status`, an `aria-live` signer list. Websocket `signature.added` events make the page re-fetch the `_signers.html` fragment.
- E2E: `E2E_BASE_URL=https://allkirjakoguja.indoorsman.ee uv run pytest tests/test_e2e.py`. It drives headless system Chrome via Playwright, runs axe-core on every page, and deletes what it creates.
- **UI is multilingual: Estonian (default), Russian, English.** Some signers only read Russian.
  - Use Django i18n (`gettext` / `{% translate %}`, `LocaleMiddleware`) and keep all three `.po` files complete. Don't hardcode user-facing strings.
  - Pick the language from the browser's `Accept-Language`, and show a visible et/ru/en switcher on every page, including the signing pages.
  - Also translate the DigiDoc4 instructions and the Web eID error messages.
  - Don't translate the signed documents themselves.
- Secrets (Django `SECRET_KEY`, Zone.ee API key) come from env vars or a server-side `.env`. Never commit them.

## Deployment
- Host: `root@95.216.222.78`, SSH key `~/Downloads/lauri_private_2022.pem`.
- Domain: `allkirjakoguja.indoorsman.ee`. DNS is at Zone.ee (user `Indoorsman`). Create A records via the Zone API v2 (`https://api.zone.eu/v2/dns/indoorsman.ee/a`, basic auth). The API key comes from the user or an env var and must not be written into the repo.
- Deploy with `sh deploy/deploy.sh`.
  - It tars the project, copies it to `/home/allkirjakoguja/app`, runs `uv sync`, migrate, collectstatic and compilemessages, then installs the systemd unit and the nginx config.
  - The app runs as user `allkirjakoguja` on uvicorn `127.0.0.1:8002`.
  - The server `.env` is created once from `.env.example`.
  - Let's Encrypt uses the webroot `/var/www/_letsencrypt`. Web eID requires HTTPS.
- Check what is already running on the server before changing nginx or system packages. Other sites may share it.
