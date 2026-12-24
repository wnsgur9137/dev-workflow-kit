#!/usr/bin/env python3
"""/workflow:design-review 도우미 — iOS 시뮬레이터 기기 고르기·상태 저장과 되돌리기·여러 기기 동시 촬영·Duo 자세·실행 폴더.

표준 라이브러리만 쓴다. 시뮬레이터는 `xcrun simctl`로 다루고(환경 변수 DR_SIMCTL로 바꿀 수 있음),
화면 요소 읽기·누르기·스크롤과 Duo 자세는 AXe(https://github.com/cameroncooke/AXe, 2.3.0 이상)로 한다(DR_AXE로 경로를 줄 수 있음).
AXe가 없으면 Duo 자세만 같은 폴더의 duo_posture.js(JXA)로 Device Hub 버튼을 눌러 바꾼다(DR_DUO_BACKEND=auto|axe|devicehub).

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
  design_review.py ui check
  design_review.py ui list <실행 폴더> <UDID> [--all]
  design_review.py ui tap <실행 폴더> <UDID> --id=<식별자>|--label=<이름> [--type=<종류>] [--expect=<이름|식별자>]
  design_review.py ui scroll <실행 폴더> <UDID> --to-id=<식별자>|--to-label=<이름>|--to-end
                             [--inside-id=<식별자>] [--direction=up|down|left|right]
  design_review.py duo check <UDID>
  design_review.py duo buttons <UDID>
  design_review.py duo set <실행 폴더> <UDID> <closed|half|open|rothalf|rotopen>
  design_review.py duo restore <실행 폴더> <UDID>
  design_review.py report <실행 폴더>

종료 코드: 0 성공 · 1 실패 · 2 인자 오류 · 3 기기 이름이 여럿과 맞음 · 4 기기 없음
          · 5 손쉬운 사용 권한·GUI 없음(또는 쓸 수 있는 AXe 없음) · 6 기기 잠김
"""
from __future__ import annotations

import concurrent.futures as cf
import contextlib
import datetime as dt
import fcntl
import getpass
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
import threading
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
# 검증한 첫 버전. 1.x는 펼친 Duo에서 탭이 성공했다고 알리지만 안쪽 화면에 닿지 않는다(ADR-015).
AXE_MIN = (2, 3, 0)
AXE_INSTALL = "brew install cameroncooke/axe/axe"
DUO_HALF = 130  # 반쯤 접힘 — Device Hub "Partially Open"과 같은 각도
# AXe displays의 화면 역할 → simctl io --display 이름
AXE_DISPLAYS = {"outer": "primary", "inner": "primary-1"}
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
    s = SAFE_NAME.sub("-", name.strip()).strip("-.")
    return s or "_"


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
                hits = [d for d in devices if d["name"] == name and (not ver or d["runtime"] == ver or d["runtime"].startswith(ver + "."))]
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

def make_rundir(repo: str, root: Path | None = None, subs: tuple[str, ...] = ("shots", "ax", "sheets")) -> Path:
    """root는 실행 폴더의 뿌리(기본 state_root()). 기기 잠금은 root와 관계없이 늘 state_root()에 둔다."""
    base = (root or state_root()) / slug(repo)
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
    for sub in subs:
        (path / sub).mkdir()
    return path


def cleanup(days: int | None = None, root: Path | None = None) -> list[str]:
    """이름의 시각이 보관 기간을 넘은 실행 폴더를 지운다. 링크·이름 형식이 다른 것은 건드리지 않는다."""
    if days is None:
        try:
            days = int(os.environ.get("DR_RETENTION_DAYS") or RETENTION_DAYS_DEFAULT)
        except ValueError:
            days = RETENTION_DAYS_DEFAULT  # 잘못된 값으로 실행 폴더 만들기까지 막지 않는다
    if days <= 0:
        return []
    root = root or state_root()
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
                try:
                    st = json.loads((run / "device-state.json").read_text())
                    if any(not r.get("restored") for r in st.get("devices", {}).values()):
                        continue  # 기기를 되돌리지 않은 실행은 원래 값이 여기에만 있다 — 지우지 않는다
                except (OSError, ValueError):
                    pass
                try:
                    if not json.loads((run / "mac-state.json").read_text()).get("restored"):
                        continue  # macOS 검토를 되돌리지 않은 실행 — 앱 설정 백업·원래 화면 모드가 여기에만 있다
                except FileNotFoundError:
                    pass
                except (OSError, ValueError):
                    continue  # 읽을 수 없으면 지우지 않는다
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


@contextlib.contextmanager
def _locks_mutex():
    """잠금을 판정·만들기·지우기하는 짧은 구간을 프로세스끼리 줄 세운다(경쟁으로 남의 잠금을 지우지 않게)."""
    d = state_root() / "locks"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / ".mutex", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _owner_of(p: Path) -> str:
    try:
        return (p / "owner").read_text().strip()
    except OSError:
        return ""


def _lock_held(owner: str, name: str) -> bool:
    """잠금 주인이 아직 살아 있는지. 'pid:<n>'은 프로세스, 'run:<폴더>'는 그 실행 폴더가 있고
    그 기기를 아직 되돌리지 않았는지(기록을 쓰기 전이어도 잡힌 것으로 본다)."""
    kind, _, val = owner.partition(":")
    if kind == "pid":
        try:
            return _pid_alive(int(val))
        except ValueError:
            return False
    if kind == "run":
        run = Path(val)
        if not run.is_dir():
            return False
        if name.startswith("mac-"):  # macOS 검토(mac_review.py)의 잠금 — 그 실행의 mac-state.json
            try:
                st = json.loads((run / "mac-state.json").read_text())
            except FileNotFoundError:
                return True  # iOS와 같이 잡힌 것으로 본다(save는 잠금 전에 상태를 쓴다)
            except (OSError, ValueError):
                return True
            if st.get("saving"):  # 저장 중 — 저장하던 프로세스가 죽었으면 놓아 준다
                pid = st.get("saver_pid")
                return isinstance(pid, int) and pid > 0 and _pid_alive(pid)
            return not st.get("restored")
        try:
            rec = json.loads((run / "device-state.json").read_text())["devices"].get(name)
        except FileNotFoundError:
            return True
        except (OSError, ValueError, KeyError):
            return True  # 읽는 도중(쓰는 중)일 수 있다 — 빼앗지 않는다
        return not (rec and rec.get("restored"))
    return False


