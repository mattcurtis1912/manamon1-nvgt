"""TLS test: python tests/test_tls.py (needs openssl on PATH, e.g. from Git for Windows)."""
import asyncio, json, os, ssl, subprocess, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import websockets
from manamon_server.db import Database
from manamon_server.server import ManamonServer, tls_context


async def main():
    d = tempfile.mkdtemp()
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                    "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"],
                   check=True, capture_output=True)
    srv = ManamonServer({"name": "TLS test"}, Database(os.path.join(d, "t.db")))
    server = await websockets.serve(srv.handler, "127.0.0.1", 0, ssl=tls_context({"ssl_cert": cert, "ssl_key": key}))
    port = server.sockets[0].getsockname()[1]
    ok = True
    trust = ssl.create_default_context(cafile=cert)
    async with websockets.connect(f"wss://localhost:{port}", ssl=trust) as ws:
        w = json.loads(await ws.recv())
        print("PASS encrypted connection (wss) works:", w["server"])
    try:
        async with websockets.connect(f"ws://localhost:{port}", open_timeout=3) as ws:
            await asyncio.wait_for(ws.recv(), 3)
        print("FAIL an unencrypted connection was accepted"); ok = False
    except Exception:
        print("PASS unencrypted connections are refused")
    try:
        async with websockets.connect(f"wss://localhost:{port}", ssl=ssl.create_default_context(), open_timeout=3) as ws:
            await ws.recv()
        print("FAIL an untrusted certificate was accepted by a verifying client"); ok = False
    except ssl.SSLCertVerificationError:
        print("PASS clients that verify certificates reject an untrusted one")
    server.close()
    print("ALL PASSED" if ok else "SOME FAILED")
    return ok

sys.exit(0 if asyncio.run(main()) else 1)
