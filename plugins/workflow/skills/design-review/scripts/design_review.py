#!/usr/bin/env python3
"""/workflow:design-review 도우미 — iOS 시뮬레이터 기기 고르기·상태 저장과 되돌리기·여러 기기 동시 촬영·Duo 자세·실행 폴더.

표준 라이브러리만 쓴다. 시뮬레이터는 `xcrun simctl`로 다루고(환경 변수 DR_SIMCTL로 바꿀 수 있음),
Duo 자세는 같은 폴더의 duo_posture.js(JXA)를 osascript로 부른다.

사용:
  design_review.py devices [--json]
  design_review.py resolve <이름|UDID|이름@버전|booted>[,...]
  design_review.py rundir <저장소 이름>
  design_review.py cleanup [--days=N]
  design_review.py state save <실행 폴더> <UDID>...
  design_review.py state prepare <실행 폴더>
  design_review.py state restore <실행 폴더>
  design_review.py shot <실행 폴더> --screen=<ID> [--state=<상태>] [--modes=light,dark,ax]
                        [--devices=<UDID>,...] [--display=<이름>] [--posture=<자세|current>] [--parallel=N] [--settle-ms=N]
  design_review.py duo buttons <UDID>
  design_review.py duo set <실행 폴더> <UDID> <closed|half|open|rothalf|rotopen>
  design_review.py duo restore <실행 폴더> <UDID>
  design_review.py report <실행 폴더>

종료 코드: 0 성공 · 1 실패 · 2 인자 오류 · 3 기기 이름이 여럿과 맞음 · 4 기기 없음 · 5 손쉬운 사용 권한·GUI 없음 · 6 기기 잠김
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import html
import json
import os
import plistlib
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_ROOT_DEFAULT = Path.home() / ".local/state/dev-workflow-kit/design-review"
RETENTION_DAYS_DEFAULT = 30
RUN_NAME = re.compile(r"^(\d{8})-(\d{4})(?:-\d+)?$")
MODES = {
    "light": ("light", None),
    "dark": ("dark", None),
    "ax": ("light", "accessibility-extra-extra-extra-large"),
}
POSTURES = ("closed", "half", "open", "rothalf", "rotopen")
# Device Hub 아래 막대의 자세 버튼 help 문구. 이 넷만 누른다.
DUO_BUTTONS = ("Closed", "Partially Open", "Open", "Rotate Right")
SAFE_NAME = re.compile(r"[^0-9A-Za-z가-힣._-]+")


class DRError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- 실행 도우미

def simctl_base() -> list[str]:
    env = os.environ.get("DR_SIMCTL")
    return shlex.split(env) if env else ["xcrun", "simctl"]


def run_cmd(cmd: list[str], timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess:
    """명령을 실행한다. 테스트는 이 함수를 바꿔 끼운다."""
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise DRError(f"시간 초과({timeout:.0f}초): {' '.join(cmd[:4])}") from e
    if check and cp.returncode != 0:
        raise DRError(f"실패({cp.returncode}): {' '.join(cmd[:5])}: {cp.stderr.strip()[:300]}")
    return cp


def simctl(*args: str, timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess:
    return run_cmd(simctl_base() + list(args), timeout=timeout, check=check)


def state_root() -> Path:
    return Path(os.environ.get("DR_STATE_DIR") or STATE_ROOT_DEFAULT).expanduser()


def now() -> dt.datetime:
    return dt.datetime.now()


def slug(name: str) -> str:
    s = SAFE_NAME.sub("-", name.strip()).strip("-")
    return s or "device"


def png_size(path: Path) -> tuple[int, int]:
    with open(path, "rb") as f:
        head = f.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise DRError(f"PNG가 아닙니다: {path}")
    w, h = struct.unpack(">II", head[16:24])
    return w, h


# ---------------------------------------------------------------- 기기 목록

def _runtime_version(key: str) -> str:
    # com.apple.CoreSimulator.SimRuntime.iOS-27-2(-iPhone19-4) → 27.2
    m = re.search(r"\.iOS-(\d+)-(\d+)", key)
    return f"{m.group(1)}.{m.group(2)}" if m else ""


def _displays(bundle_path: str) -> list[dict]:
    p = Path(bundle_path) / "Contents/Resources/capabilities.plist"
    try:
        with open(p, "rb") as f:
            caps = plistlib.load(f).get("capabilities", {})
    except (OSError, plistlib.InvalidFileException):
        return []
    out = []
    for d in caps.get("displays", []) or []:
        if d.get("displayType") != "integrated":
            continue
        scale = float(d.get("scale") or 1) or 1
        out.append({
            "name": d.get("deviceName", ""),
            "width_pt": round(d.get("width", 0) / scale),
            "height_pt": round(d.get("height", 0) / scale),
            "scale": scale,
        })
    return out


def list_devices() -> list[dict]:
    devs = json.loads(simctl("list", "devices", "available", "-j").stdout).get("devices", {})
    types = json.loads(simctl("list", "devicetypes", "-j").stdout).get("devicetypes", [])
    type_map = {t["identifier"]: t for t in types}
    out = []
    for runtime, items in devs.items():
        if ".iOS-" not in runtime:
            continue
        ver = _runtime_version(runtime)
        for d in items:
            t = type_map.get(d.get("deviceTypeIdentifier", ""), {})
            displays = _displays(t.get("bundlePath", "")) if t else []
            out.append({
                "name": d["name"],
                "udid": d["udid"],
                "runtime": ver,
                "state": d.get("state", ""),
                "family": t.get("productFamily", ""),
                "displays": displays,
                "foldable": len(displays) > 1,
            })
    out.sort(key=lambda x: (x["state"] != "Booted", x["name"], x["runtime"]))
    return out


def resolve(specs: list[str], devices: list[dict] | None = None) -> list[dict]:
    """이름·UDID·이름@버전·booted를 기기로 바꾼다. 여럿과 맞으면 멋대로 고르지 않는다."""
    devices = list_devices() if devices is None else devices
    chosen: list[dict] = []
    for raw in specs:
        spec = raw.strip()
        if not spec:
            continue
        if spec == "booted":
            hits = [d for d in devices if d["state"] == "Booted"]
            if not hits:
                raise DRError("켜진 시뮬레이터가 없습니다", 4)
        else:
            name, _, ver = spec.partition("@")
            hits = [d for d in devices if d["udid"].lower() == spec.lower()]
            if not hits:
                hits = [d for d in devices if d["name"] == name and (not ver or d["runtime"] == ver)]
            if not hits:
                raise DRError(f"기기를 찾지 못했습니다: {spec} (만들지 않습니다. Xcode → Devices and Simulators에서 추가)", 4)
            if len(hits) > 1:
                cands = ", ".join(f"{d['name']}@{d['runtime']} ({d['udid']})" for d in hits)
                raise DRError(f"'{spec}'이(가) 여러 기기와 맞습니다: {cands} — 이름@버전이나 UDID로 지정하세요", 3)
        for d in hits:
            if d["udid"] not in {c["udid"] for c in chosen}:
                chosen.append(d)
    if not chosen:
        raise DRError("고른 기기가 없습니다", 2)
    return chosen


# ---------------------------------------------------------------- 실행 폴더·보관

def make_rundir(repo: str) -> Path:
    base = state_root() / slug(repo)
    base.mkdir(parents=True, exist_ok=True)
    stamp = now().strftime("%Y%m%d-%H%M")
    path = base / stamp
    n = 1
    while True:
        try:
            path.mkdir()
            break
        except FileExistsError:
            n += 1
            path = base / f"{stamp}-{n}"
    for sub in ("shots", "ax", "sheets"):
        (path / sub).mkdir()
    return path


def cleanup(days: int | None = None) -> list[str]:
    """이름의 시각이 보관 기간을 넘은 실행 폴더를 지운다. 링크·이름 형식이 다른 것은 건드리지 않는다."""
    if days is None:
        days = int(os.environ.get("DR_RETENTION_DAYS") or RETENTION_DAYS_DEFAULT)
    if days <= 0:
        return []
    root = state_root()
    if not root.is_dir() or root.is_symlink():
        return []
    limit = now() - dt.timedelta(days=days)
    removed = []
    for repo_dir in sorted(root.iterdir()):
        if repo_dir.name == "locks" or repo_dir.is_symlink() or not repo_dir.is_dir():
            continue
        for run in sorted(repo_dir.iterdir()):
            m = RUN_NAME.match(run.name)
            if not m or run.is_symlink() or not run.is_dir():
                continue
            try:
                t = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M")
            except ValueError:
                continue
            if t < limit:
                shutil.rmtree(run, ignore_errors=True)
                removed.append(f"{repo_dir.name}/{run.name}")
    return removed


# ---------------------------------------------------------------- 잠금

def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lock_path(name: str) -> Path:
    return state_root() / "locks" / f"{slug(name)}.lock"


def _lock_held(owner: str, name: str) -> bool:
    """잠금 주인이 아직 살아 있는지. 'pid:<n>'은 프로세스, 'run:<폴더>'는 그 실행이 기기를 되돌리기 전인지로 본다."""
    kind, _, val = owner.partition(":")
    if kind == "pid":
        try:
            return _pid_alive(int(val))
        except ValueError:
            return False
    if kind == "run":
        try:
            rec = json.loads((Path(val) / "device-state.json").read_text())["devices"].get(name)
        except (OSError, ValueError, KeyError):
            return False
        return bool(rec) and not rec.get("restored")
    return False


def acquire_lock(name: str, run: Path | None = None) -> None:
    """mkdir로 잠근다. 기기 잠금(run 지정)은 그 실행이 되돌릴 때까지, 그 밖은 이 프로세스가 살아 있는 동안 유효하다.
    주인이 끝난 잠금은 풀고 다시 잡는다. 같은 실행이 다시 잡으면 그대로 둔다."""
    owner = f"run:{run}" if run else f"pid:{os.getpid()}"
    p = lock_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            p.mkdir()
            (p / "owner").write_text(owner + "\n")
            return
        except FileExistsError:
            try:
                cur = (p / "owner").read_text().strip()
            except OSError:
                cur = ""
            if cur == owner:
                return
            if cur and _lock_held(cur, name):
                hint = f" — 그 실행이 끝났으면 `state restore {cur[4:]}`" if cur.startswith("run:") else ""
                raise DRError(f"다른 실행이 쓰는 중입니다: {name} ({cur}){hint}", 6)
            shutil.rmtree(p, ignore_errors=True)
    raise DRError(f"잠그지 못했습니다: {name}", 6)


def release_lock(name: str) -> None:
    shutil.rmtree(lock_path(name), ignore_errors=True)


# ---------------------------------------------------------------- 기기 상태

def _state_file(run: Path) -> Path:
    return run / "device-state.json"


def load_state(run: Path) -> dict:
    try:
        return json.loads(_state_file(run).read_text())
    except FileNotFoundError:
        return {"devices": {}}


def save_state_file(run: Path, data: dict) -> None:
    tmp = _state_file(run).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    os.replace(tmp, _state_file(run))


def _status_overrides(udid: str) -> str:
    cp = simctl("status_bar", udid, "list", check=False)
    text = cp.stdout.strip()
    lines = [ln for ln in text.splitlines() if ln.strip() and not set(ln.strip()) <= {"="}
             and not ln.startswith("Current Status Bar Overrides")]
    return "\n".join(lines)


def state_save(run: Path, udids: list[str]) -> dict:
    data = load_state(run)
    devices = {d["udid"]: d for d in list_devices()}
    locked = []
    try:
        for u in udids:
            if u not in devices:
                raise DRError(f"기기를 찾지 못했습니다: {u}", 4)
            acquire_lock(u, run)
            locked.append(u)
    except DRError:
        for u in locked:
            release_lock(u)
        raise
    for u in udids:
        if u in data["devices"]:
            continue  # 이미 저장한 원래 값을 덮지 않는다
        d = devices[u]
        rec = {"name": d["name"], "runtime": d["runtime"], "was_booted": d["state"] == "Booted",
               "foldable": d["foldable"], "displays": d["displays"]}
        if rec["was_booted"]:
            rec["appearance"] = simctl("ui", u, "appearance").stdout.strip()
            rec["content_size"] = simctl("ui", u, "content_size").stdout.strip()
            rec["status_bar"] = _status_overrides(u)
        data["devices"][u] = rec
        save_state_file(run, data)
    return data


def state_prepare(run: Path) -> None:
    data = load_state(run)
    for u, rec in data["devices"].items():
        if not rec.get("was_booted"):
            simctl("boot", u, check=False)
            simctl("bootstatus", u, "-b", timeout=600)
            # 꺼져 있던 기기는 켠 뒤의 값을 원래 값으로 둔다(끝나면 다시 끄므로 참고용)
            rec.setdefault("appearance", simctl("ui", u, "appearance").stdout.strip())
            rec.setdefault("content_size", simctl("ui", u, "content_size").stdout.strip())
            rec.setdefault("status_bar", "")
        if rec.get("status_bar"):
            rec["status_bar_warning"] = "원래 상태 막대 덮어쓰기가 있어 끝날 때 지우지 않습니다"
        else:
            simctl("status_bar", u, "override", "--time", "9:41", "--batteryState", "charged",
                   "--batteryLevel", "100", "--cellularBars", "4", "--wifiBars", "3")
            rec["status_bar_overridden"] = True
        simctl("ui", u, "appearance", "light")
        simctl("ui", u, "content_size", "large")
        save_state_file(run, data)


def state_restore(run: Path) -> list[str]:
    """원래 값으로 되돌린다. 하나가 실패해도 나머지를 계속하고, 실패를 모아 돌려준다."""
    data = load_state(run)
    problems = []
    for u, rec in data["devices"].items():
        steps = []
        if rec.get("appearance"):
            steps.append(("ui", u, "appearance", rec["appearance"]))
        if rec.get("content_size"):
            steps.append(("ui", u, "content_size", rec["content_size"]))
        if rec.get("status_bar_overridden"):
            steps.append(("status_bar", u, "clear"))
        if not rec.get("was_booted"):
            steps = [("shutdown", u)]  # 꺼져 있던 기기는 끄기만 한다(끄면 값은 의미가 없다)
        for s in steps:
            cp = simctl(*s, check=False)
            if cp.returncode != 0 and not (s[0] == "shutdown" and "current state: Shutdown" in cp.stderr):
                problems.append(f"{rec.get('name', u)}: {' '.join(s[:1] + s[2:])} 실패")
        release_lock(u)
        rec["restored"] = True
    save_state_file(run, data)
    return problems


# ---------------------------------------------------------------- 촬영

def _wait_ui(udid: str, settle_ms: int) -> None:
    mbm = os.environ.get("DR_MOBILEBUILDMCP") or shutil.which("mobilebuildmcp")
    if mbm and os.environ.get("DR_NO_WAIT_UI") != "1":
        cp = run_cmd([mbm, "ui-automation", "wait-for-ui", "--simulator-id", udid, "--predicate", "settled",
                      "--settled-duration-ms", str(settle_ms), "--timeout-ms", "8000", "--output", "json"],
                     timeout=60, check=False)
        if cp.returncode == 0:
            return
    time.sleep(settle_ms / 1000)


def _apply_mode(udid: str, mode: str) -> None:
    appearance, size = MODES[mode]
    simctl("ui", udid, "appearance", appearance)
    simctl("ui", udid, "content_size", size or "large")


def shot(run: Path, screen: str, state: str, modes: list[str], udids: list[str] | None,
         display: str | None, posture: str | None, parallel: int, settle_ms: int) -> list[dict]:
    data = load_state(run)
    devs = data["devices"]
    # 접이식 기기는 화면이 둘이라 자세와 화면을 정해야 찍힌다: 자세가 없으면 일반 기기만, 있으면 접이식 기기만 기본 대상
    targets = udids or [u for u, r in devs.items() if bool(r.get("foldable")) == bool(posture)]
    unknown = [u for u in targets if u not in devs]
    if unknown:
        raise DRError(f"상태를 저장하지 않은 기기입니다(먼저 state save): {', '.join(unknown)}", 2)
    if not targets:
        raise DRError("찍을 기기가 없습니다(접이식 기기는 --posture로 찍습니다)", 2)
    for u in targets:
        if devs[u].get("foldable") and not (posture and display):
            raise DRError(f"접이식 기기는 --posture와 --display를 함께 줍니다(duo set이 알려 준 화면): {devs[u]['name']}", 2)
        if posture and not devs[u].get("foldable"):
            raise DRError(f"접이식이 아닌 기기에는 자세가 없습니다: {devs[u]['name']}", 2)
    for m in modes:
        if m not in MODES:
            raise DRError(f"모르는 모드: {m} (light, dark, ax)", 2)
    if posture and posture not in POSTURES + ("current",):
        raise DRError(f"모르는 자세: {posture}", 2)
    name = f"{slug(screen)}-{slug(state)}"

    def one(u: str) -> list[dict]:
        rec = data["devices"][u]
        folder = run / "shots" / slug(rec["name"])
        if posture:
            folder = folder / posture
        folder.mkdir(parents=True, exist_ok=True)
        results = []
        try:
            for m in modes:
                _apply_mode(u, m)
                _wait_ui(u, settle_ms)
                out = folder / f"{name}.{m}.png"
                args = ["io", u, "screenshot"]
                if display and rec.get("foldable"):
                    args.append(f"--display={display}")
                cp = simctl(*args, str(out), timeout=30, check=False)
                item = {"device": rec["name"], "udid": u, "posture": posture, "screen": screen,
                        "state": state, "mode": m, "file": str(out.relative_to(run))}
                if cp.returncode == 0 and out.exists():
                    item["width"], item["height"] = png_size(out)
                    item["ok"] = True
                else:
                    item["ok"] = False
                    item["error"] = (cp.stderr or "screenshot 실패").strip()[:200]
                results.append(item)
        finally:
            _apply_mode(u, "light")  # 다음 화면 이동은 기본 모드에서
        return results

    out: list[dict] = []
    with cf.ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
        for res in ex.map(one, targets):
            out.extend(res)
    with open(run / "shots" / "index.jsonl", "a") as f:
        for item in out:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return out


# ---------------------------------------------------------------- Duo 자세

def gui_session() -> bool:
    """잠기지 않았는지까지는 모르지만, 적어도 GUI 로그인 세션(Aqua)인지 본다. SSH·launchd 백그라운드면 False."""
    cp = run_cmd(["launchctl", "managername"], timeout=10, check=False)
    return cp.stdout.strip() == "Aqua"


def _jxa(device_name: str, action: str, arg: str = "") -> subprocess.CompletedProcess:
    if not gui_session():
        raise DRError("GUI 로그인 세션에서 실행해야 합니다(지금은 백그라운드 세션이라 Device Hub를 조작할 수 없음)", 5)
    cmd = ["osascript", "-l", "JavaScript", str(HERE / "duo_posture.js"), device_name, action]
    if arg:
        cmd.append(arg)
    cp = run_cmd(cmd, timeout=60, check=False)
    if cp.returncode != 0:
        err = cp.stderr.strip()
        if "-1719" in err or "-25211" in err or "assistive" in err.lower() or "손쉬운 사용" in err:
            raise DRError("손쉬운 사용 권한이 없습니다(시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용)", 5)
        if "-10810" in err or "-600" in err:
            raise DRError("GUI 로그인 세션에서 실행해야 합니다(System Events·Device Hub를 열 수 없음)", 5)
        raise DRError(f"Device Hub 조작 실패: {err[:300]}")
    return cp


def duo_buttons(udid: str) -> list[str]:
    name = _device_name(udid)
    out = _jxa(name, "list").stdout
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _device_name(udid: str) -> str:
    for d in list_devices():
        if d["udid"] == udid:
            return d["name"]
    raise DRError(f"기기를 찾지 못했습니다: {udid}", 4)


def _press(name: str, button: str) -> None:
    if button not in DUO_BUTTONS:
        raise DRError(f"정하지 않은 버튼은 누르지 않습니다: {button}", 2)
    _jxa(name, "press", button)
    time.sleep(float(os.environ.get("DR_POSTURE_WAIT", "3")))


def _inner_orientation(run: Path, udid: str) -> int:
    """펼친 상태의 안쪽 화면이 가로면 0, 세로면 1. 버튼을 눌렀다는 사실 대신 찍은 이미지로 판정한다."""
    tmp = run / "shots" / ".orientation.png"
    cp = simctl("io", udid, "screenshot", "--display=primary-1", str(tmp), timeout=20, check=False)
    if cp.returncode != 0 or not tmp.exists():
        raise DRError("안쪽 화면을 찍지 못했습니다")
    w, h = png_size(tmp)
    tmp.unlink(missing_ok=True)
    return 0 if w > h else 1


def _rotate_to(run: Path, udid: str, name: str, want: int) -> None:
    for i in range(4):
        if _inner_orientation(run, udid) == want:
            return
        if i < 3:
            _press(name, "Rotate Right")
    raise DRError("안쪽 화면 방향을 맞추지 못했습니다")


def duo_set(run: Path, udid: str, posture: str) -> str:
    """자세를 바꾸고 찍을 display 이름을 돌려준다. Device Hub 창은 하나라 전역 잠금을 건다."""
    if posture not in POSTURES:
        raise DRError(f"모르는 자세: {posture}", 2)
    data = load_state(run)
    rec = data["devices"].get(udid)
    if not rec:
        raise DRError("상태를 저장하지 않은 기기입니다(먼저 state save)", 2)
    name = rec["name"]
    acquire_lock("devicehub")
    try:
        if "posture_start" not in rec:
            rec["posture_start"] = "open-landscape"  # 처음 자세는 알 수 없어 되돌릴 기준을 정해 둔다
            save_state_file(run, data)
        _press(name, "Open")
        if posture == "closed":
            _rotate_to(run, udid, name, 0)
            _press(name, "Closed")
            return "primary"
        _rotate_to(run, udid, name, 1 if posture.startswith("rot") else 0)
        if posture.endswith("half"):
            _press(name, "Partially Open")
        return "primary-1"
    finally:
        release_lock("devicehub")


def duo_restore(run: Path, udid: str) -> None:
    data = load_state(run)
    rec = data["devices"].get(udid, {})
    name = rec.get("name") or _device_name(udid)
    acquire_lock("devicehub")
    try:
        _press(name, "Open")
        _rotate_to(run, udid, name, 0)
    finally:
        release_lock("devicehub")


# ---------------------------------------------------------------- 보고서

def report(run: Path) -> Path:
    """실행 폴더의 findings.md와 사진으로 report.html을 만든다. 사진은 상대 경로로 걸어 폴더째 옮길 수 있다."""
    findings = (run / "findings.md").read_text() if (run / "findings.md").exists() else "(findings.md 없음)"
    items = []
    idx = run / "shots" / "index.jsonl"
    if idx.exists():
        for line in idx.read_text().splitlines():
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    groups: dict[str, list[dict]] = {}
    for it in items:
        if it.get("ok"):
            groups.setdefault(f"{it['screen']} · {it['state']}", []).append(it)
    parts = [
        "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>",
        f"<title>디자인 검토 {html.escape(run.name)}</title>",
        "<style>body{font:15px/1.6 -apple-system,sans-serif;max-width:1200px;margin:2rem auto;padding:0 1rem}"
        "pre{white-space:pre-wrap;background:#f6f6f6;padding:1rem;border-radius:8px}"
        "figure{display:inline-block;margin:.5rem;vertical-align:top;text-align:center}"
        "figure img{max-height:420px;border:1px solid #ddd;border-radius:6px}"
        "figcaption{font-size:12px;color:#555}@media(prefers-color-scheme:dark){body{background:#111;color:#eee}"
        "pre{background:#222}figcaption{color:#aaa}}</style></head><body>",
        f"<h1>디자인 검토 — {html.escape(run.parent.name)} / {html.escape(run.name)}</h1>",
        "<h2>지적</h2>", f"<pre>{html.escape(findings)}</pre>", "<h2>화면</h2>",
    ]
    for key in sorted(groups):
        parts.append(f"<h3>{html.escape(key)}</h3><div>")
        for it in groups[key]:
            cap = " · ".join(x for x in (it["device"], it.get("posture") or "", it["mode"]) if x)
            parts.append(f"<figure><img loading='lazy' src='{html.escape(it['file'])}' alt='{html.escape(cap)}'>"
                         f"<figcaption>{html.escape(cap)}</figcaption></figure>")
        parts.append("</div>")
    parts.append("</body></html>")
    out = run / "report.html"
    out.write_text("\n".join(parts))
    return out


# ---------------------------------------------------------------- CLI

def _opts(args: list[str]) -> tuple[list[str], dict[str, str]]:
    pos, opts = [], {}
    for a in args:
        if a.startswith("--"):
            k, _, v = a[2:].partition("=")
            opts[k] = v if v else "1"
        else:
            pos.append(a)
    return pos, opts


def _run_path(p: str) -> Path:
    path = Path(p).expanduser().resolve()
    if not path.is_dir():
        raise DRError(f"실행 폴더가 없습니다: {p}", 2)
    return path


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    pos, opts = _opts(rest)
    try:
        if cmd == "devices":
            devs = list_devices()
            if "json" in opts:
                print(json.dumps(devs, ensure_ascii=False, indent=2))
            else:
                for d in devs:
                    size = " / ".join(f"{x['name']} {x['width_pt']}×{x['height_pt']}pt" for x in d["displays"])
                    fold = " · 접이식" if d["foldable"] else ""
                    print(f"{d['name']}@{d['runtime']}\t{d['state']}\t{d['udid']}\t{size}{fold}")
        elif cmd == "resolve":
            if not pos:
                raise DRError("기기를 지정하세요", 2)
            specs = [s for p in pos for s in p.split(",")]
            print(json.dumps(resolve(specs), ensure_ascii=False, indent=2))
        elif cmd == "rundir":
            if not pos:
                raise DRError("저장소 이름을 지정하세요", 2)
            removed = cleanup()
            path = make_rundir(pos[0])
            for r in removed:
                print(f"보관 기간이 지나 지움: {r}", file=sys.stderr)
            print(path)
        elif cmd == "cleanup":
            days = int(opts["days"]) if "days" in opts else None
            for r in cleanup(days):
                print(f"지움: {r}")
        elif cmd == "state":
            if len(pos) < 2:
                raise DRError("state save|prepare|restore <실행 폴더> ...", 2)
            sub, run = pos[0], _run_path(pos[1])
            if sub == "save":
                if len(pos) < 3:
                    raise DRError("UDID를 지정하세요", 2)
                print(json.dumps(state_save(run, pos[2:]), ensure_ascii=False, indent=2))
            elif sub == "prepare":
                state_prepare(run)
                print("준비함: 9:41·배터리 100%·라이트·기본 글자 크기")
            elif sub == "restore":
                problems = state_restore(run)
                for p in problems:
                    print(f"되돌리지 못함: {p}", file=sys.stderr)
                print("되돌림" if not problems else "일부 되돌리지 못함")
                return 1 if problems else 0
            else:
                raise DRError(f"모르는 state 명령: {sub}", 2)
        elif cmd == "shot":
            if not pos or "screen" not in opts:
                raise DRError("shot <실행 폴더> --screen=<ID>", 2)
            res = shot(_run_path(pos[0]), opts["screen"], opts.get("state", "default"),
                       (opts.get("modes") or "light,dark,ax").split(","),
                       opts["devices"].split(",") if opts.get("devices") else None,
                       opts.get("display"), opts.get("posture"),
                       int(opts.get("parallel") or 2), int(opts.get("settle-ms") or 1000))
            for it in res:
                mark = "찍음" if it["ok"] else "실패"
                size = f" {it.get('width')}×{it.get('height')}" if it["ok"] else f" — {it.get('error')}"
                print(f"{mark} {it['file']}{size}")
            return 0 if all(it["ok"] for it in res) else 1
        elif cmd == "duo":
            if not pos:
                raise DRError("duo buttons|set|restore ...", 2)
            sub = pos[0]
            if sub == "buttons" and len(pos) == 2:
                btns = duo_buttons(pos[1])
                for b in btns:
                    print(b)
                missing = [b for b in DUO_BUTTONS if b not in btns]
                if missing:
                    print(f"없는 버튼: {', '.join(missing)}", file=sys.stderr)
                    return 1
            elif sub == "set" and len(pos) == 4:
                print(duo_set(_run_path(pos[1]), pos[2], pos[3]))
            elif sub == "restore" and len(pos) == 3:
                duo_restore(_run_path(pos[1]), pos[2])
                print("펼침 + 안쪽 가로로 되돌림")
            else:
                raise DRError("duo buttons <UDID> | set <실행 폴더> <UDID> <자세> | restore <실행 폴더> <UDID>", 2)
        elif cmd == "report":
            if not pos:
                raise DRError("report <실행 폴더>", 2)
            print(report(_run_path(pos[0])))
        else:
            raise DRError(f"모르는 명령: {cmd}", 2)
    except DRError as e:
        print(f"오류: {e}", file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