def acquire_lock(name: str, run: Path | None = None) -> None:
    """기기 잠금(run 지정)은 그 실행이 되돌릴 때까지, 그 밖은 이 프로세스가 살아 있는 동안 유효하다.
    주인이 끝난 잠금은 풀고 다시 잡는다. 같은 주인이 다시 잡으면 그대로 둔다."""
    owner = f"run:{run}" if run else f"pid:{os.getpid()}"
    p = lock_path(name)
    with _locks_mutex():
        if p.exists():
            cur = _owner_of(p)
            if cur == owner:
                return
            if cur and _lock_held(cur, name):
                cmd = "mac_review.py restore" if name.startswith("mac-") else "state restore"
                hint = f" — 그 실행이 끝났으면 `{cmd} {cur[4:]}`" if cur.startswith("run:") else ""
                raise DRError(f"다른 실행이 쓰는 중입니다: {name} ({cur}){hint}", 6)
            shutil.rmtree(p, ignore_errors=True)
        p.mkdir()
        (p / "owner").write_text(owner + "\n")


def release_lock(name: str, run: Path | None = None) -> None:
    """내가 잡은 잠금만 푼다."""
    owner = f"run:{run}" if run else f"pid:{os.getpid()}"
    p = lock_path(name)
    with _locks_mutex():
        if p.exists() and _owner_of(p) == owner:
            shutil.rmtree(p, ignore_errors=True)


def _own_device(run: Path, udid: str) -> None:
    """이 실행이 그 기기를 아직 쥐고 있는지. 되돌린 뒤나 남의 잠금이면 기기를 건드리지 않는다."""
    rec = load_state(run)["devices"].get(udid)
    if not rec or rec.get("restored"):
        raise DRError(f"이 실행이 쥔 기기가 아닙니다(되돌렸거나 저장 전): {udid} — 다시 `state save`", 6)
    if _owner_of(lock_path(udid)) != f"run:{run}":
        raise DRError(f"기기 잠금이 이 실행의 것이 아닙니다: {udid}", 6)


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


def _device_dir(rec: dict, others: list[dict]) -> str:
    """스크린샷 폴더 이름. 이름이 같은 기기가 이미 있으면 버전을, 그래도 겹치면 UDID 앞부분을 붙인다."""
    used = {(o.get("dir") or "").lower() for o in others}  # macOS 파일 시스템은 대소문자를 구별하지 않는다
    cands = [] if any(o["name"] == rec["name"] for o in others) else [slug(rec["name"])]
    cands += [slug(f"{rec['name']}@{rec['runtime']}"), slug(f"{rec['name']}-{rec['udid'][:8]}"), slug(rec["udid"])]
    return next(c for c in cands if c.lower() not in used)


def state_save(run: Path, udids: list[str]) -> dict:
    devices = {d["udid"]: d for d in list_devices()}
    for u in udids:
        if u not in devices:
            raise DRError(f"기기를 찾지 못했습니다: {u}", 4)
    locked = []
    try:
        for u in udids:
            acquire_lock(u, run)
            locked.append(u)
    except DRError:
        for u in locked:
            release_lock(u, run)
        raise
    data = load_state(run)
    try:
        _save_records(run, data, udids, devices)
    except BaseException:
        # 기록을 쓰기 전에 실패한 기기의 잠금은 되돌릴 값이 없으니 바로 푼다(남으면 restore로도 풀 수 없다)
        for u in locked:
            if u not in load_state(run)["devices"]:
                release_lock(u, run)
        raise
    return data


def _save_records(run: Path, data: dict, udids: list[str], devices: dict) -> None:
    for u in udids:
        if u in data["devices"]:
            rec = data["devices"][u]
            if rec.pop("restored", None):
                # 되돌린 뒤라 기기는 원래 상태다 — 바꾼 표시를 지운다(prepare가 다시 정한다)
                rec.pop("prepared", None)
                rec.pop("status_bar_overridden", None)
            save_state_file(run, data)
            continue
        d = devices[u]
        rec = {"name": d["name"], "udid": u, "runtime": d["runtime"], "was_booted": d["state"] == "Booted",
               "foldable": d["foldable"], "displays": d["displays"]}
        rec["dir"] = _device_dir(rec, list(data["devices"].values()))
        if rec["was_booted"]:
            rec["appearance"] = simctl("ui", u, "appearance").stdout.strip()
            rec["content_size"] = simctl("ui", u, "content_size").stdout.strip()
            rec["status_bar"] = _status_overrides(u)
        data["devices"][u] = rec
        save_state_file(run, data)


def state_prepare(run: Path) -> None:
    data = load_state(run)
    for u, rec in data["devices"].items():
        if rec.get("restored"):
            continue
        _own_device(run, u)
        if not rec.get("was_booted"):
            simctl("boot", u, check=False)
            simctl("bootstatus", u, "-b", timeout=600)
            # 꺼져 있던 기기도 화면 모드·글자 크기는 기기 설정이라 꺼도 남는다 — 켠 직후 값을 원래 값으로 저장한다
            rec.setdefault("appearance", simctl("ui", u, "appearance").stdout.strip())
            rec.setdefault("content_size", simctl("ui", u, "content_size").stdout.strip())
            rec.setdefault("status_bar", _status_overrides(u))
            save_state_file(run, data)
        if rec.get("status_bar"):
            rec["status_bar_warning"] = "원래 상태 막대 덮어쓰기가 있어 끝날 때 지우지 않습니다"
        else:
            rec["status_bar_overridden"] = True  # 명령보다 먼저 저장해 중간에 실패해도 되돌리게 한다(덮어쓰기는 여러 번 해도 같다)
            save_state_file(run, data)
            simctl("status_bar", u, "override", "--time", "9:41", "--batteryState", "charged",
                   "--batteryLevel", "100", "--cellularBars", "4", "--wifiBars", "3")
        rec["prepared"] = True  # 이제 값을 바꾼다 — 끝날 때 꺼져 있어도 켜서 되돌려야 한다
        save_state_file(run, data)
        simctl("ui", u, "appearance", "light")
        simctl("ui", u, "content_size", "large")


