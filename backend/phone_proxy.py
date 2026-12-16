"""The phone address: the whole system over HTTPS, so a phone can use its camera.

Browsers open the camera only on https:// pages (or on the computer itself,
127.0.0.1). So to use a PHONE as the camera in the car:

    python start_system.py --phone

starts this small server on https://<this computer's address>:8443 . It passes
everything on to the services that already run on this computer:

    https://<computer>:8443/...          -> the dashboard (R Shiny, 127.0.0.1:3838)
    wss://<computer>:8443/dms-api/ws/... -> the camera WebSocket of the API (127.0.0.1:8000)

The phone and the computer must be on the same Wi-Fi. The certificate is made
here (self-signed), so the phone says "Your connection is not private" the first
time: tap Advanced -> Proceed. The traffic is still encrypted.

The certificate is saved in data/https/ (cert.pem, key.pem) and made again when
the computer's address changes.
"""

import asyncio
import ipaddress
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import websockets
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

ROOT = Path(__file__).resolve().parents[1]
CERT_DIR = ROOT / "data" / "https"
import os

DASHBOARD = os.environ.get("DMS_DASHBOARD_ADDRESS", "127.0.0.1:3838")
API = os.environ.get("DMS_API_ADDRESS", "127.0.0.1:8000")
PORT = int(os.environ.get("DMS_PHONE_PORT", "8443"))

# headers that belong to one connection only and are not passed on
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
               "trailers", "transfer-encoding", "upgrade", "host"}


# ---------------------------------------------------------------------------
# The address and the certificate
# ---------------------------------------------------------------------------

def lan_address() -> str:
    """This computer's address on the Wi-Fi (e.g. 192.168.1.23). No data is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def make_certificate(address: str) -> tuple[Path, Path]:
    """A self-signed certificate for this address (made again if the address changed)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    cert_file, key_file, for_file = CERT_DIR / "cert.pem", CERT_DIR / "key.pem", CERT_DIR / "address.txt"
    if cert_file.exists() and key_file.exists() and for_file.exists() \
            and for_file.read_text().strip() == address:
        return cert_file, key_file

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Driver Monitoring System")])
    now = datetime.now(timezone.utc)
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if address != "127.0.0.1":
        names.append(x509.IPAddress(ipaddress.ip_address(address)))
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .sign(key, hashes.SHA256()))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    for_file.write_text(address)
    return cert_file, key_file


# ---------------------------------------------------------------------------
# Passing requests on
# ---------------------------------------------------------------------------

_client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0))


async def http_pass(request: Request):
    url = f"http://{DASHBOARD}{request.url.path}"
    if request.url.query:
        url += "?" + request.url.query
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in HOP_HEADERS]
    try:
        upstream = await _client.send(
            _client.build_request(request.method, url, headers=headers, content=await request.body()),
            stream=True)
    except httpx.HTTPError:
        return PlainTextResponse("The dashboard is not running on this computer "
                                 "(start it with: python start_system.py --phone).", status_code=502)
    out_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_HEADERS}
    return StreamingResponse(upstream.aiter_raw(), status_code=upstream.status_code,
                             headers=out_headers, background=BackgroundTask(upstream.aclose))


async def ws_pass(ws: WebSocket):
    path = ws.url.path
    target = (f"ws://{API}{path[len('/dms-api'):]}" if path.startswith("/dms-api/")
              else f"ws://{DASHBOARD}{path}")
    if ws.url.query:
        target += "?" + ws.url.query
    await ws.accept()
    try:
        async with websockets.connect(target, max_size=None, open_timeout=10) as upstream:
            async def phone_to_server():
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        await upstream.close()
                        return
                    if msg.get("bytes") is not None:
                        await upstream.send(msg["bytes"])
                    elif msg.get("text") is not None:
                        await upstream.send(msg["text"])

            async def server_to_phone():
                async for data in upstream:
                    if isinstance(data, bytes):
                        await ws.send_bytes(data)
                    else:
                        await ws.send_text(data)
                await ws.close()

            tasks = [asyncio.create_task(phone_to_server()), asyncio.create_task(server_to_phone())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
    except (OSError, websockets.exceptions.WebSocketException, WebSocketDisconnect):
        pass
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass


app = Starlette(routes=[
    WebSocketRoute("/{path:path}", ws_pass),
    Route("/{path:path}", http_pass, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]),
])


if __name__ == "__main__":
    import uvicorn

    address = lan_address()
    cert, key = make_certificate(address)
    print(f"Phone address: https://{address}:{PORT}")
    uvicorn.run(app, host="0.0.0.0", port=PORT, ssl_certfile=str(cert), ssl_keyfile=str(key),
                log_level="warning")
