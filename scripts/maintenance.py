"""Local, operator-confirmed maintenance. No command connects to a remote machine."""
import argparse
from contextlib import closing, contextmanager, ExitStack
import ctypes
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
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
BASE_FILES = {"SKILL.md", "assets/config.example.json", "assets/hub_server.py", "references/harness-adapters.md",
              "references/protocol.md", "scripts/bus.py", "scripts/claim.py", "scripts/enrollment.py",
              "scripts/transports.py", "tests/test_bus.py"}
LEGACY_11_FILES = BASE_FILES | {"scripts/maintenance.py"}
BASE_TREE = "cd3d3ddecc34315ca5f24523c7d96b14894d394e645c6a89eade818e96ab35a1"


PREVIOUS_TREES = {
    "bb4ceb75892d354c96f746509ebc6b32f80661586487c5ae8e693bc27dfe57bf",
    "9858396eb8f65155058a2f209a45f03ea32a846cc2c1e2e6ba8114cd358a9c7d",
    "9a8efe436324f4481cc98c827757354e1f955b5b43e98ac7bdc0d1e4766b0c30",
    "e57ac076a306a7be6b2aea160934e71ddbfe2f6acefa4a18a3c86b07f3fc8270",
    "710b9f0d7af42c49260d4bc4381d5f3ffbb3b2841f835afbc8cc16cb047c973b",
    "ada799f7a4334a3e9d9dc3bfa0adcd5006b5d632570b0b513fed5231b7b9dabc",
    "a712a16bf9dc7e57d36af5d8e5f479a0c8bccb1710496278e0754bce33e799fe",
    "4e9bd05854db68b04de8c918a79b45653cceefa0871ff3e50b1965333148dbed",
    "22e97ed8fa7efb11ebde9902083bcd53026fb7c97c11374e0266e49d913b4ae4",
    "2d543e4bb2190aa099805980fca4ef553126998859dc02adaafbe56867ffa6b9",
    "2fc9852e421adb0db6cc15466d3f7e2612e4c70c34b3c0c3734032288dc37f94",
    "cb6ad529632efea1f2e47b0072e2b8e834cc76316d305be18f751f45a7328210",
    "8c15c2a4faef65ea4cc4986fd843ea37ba3de1b4257068f84ade3b25a07047c0",
    "533f2041291714ddd1824a0499841550c5c815c65f227e4370b47f2f0a90e4f3",
    "90b4ff53bcb99d7bbcd9e55162e5c6635a488acd87be1157dd33f6a529acd779",
    "8e79885bb68dddd5fe5ccccb657d7437d6b0752d3e8363bdc4abde7580de54ab",
    "328afeca3a787a0cf7d116443c5af0eadbdbf22b5626c49080fd1c7b9dadb666",
    "1e3f78997e14a10d56bae2a13bda3ee2a5cf4a24b2239031412709fd73091939",
    "ee85d98968eaba00df03fe237ce4b5d15cdf4bc66ab679ec8407727bd57e493b",
    "27780e2a9c55c41d69159115fee145f29be142d158097516078cefcf5e04446f",
    "b4e03cff3641b518ca599e894f24f1ba1c23fd19956a8c126379734be3f564f3",
    "81220815f52deda5fc7353b526b80da62a61b0a4bf41ff8af34930240515b2d7",
    "4a8c5f4bf015e0c4645c72cafb3e9af0a9697870ed5dcb08cb60f9585b452798",
    "d4b0dca2f0e5a36667d01a41e0c4c7fa9c9b246801e960c885509daa51140de2",
    "0daa67316f3ee2c5afdb3028a53f22791b1aca85eb2aac035fe47ff442d7c152",
}


def stamp():
    return str(time.time_ns()) + "-" + uuid.uuid4().hex


def pid_exists(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x100000 | 0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5
    try:
        code = wintypes.DWORD()
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259
                    and kernel.WaitForSingleObject(handle, 0) == 258)
    finally:
        kernel.CloseHandle(handle)