def state_restore(run: Path) -> list[str]:
    """원래 값으로 되돌린다. 이미 되돌린 기기는 건너뛴다(그사이 다른 실행이 잡았을 수 있다).
    하나가 실패해도 나머지를 계속하고, 실패한 기기는 잠금을 유지한 채 실패를 돌려준다."""
    data = load_state(run)
    problems = []
    try:
        booted = {d["udid"] for d in list_devices() if d["state"] == "Booted"}
    except DRError as e:
        return [f"기기 목록을 읽지 못해 아무것도 되돌리지 않음: {e}"]
    for u, rec in data["devices"].items():
        if rec.get("restored"):
            continue
        with _locks_mutex():
            owner = _owner_of(lock_path(u))
        if owner not in ("", f"run:{run}"):
            problems.append(f"{rec.get('name', u)}: 잠금이 다른 실행에 있어 건드리지 않음")
            continue
        if owner == "":
            problems.append(f"경고: {rec.get('name', u)}: 잠금이 없어져 있었음(누가 지웠을 수 있음) — 되돌리기는 진행")
        steps = []
        changed = rec.get("prepared") or rec.get("status_bar_overridden")
        if changed and u not in booted:
            # 도중에 꺼졌어도 바뀐 값은 기기 설정에 남는다 — 켜서 되돌린다(원래 켜져 있던 기기는 켠 채로 둔다).
            # 값을 바꾸기 전에 끝났으면 켤 필요가 없다.
            steps += [("boot", u), ("bootstatus", u, "-b")]
        if changed and rec.get("appearance"):
            steps.append(("ui", u, "appearance", rec["appearance"]))
        if changed and rec.get("content_size"):
            steps.append(("ui", u, "content_size", rec["content_size"]))
        if rec.get("status_bar_overridden"):
            steps.append(("status_bar", u, "clear"))
        if not rec.get("was_booted"):
            steps.append(("shutdown", u))  # 원래 꺼져 있던 기기만 끈다
        failed = []
        for s_ in steps:
            label = " ".join(s_[:1] + s_[2:])
            try:
                cp = simctl(*s_, check=False, timeout=600 if s_[0] == "bootstatus" else 120)
            except DRError as e:  # 시간 초과 — 이 기기만 멈추고 다음 기기로
                failed.append(f"{label} ({e})")
                break
            if cp.returncode != 0 and not (s_[0] in ("shutdown", "boot") and "current state:" in cp.stderr):
                failed.append(label)
                if s_[0] in ("boot", "bootstatus"):
                    break  # 켜지 못했으면 나머지 단계도 실패한다
        if failed:
            rec["restore_failed"] = failed
            problems.append(f"{rec.get('name', u)}: {', '.join(failed)} 실패 — 잠금을 유지함, 다시 `state restore {run}`")
        else:
            rec.pop("restore_failed", None)
            rec["restored"] = True
            save_state_file(run, data)
            release_lock(u, run)
    # 기록 없이 남은 이 실행의 잠금(save 도중 강제 종료 등)은 기기를 건드리지 않았으므로 푼다
    locks = state_root() / "locks"
    if locks.is_dir():
        for p in locks.glob("*.lock"):
            name = p.name[:-5]
            if name not in data["devices"] and _owner_of(p) == f"run:{run}":
                release_lock(name, run)
    save_state_file(run, data)
    return problems


# ---------------------------------------------------------------- 화면 요소·누르기 (AXe)

class AxeError(DRError):
    """AXe가 돌려준 실패. axe_code는 AXe의 오류 코드(elementNotFound 등)."""

    def __init__(self, message: str, axe_code: str = ""):
        super().__init__(message)
        self.axe_code = axe_code


_axe_versions: dict[str, tuple[int, int, int] | None] = {}


def _axe_bin() -> str | None:
    return os.environ.get("DR_AXE") or shutil.which("axe")


def _axe_probe() -> tuple[int, int, int] | None:
    """PATH(또는 DR_AXE)의 AXe 버전. 이름이 같은 다른 프로그램(Deque axe 등)이거나 읽지 못하면 None."""
    binary = _axe_bin()
    if not binary:
        return None
    if binary not in _axe_versions:
        ver = None
        with contextlib.suppress(OSError, DRError):
            cp = run_cmd([binary, "--version"], timeout=20, check=False)
            m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (cp.stdout or "").strip())
            if cp.returncode == 0 and m:
                ver = tuple(int(x) for x in m.groups())
        _axe_versions[binary] = ver  # type: ignore[assignment]
    return _axe_versions[binary]


def axe_version() -> str | None:
    """쓸 수 있는(AXE_MIN 이상) AXe의 버전. 없으면 None."""
    ver = _axe_probe()
    return ".".join(map(str, ver)) if ver and ver >= AXE_MIN else None


def axe_require() -> str:
    ver = axe_version()
    if ver:
        return ver
    found, need = _axe_probe(), ".".join(map(str, AXE_MIN))
    why = ("AXe를 찾지 못했습니다" if not _axe_bin() else
           f"AXe 버전을 읽지 못했습니다({_axe_bin()})" if not found else
           f"AXe {'.'.join(map(str, found))} — {need} 이상이 필요합니다")
    raise DRError(f"{why} (설치: {AXE_INSTALL})", 5)


def axe(udid: str, *args: str, timeout: float = 60):
    """AXe 명령을 JSON 출력으로 실행하고 결과(data.result)를 돌려준다."""
    label = " ".join(args[:2])
    try:
        cp = run_cmd([_axe_bin() or "axe", "--output", "json", *args, "--udid", udid], timeout=timeout, check=False)
    except OSError as e:
        raise DRError(f"AXe를 실행하지 못했습니다: {e}") from e
    try:
        env = json.loads(cp.stdout)
        failed, err, data = env["didError"], env.get("error") or {}, env.get("data") or {}
        err = err if isinstance(err, dict) else {"message": err}
        result = data.get("result")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise AxeError(f"axe {label} 출력을 읽지 못했습니다: {(cp.stderr or cp.stdout).strip()[:300]}") from e
    if failed or cp.returncode != 0:
        raise AxeError(f"axe {label} 실패: {str(err.get('message') or cp.stderr).strip()[:300]}", str(err.get("code") or ""))
    return result


