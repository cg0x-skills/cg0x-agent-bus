"""Transport implementations for Agent Bus. The directory transport uses atomic SQLite transactions."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib import error, parse, request
import errno
from http.client import IncompleteRead
import ipaddress
import json
import os
import socket
import secrets
import stat
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


def loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ReadDeadline(Exception):
    """A bounded enrollment read used its remaining time."""

def transient_read(exc):
    reason = exc.reason if isinstance(exc, error.URLError) else exc
    return isinstance(reason, (TimeoutError, ConnectionError, IncompleteRead)) or (
        isinstance(reason, OSError) and reason.errno in
        (errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH, socket.EAI_AGAIN))

def http_json(url, headers, body=None, limit=None, timeout=15):
    target = parse.urlsplit(url)
    if (not target.hostname or target.username or target.password or target.fragment or
            not (target.scheme == "https" or target.scheme == "http" and loopback(target.hostname))):
        raise ValueError("Use HTTPS or loopback HTTP with no embedded credentials")
    handlers = [NoRedirect()]
    if loopback(target.hostname):
        handlers.append(request.ProxyHandler({}))
    call = request.Request(url, headers=dict(headers, **{"Content-Type": "application/json"}),
                           data=None if body is None else encode(body))
    try:
        with request.build_opener(*handlers).open(call, timeout=timeout) as response:
            raw = response.read() if limit is None else response.read(limit + 1)
            if limit is not None and len(raw) > limit:
                raise ValueError("Control response exceeds size limit")
            return json.loads(raw.decode("utf-8"))
    except error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from None



def safe_local(path):
    p = Path(os.path.abspath(Path(path).expanduser()))
    if os.name == "nt":
        import ctypes
        if len(p.drive) != 2 or ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2, 3, 6):
            raise ValueError("Use a local filesystem")
        if any(":" in piece or (os.path.isreserved(piece) if hasattr(os.path, "isreserved") else Path(piece).is_reserved())
               for piece in p.parts[1:]):
            raise ValueError("Use an ordinary file path")
    for part in (*reversed(p.parents), p):
        try:
            st = part.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 1024:
            raise ValueError("Links and junctions are not allowed")
    return p


def windows_private(fd, path, create=False):
    import ctypes as c
    import msvcrt
    from ctypes import wintypes as w
    adv = c.windll.advapi32
    kernel = c.windll.kernel32
    ptr = c.c_void_p
    def checked(ok):
        if not ok:
            raise ValueError("Unable to verify private file ACL")
    def sid_text(sid):
        text = w.LPWSTR()
        checked(adv.ConvertSidToStringSidW(sid, c.byref(text)))
        try:
            return text.value
        finally:
            kernel.LocalFree(c.cast(text, ptr))
    token = w.HANDLE()
    checked(adv.OpenProcessToken(w.HANDLE(-1), 8, c.byref(token)))
    try:
        size = w.DWORD()
        adv.GetTokenInformation(token, 1, None, 0, c.byref(size))
        buf = c.create_string_buffer(size.value)
        checked(adv.GetTokenInformation(token, 1, buf, size, c.byref(size)))
        user = sid_text(ptr.from_buffer(buf))
    finally:
        kernel.CloseHandle(token)
    desc = ptr()
    if create:
        rule = "D:P(A;;FA;;;" + user + ")(A;;FA;;;SY)(A;;FA;;;BA)"
        checked(adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(rule, 1, c.byref(desc), None))
        try:
            checked(adv.SetFileSecurityW(str(path), 0x80000004, desc))
        finally:
            kernel.LocalFree(desc)
    owner, acl, desc = ptr(), ptr(), ptr()
    checked(adv.GetSecurityInfo(w.HANDLE(msvcrt.get_osfhandle(fd)), 1, 5, c.byref(owner), None,
                                c.byref(acl), None, c.byref(desc)) == 0)
    try:
        trusted = {user, "S-1-5-18", "S-1-5-32-544"}
        checked(acl.value and sid_text(owner) in trusted)
        count = c.c_ushort.from_address(acl.value + 4).value
        for i in range(count):
            ace = ptr()
            checked(adv.GetAce(acl, i, c.byref(ace)))
            typ, flags = (c.c_ubyte * 2).from_address(ace.value)
            if flags & 8 or typ == 1:  # Inherit-only or deny.
                continue
            checked(typ == 0 and sid_text(ptr(ace.value + 8)) in trusted)
    finally:
        kernel.LocalFree(desc)


def validated_token(text):
    if not isinstance(text, str) or not text.strip() or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError("Expected one nonempty UTF-8 credential line without controls")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError:
        raise ValueError("Invalid credential encoding") from None
    if size > 8192:
        raise ValueError("Credential file exceeds size limit")
    return text


def read_token(path):
    path = safe_local(path)
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError("Expected a private regular token file without links")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as f:
        actual = os.fstat(f.fileno())
        if not os.path.samestat(st, actual) or actual.st_nlink != 1:
            raise ValueError("Token file changed during open")
        if os.name == "nt":
            windows_private(f.fileno(), path)
        elif actual.st_mode & 0o077 or actual.st_uid != os.geteuid():
            raise ValueError("Token must be owned by this user; chmod 600")
        raw = f.read(8193)
    try:
        text = raw.decode("utf-8").strip("\r\n")
    except UnicodeError:
        raise ValueError("Invalid token file encoding") from None
    if len(raw) > 8192 or not text.strip() or any(c in text for c in "\r\n\x00"):
        raise ValueError("Expected one nonempty UTF-8 token line")
    return validated_token(text)


def ensure_token(path, existing=None):
    path = safe_local(path)
    if existing is not None:
        validated_token(existing)
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                if os.name == "nt":
                    windows_private(f.fileno(), tmp, create=True)
                f.write((existing if existing is not None else secrets.token_hex(32)).encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, path)  # Publish complete bytes only if the destination is still absent.
            except FileExistsError:
                pass
        finally:
            os.unlink(tmp)
    token = read_token(path)
    if existing is not None and token != existing:
        raise ValueError("Existing station credential does not match; leave both credentials unchanged")
    return token


class HttpHub:
    monitor_read = None
    read_delays = ()
    read_deadline = None

    def __init__(self, config, config_dir=None):
        self.base = config["url"].rstrip("/")
        if "token_file" in config:
            filename = config["token_file"]
            if not isinstance(filename, str) or not filename:
                raise ValueError("Invalid token_file path")
            token = read_token((config_dir or Path.cwd()) / Path(filename).expanduser())
        else:
            token = os.environ.get(config.get("token_env", "HUB_TOKEN"))
        if not token:
            raise ValueError("Hub bearer environment variable is empty")
        self.headers = {"Authorization": "Bearer " + validated_token(token).encode("utf-8").decode("latin-1")}

    def get(self, path, **params):
        url = self.base + "/hub/" + path + "?" + parse.urlencode(params)
        if self.monitor_read is not None:
            return self.monitor_read(lambda: self.exchange(url, self.headers))
        delays = iter(self.read_delays)
        while True:
            try:
                return self.exchange(url, self.headers)
            except (OSError, IncompleteRead) as exc:
                transient = transient_read(exc)
                delay = next(delays, None)
                if transient and self.read_deadline is not None:
                    remaining = self.read_deadline - time.monotonic()
                    if remaining <= 0 or (delay is not None and delay >= remaining):
                        time.sleep(max(0, remaining))
                        raise ReadDeadline() from None
                if self.read_delays and transient and delay is None:
                    raise RuntimeError(f"Hub read failed after {len(self.read_delays)} retries: {exc}") from exc
                if not transient or delay is None:
                    raise
                time.sleep(delay)

    def exchange(self, url, headers, body=None):
        return http_json(url, headers, body, timeout=self.request_timeout(body))

    def request_timeout(self, body):
        if body is not None or self.read_deadline is None:
            return 15
        remaining = self.read_deadline - time.monotonic()
        if remaining <= 0:
            raise ReadDeadline()
        return min(15, remaining)

    def post(self, channel, payload, reply_to):
        result = self.exchange(self.base + "/hub/post", self.headers,
                           dict(channel=channel, payload=payload, reply_to=reply_to))
        if result.get("ok") is not True or not isinstance(result.get("id"), str):
            raise ValueError("Invalid post receipt")
        return result

    def poll(self, channel, limit, reply_to=None):
        params = {"reply_to": reply_to} if reply_to else {}
        return self.get("poll/" + parse.quote(channel, safe=""), limit=limit, **params)

    def ack(self, ids):
        result = self.exchange(self.base + "/hub/ack", self.headers, dict(ids=ids, archive=True))
        if result.get("deleted") != 0 or type(result.get("acked")) is not int:
            raise ValueError("Invalid archive receipt")
        return result

    def history(self, **params):
        return self.get("history", **params)

    def health(self):
        health = self.get("health")
        if not health.get("token_configured") or not any(
                p == "*" or "bus:".startswith(p) for p in health["protected_prefixes"]):
            raise ValueError("Hub must protect all bus channels and configure a token")
        return health


class LocalDir:
    reader = False

    def __init__(self, path, reader=False):
        path = Path(path)
        self.db = path / "messages.sqlite3"
        self.reader = reader
        if reader:
            return
        path.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY, channel TEXT NOT NULL, payload TEXT NOT NULL, reply_to TEXT,
                created_at REAL NOT NULL, thread_id TEXT, status TEXT NOT NULL, acked_at REAL)""")

    def connect(self):
        conn = (sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True, timeout=1)
                if self.reader else sqlite3.connect(self.db, timeout=15))
        conn.row_factory = sqlite3.Row
        return conn

    def post(self, channel, payload, reply_to):
        rid = str(uuid.uuid4())
        with closing(self.connect()) as conn, conn:
            conn.execute("INSERT INTO messages (id,channel,payload,reply_to,created_at,thread_id,status,acked_at) VALUES (?,?,?,?,?,?,'pending',NULL)",
                         (rid, channel, encode(payload).decode(), reply_to, time.time(), payload.get("thread_id")))
        return {"ok": True, "id": rid}

    @staticmethod
    def decode(row):
        row = dict(row)
        row["payload"] = json.loads(row["payload"])
        return row

    def poll(self, channel, limit, reply_to=None):
        where = "channel=? AND status='pending'"
        params = [channel]
        if reply_to is not None:
            where += " AND reply_to=?"
            params.append(reply_to)
        with closing(self.connect()) as conn:
            conn.execute("BEGIN")
            total = conn.execute("SELECT count(*) FROM messages WHERE " + where, params).fetchone()[0]
            rows = conn.execute("SELECT id,channel,payload,reply_to,created_at FROM messages WHERE " +
                                where + " ORDER BY created_at,rowid LIMIT ?", params + [limit])
            items = [self.decode(row) for row in rows]
        return {"items": items, "remaining": total - len(items)}

    def ack(self, ids):
        with closing(self.connect()) as conn, conn:
            cur = conn.executemany("UPDATE messages SET status='acked',acked_at=? WHERE id=? AND status='pending'",
                                   [(time.time(), rid) for rid in ids])
            return {"deleted": 0, "acked": cur.rowcount}

    def history(self, limit=50, status="all", order="desc", channel=None, thread_id=None, prefix=None):
        if self.reader and not self.db.exists():
            return {"items": []}
        where, values = [], []
        for key, value in (("channel", channel), ("thread_id", thread_id), ("status", None if status == "all" else status)):
            if value is not None:
                where.append(key + "=?")
                values.append(value)
        if prefix is not None:
            where.append("instr(channel,?)=1")
            values.append(prefix)
        direction = {"asc": "ASC", "desc": "DESC"}[order]
        sql = ("SELECT * FROM messages WHERE " + (" AND ".join(where) or "1") +
               f" ORDER BY created_at {direction},rowid {direction} LIMIT ?")
        with closing(self.connect()) as conn:
            return {"items": [self.decode(row) for row in conn.execute(sql, values + [limit])]}

    def health(self):
        return {"ok": True}


