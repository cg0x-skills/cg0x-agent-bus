"""Trusted invitation client. Preview and install passive files; never import code from a received archive."""
import argparse
import base64
from contextlib import closing
import hashlib
import hmac
import io
import ipaddress
import json
import math
import os
from pathlib import Path
import platform
import socket
import subprocess
import sqlite3
import stat
import string
import sys
import tempfile
import time
from urllib import parse, request
import uuid
import zipfile

# The standalone handoff prepends the same trusted wire classes to this source.
if "HttpHub" not in globals():
    from transports import HttpHub, LocalDir, NoRedirect, ReadDeadline, encode, ensure_token, http_json, loopback

MAX_ZIP = 512 * 1024
FILES = ("SKILL.md", "assets/config.example.json", "assets/hub_server.py", "assets/dashboard.html",
         "references/harness-adapters.md", "references/protocol.md", "scripts/bus.py",
         "scripts/claim.py", "scripts/dashboard.py", "scripts/enrollment.py", "scripts/maintenance.py", "scripts/transports.py", "tests/test_bus.py")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


EFFECT_LABELS = {"git-push": "推送远端仓库", "outside-workspace": "写入项目之外",
                 "external-send": "对外发送或公开发布", "delete-data": "不可逆删除数据",
                 "credentials": "变更或披露凭据", "funds": "付款或购买资源"}
LEGACY_SAFETY_POLICY = dict.fromkeys(EFFECT_LABELS, "confirm")
DEFAULT_SAFETY_POLICY = dict(LEGACY_SAFETY_POLICY, **dict.fromkeys(
    ("git-push", "outside-workspace", "external-send"), "allow"))


def checked_policy(value):
    need(isinstance(value, dict) and set(value) <= set(EFFECT_LABELS) | {"outside_workspace_roots"},
         "Unknown safety policy field")
    for effect, state in value.items():
        if effect == "outside_workspace_roots":
            need(isinstance(state, list), "Expected a list of absolute outside directories")
            for root in state:
                need(isinstance(root, str) and Path(root).is_absolute() and not Path(root).drive.startswith("\\\\")
                     and ".." not in Path(root).parts,
                     "Choose absolute local directories without traversal")
                path = local_path(root)
                need(not path.exists() or path.is_dir(), "Outside root must name a directory")
        else:
            need(state in ("allow", "confirm"), "Choose allow or confirm for each effect")
    return value


def effective_policy(cfg, project=None):
    policy = dict(LEGACY_SAFETY_POLICY)
    policy.update(checked_policy(cfg.get("safety_policy", {})))
    binding = cfg.get("projects", {}).get(project, {})
    policy.update(checked_policy(binding.get("safety_policy", {})))
    return policy


def format_safety_table(policy, source):
    lines = ["| 操作 | 本机策略 |", "|---|---|"]
    for effect, label in EFFECT_LABELS.items():
        state = "已开放（免授权）" if policy[effect] == "allow" else "需授权"
        lines.append(f"| {label}（{effect}） | {state} |")
    lines.append("")
    roots = policy.get("outside_workspace_roots", [])
    lines.append("跨目录清单：" + ("、".join(roots) if roots else "未指定附加目录清单"))
    lines.append("已授权的 Git 本地修改、升级替换与备份、非毁灭性数据库读写及增量迁移属于常规操作。"
                 "已开放项可在授权 implement 任务中直接执行，无需再次确认；需授权项遇此暂停并报 blocked。可随时让 Agent 通过 safety set 调整。")
    if source == "legacy-default":
        lines.append("旧配置沿用逐项确认。可预览 safety set --preset recommended，确认切换后加 --apply。")
    return "\n".join(lines)


def safety_view(cfg, project=None):
    policy = effective_policy(cfg, project)
    binding = cfg.get("projects", {}).get(project, {})
    source = "configured" if "safety_policy" in cfg or "safety_policy" in binding else "legacy-default"
    targets = {name: {"effect": entry.get("effect"), "target": entry.get("target")}
               for name, entry in binding.get("operations", {}).items() if "target" in entry}
    return dict(safety_policy={k: policy[k] for k in EFFECT_LABELS}, safety_policy_source=source,
                outside_workspace_roots=policy.get("outside_workspace_roots", []), registered_targets=targets,
                safety_policy_table=format_safety_table(policy, source))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 80 and all(c.isalnum() or c in "-_" for c in value)


def check_code(code):
    need(isinstance(code, str) and code[:4] == "inv_" and 12 <= len(code[4:]) <= 16 and
         all(c in string.ascii_letters + string.digits for c in code[4:]), "Invalid invitation code")


def signing(key, data):
    return hmac.new(bytes.fromhex(key), canonical(data), hashlib.sha256).hexdigest()


def signed(key, **data):
    return dict(data, mac=signing(key, data))


def derive_upgrade_key(proof, code, master_id):
    return signing(proof, {"purpose": "coordinator_upgrade_key", "version": 1, "code": code, "master_id": master_id})


def authenticate(data, key, fields):
    need(isinstance(data, dict) and set(data) == set(fields) | {"mac"}, "Unexpected control fields")
    unsigned = {k: data[k] for k in fields}
    need(isinstance(data["mac"], str) and hmac.compare_digest(signing(key, unsigned), data["mac"]),
         "Control record authentication failed")