def _flatten(node, out: list[dict]) -> None:
    if isinstance(node, list):
        for n in node:
            _flatten(n, out)
    elif isinstance(node, dict):
        f = node.get("frame")
        if node.get("type") and isinstance(f, dict):
            out.append({
                "type": node["type"],
                "label": node.get("AXLabel") or "",
                "id": node.get("AXUniqueId") or "",
                "value": "" if node.get("AXValue") is None else str(node["AXValue"]),
                "enabled": node.get("enabled") is not False,
                "frame": [round(float(f.get(k) or 0), 1) for k in ("x", "y", "width", "height")],
            })
        for key in ("roots", "children"):
            _flatten(node.get(key), out)


def ui_elements(udid: str) -> list[dict]:
    """켜진 화면의 요소를 읽는 순서대로. 이름·식별자·값이 없는 묶음(Group 등)은 빼고, 이름 없는 버튼·이미지는 남긴다."""
    for i in range(2):
        try:
            out: list[dict] = []
            try:
                _flatten(axe(udid, "describe-ui"), out)
            except (ValueError, TypeError, AttributeError) as e:
                raise AxeError(f"axe describe-ui 출력 형식이 다릅니다: {e}") from e
            if not out:
                raise AxeError("axe describe-ui가 요소를 하나도 돌려주지 않았습니다")
            break
        except AxeError:
            if i:
                raise
            time.sleep(1)  # 부팅 직후·부하가 클 때 첫 읽기가 시간 초과로 실패할 수 있다 — 읽기만 한 번 다시 한다
    return [e for e in out if e["label"] or e["id"] or e["value"] or e["type"] not in ("Group", "Other", "GenericElement")]


def _look(elements: list[dict]) -> list[tuple]:
    """화면이 달라졌는지 비교할 값 — 보이는 내용(이름·값·활성·위치)만. 종류·식별자·순서는 뺀다: 화면이 그대로여도
    접근성 트리가 늦게 다듬어져 같은 자리의 StaticText가 Button으로 바뀌고 식별자가 붙는다(2026-12-23 실측)."""
    return sorted((e["label"], e["value"], e["enabled"], *e["frame"]) for e in elements)


def _settled(udid: str, hold: float, limit: float = 8) -> tuple[list[dict], bool]:
    """요소가 hold초 동안 그대로일 때의 (목록, True). limit초가 지나면(계속 움직이는 화면) (마지막 목록, False).
    읽기 자체가 hold보다 오래 걸려도 적어도 한 번은 다시 읽어 비교한다."""
    start = time.monotonic()
    last = ui_elements(udid)
    since = time.monotonic()
    while True:
        time.sleep(0.2)
        cur = ui_elements(udid)
        now = time.monotonic()
        if _look(cur) != _look(last):
            since = now
        last = cur
        if now - since >= hold:
            return last, True
        if now - start >= limit:
            return last, False


def _dump_ui(run: Path, rec: dict, posture: str | None, filename: str, screen: str, state: str) -> Path:
    folder = run / "ax" / (rec.get("dir") or slug(rec["name"]))
    if posture:
        folder = folder / posture
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / filename
    out.unlink(missing_ok=True)  # 이전 목록이 남아 새 목록처럼 보이지 않게
    out.write_text(json.dumps({
        "device": rec["name"], "udid": rec["udid"], "posture": posture, "screen": screen, "state": state,
        "frame_unit": "pt [x, y, width, height]", "elements": ui_elements(rec["udid"]),
    }, ensure_ascii=False, indent=1))
    return out


def ui_tap(run: Path, udid: str, key: str, value: str, kind: str | None = None, expect: str | None = None) -> None:
    """요소 하나를 누르고 화면이 정말 바뀌었는지 확인한다. expect가 있으면 누르기 전에는 없던 그 이름·식별자가 보일 때까지 기다린다.
    저절로 바뀌는 화면을 누른 결과로 보지 않게, 요소가 나타나고 화면이 멈춘 뒤에 누르기 전 모습을 잡는다."""
    axe_require()
    _own_device(run, udid)

    def shows(els: list[dict]) -> bool:
        return any(expect in (e["label"], e["id"]) for e in els)

    for _ in range(10):  # 아직 안 보이면 기다린다. 끝까지 없으면 AXe가 아래에서 알려 준다
        if any(e[key] == value and kind in (None, e["type"]) for e in ui_elements(udid)):
            break
        time.sleep(0.5)
    els, stable = _settled(udid, 0.5 if expect else 1.2, 5)  # expect가 없으면 1초마다 바뀌는 타이머도 걸러야 한다
    if expect and shows(els):
        raise DRError(f"'{expect}'은(는) 누르기 전부터 보여 도착을 확인할 수 없습니다 — 도착 화면에만 있는 이름·식별자를 쓰세요(누르지 않음)", 2)
    if not stable and not expect:
        raise DRError("화면이 계속 바뀌어 누른 결과를 확인할 수 없습니다 — --expect를 붙이세요(누르지 않음)")
    before = _look(els)
    axe(udid, "tap", f"--{key}={value}", *([f"--element-type={kind}"] if kind else []))
    cur, start = None, time.monotonic()
    for _ in range(12):
        time.sleep(0.4)
        cur = None
        with contextlib.suppress(DRError):  # 시간 초과 포함. 눌린 뒤다 — 못 읽었다고 "안 눌림"으로 끝내지 않는다
            cur = ui_elements(udid)
        if cur is not None and (shows(cur) if expect else _look(cur) != before):
            with contextlib.suppress(DRError):
                _settled(udid, 0.4, 4)
            return
        if time.monotonic() - start > 60:
            break
    if cur is None:
        raise DRError("눌렀지만 화면을 읽지 못해 결과를 모릅니다 — 다시 누르기 전에 ui list나 스크린샷으로 지금 화면을 확인하세요")
    if _look(cur) == before:
        raise DRError("눌렀지만 화면이 그대로입니다 — 이미 그 화면이거나 탭이 듣지 않았습니다")
    raise DRError(f"눌러서 화면은 바뀌었지만 '{expect}'이(가) 보이지 않습니다 — 지금 화면을 확인하세요")