class AgentRelay:
    """One exact Relay project per bus channel. Immutable child notes acknowledge work records."""
    def __init__(self, script, own_channel):
        self.script = str(Path(script).resolve(strict=True))
        self.own_channel = own_channel

    read_deadline = None

    def run(self, *args):
        timeout = 60
        if self.read_deadline is not None:
            timeout = min(timeout, self.read_deadline - time.monotonic())
            if timeout <= 0:
                raise ReadDeadline()
        try:
            result = subprocess.run([sys.executable, "-X", "utf8", self.script, *args],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            if self.read_deadline is not None and time.monotonic() >= self.read_deadline:
                raise ReadDeadline() from None
            raise
        return json.loads(result.stdout.decode("utf-8"))

    def put(self, channel, kind, rid, body, parent=None):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "envelope.json"
            file.write_bytes(encode(body))
            args = ["put", kind, str(file), "--project", channel, "--title", "Agent Bus", "--summary",
                    "Protocol record", "--author", "Agent Bus", "--id", rid]
            if parent:
                args += ["--parent", parent]
            receipt = self.run(*args)
            if receipt["id"] != rid:
                raise ValueError("Relay receipt mismatch")

    def post(self, channel, payload, reply_to):
        rid = payload["message_id"]
        self.put(channel, "work", rid, dict(payload=payload, reply_to=reply_to))
        return {"ok": True, "id": rid}

    @staticmethod
    def timestamp(value):
        if isinstance(value, (float, int)):
            return value
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()

    def rows(self, channel, order="asc"):
        records = self.run("list", "--project", channel)
        acked = {r["parent"]: self.timestamp(r["created"]) for r in records if r["kind"] == "note"}
        for r in (reversed(records) if order == "asc" else records):
            if r["kind"] == "work":
                body = self.run("read", r["id"])
                stamp = acked.get(r["id"])
                yield dict(id=r["id"], channel=channel, **body, created_at=self.timestamp(r["created"]),
                           thread_id=body["payload"]["thread_id"], status="acked" if stamp is not None else "pending",
                           acked_at=stamp)

    def poll(self, channel, limit, reply_to=None):
        rows = [r for r in self.rows(channel) if r["status"] == "pending" and
                (reply_to is None or r["reply_to"] == reply_to)]
        return {"items": [{k: r[k] for k in ("id", "channel", "payload", "reply_to", "created_at")}
                          for r in rows[:limit]], "remaining": max(0, len(rows) - limit)}

    def ack(self, ids):
        pending = {r["id"] for r in self.rows(self.own_channel) if r["status"] == "pending"}
        targets = pending.intersection(ids)
        for rid in targets:
            self.put(self.own_channel, "note", str(uuid.uuid5(uuid.UUID(rid), "archive")), {}, rid)
        return {"deleted": 0, "acked": len(targets)}

    def history(self, channel, limit=50, status="all", order="desc", thread_id=None):
        items = []
        for row in self.rows(channel, order):
            if (status == "all" or row["status"] == status) and (thread_id is None or row["thread_id"] == thread_id):
                items.append(row)
                if len(items) == limit:
                    break
        return {"items": items}

    def health(self):
        self.run("list", "--project", self.own_channel)
        return {"ok": True}