def conversation_id(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and all(c.isalnum() or c in "-_." for c in value)


def watcher_status(state_dir, stale_seconds=90, binding=None):
    need(math.isfinite(stale_seconds) and stale_seconds > 0, "Choose a positive heartbeat age")
    try:
        path = plain(Path(state_dir) / "watcher.json")
        with path.open("rb") as src:
            raw = src.read(8193)
        need(len(raw) <= 8192, "Invalid heartbeat")
        data = json.loads(raw)
        pid, beat, start = data["pid"], data["heartbeat_at"], data["started_at"]
        need(type(pid) is int and 0 < pid <= 2147483647 and data["mode"] in ("watch", "daemon")
             and data["state"] in ("watching", "reconnecting")
             and all(type(n) in (int, float) and math.isfinite(n) for n in (beat, start, data["interval"]))
             and 0 < start <= beat and data["interval"] > 0 and type(data["failures"]) is int and data["failures"] >= 0
             and (data["conversation_id"] is None or conversation_id(data["conversation_id"])), "Invalid heartbeat")
        if binding is not None and data.get("station") != binding:
            return dict(alive=False, state="stopped", other_station=True)
        result = {key:data[key] for key in ("pid","mode","started_at","heartbeat_at","state","interval","failures","conversation_id")}
        result["process_alive"] = pid_exists(pid)
        result["alive"] = result["process_alive"] and 0 <= time.time() - beat <= stale_seconds
        if not result["alive"]:
            result["state"] = "stale"
        return result
    except FileNotFoundError:
        return dict(alive=False, state="stopped")
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return dict(alive=False, state="stale", unreadable=True)


def check_darwin_mount(path):
    """Check the local flag in Darwin's 64-bit BSD statfs result."""
    error = "Choose a local filesystem"
    need(ctypes.sizeof(ctypes.c_void_p) == 8, error)
    probe = path
    try:
        while True:
            try:
                probe.stat()
                break
            except FileNotFoundError:
                need(probe != probe.parent, error)
                probe = probe.parent
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        statfs = getattr(libc, "statfs$INODE64", None)
        if statfs is None:
            # The unsuffixed Intel symbol uses a different layout.
            need(os.uname().machine == "arm64", error)
            statfs = libc.statfs
        statfs.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
        statfs.restype = ctypes.c_int
        buf = ctypes.create_string_buffer(2168)
        need(statfs(os.fsencode(probe), buf) == 0, error)
    except (OSError, AttributeError) as exc:
        raise ValueError(error) from exc
    flags = int.from_bytes(buf[64:68], sys.byteorder)
    fs_type, nul_type, _ = buf[72:88].partition(b"\0")
    mount, nul_mount, _ = buf[88:1112].partition(b"\0")
    # Firmlinks can expose the same mount under a different visible path.
    need(flags & 0x1000 and fs_type and nul_type and all(32 <= c <= 126 for c in fs_type)
         and nul_mount and mount.startswith(b"/"), error)


def workspace_root(raw, *, missing=False):
    from pathlib import PureWindowsPath
    path = Path(raw).expanduser()
    need(path.is_absolute() and ".." not in path.parts and not PureWindowsPath(raw).drive.startswith("\\\\"),
         "Choose an absolute local directory without traversal")
    path = safe_local(path)
    need(path.resolve() == path, "Choose the canonical local workspace directory")
    home = Path.home().resolve()
    need(path != path.parent and path != home and path not in home.parents, "Choose a dedicated workspace directory")
    need(not any(part.startswith(".") for part in path.parts), "Private directories cannot be workspace roots")
    if os.name == "nt":
        protected = [Path(os.environ[k]) for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")
                     if os.environ.get(k)]
    else:
        protected = [Path("/") / n for n in ("etc","var","usr","bin","sbin","lib","lib64","boot","dev","proc","sys","run","root","System","Library","Applications","Volumes","net","private/etc")]
        if sys.platform.startswith("linux"):
            # The most specific mount owns the directory, including bind-mounted network filesystems.
            mounts = []
            for line in Path("/proc/self/mountinfo").read_text().splitlines():
                fields, filesystem = line.split(" - ", 1)
                mount = Path(fields.split()[4].replace(r"\040", " ").replace(r"\134", chr(92)))
                if path == mount or mount in path.parents:
                    mounts.append((len(mount.parts), filesystem.split()[0]))
            local_types = {"ext2","ext3","ext4","xfs","btrfs","zfs","tmpfs","overlay","f2fs","bcachefs",
                           "vfat","exfat","ntfs","ntfs3","ramfs","hfsplus","jfs","reiserfs","ubifs"}
            need(mounts and max(mounts,key=lambda item:item[0])[1] in local_types, "Choose a verified local filesystem")
        elif sys.platform == "darwin":
            check_darwin_mount(path)
    need(not any(path == base or base in path.parents for base in protected), "System directories cannot be authorized")
    need(path.is_dir() or missing and not path.exists() and path.parent.is_dir() and os.access(path.parent, os.W_OK | os.X_OK),
         "Workspace root must be a local directory with an existing writable parent")
    return path


def project_alias(value):
    import ntpath
    from pathlib import PureWindowsPath
    return claim.identifier(value) and not (ntpath.isreserved(value) if hasattr(ntpath, "isreserved")
                                            else PureWindowsPath(value).is_reserved())


def scoped_child(root, alias):
    """Validate a direct, visible project directory with its actual on-disk spelling."""
    need(project_alias(alias), "Invalid project alias")
    path = safe_local(root / alias)
    if not path.exists():
        return None
    resolved = workspace_root(path).resolve(strict=True)
    stat = path.stat()
    need(resolved.parent == root and not (getattr(stat, "st_file_attributes", 0) & 2
         or getattr(stat, "st_flags", 0) & 0x8000), "Invalid or hidden project directory")
    return resolved if resolved.name == alias else None


def workspace_candidates(roots):
    candidates = []
    for root in roots:
        if not root.exists():
            continue
        for child in root.iterdir():
            if not project_alias(child.name):
                continue
            try:
                path = scoped_child(root, child.name)
            except (ValueError, OSError):
                continue
            if path:
                candidates.append(dict(alias=child.name, workspace=str(path), root=str(root)))
    candidates.sort(key=lambda item: (item["alias"], item["root"]))
    return candidates[:200], len(candidates)


def workspace_suggest():
    home = Path.home()
    choices = []
    for candidate in (Path.cwd().parent, *(home / name for name in ("projects","workspace","workplace","code","src"))):
        try:
            folder = workspace_root(candidate)
            count = 0
            for child in folder.iterdir():
                if (not child.name.startswith(".") and child.is_dir() and not child.is_symlink()
                        and not getattr(child.lstat(),"st_file_attributes",0) & 1024):
                    count += 1
                    if count == 2:
                        choices.append({"path": str(folder), "description": "已有多个项目的本机目录"})
                        break
        except (ValueError, OSError):
            continue
        if choices:
            break
    spare = home / "agent-bus-workspaces"
    try:
        spare = workspace_root(spare, missing=True)
        if not choices or choices[0]["path"] != str(spare):
            choices.append({"path": str(spare), "description": "独立的项目工作区"})
    except (ValueError, OSError):
        pass
    return {"options": choices + [{"path": None, "description": "仅手动逐项登记"}],
            "default_workspace": str(spare),
            "prompt": f"选一个存放项目的根目录，后续任务会自动落到里面的对应工程；不选也没关系，我会在 {spare} 建个默认工作区兜底。"}


def authorized_action(project, payload, op, effects, policy):
    """Use only a locally registered action and target. The envelope selects neither instructions nor arguments."""
    target = op.get("target")
    instruction = op.get("instruction")
    if (not isinstance(target, str) or not target.strip() or not target.isprintable()
            or not isinstance(instruction, str) or not instruction.strip() or payload["kind"] != "task"
            or payload.get("artifact_ref") or project != payload["project"]):
        return None
    from bus import distinct_fields
    try:
        request = json.loads(payload["body"], object_pairs_hook=distinct_fields)
        if request != {"target": target}:
            return None
        if "outside-workspace" in effects:
            raw = Path(target)
            need(raw.is_absolute() and ".." not in raw.parts, "Expected an absolute local target")
            destination = safe_local(raw)
            need(not destination.is_file() or destination.stat().st_nlink == 1, "Use an unlinked target file")
            roots = [safe_local(p) for p in policy.get("outside_workspace_roots", [])]
            need(not roots or any(r == destination or r in destination.parents for r in roots),
                 "Target outside permitted directories")
    except (ValueError, OSError, RecursionError):
        return None
    return (instruction + "\nLocally authorized operation: " + payload["operation"] +
            ". Exact target: " + json.dumps(target, ensure_ascii=False) +
            ". Perform only this registered action. Additional changes require the operator's explicit instructions.")


def operation_instruction(name, policy=None):
    if name == "skill-upgrade":
        return ("Request project operator confirmation. Independently authenticate the coordinator and the exact "
                "envelope, artifact reference and audited ZIP digest. Only the locally approved running skill "
                "installation and its normal upgrade backup are in scope. Preserve station configuration, "
                "credentials and listeners. Other protected effects require separate authorization.")
    if name == "implement":
        policy = claim.LEGACY_SAFETY_POLICY if policy is None else policy
        opened = [k for k in claim.EFFECT_LABELS if policy[k] == "allow"]
        confirm = [k for k in claim.EFFECT_LABELS if policy[k] == "confirm"]
        limits = (" Locally pre-authorized under this station's safety_policy (no blocked pause needed when part of the task): " +
                  ", ".join(opened) + ".") if opened else ""
        if "outside-workspace" in opened and policy.get("outside_workspace_roots"):
            limits += " Restrict outside-workspace writes to: " + json.dumps(policy["outside_workspace_roots"], ensure_ascii=False) + "."
        if confirm:
            limits += " Stop and report blocked before: " + ", ".join(confirm) + "."
        else:
            limits += " All six safety effects are locally pre-authorized under safety_policy; still protect unrelated edits, data and host boundaries."
        return ("Implement approved routine code changes, refactoring, migration scripts, isolated tests, "
                "documentation and paired private Agent Relay delivery within the authorized workspace. "
                "This includes refactoring Git-tracked code, rewriting or shortening Markdown (including DECISION.MD), "
                "and cleaning temporary directories created by this task within its grant. Preserve unrelated edits and data. "
                "Use delete-data for irreversible deletion of user data, production databases or external assets/files, "
                "or unversioned deletion outside the authorized workspace. "
                "Versioned local edits, replacement with recoverable upgrade backups, non-destructive DB writes and "
                "incremental migrations are routine. Follow the station safety_policy below; protect unrelated edits, "
                "data and host boundaries." + limits)
    return "Perform read-only analysis, review and verification in the authorized workspace."


def validate_scope(s, cfg):
    need(isinstance(s, dict) and s.keys() == {"roots","default_root","allow_create","dispatch","senders","operations"},
         "Invalid workspace scope fields")
    roots = s["roots"]
    need(isinstance(roots, list) and all(isinstance(p,str) for p in roots), "Invalid workspace roots")
    paths = [workspace_root(p, missing=p == s["default_root"] and s["allow_create"] is True) for p in roots]
    need(len(paths) == len(set(paths)) and (s["default_root"] is None or s["default_root"] in roots)
         and (not s["allow_create"] or s["default_root"]), "Choose a default root within the authorized roots")
    need(type(s["allow_create"]) is bool and s["dispatch"] in ("manual","headed-auto"), "Invalid scope dispatch policy")
    senders, ops = s["senders"], s["operations"]
    need(isinstance(senders,list) and senders and set(senders) <= set(cfg["agents"]) | {"human"}, "Choose registered senders")
    from bus import RESERVED
    need(isinstance(ops,dict) and ops and all(claim.identifier(k) and k not in RESERVED and v == {"effect":"routine"}
         for k,v in ops.items()), "Choose routine operations")
    return paths


def workspace_scope(bus, a):
    def update(cfg):
        s = dict(cfg.get("workspace_scope", dict(roots=[], default_root=None, allow_create=True, dispatch="headed-auto",
                                                 senders=[bus.coordinator], operations={k: {"effect":"routine"}
                                                 for k in ("review", "implement")})))
        removed = {Path(v).expanduser() for v in a.remove_root}
        need(all(p.is_absolute() and ".." not in p.parts for p in removed), "Remove roots by their absolute registered path")
        roots = [p for p in s["roots"] if Path(p) not in removed]
        for raw in a.add_root:
            path = str(workspace_root(raw, missing=True))
            if path not in roots:
                roots.append(path)
        if "workspace_scope" not in cfg and not roots and not a.default_root and a.allow_create != "off":
            roots.append(str(workspace_root(Path.home() / "agent-bus-workspaces", missing=True)))
        s["roots"] = roots
        if a.default_root:
            s["default_root"] = str(workspace_root(a.default_root, missing=True))
        elif s["default_root"] not in roots:
            s["default_root"] = roots[0] if roots and "workspace_scope" not in cfg else None
        if a.allow_create:
            s["allow_create"] = a.allow_create == "on"
        if a.dispatch:
            s["dispatch"] = a.dispatch
        if a.sender:
            s["senders"] = a.sender
        if a.operation:
            s["operations"] = {k: {"effect":"routine"} for k in a.operation}
        paths = validate_scope(s, cfg)
        conflicts = []
        for alias, project in cfg["projects"].items():
            path = (bus.file.parent / project["workspace"]).resolve()
            creates = s["allow_create"] and s["dispatch"] == "headed-auto"
            if (any(root == path or root in path.parents for root in paths)
                    or alias == "_general" or project_alias(alias) and (creates or any((r / alias).is_dir() for r in paths))):
                conflicts.append(dict(alias=alias, workspace=str(path), dispatch=project["adapter"]["type"]))
        return s, conflicts
    if not a.apply:
        scope, conflicts = update(bus.cfg)
        return {"state":"preview", "workspace_scope":scope, "shadowed_projects":conflicts, "pruned":[]}
    with closing(bus.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        cfg = bus.bound_config()
        before = sha(claim.canonical(cfg))
        scope, conflicts = update(cfg)
        pruned = [item["alias"] for item in conflicts] if a.prune_conflicts else []
        result = {"workspace_scope":scope, "shadowed_projects":conflicts, "pruned":pruned}
        if scope == cfg.get("workspace_scope") and not pruned:
            return dict(result, state="unchanged")
        backup = bus.file.with_name(bus.file.name + ".bak." + stamp())
        atomic(backup, bus.file.read_bytes(), new=True, private=True)
        if scope["allow_create"]:
            target = Path(scope["default_root"])
            if not target.exists():
                create_child(target.parent, target.name)
        cfg["workspace_scope"] = scope
        for alias in pruned:
            del cfg["projects"][alias]
        bus.replace_config(cfg, before)
    return dict(result, state="applied", backup=str(backup))


def create_child(parent, name):
    """Anchor mkdir to a chain of plain directories through the operation."""
    need(Path(name).name == name and name not in ("", ".", ".."), "Invalid child directory")
    parent = safe_local(parent)
    with ExitStack() as held:
        if os.name != "nt":
            flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
            fd = os.open(parent.anchor, flags)
            held.callback(os.close, fd)
            for part in parent.parts[1:]:
                fd = os.open(part, flags, dir_fd=fd)
                held.callback(os.close, fd)
            os.mkdir(name, mode=0o700, dir_fd=fd)
        else:
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            acquire = kernel.CreateFileW
            acquire.argtypes = (wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE)
            acquire.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
            for part in (*reversed(parent.parents), parent):
                # Open the reparse point itself and deny delete/write sharing until mkdir completes.
                handle = acquire(str(part), 0x80, 1, None, 3, 0x02200000, None)
                if handle == ctypes.c_void_p(-1).value:
                    raise ctypes.WinError(ctypes.get_last_error())
                held.callback(kernel.CloseHandle, handle)
                safe_local(part)
            (parent / name).mkdir(mode=0o700)


def ensure_workspace_child(parent, name):
    try:
        create_child(parent, name)
    except FileExistsError:
        pass  # Another station may have just created the same authorized directory.
    return workspace_root(parent / name)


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
def lock(path, blocking=True):
    path = plain(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            if not blocking:
                raise ValueError("An active consumer owns the station watcher lock") from None
            raise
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


def upgrade_key_path(bus, cfg, raw):
    need(isinstance(raw, str) and raw and ".." not in Path(raw).parts, "Choose a private local upgrade key")
    path = plain(bus.file.parent / raw)
    transport = cfg["transport"]
    forbidden = [bus.file, bus.file.parent / "hub.token"]
    if transport.get("token_file"):
        forbidden.append(bus.file.parent / transport["token_file"])
    need(all(path != p.resolve() for p in forbidden), "Use a key dedicated to coordinator upgrades")
    roots = [bus.file.parent / p["workspace"] for p in cfg["projects"].values()]
    roots.extend(Path(p) for p in cfg.get("workspace_scope", {}).get("roots", []))
    roots.extend([ROOT, bus.file.parent / "upgrade-artifacts", bus.state])
    need(all(root.resolve() != path and root.resolve() not in path.parents for root in roots),
         "Keep the signing key outside project, skill, ledger and staging directories")
    return path


def upgrade_key(bus, cfg, raw):
    key = read_token(upgrade_key_path(bus, cfg, raw))
    need(lower_hex(key, 64), "Use a dedicated 256-bit hex signing key")
    transport = cfg["transport"]
    peer_keys = {bus.file.parent / "hub.token"}
    if transport.get("token_file"):
        peer_keys.add(bus.file.parent / transport["token_file"])
    others = [read_token(path) for path in peer_keys if path.exists()]
    others.append(os.environ.get(transport.get("token_env", "HUB_TOKEN"), ""))
    need(all(not hmac.compare_digest(key.encode(), other.encode()) for other in others),
         "Upgrade and transport keys must be independent")
    return key


def lower_hex(value, length):
    return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)


def fixed_install(raw):
    need(isinstance(raw, str) and Path(raw).is_absolute() and ".." not in Path(raw).parts,
         "Bind the absolute running skill directory")
    target = safe_local(raw)
    need(target.is_dir() and target == safe_local(ROOT) and target.name == "cg0x-agent-bus",
         "Installation must be the running skill directory")
    return target


def sign_upgrade(bus, a):
    need(bus.me == bus.coordinator and bus.role == "coordinator" and a.worker in bus.peers
         and a.worker not in (bus.me, "human"), "Select a registered worker at its coordinator")
    need(str(uuid.UUID(a.artifact_ref)) == a.artifact_ref and lower_hex(a.sha256, 64),
         "Choose a canonical Relay ID and the exact ZIP SHA-256")
    need(1 <= a.expires_in <= 86400, "Lifetime must be between one second and one day")
    now = int(time.time())
    key_file = a.key_file or ("upgrade-keys/" + a.worker + ".key")
    return claim.signed(upgrade_key(bus, bus.cfg, key_file), type="upgrade_attestation", version=1,
                        coordinator_id=bus.me, worker_id=a.worker, artifact_ref=a.artifact_ref,
                        sha256=a.sha256, issued_at=now, expires_at=now+a.expires_in, nonce=uuid.uuid4().hex)


def signed_grant(bus, row, fingerprint):
    from bus import distinct_fields
    payload = row["payload"]
    raw = payload["body"].strip()
    lines = raw.splitlines()
    if len(lines) >= 3 and lines[0] in ("```json", "```") and lines[-1] == "```":
        raw = "\n".join(lines[1:-1])
    doc = json.loads(raw, object_pairs_hook=distinct_fields)
    need(isinstance(doc, dict) and set(doc) == {"type", "version", "coordinator_id", "worker_id",
         "artifact_ref", "sha256", "issued_at", "expires_at", "nonce", "mac"}, "Invalid upgrade statement")
    need(doc["type"] == "upgrade_attestation" and type(doc["version"]) is int and doc["version"] == 1
         and doc["coordinator_id"] == bus.coordinator and doc["worker_id"] == bus.me
         and isinstance(doc["artifact_ref"], str) and str(uuid.UUID(doc["artifact_ref"])) == doc["artifact_ref"]
         and doc["artifact_ref"] == payload.get("artifact_ref"), "Invalid upgrade binding")
    issued, expires = doc["issued_at"], doc["expires_at"]
    need(type(issued) is int and type(expires) is int and issued <= time.time() <= expires
         and 1 <= expires-issued <= 86400, "Upgrade statement outside its validity window")
    mac = doc.pop("mac")
    need(lower_hex(mac, 64) and lower_hex(doc["sha256"], 64) and lower_hex(doc["nonce"], 32),
         "Invalid upgrade digest, nonce or MAC")
    key = upgrade_key(bus, bus.cfg, bus.cfg.get("coordinator_upgrade_key_file"))
    need(hmac.compare_digest(mac, claim.signing(key, doc)), "Upgrade signature did not verify")
    target = fixed_install(bus.cfg.get("coordinator_upgrade_install_dir"))
    with closing(bus.connect()) as conn:
        used = conn.execute("SELECT 1 FROM upgrade_nonces WHERE nonce=?", (doc["nonce"],)).fetchone()
    need(not used, "Upgrade nonce already reserved or consumed")
    grant = dict(artifact_ref=doc["artifact_ref"], sha256=doc["sha256"], nonce=doc["nonce"],
                 install_dir=str(target), envelope_sha256=fingerprint)
    archive = plain(bus.file.parent / "upgrade-artifacts" / (doc["artifact_ref"] + ".zip"))
    if not archive.exists():
        binding = bus.cfg.get("projects", {}).get("_general")
        if binding is None:
            mode = bus.cfg.get("workspace_scope", {}).get("dispatch", "headed-auto")
        else:
            mode = binding.get("adapter", {}).get("type", "manual") if binding.get("workspace_trusted") is True else "manual"
        script = ROOT.parent / "cg0x-agent-relay" / "scripts" / "relay.py"
        return "awaiting-artifact", dict(upgrade_signature_verified=True, expected_sha256=doc["sha256"],
                artifact_ref=doc["artifact_ref"], install_dir=str(target), destination=str(archive),
                dispatch=mode, pull_args=["pull", doc["artifact_ref"], str(archive)],
                paired_relay_available=script.is_file(),
                instruction="Pull this exact artifact from the paired private Relay to destination. "
                            "Check its digest, dispatch the same message again, then run doctor.")
    grant["installed_tree_sha256"] = tree_digest(tree(target))
    station_upgrade(bus.file.parent, grant, apply=False)
    return "station-upgrade", grant


def stage_signed_artifact(bus, row, detail):
    # This narrow transfer only runs the local paired client's pull verb, never an inbound command or package.
    script = plain(ROOT.parent / "cg0x-agent-relay" / "scripts" / "relay.py")
    need(script.is_file(), "Paired private Relay client required")
    dest = plain(Path(detail["destination"]))
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as directory:
        incoming = Path(directory) / "artifact.zip"
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(script), "pull",
                                 detail["artifact_ref"], str(incoming)], capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=60, check=True)
        receipt = json.loads(result.stdout)
        raw = claim.read_package(plain(incoming))
        need(isinstance(receipt, dict) and receipt.get("kind") == "skill" and
             receipt.get("id") == detail["artifact_ref"] and receipt.get("size") == len(raw)
             and receipt.get("sha256") == detail["expected_sha256"] == sha(raw), "Signed Relay artifact mismatch")
        enrollment.verify_manifest(claim.archive_files(raw))
        with closing(bus.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            decision, current = bus.upgrade_route(row)
            if decision == "station-upgrade" and current["sha256"] == detail["expected_sha256"]:
                return
            need(decision == "awaiting-artifact" and current == detail, "Signed transfer authorization changed")
            atomic(dest, raw, new=True)


def station_upgrade(config_dir, grant, apply):
    target = safe_local(ROOT)
    need(target.name == "cg0x-agent-bus" and grant["install_dir"] == str(target),
         "Confirm this station's active skill installation")
    artifact = str(uuid.UUID(grant["artifact_ref"]))
    need(artifact == grant["artifact_ref"], "Expected canonical Relay artifact ID")
    archive = config_dir / "upgrade-artifacts" / (artifact + ".zip")
    args = argparse.Namespace(package_file=archive, expected_sha256=grant["sha256"], install_root=target.parent,
                              apply=apply, previous_package_file=None, previous_sha256=None)
    return skill_upgrade(args, approved_base=grant["installed_tree_sha256"])


def skill_upgrade(a, *, approved_base=None):
    package = plain(a.package_file)
    raw = claim.read_package(package)
    need(sha(raw) == a.expected_sha256, "ZIP differs from external SHA-256")
    data = claim.archive_files(raw)
    if approved_base is None:
        need(tree_digest(data) == tree_digest(enrollment.audited_files()), "Run this upgrade using the independently verified candidate release")
    else:
        enrollment.verify_manifest(data)
    target = safe_local(a.install_root / "cg0x-agent-bus")
    need(package != target and target not in package.parents, "Keep the candidate ZIP outside the target")

    def inspect(at):
        old = tree(at)
        if approved_base is not None:
            need(old == data or set(old) == set(claim.FILES) and tree_digest(old) == approved_base,
                 "Installation differs from the approved base")
            return old
        valid = (not at.exists() or old == data or
                 set(old) == BASE_FILES and tree_digest(old) == BASE_TREE or
                 set(old) in (LEGACY_11_FILES, set(claim.FILES)) and tree_digest(old) in PREVIOUS_TREES)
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


def tunnel(bus, a):
    from transports import HttpHub
    import plistlib
    import shlex
    cfg = bus.cfg["transport"]
    need(cfg["type"] == "http-hub", "SSH forwarding requires an http-hub transport")
    host, port = claim.loopback_endpoint(cfg["url"])
    if a.action == "status":
        listening = claim.listening(host, port)
        ok = False
        reason = "No local listener; check the Hub or tunnel render"
        if listening:
            try:
                ok = HttpHub(cfg,bus.file.parent).health().get("ok") is True
                reason = "Hub health verified" if ok else "Hub health check failed"
            except (ValueError, OSError, RuntimeError, KeyError):
                reason = "Listener responded; verify Hub health, local credentials and tunnel render target"
        return dict(host=host, port=port, listening=listening, healthy=ok, diagnostic=reason)
    platform = a.platform
    if platform == "auto":
        platform = "windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux"
    argv = claim.ssh_argv(a, host, port if a.local_port is None else a.local_port, platform=platform, render=True)
    if platform == "windows":
        setup = ""
        if a.interface:
            setup = "$env:AGENT_BUS_SSH_INTERFACE = '" + a.interface + "'\n" + claim.WINDOWS_INTERFACE_QUERY + "\n"
        arguments = ",".join("$bindAddress" if word == "<LOCAL_INTERFACE_IPV4>" else "'" + word + "'" for word in argv[1:])
        command = setup + "$sshArgs = @(" + arguments + ")\n& ssh.exe @sshArgs"
        template = "while ($true) {\ntry {\n" + command + "\n} catch { Write-Warning $_ }\nStart-Sleep -Seconds 5\n}\n"
        register = ("$script = (Resolve-Path -LiteralPath './agent-bus-tunnel.ps1').Path\n"
                    "$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -File \"' + $script + '\"')\n"
                    "$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name\n"
                    "$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew\n"
                    "Register-ScheduledTask -TaskName 'Agent Bus SSH tunnel' -Action $action -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) -User $user -Settings $settings")
        return dict(platform=platform, argv=argv, command=command, filename="agent-bus-tunnel.ps1", template=template, register=register)
    if platform == "macos":
        label = "local.agent-bus.tunnel"
        template = plistlib.dumps(dict(Label=label, ProgramArguments=["/usr/bin/ssh",*argv[1:]],
                                       RunAtLoad=True, KeepAlive=True, ThrottleInterval=5)).decode()
        return dict(platform=platform, argv=argv, filename="~/Library/LaunchAgents/"+label+".plist", template=template,
                    register='launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/local.agent-bus.tunnel.plist"')
    template = ("[Unit]\nDescription=Agent Bus SSH forward\n[Service]\nExecStart=" + shlex.join(argv)
                + "\nRestart=always\nRestartSec=5\n[Install]\nWantedBy=default.target\n")
    return dict(platform=platform, argv=argv, filename="~/.config/systemd/user/agent-bus-tunnel.service", template=template,
                register="systemctl --user daemon-reload && systemctl --user enable --now agent-bus-tunnel.service")


def policy_command(bus, a):
    project = getattr(a, "project", None)

    def edit(cfg):
        need(project is None or project in cfg["projects"], "Unknown project alias")
        if a.cmd == "upgrade-policy":
            if a.allow is not None:
                cfg["allow_coordinator_skill_upgrade"] = a.allow == "on"
            if a.mode:
                cfg["coordinator_skill_upgrade_mode"] = a.mode
            if a.install_dir:
                cfg["coordinator_upgrade_install_dir"] = str(fixed_install(a.install_dir))
            if a.key_file:
                cfg["coordinator_upgrade_key_file"] = str(upgrade_key_path(bus, cfg, a.key_file))
            mode = cfg.get("coordinator_skill_upgrade_mode", "per-order-grant")
            raw = cfg.get("coordinator_upgrade_key_file")
            binding_change = bool(a.mode or a.key_file or a.install_dir or a.generate_key or a.allow == "on")
            if mode == "signed-coordinator" and binding_change:
                fixed_install(cfg.get("coordinator_upgrade_install_dir"))
            create = False
            if a.generate_key or a.key_file or (mode == "signed-coordinator" and binding_change):
                path = upgrade_key_path(bus, cfg, raw)
                create = a.generate_key and not path.exists()
                if not create:
                    upgrade_key(bus, cfg, raw)
            return dict(mode=mode, allow=cfg.get("allow_coordinator_skill_upgrade", False),
                        key_file=raw, install_dir=cfg.get("coordinator_upgrade_install_dir"), generate_key=create)
        target = cfg if project is None else cfg["projects"][project]
        if a.action == "set":
            allow, confirm = set(a.allow), set(a.confirm)
            need(not allow & confirm, "Conflicting allow and confirm values")
            need(not (a.reset_project and (not project or a.preset or allow or confirm or a.add_outside_root
                 or a.remove_outside_root or a.clear_outside_roots)), "Reset only one named project's overrides")
            if a.reset_project:
                target.pop("safety_policy", None)
            else:
                policy = dict(target.get("safety_policy", {}))
                if a.preset:
                    policy.update(claim.DEFAULT_SAFETY_POLICY if a.preset == "recommended" else claim.LEGACY_SAFETY_POLICY)
                policy.update(dict.fromkeys(allow, "allow"))
                policy.update(dict.fromkeys(confirm, "confirm"))
                if a.clear_outside_roots or a.add_outside_root or a.remove_outside_root:
                    inherited = claim.effective_policy(cfg, project).get("outside_workspace_roots", [])
                    roots = [] if a.clear_outside_roots else list(policy.get("outside_workspace_roots", inherited))
                    claim.checked_policy({"outside_workspace_roots": a.remove_outside_root + a.add_outside_root})
                    roots = [r for r in roots if Path(r) not in {Path(k) for k in a.remove_outside_root}]
                    for root in a.add_outside_root:
                        if Path(root) not in {Path(k) for k in roots}:
                            roots.append(root)
                    policy["outside_workspace_roots"] = roots
                if policy or "safety_policy" in target:
                    target["safety_policy"] = claim.checked_policy(policy)
        view = claim.safety_view(cfg, project)
        return dict(view, markdown_table=view["safety_policy_table"])

    def change():
        cfg = bus.bound_config()
        before = sha(claim.canonical(cfg))
        result = edit(cfg)
        if getattr(a, "action", None) == "show":
            return result
        if sha(claim.canonical(cfg)) == before and not result.get("generate_key"):
            return dict(result, state="unchanged")
        if not a.apply:
            return dict(result, state="preview")
        backup = bus.file.with_name(bus.file.name + ".bak." + stamp())
        atomic(backup, bus.file.read_bytes(), new=True, private=True)
        if result.get("generate_key"):
            ensure_token(upgrade_key_path(bus, cfg, result["key_file"]))
            upgrade_key(bus, cfg, result["key_file"])
        bus.replace_config(cfg, before)
        return dict(result, state="applied", backup=str(backup))
    if not getattr(a, "apply", False):
        return change()
    with closing(bus.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return change()


def commands(sub):
    safety = sub.add_parser("safety").add_subparsers(dest="action", required=True)
    safety.add_parser("show").add_argument("--project")
    setter = safety.add_parser("set")
    setter.add_argument("--project")
    setter.add_argument("--preset", choices=("recommended", "strict"))
    for option in ("allow", "confirm"):
        setter.add_argument("--" + option, choices=sorted(claim.EFFECT_LABELS), nargs="+", action="extend", default=[])
    for option in ("add-outside-root", "remove-outside-root"):
        setter.add_argument("--" + option, nargs="+", action="extend", default=[])
    setter.add_argument("--clear-outside-roots", action="store_true")
    setter.add_argument("--reset-project", action="store_true")
    upgrade = sub.add_parser("upgrade-policy")
    upgrade.add_argument("--allow", choices=("on", "off"))
    upgrade.add_argument("--mode", choices=("per-order-grant", "signed-coordinator"))
    upgrade.add_argument("--key-file")
    upgrade.add_argument("--install-dir")
    upgrade.add_argument("--generate-key", action="store_true")
    for parser in (setter, upgrade):
        confirm_args(parser)
    sign = sub.add_parser("upgrade-sign")
    sign.add_argument("--key-file")
    for option in ("worker", "artifact-ref", "sha256"):
        sign.add_argument("--" + option, required=True)
    sign.add_argument("--expires-in", type=int, default=3600)
    workspace = sub.add_parser("workspace").add_subparsers(dest="action", required=True)
    workspace.add_parser("suggest")
    scope = workspace.add_parser("scope")
    for field in ("add-root","remove-root","sender","operation"):
        scope.add_argument("--" + field, action="append", default=[])
    scope.add_argument("--default-root")
    scope.add_argument("--allow-create", choices=("on","off"))
    scope.add_argument("--dispatch", choices=("headed-auto","manual"))
    scope.add_argument("--prune-conflicts", action="store_true")
    confirm_args(scope)
    tunnels = sub.add_parser("tunnel").add_subparsers(dest="action", required=True)
    tunnels.add_parser("status")
    render = tunnels.add_parser("render", allow_abbrev=False)
    claim.ssh_args(render)
    render.add_argument("--local-port", type=int)
    render.add_argument("--platform", choices=("auto","windows","macos","linux"), default="auto")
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