def ui_scroll(run: Path, udid: str, target: str | None, inside: str | None, direction: str) -> None:
    axe_require()
    _own_device(run, udid)
    if direction not in ("up", "down", "left", "right"):
        raise DRError(f"모르는 방향: {direction} (up, down, left, right)", 2)
    gesture = ["gesture", f"scroll-{direction}", *([f"--inside-id={inside}"] if inside else [])]
    if target:
        axe(udid, *gesture, target, timeout=120)
        _settled(udid, 0.4, 4)
        return
    last = _look(_settled(udid, 0.4, 4)[0])
    for i in range(30):
        axe(udid, *gesture, "--distance", "0.6")
        cur = _look(_settled(udid, 0.4, 4)[0])
        if cur == last:
            if i == 0:
                raise DRError("움직이지 않음 — 내용이 한 화면에 다 들어가거나 이미 끝이면 정상입니다. 아니면 --inside-id로 스크롤할 목록을 지정하세요")
            return
        last = cur
    raise DRError("30번 스크롤해도 끝나지 않습니다")


# ---------------------------------------------------------------- 촬영

def _wait_ui(udid: str, settle_ms: int) -> None:
    """화면 요소가 settle_ms 동안 그대로일 때까지(최대 8초) 기다린다. 모드 전환 애니메이션은 요소에 드러나지 않으므로
    적어도 settle_ms는 기다린다. AXe가 없거나 읽지 못하면 정해진 시간만 기다린다."""
    if os.environ.get("DR_NO_WAIT_UI") != "1" and axe_version():
        with contextlib.suppress(DRError):
            _settled(udid, settle_ms / 1000)
            return
    time.sleep(settle_ms / 1000)


def _apply_mode(udid: str, mode: str) -> None:
    appearance, size = MODES[mode]
    simctl("ui", udid, "appearance", appearance)
    simctl("ui", udid, "content_size", size or "large")


def shot(run: Path, screen: str, state: str, modes: list[str], udids: list[str] | None,
         display: str | None, posture: str | None, parallel: int, settle_ms: int) -> list[dict]:
    data = load_state(run)
    devs = {u: r for u, r in data["devices"].items() if not r.get("restored")}
    # 접이식 기기는 화면이 둘이라 자세와 화면을 정해야 찍힌다: 자세가 없으면 일반 기기만, 있으면 접이식 기기만 기본 대상
    targets = udids or [u for u, r in devs.items() if bool(r.get("foldable")) == bool(posture)]
    released = [u for u in targets if u not in devs and data["devices"].get(u, {}).get("restored")]
    if released:
        raise DRError(f"이미 되돌린 기기입니다 — 다시 찍으려면 `state save {run} <UDID>` → `state prepare {run}`부터: {', '.join(released)}", 6)
    unknown = [u for u in targets if u not in devs]
    if unknown:
        raise DRError(f"이 실행이 쥔 기기가 아닙니다(먼저 state save): {', '.join(unknown)}", 2)
    if not targets:
        raise DRError("찍을 기기가 없습니다(접이식 기기는 --posture로 찍습니다)", 2)
    for m in modes:
        if m not in MODES:
            raise DRError(f"모르는 모드: {m} (light, dark, ax)", 2)
    if posture and posture not in POSTURES + ("current",):
        raise DRError(f"모르는 자세: {posture}", 2)
    if not 1 <= parallel <= 6:
        raise DRError("--parallel은 1~6입니다", 2)
    for u in targets:
        if devs[u].get("foldable") and not (posture and display):
            raise DRError(f"접이식 기기는 --posture와 --display를 함께 줍니다(duo set이 알려 준 화면): {devs[u]['name']}", 2)
        if posture and not devs[u].get("foldable"):
            raise DRError(f"접이식이 아닌 기기에는 자세가 없습니다: {devs[u]['name']}", 2)
        _own_device(run, u)
    # 모드를 바꾸기 전에 "값을 바꿈" 표시를 남긴다(prepare 없이 찍어도 restore가 되돌리게)
    for u in targets:
        data["devices"][u]["prepared"] = True
    save_state_file(run, data)
    name = f"{slug(screen)}-{slug(state)}"
    index = run / "shots" / "index.jsonl"
    write_lock = threading.Lock()
    ax_mode = next((m for m in modes if m != "ax"), None)  # 요소 목록은 기본 글자 크기에서 한 번만

    def record(item: dict) -> None:
        with write_lock, open(index, "a") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")

    def one(u: str) -> list[dict]:
        rec = devs[u]
        folder = run / "shots" / (rec.get("dir") or slug(rec["name"]))
        if posture:
            folder = folder / posture
        folder.mkdir(parents=True, exist_ok=True)
        results = []
        try:
            for m in modes:
                out = folder / f"{name}.{m}.png"
                item = {"device": rec["name"], "runtime": rec.get("runtime", ""), "udid": u, "posture": posture,
                        "screen": screen, "state": state, "mode": m, "file": str(out.relative_to(run))}
                try:
                    _apply_mode(u, m)
                    _wait_ui(u, settle_ms)
                    out.unlink(missing_ok=True)  # 이전 사진이 남아 성공처럼 보이지 않게
                    args = ["io", u, "screenshot"]
                    if display and rec.get("foldable"):
                        args.append(f"--display={display}")
                    cp = simctl(*args, str(out), timeout=30, check=False)
                    if cp.returncode == 0 and out.exists():
                        item["width"], item["height"] = png_size(out)
                        item["ok"] = True
                    else:
                        item["ok"] = False
                        item["error"] = (cp.stderr or "screenshot 실패").strip()[:200]
                except DRError as e:
                    item["ok"] = False
                    item["error"] = str(e)[:200]
                if m == ax_mode and item["ok"] and axe_version():
                    try:
                        item["ax"] = str(_dump_ui(run, rec, posture, f"{name}.json", screen, state).relative_to(run))
                    except (DRError, OSError) as e:  # 요소 목록은 덤이다 — 사진까지 실패로 만들지 않는다
                        item["ax_error"] = str(e)[:200]
                results.append(item)
                record(item)
        finally:
            try:
                _apply_mode(u, "light")  # 다음 화면 이동은 기본 모드에서
            except DRError:
                pass
        return results

    out: list[dict] = []
    with cf.ThreadPoolExecutor(max_workers=parallel) as ex:
        for res in ex.map(one, targets):
            out.extend(res)
    return out


# ---------------------------------------------------------------- Duo 자세

