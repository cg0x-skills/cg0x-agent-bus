"""Read-only views over the station's history windows and local receipt ledger."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hmac
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import secrets
import signal
import socket
import sqlite3
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from maintenance import atomic, watcher_status
from transports import AgentRelay, HttpHub, LocalDir, loopback

STATES = ("blocked", "pending", "in_progress", "done")
LOOPBACK = ("127.0.0.1", "::1", "localhost")
PAGE = Path(__file__).resolve().parents[1] / "assets/dashboard.html"
HTTP_READ_ERRORS = (ValueError, RuntimeError, OSError, HTTPException, KeyError, TypeError, AttributeError)
CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
       "connect-src 'self'; img-src data:; frame-ancestors 'none'")


def arguments(sub):
    board = sub.add_parser("board", help="Read observed work orders as JSON")
    board.add_argument("--agent")
    board.add_argument("--status", choices=("all", *STATES), default="all")
    page = sub.add_parser("dashboard", help="View work orders locally or save an offline snapshot")
    for parser in (board, page):
        parser.add_argument("--limit", type=int, default=200)
    page.add_argument("--host", default=LOOPBACK[0])
    page.add_argument("--port", type=int, default=0)
    page.add_argument("--poll-interval", type=float, default=5)
    page.add_argument("--open", action="store_true")
    page.add_argument("--snapshot", type=Path)


def clock(value):
    return type(value) in (int, float) and math.isfinite(value)


def reader_uri(path):
    # Live rollback journals require normal SQLite locking, including when a
    # writer holds EXCLUSIVE. A dormant WAL database can create sidecars even
    # in mode=ro. Defer its read until a writer supplies the shared index.
    with path.open("rb") as stream:
        stream.seek(18)
        wal_mode = stream.read(2) == bytes((2, 2))
    if wal_mode and not all(Path(str(path) + suffix).is_file() for suffix in ("-wal", "-shm")):
        raise sqlite3.OperationalError("WAL reader unavailable")
    return path.as_uri() + "?mode=ro"


class LocalHistory(LocalDir):
    def connect(self):
        conn = sqlite3.connect(reader_uri(self.db), uri=True, timeout=1)
        conn.row_factory = sqlite3.Row
        return conn

    def business_history(self, *, status, order, limit):
        if not self.db.exists():
            return {"items": []}
        where = "instr(channel,'bus:')=1 AND instr(channel,'bus:enroll:')!=1"
        params = []
        if status != "all":
            where += " AND status=?"
            params.append(status)
        direction = {"desc": "DESC", "asc": "ASC"}[order]
        sql = f"SELECT * FROM messages WHERE {where} ORDER BY created_at {direction},rowid {direction} LIMIT ?"
        with closing(self.connect()) as conn:
            return {"items": [self.decode(row) for row in conn.execute(sql, [*params, limit])]}

    @staticmethod
    def decode(row):
        try:
            return LocalDir.decode(row)
        except (ValueError, TypeError, RecursionError):
            return {"channel": row["channel"], "payload": None}


def relay_windows(bus, channel, limit):
    transport = AgentRelay(bus.path(bus.cfg["transport"]["script"]), channel(bus.me))
    metadata = []
    for peer in sorted(bus.peers):
        name = channel(peer)
        records = transport.run("list", "--project", name)
        archived = {r["parent"]: transport.timestamp(r["created"]) for r in records if r["kind"] == "note"}
        for record in records:
            if record["kind"] == "work":
                rid = record["id"]
                metadata.append(dict(id=rid, channel=name, created_at=transport.timestamp(record["created"]),
                                     acked_at=archived.get(rid), status="acked" if rid in archived else "pending"))
    metadata.sort(key=lambda r: (r["created_at"], r["id"]))
    recent = metadata[::-1][:limit]
    pending = [r for r in metadata if r["status"] == "pending"][:200]
    for row in {r["id"]: r for r in recent + pending}.values():
        record = transport.run("read", row["id"])
        row.update(payload=record.get("payload"), reply_to=record.get("reply_to"))
    return recent, pending


def history_windows(history, limit, **scope):
    def window(status, order, size):
        rows = history(**scope, status=status, order=order, limit=size)["items"]
        if not isinstance(rows, list) or len(rows) > size:
            raise ValueError("Invalid history window")
        return rows
    recent = window("all", "desc", limit)
    pending = window("pending", "asc", 200) if len(recent) == limit else []
    return recent, pending


def http_windows(bus, channel, limit, warnings):
    config = bus.cfg["transport"]
    def reader():
        transport = HttpHub(config, bus.file.parent)
        transport.read_delays = (1, 2)
        return transport

    if reader().health().get("ok") is not True:
        raise ValueError("health")

    def read_channel(name):
        try:
            return history_windows(reader().history, limit, channel=name)
        except HTTP_READ_ERRORS:
            return None

    names = [channel(peer) for peer in sorted(bus.peers)]
    if loopback(urlsplit(config["url"]).hostname):
        results = [read_channel(name) for name in names]
    else:
        with ThreadPoolExecutor(max_workers=min(4, max(1, len(names)))) as readers:
            results = list(readers.map(read_channel, names))
    windows = [window for window in results if window is not None]
    if not windows:
        raise ValueError("No readable channel")
    missing = [name for name, window in zip(names, results) if window is None]
    if missing:
        warnings.append("部分频道读取失败（" + "、".join(missing) + "），以下仅展示已读取频道。")
    return windows


def read_windows(bus, channel, limit, warnings):
    config = bus.cfg["transport"]
    kind = config["type"]
    try:
        if kind == "agent-relay":
            windows = [relay_windows(bus, channel, limit)]
            warnings.append("Relay 视图仅覆盖本站登记的节点频道。")
        elif kind == "local-dir":
            transport = LocalHistory(bus.path(config["directory"]), reader=True)
            windows = [history_windows(transport.business_history, limit)]
        else:
            windows = http_windows(bus, channel, limit, warnings)
    except (ValueError, RuntimeError, OSError, HTTPException, subprocess.SubprocessError, sqlite3.Error, KeyError, TypeError, AttributeError):
        warnings.append("传输不可读。请检查 Hub、回环隧道、凭据或本地队列。")
        return [], {"ok": False, "error": warnings[-1]}
    if any(len(recent) == limit for recent, _ in windows):
        warnings.append("最近历史已达窗口上限，部分线程可能仅显示局部记录。")
    if any(len(pending) == 200 for _, pending in windows):
        warnings.append("最早待处理窗口已满 200 条，窗口外可能还有积压。")
    return [row for pair in windows for window in pair for row in window], {"ok": True}


def read_ledger(path, rows):
    if not rows or not path.is_file():
        return
    with closing(sqlite3.connect(reader_uri(path), uri=True, timeout=1)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, key, columns in (("parked", "id", ("reason", "parked_at")),
                                    ("discarded", "id", ("reason", "discarded_at")),
                                    ("handoffs", "mid", ("receipt",))):
            if table not in tables:
                continue
            index = defaultdict(list)
            for row in rows:
                value = row["payload"]["message_id"] if key == "mid" else row["id"]
                index[value].append(row)
            keys = list(index)
            for offset in range(0, len(keys), 400):
                batch = keys[offset:offset + 400]
                params = ",".join("?" for _ in batch)
                sql = f"SELECT {key},{','.join(columns)} FROM {table} WHERE {key} IN ({params})"
                for value, *values in db.execute(sql, batch):
                    for row in index[value]:
                        if key == "mid":
                            if isinstance(values[0], str):
                                row["handoff_receipt"] = values[0]
                        else:
                            row["local_" + table] = dict(zip(columns, values))


def order(timeline, now):
    timeline.sort(key=lambda item: (item["created_at"], item["id"]))
    tasks = [item for item in timeline if item["payload"]["kind"] == "task"]
    def task_rank(item):
        return item["created_at"], item["payload"]["hop"], item["id"]
    anchor = max(tasks, key=task_rank) if tasks else timeline[0]
    payload = anchor["payload"]
    by_id = {item["id"]: item for item in timeline}
    def current(item):
        # A delayed reply to an old task must not close a new rework cycle.
        stamp = item["created_at"]
        seen = set()
        while item["reply_to"] in by_id:
            if item["id"] in seen:
                return False
            seen.add(item["id"])
            item = by_id[item["reply_to"]]
            if item["payload"]["kind"] == "task":
                return item is anchor
        return stamp >= anchor["created_at"]
    terminal = {"blocked"}
    if payload["kind"] in ("task", "done"):
        terminal.add("done")
    elif payload["kind"] in ("question", "answer"):
        terminal.add("answer")
    last = next((r for r in reversed(timeline) if r["payload"]["kind"] in terminal and current(r)), None)
    reason = effect = None
    if "local_parked" in anchor and anchor["status"] == "pending" and "local_discarded" not in anchor:
        state, reason = "blocked", anchor["local_parked"]["reason"]
    elif last and last["payload"]["kind"] == "blocked":
        p = last["payload"]
        feedback = p.get("feedback", {})
        reason, effect = feedback.get("reason") or p["body"], feedback.get("safety_effect")
        state = "blocked"
    elif last or payload["kind"] in ("done", "answer") or (
            payload["kind"] == "fyi" and (anchor["status"] == "acked" or "local_discarded" in anchor)):
        state = "done"
    else:
        state = "pending" if anchor["status"] == "pending" else "in_progress"
    artifact = next((r["payload"]["artifact_ref"] for r in reversed(timeline) if r["payload"]["artifact_ref"]), None)
    end = now
    if state == "done":
        end = last["created_at"] if last else anchor["acked_at"] or anchor["created_at"]
    base = {k: payload[k] for k in ("thread_id", "from", "to", "project", "operation", "body")}
    return dict(base, status=state, active_id=anchor["id"], timeline=timeline, stuck_reason=reason,
                safety_effect=effect, artifact_ref=artifact, last_activity=timeline[-1]["created_at"],
                elapsed_seconds=max(0, int(end - (anchor["acked_at"] or anchor["created_at"]))))


def aggregate(bus, check, channel, limit=200, agent=None, status="all"):
    if type(limit) is not int or not 1 <= limit <= 200 or status not in ("all", *STATES):
        raise ValueError("Expected limit 1..200 and a known board status")
    now = time.time()
    warnings = []
    records, health = read_windows(bus, channel, limit, warnings)
    valid = {}
    malformed = False
    for r in records:
        try:
            name = r["channel"]
            if isinstance(name, str) and name.startswith("bus:enroll:"):
                continue
            p = r["payload"]
            if isinstance(p, dict) and p.get("type") in ("enroll_report", "enroll_welcome", "enroll_ping", "enroll_pong"):
                continue
            check(p)
            if (name != channel(p["to"]) or not isinstance(r["id"], str) or not r["id"]
                    or r["status"] not in ("acked", "pending") or not clock(r["created_at"])
                    or r.get("acked_at") is not None and not clock(r["acked_at"])
                    or r.get("reply_to") is not None and not isinstance(r["reply_to"], str)):
                raise ValueError("row")
            row = {k: r.get(k) for k in ("id", "channel", "status", "reply_to", "created_at", "acked_at", "payload")}
            valid.setdefault(row["id"], row)
        except (AttributeError, TypeError, ValueError, OverflowError, KeyError):
            malformed = True
    if malformed:
        warnings.append("已略过不符合业务信封或传输格式的记录。")
    try:
        read_ledger(bus.db, valid.values())
    except (OSError, sqlite3.Error):
        warnings.append("本机账本暂不可读，仅展示传输状态。")
    groups = defaultdict(list)
    for row in valid.values():
        groups[row["payload"]["thread_id"]].append(row)
    orders = [order(items, now) for items in groups.values()]
    contacts = {key: {k: entry[k] for k in ("role", "strengths")} for key, entry in bus.roster.items()}
    summary = {}
    for identity in dict.fromkeys((bus.me, *contacts)):
        entry = contacts.get(identity, {})
        summary[identity] = dict(agent_id=identity, role=bus.role if identity == bus.me else entry["role"],
                                 strengths=entry.get("strengths", ""), last_activity=None, **dict.fromkeys(STATES, 0))
    selected = []
    counts = dict(total=0, **dict.fromkeys(STATES, 0))
    for item in orders:
        participants = {r["payload"][k] for r in item["timeline"] for k in ("from", "to")}
        if (agent and agent not in participants) or status not in ("all", item["status"]):
            continue
        counts[item["status"]] += 1
        counts["total"] += 1
        selected.append(item)
        for identity in participants & summary.keys():
            s = summary[identity]
            s[item["status"]] += 1
            activity = max(r["created_at"] for r in item["timeline"]
                           if identity in (r["payload"]["from"], r["payload"]["to"]))
            if s["last_activity"] is None or activity > s["last_activity"]:
                s["last_activity"] = activity
    selected.sort(key=lambda item: (STATES.index(item["status"]), -item["last_activity"], item["thread_id"]))
    watcher = watcher_status(bus.state, binding=bus.db.stem)
    watcher.pop("conversation_id", None)  # A session binding stays local to the operator.
    node = dict(watcher=watcher, identity=bus.me, role=bus.role, coordinator_id=bus.coordinator, transport_type=bus.cfg["transport"]["type"],
                transport_health=health, projects=sorted(bus.cfg["projects"]), roster=contacts)
    return dict(generated_at=now, node=node, counts=counts, nodes=list(summary.values()), orders=selected, warnings=warnings)


def page(token="", interval=5, data=None):
    embedded = ""
    if data is not None:
        # Escape HTML raw-text delimiters while keeping the parsed JSON byte-for-byte equivalent in content.
        content = json.dumps(data, ensure_ascii=False, allow_nan=False)
        for c in "<>&\u2028\u2029":
            content = content.replace(c, "\\u%04x" % ord(c))
        embedded = '<script type="application/json" id="bus-snapshot-data">' + content + '</script>'
    return (PAGE.read_text(encoding="utf-8").replace("{{TOKEN}}", token).replace("{{INTERVAL}}", str(interval))
            .replace("<!-- SNAPSHOT -->", embedded)).encode("utf-8")


def server(host, port, interval, board, limit):
    if host not in LOOPBACK or not 0 <= port <= 65535:
        raise ValueError("Choose a loopback host and a valid port")
    token = secrets.token_hex(32)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, code, content=b"", mime="text/plain"):
            self.send_response(code)
            for key, value in (("Content-Type", mime + "; charset=utf-8"), ("Content-Length", str(len(content))),
                               ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                               ("Content-Security-Policy", CSP)):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            sites = self.headers.get_all("Sec-Fetch-Site")
            if self.headers.get_all("Host") != [authority] or sites not in (None, ["same-origin"], ["none"]):
                return self.respond(403)
            if self.path == "/":
                return self.respond(200, page(token, interval), "text/html")
            if self.path.partition("?")[0] != "/api/board":
                return self.respond(404)
            if (len(self.headers.get_all("X-Dashboard-Token", [])) != 1 or not
                    hmac.compare_digest(self.headers["X-Dashboard-Token"].encode("utf-8"), token.encode("ascii"))):
                return self.respond(403)
            try:
                params = parse_qs(urlsplit(self.path).query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
                if set(params) - {"agent", "status", "limit"} or any(len(v) != 1 for v in params.values()):
                    raise ValueError("query")
                result = board(limit=int(params.get("limit", [limit])[0]), agent=params.get("agent", [None])[0],
                               status=params.get("status", ["all"])[0])
            except ValueError:
                return self.respond(400)
            self.respond(200, json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf8"), "application/json")

    class IPv6(ThreadingHTTPServer):
        address_family = socket.AF_INET6
    cls = IPv6 if host == "::1" else ThreadingHTTPServer
    instance = cls(("127.0.0.1" if host == "localhost" else host, port), Handler)
    authority = ("[::1]" if host == "::1" else host) + ":" + str(instance.server_port)
    return instance, "http" + "://" + authority + "/"


def run(bus, a, check, channel):
    def board(**opts):
        return aggregate(bus, check, channel, **opts)
    if a.cmd == "board":
        return board(limit=a.limit, agent=a.agent, status=a.status)
    if (not 1 <= a.limit <= 200 or not clock(a.poll_interval) or a.poll_interval <= 0
            or a.host not in LOOPBACK or not 0 <= a.port <= 65535):
        raise ValueError("Invalid dashboard host, port, window or refresh interval")
    if a.snapshot:
        result = board(limit=a.limit)
        target = a.snapshot.expanduser().absolute()
        protected = {bus.file, bus.db}
        transport = bus.cfg["transport"]
        if transport["type"] == "local-dir":
            protected.add(bus.path(transport["directory"]) / "messages.sqlite3")
        if transport.get("token_file"):
            protected.add(bus.path(transport["token_file"]))
        if target.resolve() in protected or bus.state in target.resolve().parents:
            raise ValueError("Choose a snapshot path outside station configuration and state")
        atomic(target, page(data=result), new=True, private=True)
        return dict(mode="snapshot", path=str(target), orders=len(result["orders"]), counts=result["counts"])
    http, url = server(a.host, a.port, a.poll_interval, board, a.limit)
    with http:
        print(json.dumps(dict(mode="server", url=url, host=a.host, port=http.server_port, read_only=True)), flush=True)
        if a.open:
            webbrowser.open(url)
        def stop(signum, frame):
            raise KeyboardInterrupt
        old = signal.signal(signal.SIGTERM, stop) if threading.current_thread() is threading.main_thread() else None
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if old is not None:
                signal.signal(signal.SIGTERM, old)
