"""Local, operator-confirmed maintenance. No command connects to a remote machine."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import uuid

import claim
import enrollment
from claim import need, sha
from transports import ensure_token, read_token, safe_local, windows_private

ROOT = Path(__file__).resolve().parents[1]
# A locally supplied FastAPI release must match the upstream code reviewed against the legacy contracts.
FASTAPI_RELEASE = "fa495017001298695cb6d26498ddc5cd0a3f4bfe9b83a8b0cbef9f2cca8aed2e"
BASE_FILES = set(claim.FILES) - {"scripts/maintenance.py"}
BASE_TREE = "cd3d3ddecc34315ca5f24523c7d96b14894d394e645c6a89eade818e96ab35a1"


PREVIOUS_TREES = {
    "27780e2a9c55c41d69159115fee145f29be142d158097516078cefcf5e04446f",
    "b4e03cff3641b518ca599e894f24f1ba1c23fd19956a8c126379734be3f564f3",
    "81220815f52deda5fc7353b526b80da62a61b0a4bf41ff8af34930240515b2d7",
    "4a8c5f4bf015e0c4645c72cafb3e9af0a9697870ed5dcb08cb60f9585b452798",
    "d4b0dca2f0e5a36667d01a41e0c4c7fa9c9b246801e960c885509daa51140de2",
}


def stamp():
    return str(time.time_ns()) + "-" + uuid.uuid4().hex


def tree_digest(data):
    return sha(claim.canonical({k: sha(v.replace(b"\r\n", b"\n")) for k, v in data.items()}))


def plain(path):
    p = safe_local(path)
    if p.exists():
        need(p.is_file() and p.stat().st_nlink == 1, "Expected a regular, unlinked file")
    return p


def atomic(path, raw, new=False, private=False):
    path = plain(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            if private and os.name == "nt":
                windows_private(out.fileno(), temp, create=True)
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        if new:
            os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


@contextmanager
def lock(path):
    path = plain(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def tree(path):
    data = {}
    if path.exists():
        need(path.is_dir(), "Expected a skill directory")
        dirs = {str(Path(k).parent.as_posix()) for k in claim.FILES}
        for child in path.rglob("*"):
            safe_local(child)
            name = child.relative_to(path).as_posix()
            rel = child.relative_to(path).parts
            if len(rel) >= 2 and rel[0] in dirs and rel[1] == "__pycache__":
                if (len(rel) == 2 and child.is_dir() or len(rel) == 3 and child.is_file()
                        and child.suffix == ".pyc" and child.name.split(".", 1)[0] + ".py" in
                        {Path(k).name for k in claim.FILES if Path(k).parent.as_posix() == rel[0]}):
                    continue
            if child.is_dir():
                need(name in dirs, "Unexpected operator directory; preserve it outside the installation before upgrading")
            else:
                need(name in claim.FILES and child.stat().st_size < 2 * 1024 * 1024,
                     "Installation contains unreviewed files; preserve them outside the skill")
                data[name] = plain(child).read_bytes()
    return data


def skill_upgrade(a):
    package = plain(a.package_file)
    raw = claim.read_package(package)
    need(sha(raw) == a.expected_sha256, "ZIP differs from external SHA-256")
    data = claim.archive_files(raw)
    need(tree_digest(data) == tree_digest(enrollment.audited_files()), "Run this upgrade using the independently verified candidate release")
    target = safe_local(a.install_root / "cg0x-agent-bus")
    need(package != target and target not in package.parents, "Keep the candidate ZIP outside the target")

    def inspect(at):
        old = tree(at)
        valid = (not at.exists() or old == data or
                 set(old) == BASE_FILES and tree_digest(old) == BASE_TREE or
                 set(old) == set(claim.FILES) and tree_digest(old) in PREVIOUS_TREES)
        if not valid and a.previous_package_file and a.previous_sha256:
            prev = claim.read_package(plain(a.previous_package_file))
            need(sha(prev) == a.previous_sha256, "Old package differs from its external pin")
            valid = claim.archive_files(prev, old) == old
        need(valid, "Old installation differs from reviewed files; supply an independently pinned previous ZIP")
        return old

    journal = plain(target.parent / ".agent-bus-switch.json")
    backups = safe_local(target.parent.parent / ".cg0x-agent-bus-backups")
    need(backups != target.parent and backups not in target.parents, "Choose a separate skill root and backup location")

    def backup_path(nonce):
        return safe_local(backups / (target.name + ".bak." + nonce))

    def pending():
        if not journal.exists():
            return None
        record = json.loads(journal.read_bytes())
        nonce = uuid.UUID(record["backup_id"]).hex
        prior = backup_path(nonce)
        legacy = safe_local(target.with_name(target.name + ".bak." + nonce))
        if legacy.exists():
            need(not prior.exists(), "Ambiguous interrupted switch backups")
            prior = legacy
        if not target.exists():
            need(prior.is_dir() and tree_digest(inspect(prior)) == record["old"], "Review interrupted switch and backup manually")
        else:
            inspect(target)
        return prior
    recovery = pending()
    old = inspect(recovery if recovery and not target.exists() else target)
    result = dict(target=str(target), added=sorted(data.keys()-old.keys()),
                  changed=sorted(k for k in old if old[k] != data[k]), sha256=a.expected_sha256)
    if not a.apply:
        return dict(result, state="preview", recovery=str(recovery) if recovery else None)
    if old == data and not recovery:
        return dict(result, state="unchanged")
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = backups / ("upgrade-" + sha(os.fsencode(os.path.normcase(str(target)))) + ".lock")
    with lock(lock_path):
        prior = pending()
        if prior:
            if not target.exists():
                prior.rename(target)
            elif prior.parent == target.parent and prior.exists():
                need(tree_digest(inspect(prior)) == json.loads(journal.read_bytes())["old"], "Invalid legacy backup")
                prior.rename(safe_local(backups / prior.name))
            journal.unlink()
        need(inspect(target) == old, "Installation changed during review")
        if old == data:
            return dict(result, state="unchanged")
        nonce = uuid.uuid4().hex
        backup = backup_path(nonce) if target.exists() else None
        with tempfile.TemporaryDirectory(dir=backups) as tmp:
            staged = Path(tmp) / "payload"
            for k, v in data.items():
                atomic(staged / k, v, new=True)
            need(tree(staged) == data, "Staging verification failed")
            if backup:
                atomic(journal, claim.canonical(dict(backup_id=nonce, old=tree_digest(old))), new=True)
                target.rename(backup)
            try:
                staged.rename(target)
                need(tree(target) == data, "Installed bytes differ from candidate")
            except BaseException:
                if target.exists():
                    target.rename(safe_local(backups / (target.name + ".failed." + stamp())))
                if backup:
                    backup.rename(target)
                raise
            if backup:
                journal.unlink()
        return dict(result, state="installed", backup=str(backup) if backup else None)


def check_db(conn):
    need(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity check failed")
    return conn.execute("SELECT count(*) FROM messages").fetchone()[0]


def snapshot(db, dest):
    need(db.is_file(), "Existing database required")
    for suffix in ("-wal", "-shm", "-journal"):
        plain(Path(str(db) + suffix))
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    out = dest / "snapshot.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=10)) as src:
        with closing(sqlite3.connect(out)) as dst:
            src.backup(dst, pages=256, sleep=0.05)
            rows = check_db(dst)
    digest = hashlib.sha256()
    with out.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    result = dict(snapshot=str(out), rows=rows, sha256=digest.hexdigest(), integrity="ok")
    atomic(dest / "snapshot.json", claim.canonical(result), new=True)
    return result


def backup(a):
    db = plain(a.db_path)
    need(db.is_file(), "Existing database required")
    root = safe_local(a.output)
    need(not root.exists() or root.is_dir(), "Choose a separate backup directory")
    reserved = {db, *(Path(str(db) + s) for s in ("-wal","-shm","-journal"))}
    need(root not in reserved and not reserved.intersection(root.parents), "Separate backup destination and database files")
    folder = root / stamp()
    if not a.apply:
        return dict(state="preview", database=str(db), snapshot_directory=str(folder))
    return dict(state="backed_up", **snapshot(db, folder))


def verify_service_db(db, flavor, baseline):
    with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True, timeout=10)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        columns = {r[1]: r for r in conn.execute("PRAGMA table_info(messages)")}
        need({"id","channel","payload","reply_to","created_at","status"} <= columns.keys() and columns["id"][5] == 1,
             "Unrecognized Hub database")
        need((flavor == "message-hub") == (columns["status"][4] == "'pending'"),
             "Database schema does not match the selected service family")
        for name, typ in (("thread_id","TEXT"), ("acked_at","REAL")):
            if name not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN " + name + " " + typ)
        if flavor == "message-hub":
            for name, cols in (("idx_thread_id","thread_id"), ("idx_channel_status","channel,status"), ("idx_reply_to","reply_to")):
                conn.execute("CREATE INDEX IF NOT EXISTS " + name + " ON messages(" + cols + ")")
        need(check_db(conn) >= baseline, "Message count fell below online snapshot; inspect concurrent changes")


def hub_upgrade(a):
    target = safe_local(a.target)
    production = a.flavor == "message-hub"
    db = plain(a.db_path or target / ("data/hub.db" if production else "data/messages.sqlite3"))
    if a.db_path and not db.exists():
        need(not (target / "data/messages.sqlite3").exists() and not (target / "assets/hub_server.py").exists(),
             "Explicit database missing for an existing station")
    token = plain(a.token_file or target / "hub.token")
    backup_root = safe_local(target / "backups")
    need(token != db and backup_root not in db.parents and backup_root not in token.parents, "Separate live paths and backups")
    if production:
        need(db.is_file() and (target / "app.py").is_file(), "Use the real FastAPI target and its existing DB")
        source = plain(a.service_file or target / "app.py")
        code = source.read_bytes()
        need(sha(code.replace(b"\r\n", b"\n")) == FASTAPI_RELEASE, "Unreviewed FastAPI release; no service change")
        if a.service_file:
            need(a.expected_sha256 == sha(code), "Reviewed service file requires independent SHA-256")
        current = plain(target / "app.py").read_bytes()
        need(current == code or a.current_sha256 == sha(current), "Confirm the existing app.py with --current-sha256")
        files = {"app.py": code}
    else:
        need(not (target / "app.py").exists() and not (target / "data/hub.db").exists()
             and db.name == "messages.sqlite3" and not a.service_file,
             "Use --flavor message-hub for an existing FastAPI station")
        reviewed = enrollment.audited_files()
        files = {k:reviewed[k] for k in ("assets/hub_server.py","scripts/transports.py")}
    paths = [plain(target / k) for k in files]
    protected = [db, *(plain(Path(str(db) + s)) for s in ("-wal","-shm","-journal")),
                 *paths, plain(target / ".hub-upgrade.lock"), backup_root]
    need(len(set(protected)) == len(protected) and not any(
        x in y.parents for x in protected for y in protected), "Separate database, backups, lock and code paths")
    for keypath in (token, a.credential_source, a.existing_token_file):
        if keypath is not None:
            keypath = plain(keypath)
            need(all(keypath != p and p not in keypath.parents and keypath not in p.parents for p in protected),
                 "Keep key files separate from service code, backups, SQLite files and lock")
            need(not a.service_file or keypath != plain(a.service_file), "Keep incoming code and credentials separate")
    existed = db.is_file()
    if not existed:
        need(not any(p.exists() for p in paths) and not any(
             Path(str(db) + suffix).exists() for suffix in ("-wal","-shm","-journal")),
             "An existing station requires its live database; confirm --db-path")
    live = None
    if a.existing_token_env:
        live = os.environ.get(a.existing_token_env)
        need(bool(live), "Existing service credential is unavailable")
    if a.existing_token_file:
        live = read_token(a.existing_token_file)
    if production:
        need(live is not None, "Confirm the running service credential by file or environment reference")
    if token.exists():
        current = read_token(token)
        need(live is None or live == current, "Existing service credential mismatch")
        live = current
    if existed or any(p.exists() for p in paths):
        need(live is not None, "Supply the credential currently used by this station before upgrading")
    if a.credential_source:
        candidate = read_token(a.credential_source)
        need(live is None or live == candidate, "Incoming credential does not match the existing station")
        live = candidate
    old = {k:(p.read_bytes() if p.exists() else None) for k,p in zip(files, paths)}
    changed = [k for k in files if files[k] != old[k]]
    dest = backup_root / stamp()
    result = dict(flavor=a.flavor, database=str(db), backup_directory=str(dest), rollback_directory=str(dest / "code"),
                  token_file=str(token), key_action="reuse" if token.exists() else ("import" if live else "create"),
                  code_changes=changed)
    if not production:
        result["start_argv"] = ["python", "-B", "-X", "utf8", str(paths[0]), "--directory", str(db.parent),
                                "--token-file", str(token)]
    result["service_checklist"] = ["Record the active supervisor and endpoint; confirm the maintenance window",
        "After online backup, stop the identified instance before switching its running code",
        "Start through the authorized supervisor with the same database, port, credentials and protection settings",
        "Check health, authentication scope, doctor and authorized channel receipts",
        "On failure stop the service, restore code.json entries and restart against the current database"]
    if not a.apply:
        return dict(result, state="preview")
    with lock(target / ".hub-upgrade.lock"):
        need(db.is_file() == existed and all((p.read_bytes() if p.exists() else None) == old[k]
             for k,p in zip(files, paths)), "Hub changed during review; rerun")
        snap = snapshot(db, dest) if existed else None
        for k in changed:
            if old[k] is not None:
                atomic(dest / "code" / k, old[k], new=True)
        atomic(dest / "code.json", claim.canonical({k: sha(old[k]) if old[k] is not None else None for k in changed}), new=True)
        ensure_token(token, live)
        done = []
        try:
            for k in changed:
                atomic(target / k, files[k])
                done.append(k)
            if not existed:
                from transports import LocalDir
                LocalDir(db.parent)
            verify_service_db(db, a.flavor, snap["rows"] if snap else 0)
        except BaseException:
            for k in reversed(done):
                if old[k] is None:
                    (target / k).unlink()
                else:
                    atomic(target / k, old[k])
            raise
    return dict(result, state="upgraded", snapshot=snap)


def confirm_args(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true")
    g.add_argument("--dry-run", action="store_true")


def commands(sub):
    h = sub.add_parser("hub").add_subparsers(dest="action", required=True)
    b = h.add_parser("backup")
    b.add_argument("--db-path", type=Path, required=True)
    b.add_argument("--output", type=Path, required=True)
    confirm_args(b)
    u = h.add_parser("upgrade")
    u.add_argument("--target", type=Path, required=True)
    u.add_argument("--flavor", choices=("example","message-hub"), default="example")
    for k in ("db-path","token-file","credential-source","service-file"):
        u.add_argument("--"+k, type=Path)
    u.add_argument("--expected-sha256")
    u.add_argument("--current-sha256")
    g = u.add_mutually_exclusive_group()
    g.add_argument("--existing-token-env")
    g.add_argument("--existing-token-file", type=Path)
    confirm_args(u)
    p = sub.add_parser("skill").add_subparsers(dest="action", required=True).add_parser("upgrade")
    for k in ("package-file","install-root"):
        p.add_argument("--"+k, type=Path, required=True)
    p.add_argument("--expected-sha256", required=True)
    p.add_argument("--previous-package-file", type=Path)
    p.add_argument("--previous-sha256")
    confirm_args(p)