class _NoConsole:
    """표지: ioreg는 읽었지만 화면 앞 세션이 없음(로그인 창·사용자 전환 중)."""


NO_CONSOLE = _NoConsole()


def _console_session() -> dict | _NoConsole | None:
    """화면 앞(콘솔) 세션 정보. ioreg의 IOConsoleUsers에서 콘솔에 있는 항목을 고른다.
    읽지 못하면 None, 읽었지만 화면 앞 세션이 없으면 NO_CONSOLE."""
    cp = run_cmd(["ioreg", "-n", "Root", "-d1", "-a"], timeout=10, check=False)
    if cp.returncode != 0 or not cp.stdout.strip():
        return None
    try:
        root = plistlib.loads(cp.stdout.encode())
    except Exception:
        return None
    if not isinstance(root, dict):
        return None
    users = root.get("IOConsoleUsers")
    if not isinstance(users, list):  # 구조가 다른 macOS — 판정하지 않고 launchctl로
        return None
    for u in users:
        if isinstance(u, dict) and u.get("kCGSSessionOnConsoleKey"):
            return u
    return NO_CONSOLE


def _is_me(con: dict) -> bool:
    uid = con.get("kCGSSessionUserIDKey")
    if isinstance(uid, int):  # 환경 변수(USER·LOGNAME)에 기대지 않는다
        return uid == os.getuid()
    return con.get("kCGSSessionUserNameKey") == getpass.getuser()


def gui_check() -> None:
    """이 사용자가 화면 앞에 로그인해 있고 화면이 잠기지 않았는지 본다. 아니면 DRError(5).
    launchctl managername이 Background여도(터미널 앱·tmux 서버가 로그인 전에 떴을 때) 화면 앞 사용자가 나면
    System Events·Device Hub를 다룰 수 있다. 화면이 잠기면 Device Hub 창이 접근성에서 사라진다(2026-12-18 실측)."""
    con = _console_session()
    if con is None:  # ioreg를 못 읽으면 예전 판정(Aqua 세션)으로
        cp = run_cmd(["launchctl", "managername"], timeout=10, check=False)
        if cp.stdout.strip() != "Aqua":
            raise DRError("GUI 로그인 세션에서 실행해야 합니다(지금은 백그라운드 세션이라 Device Hub를 조작할 수 없음)", 5)
        return
    if con is NO_CONSOLE:
        raise DRError("화면 앞에 로그인한 사용자가 없습니다(로그인 창·사용자 전환 중) — 이 사용자로 로그인한 화면에서 하세요", 5)
    if not _is_me(con):
        raise DRError("이 사용자로 GUI에 로그인해야 합니다(지금 화면 앞은 다른 사용자)", 5)
    if con.get("CGSSessionScreenIsLocked"):
        raise DRError("Mac 화면이 잠겨 있습니다 — 잠금을 풀고 다시 하세요(잠기면 Device Hub 창을 다룰 수 없음)", 5)


# 손쉬운 사용 권한 오류 문구. -1719는 "권한 없음"과 "유효하지 않은 인덱스(창 없음)"가 함께 쓰는 코드라 문구로 가른다.
# 한국어 System Events: "…에 보조 접근이 허용되지 않습니다." · "보조 기기에 대한 연결이 비활성화되었습니다."
# "not allowed"·"허용되지 않"만으로는 가르지 않는다 — "Access not allowed"(-10003)·"사용자 상호 작용이 허용되지 않습니다"(-1713)는 권한 문제가 아니다.
_PERMISSION_RE = re.compile(r"\(-25211\)|assistive|보조 (접근|기기)|손쉬운 사용", re.I)


def _jxa(device_name: str, action: str, arg: str = "") -> subprocess.CompletedProcess:
    gui_check()
    cmd = ["osascript", "-l", "JavaScript", str(HERE / "duo_posture.js"), device_name, action]
    if arg:
        cmd.append(arg)
    cp = run_cmd(cmd, timeout=60, check=False)
    if cp.returncode != 0:
        err = cp.stderr.strip()
        if _PERMISSION_RE.search(err):
            raise DRError("손쉬운 사용 권한이 없습니다(시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용)", 5)
        if "Device Hub 창이 없습니다" in err or re.search(r"\(-1719\)", err):
            raise DRError("Device Hub 창을 찾지 못했습니다 — 화면 잠김을 풀거나 Device Hub에서 File → New Window", 5)
        if re.search(r"\((-10810|-600)\)", err):
            raise DRError("GUI 로그인 세션에서 실행해야 합니다(System Events·Device Hub를 열 수 없음)", 5)
        raise DRError(f"Device Hub 조작 실패: {err[:300]}")
    return cp


def _foldable_name(udid: str, unique: bool = True) -> str:
    """Device Hub는 기기를 이름으로만 찾을 수 있다 — 이름이 같은 기기가 여럿이면 다른 기기를 누를 수 있어 거부한다.
    AXe는 UDID로 기기를 정하므로 unique=False로 부른다."""
    devs = list_devices()
    me = next((d for d in devs if d["udid"] == udid), None)
    if not me:
        raise DRError(f"기기를 찾지 못했습니다: {udid}", 4)
    if not me["foldable"]:
        raise DRError(f"접이식 기기가 아닙니다: {me['name']}", 2)
    if unique and sum(1 for d in devs if d["name"] == me["name"]) > 1:
        raise DRError(f"이름이 같은 기기가 여럿이라 Device Hub에서 구별할 수 없습니다: {me['name']} — 하나의 이름을 바꾸세요"
                      " (Xcode → Devices and Simulators → 이름 바꾸기)", 3)
    return me["name"]


def duo_buttons(udid: str) -> list[str]:
    name = _foldable_name(udid)
    acquire_lock("devicehub")  # 목록을 보려고 사이드바 행을 바꿀 수 있다 — 다른 실행의 누르기와 겹치지 않게
    try:
        out = _jxa(name, "list").stdout
    finally:
        release_lock("devicehub")
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _press(name: str, button: str) -> None:
    if button not in DUO_BUTTONS:
        raise DRError(f"정하지 않은 버튼은 누르지 않습니다: {button}", 2)
    _jxa(name, "press", button)
    time.sleep(float(os.environ.get("DR_POSTURE_WAIT", "3")))


