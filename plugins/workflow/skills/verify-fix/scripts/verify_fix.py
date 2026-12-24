#!/usr/bin/env python3
"""/workflow:verify-fix 도우미 — 전용 시뮬레이터에서 수정 전·후 앱에 같은 시나리오를 돌리고 정해진 표로 판정한다.

표준 라이브러리만 쓴다. 기기 잠금과 화면 읽기는 design-review의 design_review.py를 가져다 쓴다(AXe 2.3.0 이상 필요).

사용:
  verify_fix.py check
  verify_fix.py sim ensure [--device=<기종>]        전용 시뮬레이터 UDID (없으면 만든다)
  verify_fix.py sim delete                          이 도구가 만든 시뮬레이터만 지운다
  verify_fix.py rundir <저장소 이름>
  verify_fix.py begin <실행 폴더> <UDID>            기기를 잡고 켠다
  verify_fix.py code <실행 폴더> [--repo=<경로>] [--base=<커밋>] [--new]
                                                    수정 전 코드를 worktree로 꺼내고 지금 코드를 기록
  verify_fix.py app <실행 폴더> <before|after> <앱.app>
  verify_fix.py from <새 실행 폴더> <옛 실행 폴더>   시나리오와 수정 전 앱을 옮긴다
  verify_fix.py open <실행 폴더> <before|after> [--posture=closed|open]
                                                    앱을 새로 깔고 띄운다(시나리오를 쓰기 전 살펴보기)
  verify_fix.py scenario <실행 폴더>                 시나리오 형식 검사
  verify_fix.py try <실행 폴더> [--claim=<ID>] [--side=before|after]
                                                    한 번만 돌려 본다. 판정에 쓰지 않는다
  verify_fix.py run <실행 폴더> [--new|--no-before]  양쪽을 두 번씩 돌린다
  verify_fix.py look <실행 폴더> <키> <yes|no|unsure> <이유>
  verify_fix.py verdict <실행 폴더>
  verify_fix.py finish <실행 폴더>                   기기를 놓고 worktree·빌드 폴더를 지운다

종료 코드: 0 성공(verdict는 모두 확인됨) · 1 실패(verdict는 실패 판정 있음) · 2 인자·시나리오 오류
          · 3 verdict에서 확인 못 한 것이 있음 · 4 기기 없음 · 5 쓸 수 있는 AXe 없음 · 6 기기 잠김(또는 같은 실행 폴더로 다른 명령이 도는 중)
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "design-review/scripts"))
import design_review as dr  # noqa: E402

DRError = dr.DRError
ROOT_DEFAULT = Path.home() / ".local/state/dev-workflow-kit/verify-fix"
SIM_NAME = "dwk-verify"
SIDES = ("before", "after")
SIDE_KO = {"before": "수정 전", "after": "수정 후"}
REPEAT = 2
WAIT = 10        # 요소를 기다리는 기본 시간(초)
CRASH_WATCH = 4  # 꺼짐을 확인하는 항목에서 조작 뒤 지켜보는 시간(초)
READY_WAIT = 180  # 켠 뒤 화면이 읽힐 때까지 기다리는 시간(초)
FROZEN_WAIT = 8  # 빈 화면이 이만큼 이어지면 앱이 멈춘 것으로 본다(초)
MAX_PAGES = 30
POSTURES = {"closed": ("닫힘", "primary", 0), "open": ("펼침", "primary-1", 180)}  # iPhone Duo의 자세: 이름, 켜지는 화면, 경첩 각도
OK, WARN, FAIL = "ok", "warn", "fail"
MARK = {OK: "✅", WARN: "⚠️", FAIL: "❌"}


class Blocked(Exception):
    """확인할 곳까지 가지 못함. 실패가 아니라 '확인 못 함'이다."""


class Unreadable(Blocked):
    """화면 자체를 읽지 못함. 앱이 아니라 시뮬레이터 문제다. app_ok면 앱의 화면은 읽혔으므로 앱이 멈춘 것인지 따지지 않는다."""

    def __init__(self, msg: str, app_ok: bool = False):
        super().__init__(msg)
        self.app_ok = app_ok


class Crashed(Exception):
    pass


class Frozen(Exception):
    pass


def root() -> Path:
    return Path(os.environ.get("VF_STATE_DIR") or ROOT_DEFAULT).expanduser()


def sleep(sec: float) -> None:
    time.sleep(sec)


def clock() -> float:
    return time.monotonic()


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except ValueError as e:
        raise DRError(f"JSON을 읽지 못했습니다: {path}: {e}", 2) from e


def write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    os.replace(tmp, path)


def run_path(p: str) -> Path:
    """`rundir`가 만든 폴더만 받는다. 아래의 build·apps를 지우므로, 다른 폴더(빈 인자면 현재 폴더)를 받으면 사용자의 것을 지운다."""
    path = Path(p).expanduser().resolve() if p.strip() else None
    if not path or path.parent.parent != root().resolve() or not re.fullmatch(r"\d{8}-\d{4}(-\d+)?", path.name) or not path.is_dir():
        raise DRError(f"`rundir`가 만든 실행 폴더가 아닙니다: {p!r}", 2)
    return path


@contextlib.contextmanager
def only_one(run: Path):
    """같은 실행 폴더로 두 명령이 함께 돌면 서로의 앱을 지운다. 프로세스가 죽으면 저절로 풀린다."""
    with open(run / ".busy", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise DRError(f"이 실행 폴더로 다른 명령이 돌고 있습니다: {run}", 6) from e
        yield


# ---------------------------------------------------------------- 전용 시뮬레이터

def sims_file() -> Path:
    return root() / "sim.json"


def own_sims() -> dict[str, dict]:
    return (read_json(sims_file(), {}) or {}).get("sims", {})


def require_own(udid: str) -> None:
    """앱과 키체인을 지우므로, 이 도구가 만든 기기가 아니면 아무것도 하지 않는다."""
    if udid not in own_sims():
        raise DRError(f"이 도구가 만든 시뮬레이터가 아닙니다: {udid} — `sim ensure`가 알려 준 기기만 씁니다", 2)


def _pick_type(types: list[dict], want: str | None) -> dict | None:
    if want:
        return next((t for t in types if t["name"] == want), None)

    def rank(t):
        m = re.fullmatch(r"iPhone (\d+)( Pro)?", t["name"])
        return (int(m.group(1)), bool(m.group(2))) if m else (0, False)

    phones = [t for t in types if rank(t)[0]]  # 접이식·Max·e는 고르지 않는다
    return max(phones, key=rank) if phones else None


def sim_ensure(want: str | None) -> tuple[str, bool]:
    sims = own_sims()
    alive = {d["udid"]: d for d in dr.list_devices()}
    for udid, rec in sims.items():
        if udid in alive and (rec["type"] == want if want else not alive[udid].get("foldable")):  # 접이식은 기종을 정했을 때만 쓴다
            return udid, False
    runtimes = json.loads(dr.simctl("list", "runtimes", "available", "-j").stdout)["runtimes"]
    ios = [r for r in runtimes if r.get("platform", "iOS") == "iOS" and ".iOS-" in r["identifier"]]
    ios.sort(key=lambda r: [int(x) for x in r["version"].split(".")], reverse=True)
    for rt in ios:
        t = _pick_type(rt.get("supportedDeviceTypes", []), want)
        if t:
            break
    else:
        raise DRError(f"만들 수 있는 기종을 찾지 못했습니다: {want or 'iPhone'} (iOS 런타임이 설치돼 있는지 확인하세요)", 4)
    udid = dr.simctl("create", SIM_NAME, t["identifier"], rt["identifier"]).stdout.strip()
    sims = {u: r for u, r in sims.items() if u in alive}
    sims[udid] = {"type": t["name"], "runtime": rt["version"]}
    root().mkdir(parents=True, exist_ok=True)
    write_json(sims_file(), {"sims": sims})
    return udid, True


def sim_delete() -> list[str]:
    sims, gone = own_sims(), []
    alive = {d["udid"] for d in dr.list_devices()}
    for udid in list(sims):
        if udid in alive:
            dr.acquire_lock(udid)  # 다른 실행이 쓰는 중이면 여기서 멈춘다
            try:
                dr.simctl("shutdown", udid, check=False)
                dr.simctl("delete", udid)
            finally:
                dr.release_lock(udid)
        del sims[udid]
        write_json(sims_file(), {"sims": sims})
        gone.append(udid)
    return gone


def begin(run: Path, udid: str) -> None:
    require_own(udid)
    dr.axe_require()
    dr.state_save(run, [udid])
    write_json(run / "sim.json", {"udid": udid})
    for again in (False, True):
        if again:
            dr.simctl("shutdown", udid, check=False)
        dr.simctl("boot", udid, check=False)
        dr.simctl("bootstatus", udid, "-b", timeout=600)
        if screen_ready(udid) and (not is_duo(udid) or hinge_ready(udid)):
            return
    raise DRError("켰지만 화면을 읽지 못합니다 — Mac이 바쁘면 잠시 뒤 다시 하거나, `finish` 뒤 `sim delete`로 새로 만드세요")


def screen_ready(udid: str) -> bool:
    """부팅이 끝났다고 해도 화면 읽기는 몇 분 동안 시간 초과로 실패할 수 있다(2026-12-24 실측)."""
    end = clock() + READY_WAIT
    while True:
        try:
            dr.ui_elements(udid)
            return True
        except DRError:
            if clock() >= end:
                return False
            sleep(3)


def hinge_ready(udid: str) -> bool:
    """Duo는 막 켠 뒤 화면 정보를 읽을 수 없을 때 경첩을 움직이면, 펴도 안쪽 화면이 켜지지 않는 채로 남는다(2026-12-24 실측).
    읽힐 때까지 기다린 뒤 한 번 폈다 닫아 본다. 멈춰 있어도 완전히 닫았다 펴면 풀린다."""
    end = clock() + 60
    while dr._axe_active(udid) is None and clock() < end:
        sleep(1)
    for _ in range(3):
        try:
            for degrees, display in ((180, "primary-1"), (0, "primary")):
                dr._axe_hinge(udid, degrees, display)
            return True
        except DRError:
            with contextlib.suppress(DRError):
                dr.axe(udid, "hinge", "set", "0")
    return False


def run_udid(run: Path) -> str:
    rec = read_json(run / "sim.json")
    if not rec:
        raise DRError("기기를 잡지 않았습니다 — 먼저 `begin`", 2)
    require_own(rec["udid"])
    dr._own_device(run, rec["udid"])
    return rec["udid"]


def is_duo(udid: str) -> bool:
    return any(d["udid"] == udid and d.get("foldable") for d in dr.list_devices())


# ---------------------------------------------------------------- 코드·앱

def git(repo: str | Path, *args: str, check: bool = True, timeout: float = 120) -> str:
    return dr.run_cmd(["git", "-C", str(repo), *args], check=check, timeout=timeout).stdout.strip()


def git_raw(repo: str | Path, *args: str) -> bytes:
    """글자로 바꾸지 않은 출력. 코드에는 UTF-8이 아닌 파일이 있을 수 있다."""
    try:
        cp = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=120)
    except subprocess.TimeoutExpired as e:
        raise DRError(f"시간 초과: git {args[0]}") from e
    if cp.returncode != 0:
        raise DRError(f"git {args[0]} 실패: {cp.stderr.decode(errors='replace').strip()[:300]}")
    return cp.stdout


def code_hash(repo: str | Path) -> str:
    """커밋 + 커밋 안 한 변경 + 추적 안 한 파일(submodule 안도). 빌드한 뒤 코드가 바뀌었는지 보는 데 쓴다."""
    h = hashlib.sha256()
    h.update(git_raw(repo, "rev-parse", "HEAD"))
    h.update(git_raw(repo, "diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv"))
    for raw in sorted(filter(None, git_raw(repo, "ls-files", "-o", "--exclude-standard", "-z").split(b"\0"))):
        p = Path(repo) / os.fsdecode(raw)
        h.update(raw)
        if p.is_symlink():
            h.update(os.fsencode(os.readlink(p)))
        elif p.is_file():
            h.update(p.read_bytes())
    for line in git_raw(repo, "ls-files", "-s", "-z").split(b"\0"):
        if line.startswith(b"160000 "):  # diff에는 submodule이 바뀌었다는 것만 나온다
            sub = Path(repo) / os.fsdecode(line.split(b"\t", 1)[1])
            if (sub / ".git").exists():
                h.update(code_hash(sub).encode())
    return h.hexdigest()


def code_begin(run: Path, repo: str, base: str | None, new: bool) -> dict:
    top = git(repo, "rev-parse", "--show-toplevel")
    rec = {"repo": top, "head": git(top, "rev-parse", "HEAD"), "code": code_hash(top)}
    src = run / "before-src"
    if src.exists():
        raise DRError(f"수정 전 코드가 이미 있습니다: {src} — 새로 하려면 `rundir`부터", 2)
    if not new:
        if base:
            rec["base"] = git(top, "rev-parse", "--verify", f"{base}^{{commit}}")
        else:
            default = git(top, "rev-parse", "--abbrev-ref", "origin/HEAD", check=False)
            if not default or default == "origin/HEAD":
                raise DRError("기본 브랜치를 알 수 없습니다 — --base=<커밋>을 주세요", 2)
            rec["base"] = git(top, "merge-base", "HEAD", default)
        dirty = git(top, "status", "--porcelain")
        same = not git(top, "diff", "--name-only", rec["base"], "HEAD")
        if same and not dirty:
            raise DRError("수정 전과 지금 코드가 같습니다 — 확인할 변경이 없습니다(--base를 확인하세요)", 2)
        rec["before_src"] = str(src)
    write_json(run / "code.json", rec)  # 꺼내다 멈춰도 finish가 어느 저장소의 worktree인지 알 수 있게 먼저 적는다
    if not new:
        git(top, "worktree", "add", "--detach", rec["before_src"], rec["base"], timeout=1800)
    return rec


def tree_hash(app: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(app.rglob("*")):
        rel = p.relative_to(app).as_posix()
        if p.is_symlink():
            h.update(f"{rel}\0L{os.readlink(p)}\0".encode())
        elif p.is_file():
            h.update(f"{rel}\0F".encode() + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def app_info(app: Path) -> dict:
    try:
        with open(app / "Info.plist", "rb") as f:
            info = plistlib.load(f)
        rec = {"bundle": info["CFBundleIdentifier"], "exe": info["CFBundleExecutable"]}
    except (OSError, KeyError, plistlib.InvalidFileException) as e:
        raise DRError(f"iOS 앱이 아닙니다: {app} ({e})", 2) from e
    if "iPhoneSimulator" not in info.get("CFBundleSupportedPlatforms", ["iPhoneSimulator"]):
        raise DRError(f"시뮬레이터용 빌드가 아닙니다: {app}", 2)
    return rec


def app_add(run: Path, side: str, src: Path) -> dict:
    code = read_json(run / "code.json")
    if side == "after" and not code:
        raise DRError("빌드한 코드의 기록이 없습니다 — 먼저 `code`", 2)
    src = src.expanduser().resolve()
    info = app_info(src)
    dest = run / "apps" / side
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    out = dest / src.name
    shutil.copytree(src, out, symlinks=True)
    info.update(path=str(out.relative_to(run)), hash=tree_hash(out))
    apps = read_json(run / "apps.json", {})
    other = apps.get("after" if side == "before" else "before")
    if other and other["hash"] == info["hash"]:
        shutil.rmtree(dest)
        raise DRError("수정 전 앱과 수정 후 앱이 똑같습니다 — 수정이 앱에 들어가지 않았습니다(scheme·빌드 폴더를 확인하세요)")
    if side == "after":
        info["code"] = code["code"]
    apps[side] = info
    write_json(run / "apps.json", apps)
    return info


def carry_over(new: Path, old: Path) -> list[str]:
    """--from: 옛 실행의 시나리오와 수정 전 앱을 새 실행 폴더로 옮긴다. 결과는 옮기지 않는다(양쪽을 다시 돌린다)."""
    if not (old / "scenario.json").exists():
        raise DRError(f"시나리오가 없습니다: {old}", 2)
    shutil.copy2(old / "scenario.json", new / "scenario.json")
    done = ["시나리오"]
    rec = read_json(old / "apps.json", {}).get("before")
    if rec and (old / rec["path"]).is_dir():
        app_add(new, "before", old / rec["path"])
        done.append("수정 전 앱")
    return done


# ---------------------------------------------------------------- 시나리오 형식

TARGET_KEYS = {"id", "label", "label_contains", "type"}
STEP_KINDS = {"fold", "tap", "type", "scroll", "openurl", "relaunch", "wait"}
CHECK_KINDS = {"exists", "absent", "value", "count", "enabled", "alive", "look"}


def bad(where: str, why: str) -> DRError:
    return DRError(f"시나리오 오류 — {where}: {why}", 2)


def _keys(obj, allowed: set[str], where: str) -> None:
    if not isinstance(obj, dict):
        raise bad(where, "객체({})여야 합니다")
    extra = set(obj) - allowed
    if extra:
        raise bad(where, f"모르는 키: {', '.join(sorted(extra))}")


def check_target(t, where: str) -> None:
    if isinstance(t, str) and t:
        return
    _keys(t, TARGET_KEYS, where)
    if sum(k in t for k in ("id", "label", "label_contains")) != 1:
        raise bad(where, "id, label, label_contains 중 하나만 씁니다")
    if not all(isinstance(v, str) and v for v in t.values()):
        raise bad(where, "값은 빈 문자열이 아닌 글자여야 합니다")


def check_step(s, where: str) -> None:
    _keys(s, STEP_KINDS | {"expect"}, where)
    kinds = STEP_KINDS & set(s)
    if len(kinds) != 1:
        raise bad(where, f"조작은 하나만 적습니다({', '.join(sorted(STEP_KINDS))})")
    kind = kinds.pop()
    v = s[kind]
    if "expect" in s:
        check_target(s["expect"], f"{where}.expect")
    if kind == "tap":
        check_target(v, f"{where}.tap")
    elif kind == "type":
        _keys(v, {"text", "into"}, f"{where}.type")
        if not isinstance(v.get("text"), str) or not v["text"]:
            raise bad(where, "type.text가 필요합니다")
        check_target(v.get("into"), f"{where}.type.into")
    elif kind == "scroll":
        _keys(v, {"to", "to_end", "direction", "inside"}, f"{where}.scroll")
        if ("to" in v) == ("to_end" in v):
            raise bad(where, "scroll은 to와 to_end 중 하나가 필요합니다")
        if "to" in v:
            check_target(v["to"], f"{where}.scroll.to")
        if v.get("direction", "down") not in ("down", "up", "left", "right"):
            raise bad(where, "direction은 down(아래 내용 보기), up, left, right입니다")
    elif kind == "openurl":
        if not isinstance(v, str) or ":" not in v:
            raise bad(where, "openurl은 주소여야 합니다")
    elif kind == "relaunch":
        if v is not True:
            raise bad(where, "relaunch는 true입니다")
    elif kind == "fold":
        if not isinstance(v, str) or v not in POSTURES:
            raise bad(where, f"fold는 {', '.join(POSTURES)} 중 하나입니다")
    elif kind == "wait":
        check_target(v, f"{where}.wait")


def check_check(c, where: str) -> str:
    _keys(c, CHECK_KINDS | {"equals"}, where)
    kinds = CHECK_KINDS & set(c)
    if len(kinds) != 1:
        raise bad(where, f"확인은 하나만 적습니다({', '.join(sorted(CHECK_KINDS))})")
    kind = kinds.pop()
    v = c[kind]
    if kind in ("exists", "absent", "value", "count", "enabled"):
        check_target(v, f"{where}.{kind}")
    want = {"value": str, "count": int, "enabled": bool}.get(kind)
    if want:
        if type(c.get("equals")) is not want:
            raise bad(where, f"{kind}에는 equals({want.__name__})가 필요합니다")
    elif "equals" in c:
        raise bad(where, f"{kind}에는 equals를 쓰지 않습니다")
    if kind == "alive" and not isinstance(v, bool):
        raise bad(where, "alive는 true나 false입니다")
    if kind == "look" and (not isinstance(v, str) or not v.strip()):
        raise bad(where, "look에는 예·아니요로 답할 수 있는 질문을 적습니다")
    return kind


def areas(c: dict) -> list:
    """끝까지 훑을 목록의 식별자들. 적지 않았으면 화면 가운데를 민다(None)."""
    v = c.get("scroll_inside")
    return v if isinstance(v, list) else [v]


def crash_claim(c: dict) -> bool:
    return any("alive" in x for x in c.get("symptom", []) + c["expected"])


def crash_at(c: dict) -> int:
    v = c.get("crash_at", len(c["steps"]))
    return 0 if v == "launch" else v


def check_scenario(sc) -> dict:
    _keys(sc, {"launch", "claims"}, "맨 위")
    launch = sc.get("launch", {})
    _keys(launch, {"args", "env"}, "launch")
    if not all(isinstance(a, str) for a in launch.get("args", [])):
        raise bad("launch.args", "글자 목록이어야 합니다")
    if not all(isinstance(v, str) for v in launch.get("env", {}).values()):
        raise bad("launch.env", "값은 글자여야 합니다")
    claims = sc.get("claims")
    if not isinstance(claims, list) or not claims:
        raise bad("claims", "항목이 하나 이상 필요합니다")
    seen = set()
    for i, c in enumerate(claims):
        w = f"claims[{i}]"
        _keys(c, {"id", "text", "kind", "steps", "on_screen", "symptom", "expected", "scan", "scroll_inside", "crash_at", "postures"}, w)
        cid = c.get("id")
        if not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", cid):
            raise bad(w, "id는 영문·숫자 20자 이하입니다")
        w = cid
        if cid.lower() in seen:
            raise bad(w, "id가 겹칩니다")
        seen.add(cid.lower())
        if not c.get("text"):
            raise bad(w, "text(확인할 내용)가 필요합니다")
        if c.get("kind", "fix") not in ("fix", "around"):
            raise bad(w, "kind는 fix(고친 것)나 around(주변 동작)입니다")
        if not isinstance(c.get("steps"), list):
            raise bad(w, "steps 목록이 필요합니다(없으면 [])")
        for j, s in enumerate(c["steps"], 1):
            check_step(s, f"{w}.steps[{j}]")
        if "on_screen" not in c:
            raise bad(w, "on_screen이 필요합니다 — 엉뚱한 화면에서는 무엇이든 '없음'이 됩니다")
        check_target(c["on_screen"], f"{w}.on_screen")
        if not isinstance(c.get("expected"), list) or not c["expected"]:
            raise bad(w, "expected가 필요합니다")
        kinds = [check_check(x, f"{w}.expected") for x in c["expected"]]
        if "alive" in kinds and any(x.get("alive") is False for x in c["expected"]):
            raise bad(w, "expected에 alive: false는 쓰지 않습니다")
        if c.get("kind") == "around":
            if "symptom" in c:
                raise bad(w, "주변 동작(around)에는 symptom을 적지 않습니다")
        elif "symptom" in c:
            if not isinstance(c["symptom"], list) or not c["symptom"]:
                raise bad(w, "symptom이 비었습니다")
            for x in c["symptom"]:
                check_check(x, f"{w}.symptom")
            alive = [x for x in c["symptom"] if "alive" in x]
            if alive and (len(c["symptom"]) != 1 or alive[0]["alive"] is not False):
                raise bad(w, "앱이 꺼지는 증상은 symptom에 alive: false 하나만 적습니다")
            if c["symptom"] == c["expected"]:
                raise bad(w, "symptom과 expected가 같습니다")
        at = c.get("crash_at", "launch")
        if at != "launch" and (type(at) is not int or not 1 <= at <= len(c["steps"])):
            raise bad(w, 'crash_at은 "launch"나 steps의 번호(1부터)입니다')
        if "scan" in c and not isinstance(c["scan"], bool):
            raise bad(w, "scan은 true나 false입니다")
        check_postures(c, w)
        if "scroll_inside" in c:
            names = areas(c)
            if not names or not all(isinstance(x, str) and x for x in names) or len(set(names)) != len(names):
                raise bad(w, "scroll_inside는 목록의 식별자나 서로 다른 식별자들의 목록입니다")
    return sc


def check_postures(c: dict, w: str) -> None:
    folds = [s["fold"] for s in c["steps"] if "fold" in s]
    if "postures" not in c:
        if folds:
            raise bad(w, "fold를 쓰려면 postures에 시작할 자세를 적습니다")
        return
    v = c["postures"]
    if not isinstance(v, list) or not v or any(not isinstance(x, str) or x not in POSTURES for x in v) or len(set(v)) != len(v):
        raise bad(w, f"postures는 시작할 자세의 목록입니다({', '.join(POSTURES)})")
    for start in v:
        for now, to in zip([start, *folds], folds):
            if now == to:
                raise bad(w, f"{POSTURES[start][0]}에서 시작하면 이미 {POSTURES[to][0]}인데 또 fold합니다 — 자세마다 항목을 나누세요")


def check_device(sc: dict, duo: bool) -> None:
    """자세는 Duo에서만, Duo에서는 꼭 적는다. 기본 자세를 두면 보지 않은 자세도 본 것으로 읽힌다."""
    for c in sc["claims"]:
        if duo and "postures" not in c:
            raise bad(c["id"], '이 기기는 iPhone Duo입니다 — 시작할 자세를 적으세요: "postures": ["closed", "open"]')
        if not duo and "postures" in c:
            raise bad(c["id"], 'postures는 iPhone Duo에서만 씁니다 — `sim ensure --device="iPhone Duo"`로 받은 기기로 돌리세요')


def cases(c: dict) -> list[dict]:
    """시작 자세마다 하나씩 나눈 항목. Duo가 아니면 그대로 하나다."""
    return [{**c, "posture": p} for p in c["postures"]] if "postures" in c else [c]


def name_of(c: dict) -> str:
    return f"{c['id']}@{c['posture']}" if "posture" in c else c["id"]


def posture_ko(c: dict) -> str:
    return " → ".join(POSTURES[p][0] for p in [c["posture"], *(s["fold"] for s in c["steps"] if "fold" in s)]) if "posture" in c else "-"


def load_scenario(run: Path) -> dict:
    sc = read_json(run / "scenario.json")
    if sc is None:
        raise DRError(f"시나리오가 없습니다: {run / 'scenario.json'}", 2)
    return check_scenario(sc)


def scenario_hash(sc: dict) -> str:
    return hashlib.sha256(json.dumps(sc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def need_symptom(sc: dict, mode: str) -> None:
    if mode != "fix":
        return
    fixes = [c for c in sc["claims"] if c.get("kind", "fix") == "fix"]
    if not fixes:
        raise bad("claims", "고친 것(kind: fix) 항목이 없습니다")
    for c in fixes:
        if "symptom" not in c:
            raise bad(c["id"], "symptom이 필요합니다 — 주변 동작이면 kind: around, 새 기능이면 run --new")


# ---------------------------------------------------------------- 요소 찾기와 확인 (순수 함수)

def show(t) -> str:
    if isinstance(t, str):
        return f"'{t}'"
    k = next(k for k in ("id", "label", "label_contains") if k in t)
    return f"'{t[k]}'" + (f"({t['type']})" if "type" in t else "")


def find(els: list[dict], t) -> list[dict]:
    if isinstance(t, str):
        return [e for e in els if t in (e["id"], e["label"])]
    out = []
    for e in els:
        if "type" in t and e["type"] != t["type"]:
            continue
        if ("id" in t and e["id"] == t["id"]) or ("label" in t and e["label"] == t["label"]) \
                or ("label_contains" in t and t["label_contains"] in e["label"]):
            out.append(e)
    return out


def is_frozen(els: list[dict]) -> bool:
    """앱이 멈추면 크기가 0인 Application 하나만 온다(2026-12-23 실측)."""
    return all(e["type"] == "Application" and not any(e["frame"][2:]) for e in els)


def _key(e: dict) -> tuple:
    return e["type"], e["id"], e["label"], e["value"]


def _ys(els: list[dict]) -> dict[tuple, float]:
    """한 화면에 하나만 있는 요소의 세로 위치."""
    n = Counter(map(_key, els))
    return {_key(e): e["frame"][1] for e in els if n[_key(e)] == 1}


def shift(a: list[dict], b: list[dict]) -> float | None:
    """민 뒤 내용이 움직인 거리. 두 화면이 이어졌다고 할 수 없으면 None.
    함께 있는 요소가 움직였어도 새 요소가 앞 화면에서 이미 보였어야 할 자리에 있으면, 제목만 접히고 줄은 건너뛴 것이다."""
    ya, yb = _ys(a), _ys(b)
    both = ya.keys() & yb.keys()
    moved = Counter(round(yb[k] - ya[k]) for k in both if abs(yb[k] - ya[k]) > 1)
    old = [y for k, y in ya.items() if k not in both or abs(yb[k] - y) > 1]
    for by in sorted(moved, key=lambda d: (-moved[d], -abs(d))):  # 접히는 제목과 줄이 따로 움직일 수 있어 거리마다 본다
        new = [y - by for k, y in yb.items() if k not in both]
        inside = [y for y in new if (y < max(old) - 2 if by < 0 else y > min(old) + 2)]
        if not inside or len(inside) < moved[by] >= 3:  # 여러 줄이 함께 움직였으면 새로 뜬 버튼·제목 한둘은 봐준다
            return by
    return None


def _spots(els: list[dict]) -> set:
    return {(_key(e), round(e["frame"][1])) for e in els}


def in_place(pages: list[list[dict]], cur: list[dict]) -> bool:
    """스크롤되지 않고 제자리에서 바뀌기만 했는지: 알림이 사라졌거나, 줄은 대부분 그대로인데 글자 몇 개가 바뀌었다.
    제목·탭 막대는 건너뛰어도 제자리라, 지난 화면들에서 늘 제자리였던 것을 뺀 줄로 본다."""
    if _spots(cur) <= _spots(pages[-1]):
        return True
    rows = _spots(pages[-1]) - set.intersection(*map(_spots, pages))
    return len(rows & _spots(cur)) * 2 > len(rows)


def short_list(page: list[dict], moving: list[list[dict]], inside: str | None = None) -> bool:
    """밀어도 그대로인 화면이 '목록이 짧아서'인지. moving은 같은 조작으로 돈, 스크롤된 화면들이다. 거기서 늘 제자리인 것
    (제목·탭 막대)을 뺀 내용의 아래에 한 줄 넘게 빈 자리가 있어야 한다. 스크롤이 막힌 긴 목록은 아래까지 차 있다."""
    app = next((e["frame"] for e in page if e["type"] == "Application"), None)
    if not app or not moving:
        return False
    box = next((span([e]) for e in page if inside and e["id"] == inside), None)
    if box:  # 옆 목록의 줄은 이 목록의 길이와 관계없다
        page = [e for e in page if e["frame"][0] < box[1] and e["frame"][0] + e["frame"][2] > box[0]]

    def spot(e):  # 탭의 배지처럼 값만 바뀐 것은 같은 것으로 본다
        return e["type"], e["id"], e["label"], "" if e["id"] or e["label"] else e["value"], round(e["frame"][1])

    def bottom(e):
        return e["frame"][1] + e["frame"][3]

    def wraps(e):  # 목록 전체를 감싼 묶음
        return e["type"] == "Application" or inside and e["id"] == inside or (
            e["frame"][3] >= app[3] / 2 and not e["label"] and not e["value"] and bottom(e) <= app[3] + 1)

    fixed = set.intersection(*({spot(e) for e in p} for p in moving))
    bars = [e for e in page if spot(e) in fixed and not wraps(e)]
    rows = [e for e in page if spot(e) not in fixed and not wraps(e) and e["frame"][3] > 0]
    floor = min([app[3]] + [e["frame"][1] for e in bars if e["frame"][1] > app[3] * 0.7]
                + [bottom(e) for e in page if inside and e["id"] == inside])
    return max(map(bottom, rows), default=0) + 60 <= floor


def span(els: list[dict]) -> tuple[float, float] | None:
    """요소들이 차지하는 가로 범위."""
    return (min(e["frame"][0] for e in els), max(e["frame"][0] + e["frame"][2] for e in els)) if els else None


def within(e: dict, spans: list[tuple[float, float]]) -> bool:
    mid = e["frame"][0] + e["frame"][2] / 2
    return any(a <= mid <= b for a, b in spans)


def moved_span(a: list[dict], b: list[dict], by: float) -> tuple[float, float] | None:
    """by만큼 함께 움직인 줄들의 가로 범위."""
    ya, yb = _ys(a), _ys(b)
    return span([e for e in b if _key(e) in ya and _key(e) in yb and abs(yb[_key(e)] - ya[_key(e)] - by) <= 2])


def scroll_bars(page: list[dict]) -> list[dict]:
    """화면에 있는 목록마다 하나씩 나오는 스크롤 막대. 몇 쪽짜리인지와 지금 위치(%)가 들어 있다(2026-12-24 실측: List·UITableView·ScrollView).
    막대를 숨긴 목록은 나오지 않는다."""
    out = {}
    app = next((e["frame"] for e in page if e["type"] == "Application"), None)
    right, bottom = app[2:] if app else (0, 0)
    if app and min(right, bottom) > 0.6 * max(right, bottom):  # 펼친 Duo는 앱의 가로·세로가 뒤바뀌어 올 수 있다(iPhone은 0.6 아래)
        right = bottom = max(right, bottom)
    for e in page:
        at, n = re.fullmatch(r"(\d+)\s*%", e["value"]), re.search(r"\d+", re.sub(r"(?<=\d)[.,\s](?=\d{3})", "", e["label"]))
        x, y, w, h = e["frame"]
        if app and not (0 <= x + w / 2 <= right and 0 <= y + h / 2 <= bottom):
            continue  # 화면 밖에 걸린 다른 쪽의 막대
        if e["type"] == "Slider" and at and n and w > 0 and h > 0 and re.search(r"[^\W\d]", e["label"]) and max(w, h) > 2 * min(w, h):
            out[tuple(e["frame"])] = {"frame": e["frame"], "down": h > w, "pages": int(n[0]), "at": int(at[1])}
    return list(out.values())


def blank_bar(page: list[dict]) -> bool:
    """막대의 자리가 아직 비어 있는지. 화면이 뜬 뒤 처음 읽으면 모든 막대가 `0 pages`, 0×0으로 나온다(2026-12-24 실측)."""
    return any(e["type"] == "Slider" and e["frame"][2:] == [0, 0] and re.fullmatch(r"\d+\s*%", e["value"]) for e in page)


def overlap(a: list[float], b: list[float]) -> float:
    """b의 세로 길이 가운데 a와 겹치는 비율."""
    return max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])) / b[3] if b[3] else 0.0


def bars_in(page: list[dict], box: list[float] | None) -> list[dict]:
    """box 안(없으면 화면 전체)에 있는 세로 막대."""
    return [b for b in scroll_bars(page) if b["down"] and (
        not box or box[0] <= b["frame"][0] + b["frame"][2] / 2 <= box[0] + box[2] and overlap(box, b["frame"]) >= 0.5)]


def bar_rows(page: list[dict], bar: dict) -> set[tuple]:
    """오른쪽 끝이 이 막대에 닿는 줄들의 내용(줄 안의 글자). 식별자는 `row-0`처럼 다른 목록과 같을 수 있어 쓰지 않는다."""
    bx, by, _, bh = bar["frame"]
    out = set()
    for e in page:
        x, y, w, h = e["frame"]
        if e["type"] not in ("Slider", "Application") and h < bh / 2 and -40 <= bx - x - w <= 40 and by <= y + h / 2 <= by + bh:
            out.add(tuple(sorted({t for o in page if o["type"] not in ("Slider", "Application") and x - 1 <= o["frame"][0] + o["frame"][2] / 2 <= x + w + 1
                                  and y - 1 <= o["frame"][1] + o["frame"][3] / 2 <= y + h + 1 for t in (o["label"], o["value"]) if t})))
    return out - {()}


def on_view(e: dict, els: list[dict]) -> bool:
    """조금이라도 화면 안에 있는지. 화면 밖 요소가 목록에 나오는 화면(VStack 등)이 있다."""
    app = next((a["frame"] for a in els if a["type"] == "Application" and a["frame"][2]), None)
    x, y, w, h = e["frame"]
    return not app or (min(x + w, app[2]) - max(x, 0) > 1 and min(y + h, app[3]) - max(y, 0) > 1)


def unfinished_bar(pages: list[list[dict]], fold: bool = False) -> dict | None:
    """처음부터 끝까지 본 적이 없는 세로 목록의 막대. 제목이 접히면 막대의 위쪽만 바뀌므로 자리가 겹치면 같은 막대로 본다."""
    seen: list[dict] = []
    for n, page in enumerate(pages):
        now = bars_in(page, None)
        pairs = sorted((sum(abs(p - q) for p, q in zip(o["frame"], b["frame"])), i, j) for i, o in enumerate(seen) for j, b in enumerate(now)
                       if abs(o["frame"][0] - b["frame"][0]) <= 6 and max(overlap(o["frame"], b["frame"]), overlap(b["frame"], o["frame"])) >= 0.5)
        match: dict[int, int] = {}
        for _, i, j in pairs:  # 안에 든 목록의 막대를 바깥 것과 합치지 않게 가까운 것끼리 하나씩만 짝짓는다
            if j not in match and i not in match.values():
                match[j] = i
        if fold and n == 1:  # 펼친 직후의 Duo는 목록이 옆으로 넓어지며 막대도 옮겨 간다. 막대에 닿은 줄의 내용이 그대로일 때만 같은 목록이다
            for i, o in enumerate(seen):
                for j, b in enumerate(now):
                    if i not in match.values() and j not in match and o["pages"] == b["pages"] and all(abs(o["frame"][k] - b["frame"][k]) <= 6 for k in (1, 3)):
                        was, rows = bar_rows(pages[0], o), bar_rows(page, b)
                        if len(was & rows) >= 3 and len(was & rows) >= 0.8 * max(len(was), len(rows)):
                            match[j] = i
        for j, b in enumerate(now):
            if j not in match:
                seen.append({"low": 100, "high": 0})
            old = seen[match.get(j, -1)]
            old.update(frame=b["frame"], pages=b["pages"], low=min(old["low"], b["at"]), high=max(old["high"], b["at"]))
    return next((o for o in seen if o["pages"] > 1 and (o["low"] > 1 or o["high"] < 99)), None)


def one_page(page: list[dict], box: list[float] | None) -> bool:
    """민 목록(scroll_inside)이 한 화면에 다 보이는지. 자리를 모르면 옆 메뉴나 입력란의 짧은 막대일 수 있어 근거로 쓰지 않는다."""
    bars = bars_in(page, box) if box else []
    return any(b["frame"][3] >= box[3] / 2 for b in bars) and all(b["pages"] == 1 for b in bars)


def unseen_list(pages: list[list[dict]], spans: list[tuple[float, float]], short: list[list[float]] = ()) -> str | None:
    """막대를 숨긴 목록을 위한 보조 확인. 민 자리(spans)의 옆에 왼쪽 끝과 간격이 고른 줄이 셋 넘게, 움직이지 않은 채 화면 아래까지 차 있으면
    그 맨 아래 줄의 이름. 줄이 아래까지 차지 않는 옆 메뉴와 하나씩 떠 있는 버튼은 목록으로 보지 않는다.
    short는 한 화면에 다 보인다고 이미 확인한 목록의 자리."""
    app = next((e["frame"] for e in pages[-1] if e["type"] == "Application"), None)
    if not app or not spans:
        return None

    def spot(e):  # 값은 도중에 바뀔 수 있다
        return e["type"], e["id"], e["label"], round(e["frame"][1])

    fixed = set.intersection(*({spot(e) for e in p} for p in pages[-3:]))
    still = [e for e in pages[-1] if spot(e) in fixed and e["type"] != "Application" and 0 < e["frame"][3] < app[3] / 2]
    floor = min([app[3]] + [e["frame"][1] for e in still if e["frame"][2] >= app[2] * 0.7 and e["frame"][1] > app[3] * 0.6])
    bars = bars_in(pages[-1], None)

    def known(e):  # 막대가 있는 목록은 unfinished_bar가 본다. 오른쪽 끝이 막대에 닿는 줄만 그 막대의 목록으로 본다
        x, y, w, h = e["frame"]
        return any(b[0] <= x + w / 2 <= b[0] + b[2] and b[1] <= y + h / 2 <= b[1] + b[3] for b in short) or any(-40 <= b["frame"][0] - x - w <= 40 and b["frame"][1] <= y + h / 2 <= b["frame"][1] + b["frame"][3] for b in bars)

    columns: dict[int, dict[int, dict]] = {}
    for e in still:
        if (e["label"] or e["value"] or e["id"]) and not within(e, spans) and e["frame"][1] < floor and e["type"] != "Slider" and not known(e):
            columns.setdefault(round(e["frame"][0] / 4), {})[round(e["frame"][1])] = e
    for col in columns.values():
        ys = sorted(col, reverse=True)
        gaps = [a - b for a, b in zip(ys, ys[1:])]
        if len(ys) >= 4 and max(gaps[:3]) <= 1.3 * min(gaps[:3]) and ys[0] + 2 * gaps[0] > floor:  # 다음 줄이 들어갈 자리가 없다
            low = col[ys[0]]
            return low["label"] or low["value"] or low["id"]
    return None


def count_rows(t, pages: list[list[dict]]) -> int | None:
    """맨 위부터 끝까지 이어진 화면들에서 센다. 같은 이름이 다른 자리에 또 나와 하나인지 알 수 없으면 None."""
    hits = [Counter(map(_key, find(p, t))) for p in pages]
    if len(pages) == 1:
        return sum(hits[0].values())
    for k in {k for h in hits for k in h}:
        at = [i for i, h in enumerate(hits) if k in h]
        if any(hits[i][k] > 1 for i in at) or at[-1] - at[0] + 1 != len(at):
            return None
        ys = [next(e["frame"][1] for e in pages[i] if _key(e) == k) for i in at]
        fixed = len(at) == len(pages) and max(ys) - min(ys) <= 2
        for i, y, nxt in zip(at, ys, ys[1:]):
            by = shift(pages[i], pages[i + 1])
            if not fixed and (by is None or abs(nxt - y - by) > 2):
                return None
    return len({k for h in hits for k in h})


def count_in(t, parts: list[dict]) -> int | None:
    """목록마다 세어 더한다. 목록이 여럿이면 저마다 자기 자리에 있는 것만 세고, 어느 목록에도 들지 않는 것이 있으면 None."""
    if len(parts) == 1:
        return count_rows(t, parts[0]["pages"][parts[0]["top"]:])
    boxes = [p["box"] for p in parts]
    if None in boxes:
        return None

    def at(e, els):
        """이 요소가 걸친 목록의 번호들. 가장자리에 잘린 줄도 넣는다 — 조용히 빼면 실제보다 적게 센다.
        제목이 접히면 목록이 위로 넓어지므로 그 화면에서의 자리로 본다."""
        x, y, w, h = e["frame"]
        now = [next((o["frame"] for o in els if p["inside"] and o["id"] == p["inside"]), p["box"]) for p in parts]
        return {i for i, b in enumerate(now) if b[0] <= x + w / 2 <= b[0] + b[2] and min(y + h, b[1] + b[3]) - max(y, b[1]) > 1}

    where: dict[tuple, set] = {}
    for p in parts:
        for els in p["pages"]:
            for e in find(els, t):
                if len(at(e, els)) != 1:  # 목록 밖에 있거나 두 목록에 걸쳐 있다
                    return None
                where.setdefault(_key(e), set()).update(at(e, els))
    for k in where.values():  # 목록 자리가 겹치거나 위아래로 나뉘면, 한쪽에서 밀려난 줄인지 다른 쪽 줄인지 알 수 없다
        if any(boxes[i][0] < boxes[j][0] + boxes[j][2] and boxes[j][0] < boxes[i][0] + boxes[i][2] for i in k for j in k if i < j):
            return None
    got = [count_rows(t, [[e for e in els if e["type"] == "Application" or i in at(e, els)] for els in p["pages"][p["top"]:]]) for i, p in enumerate(parts)]
    return None if None in got else sum(got)


def judge(check: dict, pages: list[list[dict]], ended: bool, top: int = 0, why: str = "끝까지 내리지 못함",
          parts: list[dict] | None = None) -> tuple[bool | None, str]:
    """확인 하나를 본 화면들로 잰다. pages[top:]가 맨 위부터 끝까지다. None은 알 수 없음(why는 그 까닭)."""
    kind = next(k for k in check if k in CHECK_KINDS)
    if kind == "alive":
        return check["alive"], "앱이 켜져 있음"  # 꺼졌으면 여기까지 오지 않는다. symptom의 alive: false는 아래 classify가 본다
    t = check[kind]
    gone = "끝까지 내려도 없음" if len(pages) > 1 else "이 화면에 없음"
    found = [e for p in pages for e in find(p, t)]
    shown = [on_view(e, p) for p in pages for e in find(p, t)]
    if found and (not any(shown) if kind != "count" else len(pages) == 1 and not all(shown)):
        return None, "요소가 화면 밖에 있음 — " + {"count": "scan: false를 빼거나 목록을 scroll_inside에 적으세요", "value": "먼저 scroll로 보이게 하세요",
                                          "enabled": "먼저 scroll로 보이게 하세요"}.get(kind, "보이는지가 문제면 look으로 물으세요")
    if kind == "exists":
        if found:
            return True, "보임"
        return (False, gone) if ended else (None, why)
    if kind == "absent":
        if found:
            return False, "보임"
        return (True, gone) if ended else (None, why)
    if kind == "count":
        if not ended:
            return None, why
        n = count_in(t, parts or [{"pages": pages, "top": top}])
        if n is None:
            return None, "이름이 같은 요소가 여러 곳에 있어 셀 수 없음"
        return n == check["equals"], f"{n}개"
    if not found:
        return (False, "요소가 없음") if ended else (None, why)
    vals = {e["value"] if kind == "value" else e["enabled"] for e in found}
    if len(vals) > 1:
        return None, f"맞는 요소가 여럿이고 값이 다름: {sorted(map(str, vals))[:4]}"
    got = vals.pop()
    return got == check["equals"], f"값 {got!r}"


# ---------------------------------------------------------------- 기기 조작

class Session:
    """앱 하나를 새로 깔고 시나리오 항목 하나를 도는 동안의 상태."""

    def __init__(self, udid: str, app: dict, app_path: Path, launch: dict, folder: Path, bundles: set[str], posture: str | None = None):
        self.posture = posture  # 지금 있어야 할 자세. Duo가 아니면 None
        self.udid, self.app, self.app_path, self.launch, self.folder, self.bundles = udid, app, app_path, launch, folder, bundles
        self.pid = 0
        self.notes: list[str] = []
        self.shots: list[str] = []
        folder.mkdir(parents=True, exist_ok=True)

    # 앱

    def reset(self) -> None:
        for b in sorted(self.bundles):
            dr.simctl("terminate", self.udid, b, check=False)
            dr.simctl("uninstall", self.udid, b, check=False)
        dr.simctl("keychain", self.udid, "reset")
        dr.simctl("privacy", self.udid, "reset", "all", check=False)
        dr.simctl("install", self.udid, str(self.app_path), timeout=300)

    def pose(self, run: Path) -> None:
        """앱을 켜기 전에 시작 자세로 맞춘다. 홈 화면에서 해야 앱이 방향을 고정했어도 돌릴 수 있다."""
        if not self.posture:
            return
        (run / "shots").mkdir(exist_ok=True)  # design_review가 방향을 보려고 찍는 자리
        with contextlib.suppress(DRError, KeyError, TypeError):  # 읽지 못하면 아래에서 맞춘다
            now = dr.axe(self.udid, "displays")
            if self.in_posture(now) and self.upright(now):
                return
        try:
            dr._duo_set_axe(run, self.udid, self.posture)
        except DRError:  # 화면 전환이 멈췄으면 완전히 닫았다 다시 한다. 앱을 켜기 전이라 결과에 끼어들지 않는다
            try:
                dr._axe_hinge(self.udid, 0, "primary")
                dr._duo_set_axe(run, self.udid, self.posture)
            except DRError as e:
                raise Blocked(f"{POSTURES[self.posture][0]} 자세로 맞추지 못함: {e}") from e

    def in_posture(self, now: dict) -> bool:
        _, display, degrees = POSTURES[self.posture]
        return dr.AXE_DISPLAYS.get(now["activeScreen"]["role"]) == display and abs(now["hinge"]["degrees"] - degrees) <= 2

    def upright(self, now: dict) -> bool:
        """맡은 방향인지. 닫힘은 세로, 펼침은 가로만 확인한다."""
        return now["activeScreen"]["orientation"] == ("portrait" if self.posture == "closed" else "landscape")

    def fold(self, to: str) -> None:
        """앱을 켠 채 경첩만 움직인다. duo_set은 늘 먼저 펴고 방향까지 돌려, 확인하려는 것과 다른 변화가 끼어든다.
        화면이 바뀌는 도중에 읽으면 오래 멈춘 뒤 실패하므로(2026-12-24 실측) 켜진 화면부터 확인한다."""
        _, display, degrees = POSTURES[to]
        self.posture = to
        try:
            dr._axe_hinge(self.udid, degrees, display)
        except DRError as e:
            if not self.alive():
                raise Crashed() from e
            try:
                ok = not is_frozen(dr.ui_elements(self.udid))
            except DRError:
                ok = False
            raise Unreadable(f"{POSTURES[to][0]} 자세로 바꾸지 못함: {e}", app_ok=ok) from e
        self.watch(1)
        self.settle()

    def fit(self, els: list[dict]) -> list[dict] | None:
        """Duo에서 읽은 화면이 있어야 할 자세의 것인지 보고, 앱 크기를 바로잡는다. AXe는 펼친 가로 화면에서도 앱 크기를 세로로 준다.
        방향이 다르면 None. 접거나 편 직후에는 방향이 늦게 따라오므로 처음부터 다시 읽는다."""
        for last in (False, True):
            try:
                now = dr.axe(self.udid, "displays")
                size = [float(now["activeScreen"][k]) for k in ("width", "height")]
                good, upright = self.in_posture(now), self.upright(now)
            except (DRError, KeyError, TypeError) as e:
                if last:
                    raise Unreadable(f"자세를 읽지 못함: {e}", app_ok=True) from e
                continue
            if not good:
                raise Blocked(f"{POSTURES[self.posture][0]} 자세여야 하는데 바뀌어 있음")
            if not upright:
                return None
            break
        return [{**e, "frame": [*e["frame"][:2], *size]} if e["type"] == "Application" and [round(x) for x in e["frame"][:1:-1]] == [round(x) for x in size] else e
                for e in els]

    def start(self) -> None:
        env = [f"SIMCTL_CHILD_{k}={v}" for k, v in self.launch.get("env", {}).items()]
        cp = dr.run_cmd((["env", *env] if env else []) + dr.simctl_base()
                        + ["launch", self.udid, self.app["bundle"], *self.launch.get("args", [])], timeout=120, check=False)
        m = re.search(r": (\d+)\s*$", cp.stdout or "")
        if cp.returncode != 0 or not m:
            raise Blocked(f"앱을 띄우지 못함: {(cp.stderr or cp.stdout).strip()[:200]}")
        self.pid = int(m.group(1))

    def alive(self) -> bool:
        cp = dr.run_cmd(["ps", "-o", "stat=,comm=", "-p", str(self.pid)], timeout=20, check=False)
        stat, _, comm = (cp.stdout or "").strip().partition(" ")
        return bool(stat) and not stat.startswith("Z") and comm.strip().endswith(f"/{self.app['exe']}")

    def watch(self, sec: float) -> None:
        end = clock() + sec
        while True:
            if not self.alive():
                raise Crashed()
            if clock() >= end:
                return
            sleep(0.25)

    # 읽기

    def read(self) -> list[dict]:
        """앱이 살아 있고 멈추지 않았을 때의 요소 목록. 꺼지면 홈 화면이, 멈추면 빈 화면이 정상 응답으로 오므로 먼저 거른다."""
        start, turning = clock(), 0.0
        while True:
            if not self.alive():
                raise Crashed()
            try:
                els = dr.ui_elements(self.udid)
            except DRError as e:
                if not self.alive():
                    raise Crashed() from e
                raise Unreadable(f"화면을 읽지 못함: {e}", app_ok=bool(turning)) from e  # 방금 앱 화면을 읽었으면 앱이 멈춘 것이 아니다
            if not self.alive():
                raise Crashed()
            if not is_frozen(els):
                els = self.fit(els) if self.posture else els
                if els is not None:
                    return els
                turning = turning or clock()
                if clock() - turning >= 4:
                    raise Blocked("화면 방향이 다름 — 닫힘은 세로, 펼침은 가로만 확인함")
                sleep(0.5)
                start = clock()
                continue
            if clock() - start >= FROZEN_WAIT:
                raise Frozen()
            sleep(0.5)

    def app_was_stuck(self) -> bool:
        """앱이 멈추면 AXe가 빈 화면 대신 시간 초과를 내기도 한다(2026-12-24 실측). 앱을 끄자 홈 화면이 바로 읽히면 앱 탓이고,
        그래도 못 읽거나 느리면 시뮬레이터 탓이다."""
        try:
            dr.simctl("terminate", self.udid, self.app["bundle"], check=False)
            sleep(1)
            start = clock()
            back = bool(dr.ui_elements(self.udid)) and clock() - start < 10
            return back and (not self.posture or self.in_posture(dr.axe(self.udid, "displays")))
        except (DRError, KeyError, TypeError):
            return False

    def settle(self, hold: float = 0.8, limit: float = 8) -> list[dict]:
        start = since = clock()
        last = self.read()
        while True:
            sleep(0.2)
            cur = self.read()
            now = clock()
            if dr._look(cur) != dr._look(last):
                since = now
            last = cur
            if now - since >= hold or now - start >= limit:
                return last

    def wait_for(self, t, sec: float = WAIT, shown: bool = False) -> list[dict]:
        end = clock() + sec
        while True:
            els = self.read()
            if any(not shown or on_view(e, els) for e in find(els, t)):
                return els
            if clock() >= end:
                raise Blocked(f"{show(t)}이(가) 보이지 않음")
            sleep(0.4)

    def shot(self, name: str) -> str:
        out = self.folder / f"{name}.png"
        display = [f"--display={POSTURES[self.posture][1]}"] if self.posture else []  # 화면이 둘이면 정하지 않은 촬영은 실패한다
        dr.simctl("io", self.udid, "screenshot", *display, str(out), timeout=30, check=False)
        if not out.exists():
            self.notes.append(f"스크린샷을 찍지 못함({name})")
            return ""
        self.shots.append(name)
        return str(out)

    def axe(self, *args: str, timeout: float = 60) -> None:
        try:
            dr.axe(self.udid, *args, timeout=timeout)
        except DRError as e:
            if not self.alive():
                raise Crashed() from e
            raise Blocked(str(e)) from e

    # 조작

    def selector(self, els: list[dict], t) -> list[str]:
        hits = find(els, t)
        if isinstance(t, str):
            key = "id" if any(e["id"] == t for e in hits) else "label"
            return [f"--{key}={t}"]
        kind = [f"--element-type={t['type']}"] if "type" in t else []
        if "label_contains" in t:
            names = {e["label"] for e in hits}
            if len(names) != 1:
                raise Blocked(f"{show(t)}에 맞는 요소가 여럿임: {sorted(names)[:4]}")
            return [f"--label={names.pop()}", *kind]
        key = "id" if "id" in t else "label"
        return [f"--{key}={t[key]}", *kind]

    def tap(self, t, expect=None, extra: tuple[str, ...] = ()) -> None:
        self.wait_for(t)
        els = self.settle()
        if expect is not None and find(els, expect):
            raise Blocked(f"{show(expect)}이(가) 누르기 전부터 보여 도착을 확인할 수 없음")
        if not find(els, t):
            raise Blocked(f"{show(t)}이(가) 누르기 직전에 사라짐")
        before = dr._look(els)
        self.axe("tap", *self.selector(els, t), *extra)
        if expect is not None:
            self.wait_for(expect)
            self.settle(0.4, 4)
        elif dr._look(self.settle()) == before:
            # 버튼이 듣지 않는 것이 증상일 수 있어 막지 않고 적어 둔다
            self.notes.append(f"{show(t)}을(를) 눌렀지만 화면이 그대로")

    def type_text(self, text: str, into) -> None:
        self.tap(into)
        old = self.field_value(into)
        if text.isascii() and text.isprintable():
            self.axe_input("type", text=text)  # 인자로 넘기면 -로 시작하는 글자를 옵션으로 읽는다
            self.typed(text, into, old)
            return
        # AXe가 시뮬레이터 클립보드를 바꾸면 Mac 클립보드도 함께 바뀐다(2026-12-24 실측)
        saved = clip_save()
        try:
            self.paste(text, into)
            self.typed(text, into, old)
        finally:
            if not clip_restore(saved, text):
                self.notes.append("Mac 클립보드를 되돌리지 못함")

    def typed(self, text: str, into, old: str) -> None:
        end = clock() + 5
        while True:
            got = self.field_value(into)
            if got != old and text in got:
                return
            if got != old and got and set(got) <= {"•", "●"}:
                if len(got) >= len(text):
                    self.notes.append(f"{show(into)}은(는) 가려진 입력칸이라 글자 수만 확인함")
                    return
            if clock() >= end:
                raise Blocked(f"{show(into)}에 넣은 글자가 다름: {got[:60]!r}")
            sleep(0.4)

    def axe_input(self, *args: str, text: str) -> None:
        cp = subprocess_input([dr._axe_bin() or "axe", *args, "--stdin", "--udid", self.udid], text)
        if cp.returncode != 0:
            if not self.alive():
                raise Crashed()
            raise Blocked(f"axe {' '.join(args)} 실패: {cp.stderr.strip()[:200]}")

    def field_value(self, into) -> str:
        hits = [e for e in find(self.read(), into) if e["type"] not in ("StaticText", "Group")]
        return hits[0]["value"] if hits else ""

    def paste(self, text: str, into) -> None:
        """자판에 없는 글자(한글 등)는 클립보드에 넣고 입력칸을 길게 눌러 뜬 메뉴로 붙여넣는다."""
        self.axe_input("clipboard", "copy", text=text)
        menu = ("Paste", "붙여넣기")
        for _ in range(3):
            self.axe("tap", *self.selector(self.read(), into), "--hold=1")
            end = clock() + 3
            while clock() < end:
                els = self.read()
                hit = [e for m in menu for e in find(els, m) if self.visible(e, els) and e["frame"][2]]
                if hit:  # 메뉴 항목과 그 안의 글자가 같은 이름으로 함께 나와 이름으로는 누를 수 없다
                    x, y, w, h = hit[-1]["frame"]
                    self.axe("tap", "-x", f"{x + w / 2:g}", "-y", f"{y + h / 2:g}")
                    return
                sleep(0.3)
        raise Blocked("붙여넣기 메뉴가 뜨지 않음")

    def page(self, direction: str, inside: str | None, els: list[dict]) -> list[dict]:
        """direction은 보려는 내용의 방향. AXe의 scroll-up은 손가락을 위로 밀어 아래 내용을 보인다.
        AXe의 거리는 화면 전체에 대한 비율이라, 화면보다 작은 목록이면 그만큼 줄인다."""
        finger = {"down": "up", "up": "down", "right": "left", "left": "right"}[direction]
        self.axe("gesture", f"scroll-{finger}", *([f"--inside-id={inside}"] if inside else []), "--distance", f"{self.stride(direction, inside, els, bool(self.posture)):.2f}")
        return self.settle(0.5, 5)

    @staticmethod
    def stride(direction: str, inside: str | None, els: list[dict], duo: bool = False) -> float:
        """Duo는 화면이 낮아 0.5로 밀면 줄을 건너뛴다(2026-12-24 실측)."""
        most = 0.5 if not duo else 0.4 if inside else 0.3
        i = 3 if direction in ("down", "up") else 2
        full = next((e["frame"][i] for e in els if e["type"] == "Application"), 0)
        part = next((e["frame"][i] for e in els if inside and e["id"] == inside), 0)
        return max(0.05, most * min(1, part / full)) if full and part else most

    def scroll(self, v: dict) -> None:
        direction, inside = v.get("direction", "down"), v.get("inside")
        cur = self.settle()
        for _ in range(MAX_PAGES):
            if "to" in v and any(self.visible(e, cur) for e in find(cur, v["to"])):
                return
            nxt = self.page(direction, inside, cur)
            if dr._look(nxt) == dr._look(cur):
                if "to_end" in v:
                    return
                break
            cur = nxt
        raise Blocked("끝까지 내리지 못함" if "to_end" in v else f"스크롤해도 {show(v['to'])}이(가) 보이지 않음")

    @staticmethod
    def visible(e: dict, els: list[dict]) -> bool:
        """화면 안에 가운데가 들어와 있는지. 화면 밖 요소가 목록에 나오는 화면(VStack 등)이 있다."""
        app = next((a["frame"] for a in els if a["type"] == "Application" and a["frame"][2]), None)
        x, y, w, h = e["frame"]
        return not app or (0 <= x + w / 2 <= app[2] and 0 <= y + h / 2 <= app[3])

    def relaunch(self) -> None:
        # 사용자가 하듯 홈으로 보낸 뒤 끈다. 바로 끄면 앱이 저장할 틈이 없어 실제와 달라진다
        self.axe("button", "home")
        self.watch(1.5)
        dr.simctl("terminate", self.udid, self.app["bundle"], check=False)
        end = clock() + 10
        while self.alive():
            if clock() >= end:
                raise Blocked("앱이 꺼지지 않음")
            sleep(0.2)
        self.start()
        self.settle()

    def openurl(self, url: str) -> None:
        cp = dr.simctl("openurl", self.udid, url, timeout=60, check=False)
        if cp.returncode != 0:
            raise Blocked(f"주소를 열지 못함: {cp.stderr.strip()[:200]}")
        for _ in range(6):  # 처음 여는 주소는 "이 앱에서 열까요?"를 묻는다
            sleep(0.5)
            els = self.read()
            name = next((m for m in ("Open", "열기") if find(els, {"label": m, "type": "Button"})), None)
            if name and any(url.split(":")[0] in e["label"] or "Open in" in e["label"] or "에서 열" in e["label"] for e in els):
                self.axe("tap", f"--label={name}", "--element-type=Button")
                break
        self.settle()

    def step(self, s: dict) -> None:
        expect = s.get("expect")
        if "tap" in s:
            self.tap(s["tap"], expect)
            return
        if "type" in s:
            self.type_text(s["type"]["text"], s["type"]["into"])
        elif "scroll" in s:
            self.scroll(s["scroll"])
        elif "openurl" in s:
            self.openurl(s["openurl"])
        elif "relaunch" in s:
            self.relaunch()
        elif "fold" in s:
            self.fold(s["fold"])
        elif "wait" in s:
            self.wait_for(s["wait"])
        if expect is not None:
            self.wait_for(expect)

    # 확인

    def scan(self, claim: dict) -> dict:
        """목록마다 끝까지 훑고 본 화면을 모은다."""
        parts = [self.scan_one(claim, inside) for inside in (areas(claim) if scans(claim) else [None])]
        return {"parts": parts, **sum_up(parts)}

    def scan_one(self, claim: dict, inside: str | None) -> dict:
        """맨 위로 올린 뒤 끝까지 내리면서 매번 읽는다. 화면 밖 항목은 목록에 거의 나오지 않기 때문이다."""
        on = claim["on_screen"]

        def keep(els):
            if not any(on_view(e, els) for e in find(els, on)):
                raise Blocked(f"내리는 동안 {show(on)}이(가) 사라짐 — on_screen은 스크롤해도 남는 요소로 적거나, 스크롤이 없는 화면이면 scan: false")
            return els

        pages = [keep(self.settle())]
        got = {"inside": inside, "pages": pages, "top": 0, "ended": True, "why": "", "moved": False,
               "span": None, "box": next((e["frame"] for e in pages[0] if inside and e["id"] == inside), None)}
        if not scans(claim):
            return got
        end = clock() + 6
        while blank_bar(pages[0]) and clock() < end:
            sleep(0.5)
            pages[0] = keep(self.settle())

        def stop(why):
            got.update(ended=False, why=why)
            return got

        def sweep(direction, once=False) -> tuple[bool, str]:
            """(움직였는지, 멈춘 까닭). once면 한 번 움직이고 돌아온다."""
            moved = sure = False
            for _ in range(MAX_PAGES):
                cur = keep(self.page(direction, inside, pages[-1]))
                if dr._look(cur) == dr._look(pages[-1]):
                    if sure or direction == "up":
                        return moved, ""
                    sure = True  # 다음 쪽을 늦게 불러오는 목록일 수 있어 끝에서 한 번 더 밀어 본다
                    sleep(1)
                    continue
                sure = False
                by, still = shift(pages[-1], cur), in_place(pages, cur)
                pages.append(cur)
                if by is not None:
                    moved = True
                    s = moved_span(pages[-2], cur, by)
                    got["span"] = (min(s[0], got["span"][0]), max(s[1], got["span"][1])) if s and got["span"] else s or got["span"]
                    if once:
                        return True, ""
                elif not still and direction == "down":
                    return moved, "한 번에 너무 많이 넘어가 건너뛴 곳이 있을 수 있음"
            return moved, "끝까지 내리지 못함"

        up, why = sweep("up")
        if why:
            return stop(why)
        if not up:  # 이미 맨 위인지, 위로 올리는 손짓만 듣지 않는지 내려 보고 되돌아가는지로 가린다
            down, why = sweep("down", once=True)
            if why or not down:
                return stop(why) if why else got
            got["moved"] = True
            up, why = sweep("up")
            if why or not up:
                return stop(why or "내려가지만 위로 올라가지 않아 맨 위를 보지 못함")
        got["top"] = len(pages) - 1
        down, why = sweep("down")
        got["moved"] = True
        return stop(why) if why else got


def sum_up(parts: list[dict]) -> dict:
    """목록들을 훑은 결과를 하나로. 하나라도 다 보지 못했으면 다 보지 못한 것이다."""
    return {"pages": [p for x in parts for p in x["pages"]], "top": parts[0]["top"], "moved": any(x["moved"] for x in parts),
            "ended": all(x["ended"] for x in parts), "why": next((x["why"] for x in parts if not x["ended"]), "")}


def trust_end(claim: dict, visits: list[dict]) -> None:
    """'다 보았다'를 믿을 수 있는지 다시 본다. 밀어도 그대로면 '다 보았다'인지 '미는 자리가 목록이 아니다'인지 알 수 없어, 목록이 짧다는
    증거(한 쪽짜리 막대나 아래의 빈 자리)가 없으면 모름으로 둔다. 끝까지 보지 않은 다른 목록이 화면에 있어도 모름이다."""
    if not scans(claim):
        return
    done = [v for v in visits if v["state"] == "done"]
    for i, inside in enumerate(areas(claim)):
        same = [v["parts"][i] for v in done]
        moving = [p for x in same if x["moved"] for p in x["pages"]]
        for x in same:
            if x["ended"] and not x["moved"] and not one_page(x["pages"][-1], x["box"]) and not short_list(x["pages"][-1], moving, inside):
                x.update(ended=False, why="밀어도 화면이 움직이지 않음 — 스크롤이 없는 화면이면 scan: false, 일부만 스크롤되면 scroll_inside")
    everywhere = [x["span"] for v in done for x in v["parts"] if x["span"]]
    for v in done:
        spans = [x["span"] for x in v["parts"] if x["span"]] or everywhere
        v.update(sum_up(v["parts"]))
        if not v["ended"]:
            continue
        if blank_bar(v["pages"][-1]):
            v.update(ended=False, why="스크롤 막대의 자리를 읽지 못해, 끝까지 보지 않은 목록이 있는지 알 수 없음")
            continue
        bar, name = unfinished_bar(v["pages"], bool(claim.get("postures"))), unseen_list(
            v["pages"], spans, [x["box"] for x in v["parts"] if x["box"] and x["ended"] and not x["moved"]])
        if bar or name:
            where = "막대 위치 x {:.0f}, y {:.0f}~{:.0f}".format(bar["frame"][0], bar["frame"][1], bar["frame"][1] + bar["frame"][3]) if bar else f"'{name}'이(가) 있는 쪽"
            v.update(ended=False, why=f"끝까지 보지 않은 목록이 있음({where}) — scroll_inside에 화면의 목록을 모두 적으세요")
        elif any(not b["down"] and b["pages"] > 1 for b in scroll_bars(v["pages"][-1])):
            v.setdefault("notes", []).append("가로로 넘기는 목록의 화면 밖은 보지 않음")


def scans(claim: dict) -> bool:
    """목록을 끝까지 훑어야 하는 항목인지."""
    checks = claim.get("symptom", []) + claim["expected"]
    return claim.get("scan", True) and not all("alive" in c or "look" in c for c in checks)


def subprocess_input(cmd: list[str], text: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as e:
        raise Blocked(f"시간 초과: {' '.join(cmd[1:3])}") from e


# Mac 클립보드의 모든 항목·형식을 글로 옮겼다가 되돌린다. 내용은 이 프로세스의 메모리에만 두고 파일이나 로그에 적지 않는다
CLIP_SAVE = """ObjC.import("AppKit");
const out = [], pb = $.NSPasteboard.generalPasteboard, items = pb.pasteboardItems;
if (items.isNil() || (items.count == 0 && pb.types.count > 0)) throw new Error("unreadable");
for (let i = 0; i < items.count; i++) {
  const it = items.objectAtIndex(i), rec = [];
  for (let j = 0; j < it.types.count; j++) {
    const t = it.types.objectAtIndex(j), d = it.dataForType(t);
    if (d.isNil()) throw new Error("unreadable");
    rec.push([t.js, d.base64EncodedStringWithOptions(0).js]);
  }
  out.push(rec);
}
JSON.stringify(out)"""
CLIP_RESTORE = """ObjC.import("AppKit");
const raw = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
const arg = JSON.parse($.NSString.alloc.initWithDataEncoding(raw, $.NSUTF8StringEncoding).js);
const pb = $.NSPasteboard.generalPasteboard;
let same = false, got = "other";
for (let i = 0; i < 15 && !same; i++) {
  const now = pb.stringForType("public.utf8-plain-text");
  got = now.isNil() && pb.types.containsObject("public.utf8-plain-text") ? "unreadable" : "other";
  same = !now.isNil() && now.js === arg.text;
  if (!same) $.NSThread.sleepForTimeInterval(0.2);
}
if (same) {
  const list = $.NSMutableArray.array;
  for (const rec of arg.items) {
    const it = $.NSPasteboardItem.alloc.init;
    for (const [t, b] of rec) it.setDataForType($.NSData.alloc.initWithBase64EncodedStringOptions(b, 0), t);
    list.addObject(it);
  }
  pb.clearContents;
  got = !list.count || pb.writeObjects(list) ? "restored" : "failed";
}
got"""


def clip_save() -> list:
    cp = subprocess_input(["osascript", "-l", "JavaScript", "-e", CLIP_SAVE], "")
    try:
        return json.loads(cp.stdout)
    except ValueError as e:
        raise Blocked("Mac 클립보드를 보관하지 못해 붙여넣지 않음 — 다른 글자를 복사한 뒤 다시 하거나, 터미널의 클립보드 접근을 허용하세요") from e


def clip_restore(items: list, text: str) -> bool:
    """Mac 클립보드가 우리가 넣은 글자일 때만 되돌린다. 그사이 사용자가 새로 복사했으면 그대로 둔다."""
    try:
        cp = subprocess_input(["osascript", "-l", "JavaScript", "-e", CLIP_RESTORE], json.dumps({"items": items, "text": text}))
    except Blocked:
        return False
    return cp.stdout.strip() in ("restored", "other")


def visit(run: Path, s: Session, claim: dict) -> dict:
    """앱을 새로 깔고 조작한 뒤 화면을 읽는다. 결과는 사실만 적고 판정은 verdict가 한다."""
    seen = {"state": "done", "step": 0, "reason": "", "pages": [], "top": 0, "ended": True, "why": "", "moved": False, "shot": ""}
    watch_at = crash_at(claim) if crash_claim(claim) else None
    step = 0
    try:
        s.reset()
        s.pose(run)
        s.start()
        if watch_at == 0:
            s.watch(CRASH_WATCH)
        s.settle()
        for step, st in enumerate(claim["steps"], 1):
            s.step(st)
            if watch_at == step:
                s.watch(CRASH_WATCH)
            s.shot(f"step-{step:02d}")
        step = len(claim["steps"]) + 1
        s.wait_for(claim["on_screen"], shown=True)
        s.settle()
        seen["shot"] = s.shot("final")
        seen.update(s.scan(claim))
        s.watch(0)
        write_json(s.folder / "elements.json", {k: seen[k] for k in ("ended", "why", "top", "pages")})
    except Crashed:
        seen.update(state="crashed", reason="앱이 꺼짐")
    except Frozen:
        seen.update(state="frozen", reason="앱이 멈춤(화면이 응답하지 않음)")
    except Blocked as e:
        seen.update(state="blocked", reason=str(e), unreadable=isinstance(e, Unreadable), app_ok=getattr(e, "app_ok", False))
    if seen["state"] != "done":
        seen["step"] = step
        seen["shot"] = s.shot("stopped")
        if seen.get("unreadable") and not seen.pop("app_ok", False) and s.app_was_stuck():
            seen.update(state="frozen", reason="앱이 멈춤(앱을 끄니 화면이 다시 읽힘)", unreadable=False)
    seen["notes"] = s.notes
    return seen


def measure(claim: dict, side: str, n: int, seen: dict) -> dict:
    """본 화면에서 항목 하나의 증상과 기대를 잰다."""
    res = {"claim": claim["id"], "posture": claim.get("posture"), "side": side, "n": n, "symptom": [], "expected": [],
           **{k: seen[k] for k in ("state", "step", "reason", "shot", "notes")}}
    if seen["state"] == "done":
        for name in ("symptom", "expected"):
            for i, c in enumerate(claim.get(name, [])):
                if "look" in c and not seen["shot"]:
                    res[name].append({"look": c["look"], "value": None, "detail": "스크린샷이 없어 볼 수 없음"})
                elif "look" in c:
                    res[name].append({"look": c["look"], "key": f"{name_of(claim)}/{side}/{n}/{name}/{i}", "value": None, "pending": True})
                else:
                    v, detail = judge(c, seen["pages"], seen["ended"], seen["top"], seen["why"], seen["parts"])
                    res[name].append({"check": c, "value": v, "detail": detail})
    return res


def visit_key(claim: dict) -> str:
    """이 값이 같은 항목은 조작과 볼 화면이 같아, 한 번 돈 결과를 함께 쓴다."""
    return json.dumps([claim.get("posture"), claim["steps"], claim["on_screen"], scans(claim), claim.get("scroll_inside"),
                       crash_at(claim) if crash_claim(claim) else None], sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------- 돌리기

def side_app(run: Path, side: str) -> tuple[dict, Path]:
    rec = read_json(run / "apps.json", {}).get(side)
    if not rec:
        raise DRError(f"{SIDE_KO[side]} 앱이 없습니다 — `app {run} {side} <앱.app>`", 2)
    path = run / rec["path"]
    if not path.is_dir() or tree_hash(path) != rec["hash"]:
        raise DRError(f"{SIDE_KO[side]} 앱이 기록과 다릅니다 — `app`으로 다시 넣으세요")
    return rec, path


def session(run: Path, udid: str, side: str, sc: dict, folder: Path, posture: str | None = None) -> Session:
    rec, path = side_app(run, side)
    bundles = {a["bundle"] for a in read_json(run / "apps.json", {}).values()}
    return Session(udid, rec, path, sc.get("launch", {}), folder, bundles, posture)


def describe(res: dict) -> str:
    if res["state"] != "done":
        where = "실행" if res["step"] == 0 else f"{res['step']}번째 조작 또는 그 뒤 확인"
        return f"{res['reason']} ({where})"
    parts = []
    for name, ko in (("symptom", "증상"), ("expected", "기대")):
        for x in res[name]:
            v = {True: "맞음", False: "아님", None: "모름"}[x["value"]]
            parts.append(f"{ko}: {v}" + (f"({x['detail']})" if x.get("detail") else " (눈으로 판단 필요)" if x.get("pending") else ""))
    return " · ".join(parts)


def run_all(run: Path, mode: str) -> dict:
    udid = run_udid(run)
    sc = load_scenario(run)
    need_symptom(sc, mode)
    check_device(sc, is_duo(udid))
    sides = SIDES if mode == "fix" else ("after",)
    apps = {s: side_app(run, s)[0]["hash"] for s in sides}
    (run / "results.json").unlink(missing_ok=True)  # 도중에 멈추면 옛 결과로 판정하지 않게
    shutil.rmtree(run / "runs", ignore_errors=True)
    out = {"scenario": scenario_hash(sc), "mode": mode, "repeat": REPEAT, "apps": apps, "attempts": []}
    groups: dict[str, list[dict]] = {}
    for c in (x for c in sc["claims"] for x in cases(c)):
        groups.setdefault(visit_key(c), []).append(c)
    unreadable = 0
    for claims in groups.values():
        visits = []
        for n in range(1, REPEAT + 1):
            for side in sides:
                folder = run / "runs" / name_of(claims[0]) / f"{side}-{n}"
                seen = visit(run, session(run, udid, side, sc, folder, claims[0].get("posture")), claims[0])
                unreadable = unreadable + 1 if seen.get("unreadable") else 0
                if unreadable >= 2:
                    raise DRError(f"시뮬레이터 화면을 두 번 잇달아 읽지 못해 멈춤 — `finish` 뒤 다시 `begin`: {seen['reason']}")
                visits.append((side, n, seen))
        trust_end(claims[0], [v for _, _, v in visits])
        for c in claims:
            for side, n, seen in visits:
                res = measure(c, side, n, seen)
                out["attempts"].append(res)
                print(f"{name_of(c)} {SIDE_KO[side]} {n}/{REPEAT}: {describe(res)}", flush=True)
    if scenario_hash(load_scenario(run)) != out["scenario"]:
        raise DRError("돌리는 동안 시나리오가 바뀌었습니다 — 다시 `run`")
    write_json(run / "results.json", out)
    return out


def set_look(run: Path, key: str, answer: str, why: str) -> None:
    data = read_json(run / "results.json")
    if not data:
        raise DRError("결과가 없습니다 — 먼저 `run`", 2)
    if answer not in ("yes", "no", "unsure"):
        raise DRError("답은 yes, no, unsure입니다", 2)
    for a in data["attempts"]:
        for x in a["symptom"] + a["expected"]:
            if x.get("key") == key:
                x.update(value={"yes": True, "no": False, "unsure": None}[answer], detail=why, pending=False)
                write_json(run / "results.json", data)
                return
    raise DRError(f"그런 키가 없습니다: {key}", 2)


# ---------------------------------------------------------------- 판정 (순수 함수)

def all_of(items: list[dict]) -> bool | None:
    vals = [x["value"] for x in items]
    return False if False in vals else None if None in vals else True


def classify(claim: dict, res: dict) -> str:
    """한 번 돈 결과 → symptom · expected · neither · crashed · frozen · blocked · both · unknown"""
    if res["state"] == "crashed":
        wants = any(x.get("alive") is False for x in claim.get("symptom", []))
        at, last = crash_at(claim), len(claim["steps"])
        here = res["step"] == at or (at == last and res["step"] == last + 1)
        return "symptom" if wants and here else "crashed"
    if res["state"] != "done":
        return res["state"]
    exp = all_of(res["expected"])
    sym = all_of(res["symptom"]) if res["symptom"] else False
    if sym and exp:
        return "both"
    if sym is None or exp is None:
        return "unknown"
    return "symptom" if sym else "expected" if exp else "neither"


OUTCOME_KO = {"symptom": "증상 보임", "expected": "기대대로", "neither": "증상도 기대도 아님", "crashed": "앱이 꺼짐", "frozen": "앱이 멈춤",
              "blocked": "화면까지 못 감", "both": "증상과 기대가 함께 맞음", "unknown": "판단할 수 없음", "flaky": "매번 다름"}


def outcome_ko(claim: dict, outcome: str) -> str:
    return "기대와 다름" if outcome == "neither" and "symptom" not in claim else OUTCOME_KO[outcome]


def side_outcome(claim: dict, attempts: list[dict]) -> str:
    got = {classify(claim, a) for a in attempts}
    return got.pop() if len(got) == 1 else "flaky"


def verdict_of(claim: dict, mode: str, before: str | None, after: str) -> tuple[str, str]:
    """(등급, 판정). 통과는 정해진 경우에만 주고, 나머지는 모두 실패나 확인 못 함이다."""
    unsure = ("blocked", "unknown", "both", "flaky")
    around = claim.get("kind") == "around"
    if mode != "fix":
        if after in unsure:
            return WARN, f"확인 못 함: 수정 후 {outcome_ko(claim, after)}"
        if after == "expected":
            return (OK, "동작함") if mode == "new" else (WARN, "동작함(재현 안 함)")
        if after == "symptom" and mode == "no-before":
            return FAIL, "안 고쳐짐"
        return FAIL, f"동작 안 함: {outcome_ko(claim, after)}"
    if before not in ("symptom", "expected"):
        why = "증상을 잘못 적었을 수 있음" if before == "neither" and not around else OUTCOME_KO[before or "blocked"]
        if around and before == "neither":
            why = "수정 전부터 기대와 다름"
        return WARN, f"확인 못 함: 수정 전 {why}" if before != "neither" else f"확인 못 함: {why}"
    if after in unsure:
        return WARN, f"확인 못 함: 수정 후 {outcome_ko(claim, after)}"
    if before == "symptom":
        if after == "expected":
            return OK, "고쳐짐"
        if after == "symptom":
            return FAIL, "안 고쳐짐"
        return FAIL, f"다른 문제: 수정 후 {outcome_ko(claim, after)}"
    if after == "expected":
        return (OK, "그대로 동작") if around else (WARN, "재현 안 됨: 수정 덕분인지 알 수 없음")
    return FAIL, f"새로 깨짐: 수정 후 {outcome_ko(claim, after)}"


def overall(levels: list[str]) -> str:
    return FAIL if FAIL in levels else WARN if WARN in levels or not levels else OK


def verdict(run: Path) -> tuple[str, str]:
    data = read_json(run / "results.json")
    if not data:
        raise DRError("결과가 없습니다 — 먼저 `run`", 2)
    sc = load_scenario(run)
    if scenario_hash(sc) != data["scenario"]:
        raise DRError("결과를 낸 뒤 시나리오가 바뀌었습니다 — 양쪽을 다시 `run`")
    for side, h in data["apps"].items():
        if side_app(run, side)[0]["hash"] != h:
            raise DRError(f"결과를 낸 뒤 {SIDE_KO[side]} 앱이 바뀌었습니다 — 다시 `run`")
    pending = [x["key"] for a in data["attempts"] for x in a["symptom"] + a["expected"] if x.get("pending")]
    if pending:
        raise DRError("눈으로 판단할 것이 남았습니다(스크린샷을 보고 `look`): " + ", ".join(pending), 2)
    sides = SIDES if data["mode"] == "fix" else ("after",)
    rows, levels, details = [], [], []
    duo = any("postures" in c for c in sc["claims"])
    for c in (x for c in sc["claims"] for x in cases(c)):
        got = {}
        for side in sides:
            tries = [a for a in data["attempts"] if a["claim"] == c["id"] and a.get("posture") == c.get("posture") and a["side"] == side]
            if len(tries) != data["repeat"]:
                raise DRError(f"{name_of(c)} {SIDE_KO[side]} 결과가 모자랍니다 — 다시 `run`")
            got[side] = side_outcome(c, tries)
            for a in tries:
                details.append(f"- {name_of(c)} {SIDE_KO[side]} {a['n']}회: {describe(a)}"
                               + "".join(f" · 참고: {x}" for x in a["notes"]) + (f" · `{a['shot']}`" if a.get("shot") else ""))
        level, text = verdict_of(c, data["mode"], got.get("before"), got["after"])
        if any("look" in x for x in c.get("symptom", []) + c["expected"]):
            text += " (눈으로 판단)"
        levels.append(level)
        rows.append(f"| {c['id']} | {posture_ko(c) + ' | ' if duo else ''}{c['text'].replace('|', '/')} | {outcome_ko(c, got['before']) if 'before' in got else '-'} "
                    f"| {outcome_ko(c, got['after'])} | {MARK[level]} {text} |")
    total = overall(levels)
    note = []
    try:
        changed = code_hash(read_json(run / "code.json")["repo"]) != read_json(run / "apps.json")["after"]["code"]
    except (DRError, OSError, KeyError, TypeError):
        changed = True
    if changed:
        total = overall([total, WARN])
        note = ["> ⚠️ **확인한 코드와 다름:** 빌드를 시작한 뒤 작업 폴더가 바뀌었습니다. 이 결과는 지금 코드의 결과가 아닙니다.", ""]
    head = {OK: "✅ 모두 확인됨", WARN: "⚠️ 확인하지 못한 것이 있음", FAIL: "❌ 고쳐지지 않았거나 깨진 것이 있음"}[total]
    lines = [f"**결과: {head}**", "", f"| 항목 | {'자세 | ' if duo else ''}확인한 내용 | 수정 전 | 수정 후 | 판정 |", "|---" * (5 + duo) + "|", *rows, ""]
    lines += note
    lines += ["### 실행 기록", "", *details, "", f"시나리오: `{run / 'scenario.json'}`"]
    text = "\n".join(lines)
    (run / "report.md").write_text(text + "\n")
    return total, text


# ---------------------------------------------------------------- 정리

def finish(run: Path) -> list[str]:
    problems = []
    if (run / "device-state.json").exists():
        problems += [p for p in dr.state_restore(run) if not p.startswith("경고:")]
    code = read_json(run / "code.json", {})
    src = run / "before-src"
    if code.get("before_src"):
        remove = ["git", "-C", code["repo"], "worktree", "remove", "--force", "--force", str(src)]
        dr.run_cmd(remove, check=False, timeout=600)
        if src.exists():
            shutil.rmtree(src, ignore_errors=True)
            dr.run_cmd(remove, check=False)  # 폴더가 없어도 등록을 지운다. prune은 사용자의 다른 worktree까지 지워 쓰지 않는다
        if f"worktree {src}" in git(code["repo"], "worktree", "list", "--porcelain", check=False).splitlines():
            problems.append(f"worktree 등록이 남음: {src}")
    else:
        shutil.rmtree(src, ignore_errors=True)
    shutil.rmtree(run / "build", ignore_errors=True)
    problems += [f"지우지 못함: {p}" for p in (src, run / "build") if p.exists()]
    return problems


# ---------------------------------------------------------------- CLI

ALLOWED = {"open": {"posture"}, "sim": {"device"}, "code": {"repo", "base", "new"}, "try": {"claim", "side"}, "run": {"new", "no-before"}}


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "look":  # 이유에 --로 시작하는 글이 올 수 있다
            pos, opts = rest, {}
        else:
            pos, opts = dr._opts(rest)
        extra = set(opts) - ALLOWED.get(cmd, set())
        if extra:
            raise DRError(f"{cmd}: 모르는 옵션 --{', --'.join(sorted(extra))}", 2)
        run = run_path(pos[0]) if pos and cmd not in ("sim", "rundir") else None
        with only_one(run) if run else contextlib.nullcontext():
            return dispatch(cmd, pos, opts, run)
    except DRError as e:
        print(f"오류: {e}", file=sys.stderr)
        return e.code


def dispatch(cmd: str, pos: list[str], opts: dict, run: Path | None) -> int:
    n = len(pos)
    if cmd == "check" and n == 0:
        dr.simctl("help")
        print(f"axe {dr.axe_require()}")
    elif cmd == "sim" and pos == ["ensure"]:
        udid, made = sim_ensure(opts.get("device"))
        rec = own_sims()[udid]
        print(f"{'새로 만듦' if made else '있던 것을 씀'}: {SIM_NAME} ({rec['type']}, iOS {rec['runtime']})", file=sys.stderr)
        print(udid)
    elif cmd == "sim" and pos == ["delete"]:
        print("지움: " + (", ".join(sim_delete()) or "없음"))
    elif cmd == "rundir" and n == 1:
        for r in dr.cleanup(root=root()):
            print(f"보관 기간이 지나 지움: {r}", file=sys.stderr)
        print(dr.make_rundir(pos[0], root(), ("apps", "runs")))
    elif cmd == "begin" and n == 2:
        begin(run, pos[1])
        print("기기를 잡고 켰음")
    elif cmd == "code" and n == 1:
        print(json.dumps(code_begin(run, opts.get("repo", "."), opts.get("base"), "new" in opts), ensure_ascii=False, indent=2))
    elif cmd == "app" and n == 3 and pos[1] in SIDES:
        print(json.dumps(app_add(run, pos[1], Path(pos[2])), ensure_ascii=False))
    elif cmd == "from" and n == 2:
        print("옮김: " + ", ".join(carry_over(run, run_path(pos[1]))))
    elif cmd == "open" and n == 2 and pos[1] in SIDES:
        sc, udid, posture = read_json(run / "scenario.json", {}) or {}, run_udid(run), opts.get("posture")
        if (posture in POSTURES) != is_duo(udid) or posture not in (None, *POSTURES):
            raise DRError("iPhone Duo면 --posture=closed나 --posture=open을 적고, 아니면 적지 않습니다", 2)
        s = session(run, udid, pos[1], sc, run / "try" / "open", posture)
        try:
            s.reset()
            s.pose(run)
            s.start()
            s.settle()
        except (Blocked, Crashed, Frozen) as e:
            raise DRError(f"띄우지 못함: {str(e) or ('앱이 꺼짐' if isinstance(e, Crashed) else '앱이 멈춤')}") from e
        print(f"띄움 — 화면은 `design_review.py ui list {run} {s.udid}`로 봅니다")
    elif cmd == "scenario" and n == 1:
        sc = load_scenario(run)
        if (run / "sim.json").exists():
            check_device(sc, is_duo(read_json(run / "sim.json")["udid"]))
        print(f"형식 맞음: 항목 {len(sc['claims'])}개")
    elif cmd == "try" and n == 1:
        udid, sc, side = run_udid(run), load_scenario(run), opts.get("side", "after")
        claims = [c for c in sc["claims"] if opts.get("claim") in (None, c["id"])]
        if side not in SIDES or not claims:
            raise DRError("--side는 before나 after, --claim은 시나리오의 항목 ID입니다", 2)
        check_device(sc, is_duo(udid))
        for c in (x for c in claims for x in cases(c)):
            folder = run / "try" / f"{name_of(c)}-{side}"
            shutil.rmtree(folder, ignore_errors=True)
            seen = visit(run, session(run, udid, side, sc, folder, c.get("posture")), c)
            trust_end(c, [seen])
            res = measure(c, side, 1, seen)
            print(f"{name_of(c)} {SIDE_KO[side]} (시험): {describe(res)}" + "".join(f" · 참고: {x}" for x in res["notes"]) + f"\n  {folder}")
    elif cmd == "run" and n == 1:
        if {"new", "no-before"} <= set(opts):
            raise DRError("--new와 --no-before는 함께 쓰지 않습니다", 2)
        data = run_all(run, "new" if "new" in opts else "no-before" if "no-before" in opts else "fix")
        for a in data["attempts"]:
            for x in a["symptom"] + a["expected"]:
                if x.get("pending"):
                    print(f"눈으로 판단: {x['key']} — {x['look']} — {a['shot']}")
    elif cmd == "look" and n >= 4:
        set_look(run, pos[1], pos[2], " ".join(pos[3:]))
        print("적음")
    elif cmd == "verdict" and n == 1:
        total, text = verdict(run)
        print(text)
        return {OK: 0, FAIL: 1, WARN: 3}[total]
    elif cmd == "finish" and n == 1:
        problems = finish(run)
        for p in problems:
            print(p, file=sys.stderr)
        print("정리함" if not problems else "일부 정리하지 못함")
        return 1 if problems else 0
    else:
        raise DRError("인자가 맞지 않습니다 — --help를 보세요", 2)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
