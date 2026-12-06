"""Development Message Hub, authenticated on every route; listen only on loopback."""
import argparse
from contextlib import closing
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import socket
from pathlib import Path
import sys
import threading
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from transports import LocalDir, encode, read_token


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, body):
        data = encode(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self):
        token = self.server.token
        if not token:
            return self.respond(503, {"error": "Configure HUB_TOKEN"})
        header = self.headers.get("Authorization", "").encode("latin-1")
        if not hmac.compare_digest(header, ("Bearer " + token).encode("utf-8")):
            return self.respond(401, {"error": "Bearer required"})
        store = self.server.store
        url = urlsplit(self.path)
        path = unquote(url.path)
        q = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        try:
            limit = int(q.pop("limit", 50))
            if not 1 <= limit <= 200:
                raise ValueError()
            if self.command == "GET":
                if path == "/hub/health":
                    value = dict(ok=True, protected_prefixes=["*"], token_configured=True)
                elif path.startswith("/hub/poll/"):
                    value = store.poll(path[len("/hub/poll/"):], limit, q.get("reply_to"))
                elif path == "/hub/history" and set(q) <= {"channel", "prefix", "thread_id", "status", "order"}:
                    if q.get("status", "all") not in {"all", "pending", "acked"}:
                        raise ValueError()
                    value = store.history(limit=limit, **q)
                else:
                    return self.respond(404, {"error": "Unknown route"})
            else:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024 * 1024:
                    return self.respond(413, {"error": "Invalid body size"})
                data = json.loads(self.rfile.read(size).decode("utf-8"))
                if path == "/hub/post":
                    if (not isinstance(data["channel"], str) or not data["channel"]
                            or not isinstance(data["payload"], dict)
                            or data.get("reply_to") is not None and not isinstance(data["reply_to"], str)):
                        raise ValueError()
                    value = store.post(data["channel"], data["payload"], data.get("reply_to"))
                elif path == "/hub/ack":
                    ids = data["ids"]
                    if (not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)
                            or type(data.get("archive", False)) is not bool):
                        raise ValueError()
                    if data.get("archive"):
                        value = store.ack(ids)
                    else:
                        with closing(store.connect()) as conn, conn:
                            cur = conn.executemany("DELETE FROM messages WHERE id=? AND status='pending'",
                                                   [(i,) for i in ids])
                            value = {"deleted": cur.rowcount}
                else:
                    return self.respond(404, {"error": "Unknown route"})
        except (ValueError, TypeError, KeyError, AttributeError):
            return self.respond(400, {"error": "Invalid request"})
        self.respond(200, value)

    do_GET = handle_api
    do_POST = handle_api


class LoopbackServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def server(directory, token, port):
    service = LoopbackServer(("localhost", port), Handler)
    service.store = LocalDir(directory)
    service.token = token
    return service


def setup_lifetime(service):
    # A private inherited pipe reaches the actual server even through a venv launcher.
    # EOF before commit rolls back. EOF after commit leaves the service running.
    if sys.stdin.buffer.read(1) == b"K" and sys.stdin.buffer.read(1) != b"S":
        return
    service.shutdown()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--directory", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token-file", type=Path)
    ap.add_argument("--ready-file", type=Path)
    ap.add_argument("--ready-nonce")
    args = ap.parse_args()
    if bool(args.ready_file) != bool(args.ready_nonce):
        ap.error("--ready-file and --ready-nonce must be supplied together")
    token = read_token(args.token_file) if args.token_file is not None else os.environ.get("HUB_TOKEN")
    if not token:
        ap.error("Provide --token-file or a configured HUB_TOKEN")
    with server(args.directory, token, args.port) as service:
        if args.ready_file:
            stage = args.ready_file.with_suffix(".tmp")
            with stage.open("xb") as f:
                f.write(encode(dict(pid=os.getpid(), port=service.server_port, nonce=args.ready_nonce)))
            stage.rename(args.ready_file)
            threading.Thread(target=setup_lifetime, args=(service,), daemon=True).start()
        service.serve_forever()