def archive_files(raw, expected=FILES):
    need(len(raw) <= MAX_ZIP, "Skill ZIP exceeds 512 KiB")
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        need(set(expected) <= set(FILES) and len(infos) == len(expected) and
             {i.orig_filename for i in infos} == set(expected), "Unexpected ZIP inventory")
        need(sum(i.file_size for i in infos) <= 2 * 1024 * 1024, "Expanded ZIP exceeds 2 MiB")
        for item in infos:
            need(item.filename == item.orig_filename and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                 and not item.external_attr & (0x10 | 0x400) and not item.flag_bits & 1
                 and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "Unsafe ZIP member")
            with archive.open(item) as stream:
                data = b"".join(iter(lambda: stream.read(65536), b""))
            data.decode("utf-8")
            files[item.filename] = data
    return files


def read_package(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_ZIP + 1)
    need(len(raw) <= MAX_ZIP, "ZIP exceeds limit")
    return raw


def source_url(url):
    u = parse.urlsplit(url)
    need(u.scheme == "https" and u.hostname and u.username is None and u.password is None and not u.fragment and not u.query,
         "Package URL must be credential-free HTTPS")
    return url


def get_package(source, args):
    mode = source.get("mode")
    shapes = {"embedded": {"mode", "base64"}, "source": {"mode"}, "relay": {"mode", "id"}, "url": {"mode", "url"}}
    need(mode in shapes and set(source) == shapes[mode], "Unknown package source")
    if mode == "embedded":
        encoded = source["base64"]
        need(isinstance(encoded, str) and len(encoded) <= 4 * ((MAX_ZIP + 2) // 3), "Oversized embedded ZIP")
        return base64.b64decode(encoded, validate=True)
    if mode == "relay":
        need(str(uuid.UUID(source["id"])) == source["id"], "Invalid Relay reference")
    if mode == "url":
        source_url(source["url"])
    if args.package_file:
        return read_package(args.package_file)
    need(mode == "url" and args.trusted_skill_url == source["url"],
         "Supply a trusted local --package-file, or pin the exact HTTPS --trusted-skill-url separately")
    with request.build_opener(NoRedirect()).open(source["url"], timeout=15) as response:
        data = response.read(MAX_ZIP + 1)
    need(len(data) <= MAX_ZIP, "ZIP exceeds limit")
    return data


class ExistingDirectory(LocalDir):
    """Use an existing LocalDir database; preview connections are URI read-only."""
    def __init__(self, folder, readonly):
        self.db = folder / "messages.sqlite3"
        need(self.db.is_file(), "Existing bus directory required")
        with self.db.open("rb") as stream:
            header = stream.read(20)
        need(header[18:20] == bytes([1, 1]), "Enrollment expects a rollback-journal LocalDir")
        self.readonly = readonly

    def connect(self):
        mode = "ro" if self.readonly else "rw"
        conn = sqlite3.connect(self.db.as_uri() + "?mode=" + mode, uri=True, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn


class EnrollmentHub(HttpHub):
    def exchange(self, url, headers, body=None):
        return http_json(url, headers, body, limit=2 * 1024 * 1024, timeout=self.request_timeout(body))


def check_http_endpoint(endpoint):
    u = parse.urlsplit(endpoint)
    need(u.hostname and (u.scheme == "https" or u.scheme == "http" and loopback(u.hostname)) and not u.query and not u.fragment and
         u.username is None and u.password is None, "Invalid Hub URL")


def connection(endpoint, readonly, token_file=None, config_dir=None):
    u = parse.urlsplit(endpoint)
    if u.scheme == "file":
        need(token_file is None, "Local directory transport does not use a token file")
        need(not u.netloc and not u.query and not u.fragment, "Use a local directory file URI")
        path = Path(request.url2pathname(u.path))
        need(path.is_absolute(), "Use an absolute local directory")
        return ExistingDirectory(path, readonly)
    check_http_endpoint(endpoint)
    auth = {"token_file": str(token_file)} if token_file is not None else {"token_env": "HUB_TOKEN"}
    return EnrollmentHub(dict(url=endpoint, **auth), config_dir)


def one_invitation(t, args):
    ch = "bus:enroll:" + args.code
    rows = t.poll(ch, 2)["items"]
    need(len(rows) == 1 and rows[0]["channel"] == ch and rows[0]["reply_to"] is None, "Invitation unavailable or ambiguous")
    row = rows[0]
    p = row["payload"]
    fields = {"type", "version", "thread_id", "master_id", "issued_at", "expires_at", "sha256", "source",
              "auto_approve", "expected_agent", "occupied_ids"}
    key = os.environ.get("AGENT_BUS_INVITE_PROOF", "")
    need(len(key) == 64 and len(bytes.fromhex(key)) == 32, "Set the trusted handoff proof separately from HUB_TOKEN")
    authenticate(p, key, fields)
    need(row["id"] == args.invite_id and p["type"] == "enroll_invite" and
         type(p["version"]) is int and p["version"] == 1 and type(p["auto_approve"]) is bool and
         p["thread_id"] == args.code and p["master_id"] == args.master_id and
         type(p["issued_at"]) is int and type(p["expires_at"]) is int and
         p["issued_at"] <= time.time() < p["expires_at"] <= p["issued_at"] + 86400,
         "Invalid, expired or mismatched invitation")
    need(p["sha256"] == args.expected_sha256, "Invitation disagrees with out-of-band digest")
    need(p["expected_agent"] is None or identifier(p["expected_agent"]), "Invalid invited identity")
    need(isinstance(p["occupied_ids"], list) and all(isinstance(i, str) and len(i) == 64
         for i in p["occupied_ids"]), "Invalid occupied identity snapshot")
    if args.agent_id is not None:
        need(identifier(args.agent_id) and args.agent_id not in ("human", args.master_id) and
             (p["expected_agent"] is None or args.agent_id == p["expected_agent"]) and
             sha(canonical([args.code, args.agent_id])) not in p["occupied_ids"], "Choose the invited, fresh worker ID")
    raw = get_package(p["source"], args)
    need(sha(raw) == args.expected_sha256, "ZIP failed independent SHA-256 verification")
    return row, raw, archive_files(raw)


def journal_path(config):
    return config.parent / ("." + config.name + ".enrollment.sqlite3")


def load_local(path, code):
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT document FROM claims WHERE code=?", (code,)).fetchone()
    return json.loads(row[0]) if row else None


def change_claim(path, code, old, new):
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        count = db.execute("UPDATE claims SET document=? WHERE code=? AND document=?",
                           (canonical(new), code, canonical(old))).rowcount
        need(count == 1, "Another claimant process changed the local journal")
    return new


def local_path(path):
    p = Path(os.path.abspath(Path(path).expanduser()))
    need(p.resolve() == p and not p.is_symlink(), "Choose a local path without symlink or junction redirection")
    return p


def writable_parent(path):
    folder = path.parent
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return folder.is_dir() and os.access(folder, os.W_OK | os.X_OK)


def check_projects(projects):
    need(isinstance(projects, list) and len(projects) <= 64 and all(identifier(i) for i in projects)
         and len(set(projects)) == len(projects), "Projects must be distinct local aliases")


def report_fields(p):
    need(identifier(p["agent_id"]) and p["agent_id"] not in ("human", p["master_id"]), "Choose a fresh worker ID")
    for k in ("harness", "os", "strengths"):
        need(isinstance(p[k], str) and len(p[k].encode()) <= 1024, "Invalid report text")
    check_projects(p["projects"])
    need(p["dispatch_mode"] == "manual", "Initial enrollment is manual")


def trusted_config(args, report, target=None):
    # This configuration is built locally; project aliases disclose no paths and grant no capabilities.
    if parse.urlsplit(args.hub_url).scheme == "file":
        transport = {"type": "local-dir", "directory": str(Path(request.url2pathname(parse.urlsplit(args.hub_url).path)))}
    else:
        transport = {"type": "http-hub", "url": args.hub_url, "token_env": "HUB_TOKEN"}
        if getattr(args, "token_file", None) is not None:
            transport = {"type": "http-hub", "url": args.hub_url, "token_file": str(args.token_file)}
    cfg = {"identity": report["agent_id"], "role": "worker", "coordinator_id": args.master_id,
           "allow_worker_to_worker_task": False, "safety_policy": dict(DEFAULT_SAFETY_POLICY),
           "roster": {}, "agents": [args.master_id, report["agent_id"]],
           "transport": transport, "state_dir": "state-" + report["agent_id"], "projects": {}}
    if not getattr(args, "no_auto_upgrade", False) and target is not None:
        cfg.update({"allow_coordinator_skill_upgrade": True,
                    "coordinator_skill_upgrade_mode": "signed-coordinator",
                    "coordinator_upgrade_key_file": "upgrade-key-" + report["agent_id"] + ".key",
                    "coordinator_upgrade_install_dir": str(target)})
    return cfg


def install_files(target, files):
    if target.exists():
        need(target.is_dir() and not target.is_symlink(), "Install destination is occupied")
        actual = {}
        for f in target.rglob("*"):
            need(f.resolve() == f and not f.is_symlink(), "Unexpected link in installation")
            if f.is_file():
                actual[f.relative_to(target).as_posix()] = f.read_bytes()
        need(actual == files, "Existing installation differs; choose a fresh root")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "payload"
        for name, data in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        stage.rename(target)


REPORT = ("type", "version", "thread_id", "invite_id", "sha256", "master_id", "agent_id",
          "harness", "os", "projects", "strengths", "dispatch_mode")


def duration(raw):
    value = float(raw)
    if not math.isfinite(value) or not 0 <= value <= 86400:
        raise argparse.ArgumentTypeError("Expected seconds in the range 0..86400")
    return value


def wait_for(transport, seconds, interval, initial, observe, pending):
    if not seconds:
        return observe()
    deadline = time.monotonic() + seconds
    http = isinstance(transport, HttpHub)
    if http:
        previous = transport.read_delays, transport.read_deadline
        transport.read_delays, transport.read_deadline = (1, 2, 4, 8), deadline
    result = initial
    try:
        while time.monotonic() < deadline:
            result = observe()
            if result["state"] not in pending:
                break
            time.sleep(max(0, min(interval, deadline - time.monotonic())))
    except ReadDeadline:
        pass
    finally:
        if http:
            transport.read_delays, transport.read_deadline = previous
    return result


def send_once(connect, transport, code, purpose, dest, data, parent):
    digest = sha(canonical([dest, data, parent]))
    with closing(connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS enroll_outbox
                   (code TEXT, purpose TEXT, digest TEXT, receipt TEXT, PRIMARY KEY(code,purpose))""")
        fresh = db.execute("INSERT OR IGNORE INTO enroll_outbox VALUES (?,?,?,NULL)",
                           (code, purpose, digest)).rowcount
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior, rid = db.execute("SELECT digest,receipt FROM enroll_outbox WHERE code=? AND purpose=?",
                                (code, purpose)).fetchone()
        need(prior == digest, "Conflicting enrollment action")
        if rid:
            return rid
        if not fresh:
            found = [r["id"] for r in transport.history(channel=dest, thread_id=code, limit=200)["items"]
                     if r["payload"] == data and r["reply_to"] == parent]
            need(len(found) == 1, "Uncertain external result; inspect history before issuing a replacement invitation")
            rid = found[0]
        else:
            rid = transport.post(dest, data, parent)["id"]
        db.execute("UPDATE enroll_outbox SET receipt=? WHERE code=? AND purpose=?", (rid, code, purpose))
        return rid


CONTROL = ("type", "version", "thread_id", "invite_id", "master_id", "agent_id", "report_id", "nonce")


def answer_ping(transport, connect, code, old):
    agent = old["report"]["agent_id"]
    rows = transport.history(channel="bus:inbox:" + agent, thread_id=code, limit=200)["items"]
    expected = dict(version=1, thread_id=code, invite_id=old["report"]["invite_id"], master_id=old["master"],
                    agent_id=agent, report_id=old["report_id"])
    for welcome in rows:
        w = welcome["payload"]
        if w.get("type") != "enroll_welcome" or welcome["reply_to"] != old["report_id"]:
            continue
        authenticate(w, old["key"], CONTROL)
        details = dict(expected, nonce=w["nonce"])
        need(w == signed(old["key"], type="enroll_welcome", **details), "Welcome binding mismatch")
        wanted = signed(old["key"], type="enroll_ping", **details)
        for ping in rows:
            if ping["reply_to"] == welcome["id"] and ping["payload"] == wanted:
                rid = send_once(connect, transport, code, "pong", "bus:inbox:" + old["master"],
                                signed(old["key"], type="enroll_pong", **details), ping["id"])
                transport.ack([welcome["id"], ping["id"]])
                return {"state": "ping_answered", "pong_id": rid}
    return {"state": "awaiting_welcome_and_ping"}


INBOX_TITLE = "📮 Agent Bus Inbox"
PINNED_INBOX_WARNING = (
    "**重要提醒：永远不要在置顶的 " + INBOX_TITLE + " 中下达项目指令或展开业务讨论。"
    "Mailroom（传达室）改名后也一样。业务上下文会影响指令同步与自动监听。**\n\n"
)
DISPATCH_USAGE = (
    "日常派单（在其他日常或项目聊天中，由主节点 Master Node 上的 Sender 发送，支持自然语言）：\n\n"
    "```text\n请通过 Agent Bus 让 <agent_id> 核对一下 <项目别名> 的文档，完成后回复我。\n```\n\n"
    "工作节点 Worker Node 上的 Executor 在绑定项目或 `_general` 中执行并直报 `done` / `blocked`。"
)


INBOX_USAGE = PINNED_INBOX_WARNING + DISPATCH_USAGE

SCOPE_GUIDE = ("安装收尾或首次接单前运行 workspace suggest，结合本机项目给出 2～3 个编号选项，含手动登记。"
               "操作者选定后按确认的根目录、发件人和常规操作执行 workspace scope ... --apply。"
               "选一个存放项目的根目录，后续任务会自动落到里面的对应工程；不选也没关系，我会在 <默认路径> 建个默认工作区兜底。 Master 为新 Worker 默认开启新项目寻址。")

MATCH_GUIDE = ("结合原信项目名和正文，唯一明确匹配才用 dispatch ID --target-project ALIAS。"
               "仅在任务明确要求新建项目且本机授权时用 dispatch ID --create-project。"
               "有歧义、候选未列全或没有匹配时，park ID，关联回复 blocked，提供可共享的候选别名，再立即 watch --interval 5。")
HEADED_GUIDE = (MATCH_GUIDE + "Mailroom（传达室）负责分拣和转交，业务交给 Executor（执行会话）。先 dispatch ID --dry-run。headed-auto 时正式 dispatch ID，在返回的 workspace 核对项目绑定，"
                "新任务（hop == 0）或本机无该 thread_id 的转交记录时，必须在该目录新建独立项目聊天，禁止复用处理其他任务或文章的旧聊天。"
                "仅同线程返工或追问优先复用该线程原承接会话，原会话不可用时新建。通过宿主跨聊天转交来信 ID 和本机登记的操作。"
                "若收到签名升级单且 dispatch ID 返回 artifact-staged，再 dispatch ID 一次；station-upgrade 返回 delivered: true 后直接 ack ID。"
                "看门铁律：阻塞 watch --interval 5，收到信后尝试派发。项目接单后 ack ID --handoff-receipt RECEIPT；暂时无法转交则 park ID --reason 原因。对有资格回复且未到 hop 上限的原信，关联上报 blocked，Worker 默认送负责人。处理完同批后立即重新阻塞 watch --interval 5。"
                "awaiting-handoff 时先核对此前投递，防止重复开聊。")


def standby_guide(config, skill_root, *, created=False, harness=None, cfg=None):
    if cfg is None:
        cfg = json.loads(Path(config).read_bytes()) if Path(config).is_file() else {}
    table = safety_view(cfg)["safety_policy_table"]
    usage = table + "\n\n" + DISPATCH_USAGE + "\n\n"
    watch = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(skill_root) / "scripts/bus.py"),
             "--config", str(config), "watch"]
    footer = ("下一步：可随时让我调整上面权限、按需扫描本机工程根目录，或切换纯后台 `OS daemon`"
              "（停止监听并归档独立窗口后侧边栏不再显示）。")
    if harness in ("codex-cli", "codebuddy", "headless", "daemon"):
        guide = "在独立终端运行 watch 或按需 poll。后台 daemon 须使用已验收的项目适配器。"
        return dict(state="guidance_only", recommended_title=None, watch_argv=watch, launch_prompt=guide,
                    original_chat=usage + guide + "\n\n" + footer)
    if harness == "claude":
        guide = ("Claude Code 可在独立终端运行 watch 或按需 poll。后台派单请先验收项目绑定的原生 claude 适配器，"
                 "经操作员确认后，在 Claude 会话外用 OS daemon 单独守信。")
        return dict(state="guidance_only", recommended_title=None, watch_argv=watch, launch_prompt=guide,
                    original_chat=usage + guide + "\n\n" + footer)
    if harness == "workbuddy":
        guide = ("WorkBuddy Desktop 在 Windows 实测仅可改会话名，缺少程序化建聊、置顶与跨聊天投递。"
                 "单次终端调用默认 120 秒、上限 600 秒，后台退出无法可靠唤醒已结束的聊天。"
                 "桌面适合发信或在当前聊天手动 poll。人工承接 _general 时运行 dispatch ID，完成后关联回报 done，"
                 "再用 ack ID --handoff-receipt <CHAT_LABEL> 记录实际承接聊天并归档。"
                 "如需无人值守，单独登录 @tencent-ai/codebuddy-code 原生 CLI，验收本机项目适配器后，经确认启用 OS daemon。")
        return dict(state="guidance_only", recommended_title=None, watch_argv=[], launch_prompt=guide,
                    original_chat=usage + guide + "\n\n" + footer)
    if harness == "deepseek-harness":
        guidance = ("DeepSeek Harness 0.2.1.0 缺少退出唤醒、跨会话派活和程序化建聊置顶。"
                    "禁止用作常驻带头 Inbox；循环 job_output 每约 10 分钟唤醒模型并消耗 token。"
                    "请按需手动 poll，或在配置 DEEPSEEK_API_KEY 与已验收适配器后，经明确确认启用 OS daemon。")
        return dict(state="guidance_only", recommended_title=INBOX_TITLE, watch_argv=[], launch_prompt=guidance,
                    original_chat=usage + guidance + "\n\n" + footer)
    if harness == "grokbot":
        guide = ("Grokbot 支持程序化建聊与跨会话派发，但本机命令退出无法唤醒空闲会话，且侧边栏置顶需手动完成。"
                 "如用户已要求接入并启用传达室，直接程序化新建无业务项目的独立会话命名为 " + INBOX_TITLE
                 + "，为它建立 `Webhook Routine`（开启 `WakeParent`，`eventFilter` 设 `body.wake == true`），"
                 + "并启动常驻 0-token 门铃监听 `watch --interval 5 --wake-webhook-file grokbot-webhook.local.json`；否则先展示步骤。"
                 + "\n\n" + HEADED_GUIDE)
        summary = "已创建独立收件箱并配置 Webhook 门铃守信。" if created else "已给出 Grokbot 传达室与 Webhook 秒醒启动句（待回执确认）。"
        return dict(state="created" if created else "guidance_only", recommended_title=INBOX_TITLE, watch_argv=watch,
                    launch_prompt=guide,
                    original_chat=PINNED_INBOX_WARNING + usage + summary + "\n\n" + footer)
    posture = {
        "antigravity": "用可唤醒本会话的异步后台 watch --interval 5，启动后结束回合。不设 NotificationTimeoutSeconds 或其他周期唤醒；断网时进程自行重连，收信后由退出通知唤醒，非零退出时报告故障。",
        "codex": "**保持当前回合阻塞在 watch --interval 5 工具调用内，零 token 等待 JSON。严禁用短 yield_time_ms 提前放回后台并结束回合。**",
    }.get(harness, "先核实宿主能力，确认退出可唤醒才用后台 watch，否则阻塞等待。两者均不可用时告知用户需要手动 poll。")
    launch = ("请先核实这份配置是否已有 watch 或 daemon，已有监听时复用。Antigravity 可先预演本机参数 "
              + json.dumps(watch[:-1] + ["inbox","activate","--harness","antigravity"], ensure_ascii=False)
              + "，当用户明确要求建立主/工作节点并启用传达室（或当次已明确授权）时，直接加 --apply 建聊并完成置顶和启动；其他 GUI 若用户明确授权且宿主支持自动建聊与唤醒，也可直接创建并启动，否则先展示步骤并等我明确确认，"
              "再新建无业务项目的独立会话，命名为 " + INBOX_TITLE + " 并置顶或星标。"
              + posture + "按以下 JSON 参数数组启动监听（默认间隔 5 秒），路径逐项按数据传入："
              + json.dumps(watch, ensure_ascii=False) + "。" + HEADED_GUIDE +
              "处理后再次等待，请分别报告创建、置顶和开始等待的实际结果。")
    summary = "已创建独立收件箱；置顶和 watch 启动待宿主回执确认。" if created else "已给出置顶收件箱（Mailroom）的启动句，展示名随时可改。"
    return dict(state="created" if created else "guidance_only", recommended_title=INBOX_TITLE, watch_argv=watch, launch_prompt=launch,
                original_chat=PINNED_INBOX_WARNING + usage + summary + "\n\n" + footer)


def check_handshake(config, transport, code, seconds, skill_root=None):
    check_code(code)
    old = load_local(journal_path(config), code)
    cfg = json.loads(config.read_bytes())
    need(old and old["state"] == "reported" and old["report"]["agent_id"] == cfg["identity"] and
         old["master"] == cfg.get("coordinator_id") and old["config"]["transport"] == cfg["transport"] and
         old["config"]["state_dir"] == cfg["state_dir"], "No matching local winning claim for this Worker and transport")
    # Share the installed station's durable outbox, including receipts from earlier releases.
    state = local_path(config.parent / cfg["state_dir"])
    state.mkdir(parents=True, exist_ok=True)
    ledger = local_path(state / (sha(encode([cfg["identity"], cfg["transport"]])) + ".sqlite3"))
    def observe():
        return answer_ping(transport, lambda: sqlite3.connect(ledger, timeout=10), code, old)
    waiting = {"state": "awaiting_welcome_and_ping"}
    result = wait_for(transport, seconds, 1, waiting, observe, {waiting["state"]})
    result.update(safety_view(cfg))
    if result["state"] == "ping_answered":
        result["standby"] = standby_guide(config, skill_root or old["target"], harness=old["report"].get("harness"))
        if seconds:
            return dict(result, state="connected", report_id=old["report_id"])
    return result


def after_report(config, transport, args, old, result):
    result.update(safety_view(old["config"]))
    seconds = getattr(args, "wait_seconds", 0)
    if not seconds:
        return result
    receipt = check_handshake(config, transport, args.code, seconds)
    if receipt["state"] == "awaiting_welcome_and_ping":
        receipt = {"state": "reported_awaiting_approval"}
    return dict(result, installed=old["target"], worker_config=str(config)) | receipt


def loopback_endpoint(endpoint):
    check_http_endpoint(endpoint)
    u = parse.urlsplit(endpoint)
    need(u.scheme == "http" and loopback(u.hostname) and "%" not in u.hostname and u.port != 0,
         "SSH forwarding requires a loopback HTTP Hub")
    return u.hostname, u.port or 80


def ssh_args(parser):
    parser.add_argument("--ssh-host")
    parser.add_argument("--ssh-key")
    parser.add_argument("--ssh-port", type=int, default=22)
    parser.add_argument("--remote-port", type=int, default=56000)
    parser.add_argument("--interface", help="Local SSH source network interface")


WINDOWS_INTERFACE_QUERY = (
    "$addresses = @(Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias $env:AGENT_BUS_SSH_INTERFACE "
    "-ErrorAction Stop | Where-Object { $_.AddressState -eq 'Preferred' -and -not $_.SkipAsSource })\n"
    "if ($addresses.Count -ne 1) { throw 'Expected one preferred IPv4 address on the selected interface' }\n"
    "$bindAddress = ([ipaddress]$addresses[0].IPAddress).ToString()")


def windows_interface_address(interface):
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(powershell),"-NoProfile","-NonInteractive","-Command",
                             WINDOWS_INTERFACE_QUERY + "\n$bindAddress"], shell=False,
                            env=dict(os.environ,AGENT_BUS_SSH_INTERFACE=interface), stdin=subprocess.DEVNULL,
                            capture_output=True,timeout=10)
    need(result.returncode == 0, "Unable to resolve one local IPv4 address for the selected interface")
    return str(ipaddress.IPv4Address(result.stdout.decode("ascii").strip()))


def ssh_argv(args, host, port, *, platform=None, render=False):
    def token(value, extra):
        return (isinstance(value,str) and value and not value.startswith("-") and
                all(c in string.ascii_letters + string.digits + extra for c in value))
    need(token(args.ssh_host, "-_."), "Use a local SSH config host alias")
    need(all(type(n) is int and 0 < n < 65536 for n in (port,args.remote_port,args.ssh_port)), "Invalid port")
    argv = ["ssh","-N","-T","-a","-x",
            "-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ExitOnForwardFailure=yes",
            "-o","ServerAliveInterval=10","-o","ServerAliveCountMax=3","-o","ControlMaster=no","-S","none",
            "-o","ForkAfterAuthentication=no","-o","ConnectTimeout=8","-p",str(args.ssh_port)]
    if args.ssh_key is not None:
        from pathlib import PureWindowsPath
        need(token(args.ssh_key, "-_./:\\") and (Path(args.ssh_key).is_absolute() or PureWindowsPath(args.ssh_key).is_absolute())
             and not PureWindowsPath(args.ssh_key).drive.startswith("\\\\"), "Use an absolute local SSH key path")
        argv += ["-o","IdentitiesOnly=yes","-i",args.ssh_key]
    if args.interface is not None:
        interface = args.interface
        need(interface and not interface.startswith("-") and all(c.isalnum() or c in "-_." for c in interface),
             "Invalid network interface")
        windows = os.name == "nt" if platform is None else platform == "windows"
        if windows:
            address = "<LOCAL_INTERFACE_IPV4>" if render else windows_interface_address(interface)
            argv += ["-4","-b",address]
        else:
            argv += ["-B",interface]
    bind = f"[{host}]" if ":" in host else host
    need(loopback(host) and "%" not in host, "Use a loopback bind address")
    return argv + ["-L", f"{bind}:{port}:127.0.0.1:{args.remote_port}", args.ssh_host]


def listening(host, port):
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def claim(args):
    if getattr(args, "ssh_host", None) is None:
        need(not getattr(args,"ssh_key",None) and not getattr(args,"interface",None) and getattr(args,"ssh_port",22) == 22
             and getattr(args,"remote_port",56000) == 56000, "Supply a local --ssh-host for tunnel options")
        return claim_connected(args)
    host, port = loopback_endpoint(args.hub_url)
    argv = ssh_argv(args, host, port)
    process = None
    try:
        if not listening(host, port):
            process = subprocess.Popen(argv, shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 10
            while True:
                need(process.poll() is None, "SSH exited before the forward became ready")
                if listening(host, port):
                    break
                need(time.monotonic() < deadline, "SSH tunnel readiness timed out")
                time.sleep(0.1)
        result = claim_connected(args)
        return dict(result, tunnel="reused" if process is None else "temporary",
                    next_tunnel="Use tunnel render with your local SSH alias for a persistent forward")
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def claim_connected(args):
    check_code(args.code)
    need(identifier(args.master_id) and len(args.expected_sha256) == 64 and
         all(c in "0123456789abcdef" for c in args.expected_sha256), "Trusted master ID and SHA-256 are required")
    need(not args.resume or args.apply, "Resume requires explicit --apply")
    config = local_path(args.worker_config) if args.worker_config else None
    token_file = getattr(args, "token_file", None)
    t = connection(args.hub_url, not args.apply, token_file, config.parent if config else None)
    journal = local_path(journal_path(config)) if config else None
    old = load_local(journal, args.code) if args.resume and journal else None
    if args.resume:
        need(old and old["endpoint"] == args.hub_url and old["report"]["invite_id"] == args.invite_id and old["sha256"] == args.expected_sha256 and
             old["master"] == args.master_id, "No matching local ownership journal")
        need(old["state"] in ("won", "posting", "reported"), "Archive outcome uncertain or lost; use a fresh invite")
        if old["state"] == "reported":
            return after_report(config, t, args, old, {"state": "already_reported", "report_id": old["report_id"]})
        raw = base64.b64decode(old["package"], validate=True)
        need(sha(raw) == args.expected_sha256, "Journal archive mismatch")
        files = archive_files(raw)
    else:
        row, raw, files = one_invitation(t, args)
        target = local_path(Path(args.install_root) / "cg0x-agent-bus") if args.install_root else None
        auto_upgrade = not getattr(args, "no_auto_upgrade", False)
        upgrade_key_dest = (local_path(config.parent / ("upgrade-key-" + args.agent_id + ".key"))
                            if auto_upgrade and config and args.agent_id else None)
        if target and config:
            key_path = local_path(config.parent / token_file) if token_file is not None else None
            if key_path is not None:
                need(key_path != target and target not in key_path.parents and key_path != config,
                     "Keep the token outside the skill and separate from config")
            need(target not in config.parents and config != target and config not in target.parents,
                 "Keep config and enrollment journal outside the skill")
            if upgrade_key_dest is not None:
                need(upgrade_key_dest != config and (key_path is None or upgrade_key_dest != key_path)
                     and upgrade_key_dest != target and target not in upgrade_key_dest.parents,
                     "Keep the coordinator upgrade key outside the skill and separate from config and hub token")
        data = dict(type="enroll_report", version=1, thread_id=args.code, invite_id=row["id"], sha256=sha(raw),
                    master_id=args.master_id, agent_id=args.agent_id, harness=args.harness, os=platform.system(),
                    projects=args.project, strengths=args.strengths, dispatch_mode="manual")
        if args.agent_id is not None:
            report_fields(data)
        preview = {"state": "verified", "sha256": sha(raw), "bytes": len(raw), "files": sorted(files),
                   "expires_at": row["payload"]["expires_at"], "python": platform.python_version(),
                   "os": platform.system(), "install_target": str(target) if target else None,
                   "target_exists": target.exists() if target else None, "config_exists": config.exists() if config else None,
                   "worker_config": str(config) if config else None, "journal": str(journal) if journal else None,
                   "target_parent_writable": writable_parent(target) if target else None,
                   "config_parent_writable": writable_parent(config) if config else None,
                   "expected_agent": row["payload"]["expected_agent"], "planned_report": data,
                   "coordinator_auto_upgrade": auto_upgrade,
                   "coordinator_upgrade_mode": "signed-coordinator" if auto_upgrade else "per-order-grant",
                   "upgrade_key_file": str(upgrade_key_dest) if upgrade_key_dest else None,
                   "upgrade_key_exists": upgrade_key_dest.exists() if upgrade_key_dest else None,
                   "coordinator_upgrade_note": (
                       "新入网默认绑定独立 256 位签名密钥并启用 signed-coordinator 协调端免批升级，"
                       "仅作用于本次安装目录且与 Hub 凭据隔离；传 --no-auto-upgrade 可关闭，"
                       "入网后可用 upgrade-policy --allow off --apply 随时停用。"
                       if auto_upgrade else
                       "已按 --no-auto-upgrade 关闭协调端自动升级，沿用 per-order-grant 逐单人工核准。"
                   ),
                   "planned_config": trusted_config(args, data, target) if args.agent_id else None}
        preview.update(safety_view({"safety_policy": DEFAULT_SAFETY_POLICY}))
        if not args.apply:
            return preview
        need(config and target and args.agent_id, "Apply needs --worker-config, --install-root and --agent-id")
        need(not config.exists() and not target.exists() and (not upgrade_key_dest or not upgrade_key_dest.exists()),
             "Choose a fresh worker config, upgrade key and installation target")
        need(writable_parent(config) and writable_parent(target), "Choose writable local destinations")
        key = os.environ.get("AGENT_BUS_INVITE_PROOF", "")
        need(len(key) == 64 and len(bytes.fromhex(key)) == 32, "Set the one-use proof from the trusted handoff")
        report = signed(key, **data)
        old = dict(state="claiming", endpoint=args.hub_url, master=args.master_id, sha256=sha(raw),
                   target=str(target), report=report, key=key, package=base64.b64encode(raw).decode(),
                   invite_digest=sha(canonical(row["payload"])), issued=row["payload"]["issued_at"],
                   expires=row["payload"]["expires_at"], config=trusted_config(args, report, target))
        config.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(journal, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        with closing(sqlite3.connect(journal, timeout=15)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS claims(code TEXT PRIMARY KEY,document BLOB NOT NULL)")
            unique = db.execute("INSERT OR IGNORE INTO claims VALUES (?,?)", (args.code, canonical(old))).rowcount
            need(unique == 1, "Local claim already exists; inspect it before using --resume")
        if os.name != "nt":
            journal.chmod(0o600)
        need(time.time() < row["payload"]["expires_at"], "Invitation expired before archive")
        ack = t.ack([row["id"]])
        if ack != {"deleted": 0, "acked": 1}:
            change_claim(journal, args.code, old, dict(old, state="lost", key="", package=""))
            raise ValueError("Invitation already claimed; no installation rights")
        old = change_claim(journal, args.code, old, dict(old, state="won"))
    if old["state"] == "won":
        archived = t.history(channel="bus:enroll:" + args.code, thread_id=args.code, status="acked", limit=2)["items"]
        need(any(r["id"] == args.invite_id and old["issued"] <= r["acked_at"] < old["expires"] and
                 sha(canonical(r["payload"])) == old["invite_digest"] for r in archived),
             "No matching archive within the invitation lifetime; inspect history before installation")
    target = local_path(old["target"])
    install_files(target, files)
    if old["config"].get("coordinator_skill_upgrade_mode") == "signed-coordinator":
        ukey_file = local_path(config.parent / old["config"]["coordinator_upgrade_key_file"])
        ensure_token(ukey_file, derive_upgrade_key(old["key"], args.code, old["master"]))
    cfg = canonical(old["config"])
    if config.exists():
        need(config.read_bytes() == cfg, "Worker config has changed; refusing overwrite")
    else:
        with tempfile.NamedTemporaryFile(dir=config.parent, delete=False) as out:
            new_file = Path(out.name)
            out.write(cfg)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.link(new_file, config)
        finally:
            new_file.unlink(missing_ok=True)
    report = old["report"]
    dest = "bus:inbox:" + old["master"]
    if old["state"] == "posting":
        rows = t.history(channel=dest, thread_id=args.code, limit=200)["items"]
        found = [r["id"] for r in rows if r["payload"] == report and r["reply_to"] == report["invite_id"]]
        need(len(found) == 1, "Report outcome uncertain; inspect history or use a new invitation")
        rid = found[0]
    else:
        old = change_claim(journal, args.code, old, dict(old, state="posting"))
        rid = t.post(dest, report, report["invite_id"])["id"]
    change_claim(journal, args.code, old, dict(old, state="reported", report_id=rid, package=""))
    result = {"state": "reported", "report_id": rid, "installed": str(target), "worker_config": str(config)}
    return after_report(config, t, args, old, result)


def claim_args(parser):
    ssh_args(parser)
    for name in ("hub-url", "code", "expected-sha256", "master-id", "invite-id"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--agent-id")
    parser.add_argument("--harness", default="manual")
    parser.add_argument("--strengths", default="")
    parser.add_argument("--project", action="append", default=[])
    for name in ("install-root", "worker-config", "package-file", "token-file"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--trusted-skill-url")
    parser.add_argument("--no-auto-upgrade", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--wait-seconds", type=duration, default=0)
    parser.add_argument("--resume", action="store_true")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    claim_args(parser)
    try:
        print(json.dumps(claim(parser.parse_args()), ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error, zipfile.BadZipFile) as exc:
        sys.exit(str(exc))
