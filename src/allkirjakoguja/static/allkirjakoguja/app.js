import * as webeid from "./web-eid-2.1.0.js";

const csrf = () => document.querySelector("[name=csrfmiddlewaretoken]").value;

// live signer list
const signers = document.getElementById("signers");
if (signers) {
    const refresh = async () => {
        const response = await fetch(signers.dataset.url);
        if (response.ok) signers.innerHTML = await response.text();
    };
    const connect = () => {
        const scheme = location.protocol === "https:" ? "wss" : "ws";
        const socket = new WebSocket(`${scheme}://${location.host}/ws/d/${signers.dataset.envelope}/`);
        socket.addEventListener("message", refresh);
        socket.addEventListener("close", () => setTimeout(connect, 5000));
    };
    connect();
}

// copy buttons
for (const button of document.querySelectorAll("[data-copy]")) {
    button.addEventListener("click", async () => {
        await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).value);
        document.getElementById("copy-status").textContent = button.dataset.copied;
    });
}

// ID-card signing via Web eID
const sign = document.getElementById("sign");
if (sign) {
    const messages = JSON.parse(document.getElementById("web-eid-messages").textContent);
    const status = document.getElementById("sign-status");
    const lang = document.documentElement.lang;
    const post = async (url, body) => {
        const response = await fetch(url, {
            method: "POST",
            headers: {"Content-Type": "application/json", "X-CSRFToken": csrf()},
            body: JSON.stringify(body),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error);
        return data;
    };
    sign.addEventListener("click", async () => {
        sign.disabled = true;
        status.textContent = messages.working;
        try {
            const {certificate, supportedSignatureAlgorithms} = await webeid.getSigningCertificate({lang});
            const {hash, hashFunction} = await post(sign.dataset.start, {certificate, supportedSignatureAlgorithms});
            const {signature} = await webeid.sign(certificate, hash, hashFunction, {lang});
            const {signed} = await post(sign.dataset.finish, {signature});
            status.textContent = `${messages.done} ${signed.join(", ")}`;
        } catch (error) {
            status.textContent = messages[error.code] ?? error.message ?? messages.ERR_WEBEID_UNKNOWN_ERROR;
        } finally {
            sign.disabled = false;
        }
    });
}
