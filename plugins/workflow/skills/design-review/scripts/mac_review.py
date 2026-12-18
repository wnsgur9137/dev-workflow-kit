#!/usr/bin/env python3
"""/workflow:design-review macOS 도우미 — 이 Mac에서 macOS 앱 창을 모드·창 크기별로 찍는다.

표준 라이브러리만 쓴다. 실행 폴더·잠금·GUI 판정은 design_review.py를 함께 쓴다.
창 찾기·화면 크기·화면 기록 권한 확인은 mac_window.swift(처음 한 번 컴파일해 둔다), 요소 목록·누르기는 mac_ax.js(JXA),
창 크기는 System Events로 한다.

화면 모드 (2026-12-18 실험 E1, macOS 27):
  - 실행 인자 `-AppleInterfaceStyle Dark`로는 앱만 다크가 되지 않는다(AppKit·SwiftUI 모두).
  - 앱 설정 `NSRequiresAquaSystemAppearance = YES`면 시스템이 다크여도 그 앱만 라이트가 된다.
  - SwiftUI(WindowGroup)는 값이 붙은 실행 인자(`-Key value`)가 있으면 첫 창을 열지 않는다 → 실행 인자를 쓰지 않고
    앱 설정 도메인(`defaults write <bundle>`)에 넣었다가 끝날 때 원래대로 되돌린다.
  그래서 검토하는 동안 시스템을 다크로 두고(원래 값을 저장했다가 되돌림), 라이트는 앱 설정으로 찍는다.
  시스템 화면 모드는 전역이라 macOS 검토는 이 Mac에서 한 번에 하나만 돈다(잠금 `mac-review`).
앱 설정 도메인: 앱은 창 위치·크기(`NSWindow Frame …`)를 스스로 기억한다. 검토 중 바꾼 창 크기가 남지 않게, 시작할 때 도메인 전체를
  `defaults export`로 실행 폴더에 두고(없는 도메인도 빈 plist로) 끝날 때 지우고 `defaults import`로 통째로 되돌린다(import는 합치기라
  먼저 지운다). 백업 파일이 없거나 읽히지 않으면 지우지 않는다. 그 앱이 떠 있으면(검토가 끄지 못했거나 사용자가 다시 띄움) 설정을
  되돌리지 않고 실패로 알린다. 첫 실행 전에는 기억된 창 위치를 지워 앱의 기본 크기로 연다.
  샌드박스 앱(entitlements에 `com.apple.security.app-sandbox`)은 설정이 컨테이너에 있어 이 방법이 맞지 않으므로 launch에서 거부하고,
  컨테이너(`~/Library/Containers/<bundle>`)가 이미 있는 bundle도 save에서 거부한다 → 샌드박스를 끈 검토용 빌드(bundle ID도 바꿈)로
  찍는다(ADR-013).
창 크기 (실험 E2): System Events `set size of window 1`이 AppKit·SwiftUI 모두 된다. 최소 크기·화면 높이는 앱이 지킨다.
촬영: `screencapture -x -o -l <창 ID>` — 그 창만, 그림자 없이. 화면 기록 권한은 save에서 미리 확인한다.

사용:
  mac_review.py save <실행 폴더> <bundle ID>
  mac_review.py launch <실행 폴더> <앱 경로> --mode=light|dark
  mac_review.py size <실행 폴더> <min|default|wide>
  mac_review.py shot <실행 폴더> --screen=<ID> [--state=<상태>]
  mac_review.py ax <실행 폴더> --screen=<ID> [--state=<상태>]
  mac_review.py press <실행 폴더> <이름>
  mac_review.py quit <실행 폴더>
  mac_review.py restore <실행 폴더>

종료 코드: 0 성공 · 1 실패 · 2 인자 오류(샌드박스 앱·bundle이 다른 앱 포함) · 5 손쉬운 사용·자동화·화면 기록 권한·GUI 없음·Mac 화면 잠김
          · 6 앱이 이미 실행 중이거나 다른 macOS 검토가 도는 중
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import design_review as dr  # noqa: E402
from design_review import DRError  # noqa: E402

STATE_FILE = "mac-state.json"
DEFAULTS_BACKUP = "mac-defaults.plist"
LOCK_NAME = "mac-review"  # 시스템 화면 모드가 전역이라 macOS 검토는 한 번에 하나
SIZES = ("min", "default", "wide")
MODES = ("light", "dark")
LAUNCH_WAIT = 60  # 첫 실행·Gatekeeper 검사·디버그 빌드는 오래 걸린다
BUNDLE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]*")
_HELPER_FALLBACK: list[bool] = []  # 컴파일이 안 된 프로세스는 해석 실행만
_AUTOMATION_RE = re.compile(r"\(-1743\)|Not authorized to send Apple events|Apple 이벤트.*권한", re.I)


# ---------------------------------------------------------------- 상태 파일

def _state_path(run: Path) -> Path:
    return run / STATE_FILE


def load(run: Path) -> dict:
    p = _state_path(run)
    if not p.exists():
        raise DRError(f"먼저 save로 상태를 저장하세요: {run}", 2)
    return json.loads(p.read_text())


def store(run: Path, data: dict) -> None:
    tmp = _state_path(run).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(_state_path(run))


def _live(run: Path) -> dict:
    data = load(run)
    if data.get("restored"):
        raise DRError(f"이미 되돌린 실행입니다 — 다시 찍으려면 새 실행 폴더에서 save부터: {run}", 6)
    if data.get("saving") or data.get("domain_restored") or data.get("appearance_restored"):
        raise DRError(f"저장 중이거나 되돌리는 중인 실행입니다 — restore를 끝내고 새 실행 폴더에서 다시: {run}", 6)
    return data


# ---------------------------------------------------------------- 시스템·앱 설정

def _classify(err: str, what: str) -> DRError:
    if dr._PERMISSION_RE.search(err):
        return DRError("손쉬운 사용 권한이 없습니다(시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용)", 5)
    if _AUTOMATION_RE.search(err):
        return DRError("System Events 자동화 권한이 없습니다(시스템 설정 → 개인정보 보호 및 보안 → 자동화)", 5)
    return DRError(f"{what}: {err[:300]}")


def _osa(*lines: str, timeout: float = 30) -> str:
    cmd = ["osascript"]
    for ln in lines:
        cmd += ["-e", ln]
    cp = dr.run_cmd(cmd, timeout=timeout, check=False)
    if cp.returncode != 0:
        raise _classify(cp.stderr.strip(), "osascript 실패")
    return cp.stdout.strip()


def system_dark() -> bool:
    return _osa('tell application "System Events" to tell appearance preferences to get dark mode') == "true"


def set_system_dark(on: bool) -> None:
    _osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {"true" if on else "false"}')


def _defaults_bool(bundle: str, key: str, value: bool | None) -> None:
    if value is None:
        dr.run_cmd(["defaults", "delete", bundle, key], timeout=10, check=False)
    else:
        dr.run_cmd(["defaults", "write", bundle, key, "-bool", "YES" if value else "NO"], timeout=10)


def _domain(bundle: str) -> dict:
    """앱 설정 도메인 전체. 없는 도메인은 빈 dict(`defaults export`가 빈 plist를 낸다). 읽기 실패는 오류다 —
    "없음"으로 보면 되돌릴 때 사용자의 설정을 백업 없이 지우게 된다."""
    cp = dr.run_cmd(["defaults", "export", bundle, "-"], timeout=10, check=False)
    if cp.returncode != 0:
        raise DRError(f"앱 설정을 읽지 못했습니다: {bundle}: {cp.stderr.strip()[:200]}")
    try:
        data = plistlib.loads(cp.stdout.encode())
    except Exception as e:
        raise DRError(f"앱 설정을 읽지 못했습니다: {bundle}: {e}") from e
    if not isinstance(data, dict):
        raise DRError(f"앱 설정 형식이 다릅니다: {bundle}")
    return data


def _forget_window_frames(bundle: str) -> None:
    for k in _domain(bundle):
        if k.startswith("NSWindow Frame") or k.startswith("NSSplitView Subview Frames"):
            dr.run_cmd(["defaults", "delete", bundle, k], timeout=10, check=False)


def _pids(bundle: str) -> list[int]:
    out = _osa(f'tell application "System Events" to get unix id of every process whose bundle identifier is "{bundle}"')
    return [int(x) for x in re.findall(r"\d+", out)]


def _has_container(bundle: str) -> bool:
    try:
        (Path.home() / "Library" / "Containers" / bundle).stat()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True  # 확인할 수 없으면 안전한 쪽(있음)으로 본다


def _app_sandboxed(app_path: Path) -> bool:
    """서명의 entitlements에 App Sandbox가 켜져 있는지. 서명이 없거나 entitlements가 없으면 False."""
    cp = dr.run_cmd(["codesign", "-d", "--entitlements", "-", "--xml", str(app_path)], timeout=30, check=False)
    out = cp.stdout or ""
    start = out.find("<?xml")
    if cp.returncode != 0 or start < 0:
        return False
    try:
        ent = plistlib.loads(out[start:].encode())
    except Exception:
        return True  # 읽을 수 없는 entitlements는 안전한 쪽으로
    return isinstance(ent, dict) and ent.get("com.apple.security.app-sandbox") is True


# ---------------------------------------------------------------- 창 도우미 (Swift)

def _helper() -> list[str]:
    """mac_window.swift를 처음 한 번 컴파일해 두고 쓴다(해석 실행은 호출마다 몇 초). 컴파일이 안 되면 해석 실행."""
    src = HERE / "mac_window.swift"
    digest = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
    binary = dr.state_root() / "bin" / f"mac_window-{digest}"
    if binary.exists():
        return [str(binary)]
    if _HELPER_FALLBACK:
        return ["swift", str(src)]
    binary.parent.mkdir(parents=True, exist_ok=True)
    tmp = binary.with_name(f"{binary.name}.{os.getpid()}.tmp")  # 동시에 컴파일해도 겹치지 않게
    try:
        cp = dr.run_cmd(["swiftc", "-O", "-o", str(tmp), str(src)], timeout=300, check=False)
        if cp.returncode == 0 and tmp.exists():
            # 실행되는지 확인한 뒤에만 캐시(화면 상태와 무관한 명령으로)
            check = dr.run_cmd([str(tmp), "capture-access"], timeout=30, check=False)
            if check.returncode == 0 and check.stdout.strip() in ("granted", "denied"):
                tmp.replace(binary)
                return [str(binary)]
    except (OSError, DRError):
        pass
    finally:
        tmp.unlink(missing_ok=True)
    _HELPER_FALLBACK.append(True)  # 이 프로세스에서는 다시 컴파일하지 않는다
    return ["swift", str(src)]


def _window(pid: int) -> tuple[int, int, int] | None:
    cp = dr.run_cmd(_helper() + ["window", str(pid)], timeout=60, check=False)
    if cp.returncode == 0 and cp.stdout.strip():
        wid, w, h = (int(x) for x in cp.stdout.split()[:3])
        return wid, w, h
    return None


def _wait_window(pid: int, timeout: float = 20) -> tuple[int, int, int]:
    end = time.monotonic() + timeout
    while True:
        found = _window(pid)
        if found:
            return found
        if time.monotonic() > end:
            raise DRError("앱 창이 뜨지 않았습니다(화면이 잠겼거나, 앱이 창 없이 시작함)")
        time.sleep(1)


def _check_capture_access() -> None:
    cp = dr.run_cmd(_helper() + ["capture-access"], timeout=60, check=False)
    answer = cp.stdout.strip() if cp.returncode == 0 else ""
    if answer not in ("granted", "denied"):
        raise DRError(f"창 도우미 실행 실패(mac_window.swift capture-access): {(cp.stderr or cp.stdout).strip()[:200]}")
    if answer == "denied":
        raise DRError("화면 기록 권한이 없습니다(시스템 설정 → 개인정보 보호 및 보안 → 화면 및 시스템 오디오 녹음 — "
                      "이 명령을 실행하는 터미널 앱을 켜고 다시 실행)", 5)


# ---------------------------------------------------------------- 명령

def save(run: Path, bundle: str) -> dict:
    """앱이 실행 중이 아니어야 한다(사용자의 창·데이터를 건드리지 않게). 시스템 다크 모드와 앱 설정 도메인 전체를 저장한다."""
    if not BUNDLE_RE.fullmatch(bundle):
        raise DRError(f"bundle ID 형식이 아닙니다: {bundle}", 2)
    if _has_container(bundle):
        raise DRError(f"이 bundle의 샌드박스 컨테이너가 있습니다(~/Library/Containers/{bundle}) — 설정이 컨테이너에 있어 되돌릴 수 없습니다. "
                      "샌드박스를 끄고 bundle ID를 새로 정한 검토용 빌드로 찍으세요(예전에 샌드박스로 실행한 적이 있으면 컨테이너가 남아 있습니다)", 2)
    if _state_path(run).exists():
        raise DRError(f"이 실행 폴더에는 이미 macOS 상태가 있습니다 — 되돌리지 않았으면 restore, 다시 찍으려면 새 실행 폴더에서: {run}", 6)
    dr.gui_check()
    if _pids(bundle):
        raise DRError(f"앱이 이미 실행 중입니다 — 종료한 뒤 다시 하세요(사용 중인 창·데이터를 건드리지 않음): {bundle}", 6)
    # 잠금을 잡기 전에 "저장 중" 상태를 쓴다 — 다른 실행은 이 프로세스가 살아 있는 동안 잠금을 빼앗지 못한다
    try:  # 원자적으로 만든다 — 같은 폴더로 save가 둘 들어와도 하나만 통과한다
        with open(_state_path(run), "x") as f:
            json.dump({"bundle": bundle, "saving": True, "saver_pid": os.getpid(), "restored": False}, f)
    except FileExistsError:
        raise DRError(f"이 실행 폴더에는 이미 macOS 상태가 있습니다: {run}", 6) from None
    try:
        dr.acquire_lock(LOCK_NAME, run)
    except BaseException:
        _state_path(run).unlink(missing_ok=True)
        raise
    stored = False
    try:
        _check_capture_access()
        _domain(bundle)  # 읽히는지 먼저 본다 — 실패하면 아무것도 바꾸지 않고 멈춘다
        dr.run_cmd(["defaults", "export", bundle, str(run / DEFAULTS_BACKUP)], timeout=10)
        plistlib.loads((run / DEFAULTS_BACKUP).read_bytes())  # 다시 읽어 백업이 온전한지 확인
        data = {
            "bundle": bundle,
            "system_dark": system_dark(),
            "changed": False, "launching": False, "pid": None, "app": None, "app_name": None, "mode": None,
            "size": None, "default_size": None,
            "domain_restored": False, "appearance_restored": False, "restored": False,
        }
        store(run, data)
        stored = True
    finally:
        if not stored:  # 아무것도 바꾸지 않았다 — 상태와 잠금을 남기지 않는다
            dr.release_lock(LOCK_NAME, run)
            _state_path(run).unlink(missing_ok=True)
    return data


def quit_app(run: Path) -> None:
    data = load(run)
    pid = data.get("pid")
    if not pid:
        return
    if pid in _pids(data["bundle"]):
        dr.run_cmd(["kill", "-TERM", str(pid)], timeout=10, check=False)
        for _ in range(20):
            if pid not in _pids(data["bundle"]):
                break
            time.sleep(0.5)
        else:
            dr.run_cmd(["kill", "-KILL", str(pid)], timeout=10, check=False)
            time.sleep(1)
            if pid in _pids(data["bundle"]):
                raise DRError(f"앱을 끄지 못했습니다(pid {pid})")
    data["pid"] = None
    store(run, data)


def _bundle_of(app_path: Path) -> str:
    try:
        return plistlib.loads((app_path / "Contents" / "Info.plist").read_bytes()).get("CFBundleIdentifier", "")
    except Exception:
        return ""


def launch(run: Path, app: str, mode: str) -> int:
    """그 모드로 앱을 새로 띄운다. 모드는 실행할 때 정해지므로 모드를 바꿀 때마다 다시 띄운다."""
    if mode not in MODES:
        raise DRError(f"모르는 모드: {mode} (light, dark)", 2)
    app_path = Path(app).expanduser().resolve()
    if not (app_path / "Contents" / "Info.plist").exists():
        raise DRError(f"앱 번들이 아닙니다: {app}", 2)
    data = _live(run)
    bundle = data["bundle"]
    if _bundle_of(app_path) != bundle:
        raise DRError(f"앱의 bundle ID가 save한 것과 다릅니다: {_bundle_of(app_path) or '(없음)'} ≠ {bundle}", 2)
    if _app_sandboxed(app_path):
        raise DRError(f"샌드박스 앱입니다(entitlements에 App Sandbox) — 설정이 컨테이너에 있어 라이트 모드를 넣거나 되돌릴 수 없습니다. "
                      f"샌드박스를 끈 검토용 빌드로 찍으세요: {app_path.name}", 2)
    dr.gui_check()
    quit_app(run)
    data = load(run)
    others = _pids(bundle)
    if others:
        if data.get("launching"):
            raise DRError(f"앞서 띄운 앱이 늦게 떴습니다 — 직접 끈 뒤 다시: {bundle} (pid {others})", 6)
        raise DRError(f"이 실행이 띄우지 않은 같은 앱이 떠 있습니다 — 종료한 뒤 다시: {bundle} (pid {others})", 6)
    # 값을 바꾸기 전에 "바꿈"·"띄우는 중" 표시를 남긴다(중단돼도 restore가 되돌리고, 늦게 뜬 앱을 알아보게)
    data.update({"changed": True, "launching": True, "size": None})
    store(run, data)
    if not system_dark():
        set_system_dark(True)
    _defaults_bool(bundle, "NSRequiresAquaSystemAppearance", True if mode == "light" else None)
    _defaults_bool(bundle, "ApplePersistenceIgnoreState", True)
    if not data.get("default_size"):
        _forget_window_frames(bundle)  # 기억된 창 크기가 아니라 앱의 기본 크기로 연다
    dr.run_cmd(["open", "-n", str(app_path)], timeout=30)
    end = time.monotonic() + LAUNCH_WAIT
    while True:
        pids = _pids(bundle)
        if pids:
            break
        if time.monotonic() > end:
            raise DRError(f"앱이 {LAUNCH_WAIT}초 안에 시작되지 않았습니다: {app_path.name} — 늦게 뜨면 직접 끄고 restore하세요")
        time.sleep(0.5)
    pid = max(pids)
    data.update({"pid": pid, "launching": False, "app": str(app_path), "app_name": app_path.stem, "mode": mode})
    store(run, data)
    _, w, h = _wait_window(pid)
    if not data.get("default_size"):
        data["default_size"] = [w, h]
        store(run, data)
    return pid


def _require_pid(data: dict) -> int:
    pid = data.get("pid")
    if not pid or pid not in _pids(data["bundle"]):
        raise DRError("앱이 떠 있지 않습니다 — 먼저 launch", 2)
    return pid


def size(run: Path, which: str) -> tuple[int, int]:
    if which not in SIZES:
        raise DRError(f"모르는 창 크기: {which} (min, default, wide)", 2)
    data = _live(run)
    dr.gui_check()
    pid = _require_pid(data)
    if which == "min":
        w, h = 1, 1  # 앱의 최소 크기로 맞춰진다
    elif which == "default":
        if not data.get("default_size"):
            raise DRError("앱의 기본 창 크기를 모릅니다 — 다시 launch", 2)
        w, h = data["default_size"]
    else:
        cp = dr.run_cmd(_helper() + ["screen"], timeout=60)
        sw, sh = (int(x) for x in cp.stdout.split()[:2])
        w, h = int(sw * 0.9), int(sh * 0.9)
    _osa(f'tell application "System Events" to tell (first process whose unix id is {pid}) '
         f'to set size of window 1 to {{{w}, {h}}}')
    time.sleep(1)
    _, rw, rh = _wait_window(pid, timeout=5)
    data["size"] = which
    store(run, data)
    return rw, rh


def shot(run: Path, screen: str, state: str) -> dict:
    data = _live(run)
    dr.gui_check()
    pid = _require_pid(data)
    size_name = data.get("size")
    if size_name not in SIZES:
        raise DRError("창 크기를 정하지 않았습니다 — launch 뒤에는 size부터", 2)
    wid, w, h = _wait_window(pid, timeout=5)
    folder = run / "shots" / dr.slug(data["app_name"]) / size_name
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{dr.slug(screen)}-{dr.slug(state)}.{data['mode']}.png"
    out.unlink(missing_ok=True)
    item = {"device": data["app_name"], "runtime": "macOS", "udid": data["bundle"], "posture": size_name,
            "screen": screen, "state": state, "mode": data["mode"], "file": str(out.relative_to(run))}
    cp = dr.run_cmd(["screencapture", "-x", "-o", "-l", str(wid), str(out)], timeout=30, check=False)
    if cp.returncode == 0 and out.exists():
        item["width"], item["height"] = dr.png_size(out)
        item["ok"] = True
    else:
        item["ok"] = False
        item["error"] = (cp.stderr or "screencapture 실패").strip()[:200]
    with open(run / "shots" / "index.jsonl", "a") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    if not item["ok"]:
        try:
            _check_capture_access()  # 권한이 사라졌으면 5
        except DRError as e:
            if e.code == 5:
                raise  # 그 밖(도우미 실패)은 원래 오류로 보고한다
        raise DRError(f"창을 찍지 못했습니다(창이 닫혔거나 가려짐): {item['error']}")
    return item


def _jxa(pid: int, *args: str) -> str:
    cp = dr.run_cmd(["osascript", "-l", "JavaScript", str(HERE / "mac_ax.js"), str(pid), *args], timeout=60, check=False)
    if cp.returncode != 0:
        raise _classify(cp.stderr.strip(), "앱 창 조작 실패")
    return cp.stdout


def ax(run: Path, screen: str, state: str) -> Path:
    data = _live(run)
    dr.gui_check()
    pid = _require_pid(data)
    rows = [json.loads(ln) for ln in _jxa(pid, "dump").splitlines() if ln.strip()]
    out = run / "ax" / dr.slug(data["app_name"]) / f"{dr.slug(screen)}-{dr.slug(state)}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    return out


def press(run: Path, name: str) -> str:
    data = _live(run)
    dr.gui_check()
    pid = _require_pid(data)
    return _jxa(pid, "press", name).strip()


def _restore_domain(run: Path, data: dict) -> None:
    bundle = data["bundle"]
    backup = run / DEFAULTS_BACKUP
    try:
        saved = plistlib.loads(backup.read_bytes())
    except Exception as e:
        raise DRError(f"백업 파일이 없거나 읽히지 않아 지우지 않았습니다({backup}): {e}") from e
    running = _pids(bundle)
    if running:
        raise DRError(f"앱이 떠 있어 설정을 되돌리지 않았습니다(pid {running}) — 앱을 끈 뒤 다시 restore")
    # import는 합치기라 검토 중 생긴 키가 남는다 → 지우고 가져온다
    dr.run_cmd(["defaults", "delete", bundle], timeout=10, check=False)
    if saved:  # 원래 없던(빈) 도메인은 지운 채로 둔다
        dr.run_cmd(["defaults", "import", bundle, str(backup)], timeout=10)


def restore(run: Path) -> list[str]:
    """앱 종료 → 앱 설정 도메인 → 시스템 화면 모드 → 잠금 풀기. 끝난 단계는 다시 하지 않고, 하나가 실패해도 나머지를 한다.
    상태 파일이 없으면(지워짐) 이 실행의 잠금만 푼다."""
    if not _state_path(run).exists():
        dr.release_lock(LOCK_NAME, run)
        return []
    data = load(run)
    if data.get("restored"):
        return []
    pid = data.get("saver_pid")
    if data.get("saving") and isinstance(pid, int) and pid > 0 and dr._pid_alive(pid):
        raise DRError(f"아직 저장 중입니다(pid {pid}) — save가 끝난 뒤 다시 restore", 6)
    failed = []
    try:
        quit_app(run)
    except DRError as e:
        failed.append(f"앱 종료: {e}")
    data = load(run)
    if data.get("changed"):
        if not data.get("domain_restored"):
            try:
                if data.get("launching"):
                    late = _pids(data["bundle"])
                    if late:
                        raise DRError(f"검토가 띄운 것으로 보이는 앱이 떠 있습니다(pid {late}) — 직접 끈 뒤 다시 restore")
                _restore_domain(run, data)
                data["domain_restored"] = True
                store(run, data)
            except DRError as e:
                failed.append(f"앱 설정: {e}")
        if not data.get("appearance_restored"):
            try:
                if system_dark() != bool(data["system_dark"]):
                    set_system_dark(bool(data["system_dark"]))
                data["appearance_restored"] = True
                store(run, data)
            except DRError as e:
                failed.append(f"시스템 화면 모드: {e}")
    if not failed:
        data["restored"] = True
        store(run, data)
        dr.release_lock(LOCK_NAME, run)
    return failed


# ---------------------------------------------------------------- CLI

def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    try:
        pos, opts = dr._opts(rest)
        if cmd == "save" and len(pos) == 2:
            d = save(dr._run_path(pos[0]), pos[1])
            print(f"저장함: 시스템 {'다크' if d['system_dark'] else '라이트'} · {d['bundle']}")
        elif cmd == "launch" and len(pos) == 2:
            print(launch(dr._run_path(pos[0]), pos[1], opts.get("mode", "")))
        elif cmd == "size" and len(pos) == 2:
            w, h = size(dr._run_path(pos[0]), pos[1])
            print(f"{w}×{h}")
        elif cmd == "shot" and len(pos) == 1 and opts.get("screen"):
            it = shot(dr._run_path(pos[0]), opts["screen"], opts.get("state", "default"))
            print(f"찍음 {it['file']} {it['width']}×{it['height']}")
        elif cmd == "ax" and len(pos) == 1 and opts.get("screen"):
            print(ax(dr._run_path(pos[0]), opts["screen"], opts.get("state", "default")))
        elif cmd == "press" and len(pos) == 2:
            print(press(dr._run_path(pos[0]), pos[1]))
        elif cmd == "quit" and len(pos) == 1:
            quit_app(dr._run_path(pos[0]))
            print("종료함")
        elif cmd == "restore" and len(pos) == 1:
            failed = restore(dr._run_path(pos[0]))
            for f in failed:
                print(f"되돌리지 못함: {f}", file=sys.stderr)
            if failed:
                return 1
            print("되돌림")
        else:
            raise DRError(f"인자가 맞지 않습니다: {' '.join(argv)} (mac_review.py -h)", 2)
    except DRError as e:
        print(f"오류: {e}", file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