def _screen_size(run: Path, udid: str, display: str) -> tuple[int, int]:
    tmp = run / "shots" / f".probe-{display}-{os.getpid()}.png"
    try:
        cp = simctl("io", udid, "screenshot", f"--display={display}", str(tmp), timeout=20, check=False)
        if cp.returncode != 0 or not tmp.exists():
            raise DRError(f"{display} 화면을 찍지 못했습니다")
        return png_size(tmp)
    finally:
        tmp.unlink(missing_ok=True)


def _stable_orientation(run: Path, udid: str, display: str) -> int:
    """화면이 가로면 0, 세로면 1. 돌아가는 도중에 찍으면 틀리게 읽을 수 있어 1초 간격으로 두 번 같게 읽힐 때만 믿는다
    (2026-12-18 실측에서 닫힘 사진이 검은 가로 화면으로 찍힌 일이 있음). 크기만 보고 밝기는 보지 않는다."""
    last = None
    for i in range(5):
        w, h = _screen_size(run, udid, display)
        o = 0 if w > h else 1
        if o == last:
            return o
        last = o
        if i < 4:
            time.sleep(1)
    raise DRError(f"{display} 화면 방향이 안정되지 않습니다")


def _inner_orientation(run: Path, udid: str) -> int:
    """펼친 상태의 안쪽 화면 방향. 좌·우(또는 위·아래) 어느 쪽으로 돌았는지는 크기로 알 수 없다."""
    return _stable_orientation(run, udid, "primary-1")


def _rotate_to(run: Path, udid: str, name: str, want: int) -> None:
    for i in range(4):
        if _inner_orientation(run, udid) == want:
            return
        if i < 3:
            _press(name, "Rotate Right")
    raise DRError("안쪽 화면 방향을 맞추지 못했습니다")


# ---------------------------------------------------------------- Duo 자세 — AXe (HID 이벤트)

def duo_backend() -> tuple[str, str]:
    """("axe", 버전) 또는 ("devicehub", ""). DR_DUO_BACKEND=auto(기본)면 쓸 수 있는 AXe가 있을 때 axe."""
    want = os.environ.get("DR_DUO_BACKEND", "auto") or "auto"
    if want not in ("auto", "axe", "devicehub"):
        hint = " — hinge 지원은 workflow 4.0.0에서 빠졌습니다" if want == "hinge" else ""
        raise DRError(f"DR_DUO_BACKEND는 auto·axe·devicehub 중 하나입니다: {want}{hint}", 2)
    if want == "axe":
        return "axe", axe_require()
    ver = axe_version() if want == "auto" else None
    return ("axe", ver) if ver else ("devicehub", "")


def _axe_active(udid: str) -> tuple[str, str] | None:
    """UI가 떠 있는 화면의 (simctl 이름, 방향). 접거나 도는 중이라 모르면 None."""
    try:
        act = axe(udid, "displays")["activeScreen"]
        return AXE_DISPLAYS[act["role"]], str(act["orientation"])
    except (DRError, KeyError, TypeError):
        return None


def _axe_wait_active(udid: str, want: str) -> None:
    """화면 전환은 경첩보다 늦게(실측 최대 4.6초) 따라온다 — hinge set이 끝났어도 원하는 화면이 켜질 때까지 기다린다."""
    got = None
    for i in range(10):
        got = _axe_active(udid)
        if got and got[0] == want:
            return
        if i < 9:
            time.sleep(1)
    raise DRError(f"{want} 화면이 켜지지 않았습니다(지금: {got[0] if got else '알 수 없음'}) — 자세를 확인하고 다시 하세요"
                  " (계속되면 DR_DUO_BACKEND=devicehub)")


def _axe_hinge(udid: str, degrees: int, want: str) -> None:
    try:
        axe(udid, "hinge", "set", str(degrees))
    except AxeError as e:
        if e.axe_code != "screensDidNotSettle":  # 각도는 맞고 화면 전환만 늦은 경우 — 아래에서 기다린다
            raise
    _axe_wait_active(udid, want)


def _axe_rotate_to(run: Path, udid: str, want: int) -> None:
    """펼친 상태에서 안쪽 화면을 가로(0)·세로(1)로. 세로로는 왼쪽, 가로로는 오른쪽으로만 돌려 늘 같은 두 방향을 오간다."""
    for i in range(3):
        if _inner_orientation(run, udid) == want:
            return
        if i < 2:
            axe(udid, "rotate", "left" if want else "right")
    raise DRError("안쪽 화면 방향을 맞추지 못했습니다")


def _duo_set_axe(run: Path, udid: str, posture: str) -> str:
    _own_device(run, udid)
    _foldable_name(udid, unique=False)
    _axe_hinge(udid, 180, "primary-1")
    if posture == "closed":
        _axe_rotate_to(run, udid, 0)  # Device Hub 방식과 같이 안쪽 가로에서 닫아야 바깥이 세로로 뜬다
        _axe_hinge(udid, 0, "primary")
        if _stable_orientation(run, udid, "primary") == 0:
            raise DRError("닫힘 뒤 바깥 화면이 가로입니다 — 자세를 확인하고 다시 하세요")
        return "primary"
    _axe_rotate_to(run, udid, 1 if posture.startswith("rot") else 0)
    if posture.endswith("half"):
        _axe_hinge(udid, DUO_HALF, "primary-1")
    return "primary-1"


def duo_check(udid: str) -> list[str]:
    """자세를 바꿀 준비가 됐는지 본다. 첫 줄은 "backend: axe <버전>" 또는 "backend: devicehub", 그 뒤는 Device Hub 버튼."""
    backend, ver = duo_backend()
    if backend == "axe":
        _foldable_name(udid, unique=False)
        axe(udid, "hinge", "read")
        return [f"backend: axe {ver}"]
    return ["backend: devicehub"] + duo_buttons(udid)


def duo_set(run: Path, udid: str, posture: str) -> str:
    """자세를 바꾸고 찍을 display 이름을 돌려준다. Device Hub 방식은 창이 하나라 전역 잠금을 건다(AXe는 기기마다 따로)."""
    if posture not in POSTURES:
        raise DRError(f"모르는 자세: {posture}", 2)
    if duo_backend()[0] == "axe":
        return _duo_set_axe(run, udid, posture)
    _own_device(run, udid)
    name = _foldable_name(udid)
    acquire_lock("devicehub")
    try:
        _press(name, "Open")
        if posture == "closed":
            _rotate_to(run, udid, name, 0)
            _press(name, "Closed")
            try:
                outer = _stable_orientation(run, udid, "primary")
            except DRError as e:
                raise DRError(f"닫힘 뒤 바깥 화면을 확인하지 못했습니다: {e}") from e
            if outer == 0:  # 닫힘은 세로로 찍는다 — 가로면 자세가 예상과 다르다
                raise DRError("닫힘 뒤 바깥 화면이 가로입니다 — 자세를 확인하고 다시 하세요")
            return "primary"
        _rotate_to(run, udid, name, 1 if posture.startswith("rot") else 0)
        if posture.endswith("half"):
            _press(name, "Partially Open")
        return "primary-1"
    finally:
        release_lock("devicehub")


def duo_restore(run: Path, udid: str) -> None:
    """처음 자세는 알 수 없으므로 "펼침 + 안쪽 가로"로 돌린다."""
    _own_device(run, udid)
    if duo_backend()[0] == "axe":
        _foldable_name(udid, unique=False)
        _axe_hinge(udid, 180, "primary-1")
        _axe_rotate_to(run, udid, 0)
        return
    name = _foldable_name(udid)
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
    latest: dict[str, dict] = {}
    for it in items:
        latest[it.get("file", "")] = it  # 다시 찍은 장은 마지막 기록만
    items = list(latest.values())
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
            k, eq, v = a[2:].partition("=")
            if eq and not v:
                raise DRError(f"값이 비었습니다: {a}", 2)
            opts[k] = v if eq else "1"
        else:
            pos.append(a)
    return pos, opts


UI_OPTS = {  # ui 하위 명령 → (값이 있어야 하는 옵션, 값이 없는 옵션)
    "check": ((), ()),
    "list": ((), ("all",)),
    "tap": (("id", "label", "type", "expect"), ()),
    "scroll": (("to-id", "to-label", "inside-id", "direction"), ("to-end",)),
}


def _check_ui_opts(sub: str, args: list[str]) -> None:
    """빠진 값이나 오타 난 옵션으로 엉뚱한 요소를 누르거나 도착 확인을 건너뛰지 않게 한다."""
    valued, flags = UI_OPTS.get(sub, ((), ()))
    for a in args:
        if a.startswith("--"):
            k, eq, _ = a[2:].partition("=")
            if k not in valued + flags:
                raise DRError(f"ui {sub}: 모르는 옵션 --{k}", 2)
            if bool(eq) != (k in valued):
                raise DRError(f"ui {sub}: --{k}는 " + (f"값이 필요합니다(--{k}=<값>)" if k in valued else "값을 받지 않습니다"), 2)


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
    try:
        pos, opts = _opts(rest)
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
                fails = [p for p in problems if not p.startswith("경고:")]
                for p in problems:
                    print(p if p.startswith("경고:") else f"되돌리지 못함: {p}", file=sys.stderr)
                print("되돌림" if not fails else "일부 되돌리지 못함")
                return 1 if fails else 0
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
                if it.get("ax_error"):
                    print(f"요소 목록 실패 {it['file']} — {it['ax_error']}", file=sys.stderr)
            return 0 if all(it["ok"] for it in res) else 1
        elif cmd == "ui":
            sub = pos[0] if pos else ""
            if sub in UI_OPTS:
                _check_ui_opts(sub, rest)
            if sub == "check" and len(pos) == 1:
                print(f"axe {axe_require()}")
            elif sub == "list" and len(pos) == 3:
                axe_require()
                _own_device(_run_path(pos[1]), pos[2])
                for e in ui_elements(pos[2]):
                    if "all" in opts or e["type"] not in ("StaticText", "Image", "Application", "Group"):
                        print("\t".join((e["type"], e["label"], e["id"], e["value"], ",".join(f"{v:g}" for v in e["frame"]))))
            elif sub == "tap" and len(pos) == 3 and ("id" in opts) != ("label" in opts):
                key = "id" if "id" in opts else "label"
                ui_tap(_run_path(pos[1]), pos[2], key, opts[key], opts.get("type"), opts.get("expect"))
                print("누름 — 도착 확인함" if "expect" in opts else "누름 — 화면이 바뀜(도착 화면은 확인하지 않음)")
            elif sub == "scroll" and len(pos) == 3 and len(opts.keys() & {"to-id", "to-label", "to-end"}) == 1:
                key = "id" if "to-id" in opts else "label"
                target = None if "to-end" in opts else f"--until-{key}={opts[f'to-{key}']}"
                ui_scroll(_run_path(pos[1]), pos[2], target, opts.get("inside-id"), opts.get("direction", "up"))
                print("보임" if target else "끝")
            else:
                raise DRError("ui check | list <실행 폴더> <UDID> | tap <실행 폴더> <UDID> --id=|--label= | scroll <실행 폴더> <UDID> --to-id=|--to-label=|--to-end", 2)
        elif cmd == "duo":
            if not pos:
                raise DRError("duo check|buttons|set|restore ...", 2)
            sub = pos[0]
            if sub in ("check", "buttons") and len(pos) == 2:
                if sub == "check":
                    lines = duo_check(pos[1])
                    print(lines[0])
                    if lines[0].startswith("backend: axe"):
                        return 0
                    btns = lines[1:]
                else:
                    btns = duo_buttons(pos[1])
                for b in btns:
                    print(b)
                if btns and btns[0] == "(막대 미확정)":  # 진단용 목록 — 누를 수 없으니 통과시키지 않는다
                    print("자세 막대를 하나로 정하지 못했습니다", file=sys.stderr)
                    return 1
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
                raise DRError("duo check <UDID> | buttons <UDID> | set <실행 폴더> <UDID> <자세> | restore <실행 폴더> <UDID>", 2)
        elif cmd == "report":
            if not pos:
                raise DRError("report <실행 폴더>", 2)
            print(report(_run_path(pos[0])))
        else:
            raise DRError(f"모르는 명령: {cmd}", 2)
    except DRError as e:
        print(f"오류: {e}", file=sys.stderr)
        return e.code
    except (ValueError, TypeError) as e:
        print(f"오류: 인자가 잘못됐습니다: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
