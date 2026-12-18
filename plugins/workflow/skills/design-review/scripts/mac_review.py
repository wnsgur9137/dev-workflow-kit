#!/usr/bin/env python3
"""/workflow:design-review macOS 도우미 — 이 Mac에서 macOS 앱 창을 모드·창 크기별로 찍는다.

표준 라이브러리만 쓴다. 실행 폴더·잠금·GUI 판정은 design_review.py를 함께 쓴다.
창 찾기·화면 크기는 mac_window.swift, 요소 목록·누르기는 mac_ax.js(JXA), 창 크기는 System Events로 한다.

화면 모드 (2026-12-18 실험 E1, macOS 27):
  - 실행 인자 `-AppleInterfaceStyle Dark`로는 앱만 다크가 되지 않는다(AppKit·SwiftUI 모두).
  - 앱 설정 `NSRequiresAquaSystemAppearance = YES`면 시스템이 다크여도 그 앱만 라이트가 된다.
  - SwiftUI(WindowGroup)는 값이 붙은 실행 인자(`-Key value`)가 있으면 첫 창을 열지 않는다 → 실행 인자를 쓰지 않고
    앱 설정 도메인(`defaults write <bundle>`)에 넣었다가 끝날 때 원래대로 되돌린다.
  그래서 검토하는 동안 시스템을 다크로 두고(원래 값을 저장했다가 되돌림), 라이트는 앱 설정으로 찍는다.
앱 설정 도메인: 앱은 창 위치·크기(`NSWindow Frame …`)를 스스로 기억한다. 검토 중 바꾼 창 크기가 남지 않게, 시작할 때 도메인 전체를
  `defaults export`로 실행 폴더에 두고 끝날 때 `defaults import`로 통째로 되돌린다(도메인이 없었으면 지운다). 첫 실행 전에는
  기억된 창 위치를 지워 앱의 기본 크기로 연다. 샌드박스 앱은 설정이 컨테이너에 있어 이 방법이 맞지 않을 수 있다 → 검토용 빌드는
  bundle ID를 바꾼다(ADR-012 Q10).
창 크기 (실험 E2): System Events `set size of window 1`이 AppKit·SwiftUI 모두 된다. 최소 크기·화면 높이는 앱이 지킨다.
촬영: `screencapture -x -o -l <창 ID>` — 그 창만, 그림자 없이. 화면 기록 권한이 없으면 실패한다.

사용:
  mac_review.py save <실행 폴더> <bundle ID>
  mac_review.py launch <실행 폴더> <앱 경로> --mode=light|dark
  mac_review.py size <실행 폴더> <min|default|wide>
  mac_review.py shot <실행 폴더> --screen=<ID> [--state=<상태>] [--size=<min|default|wide>]
  mac_review.py ax <실행 폴더> --screen=<ID> [--state=<상태>]
  mac_review.py press <실행 폴더> <이름>
  mac_review.py quit <실행 폴더>
  mac_review.py restore <실행 폴더>

종료 코드: 0 성공 · 1 실패 · 2 인자 오류 · 5 손쉬운 사용·화면 기록 권한·GUI 없음·Mac 화면 잠김 · 6 앱이 이미 실행 중이거나 다른 실행이 쓰는 중
"""
from __future__ import annotations

import json
import os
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
SIZES = ("min", "default", "wide")
MODES = ("light", "dark")
# 검토하는 동안 앱 설정 도메인에 넣는 값. 끝날 때 원래 값(없었으면 지움)으로 되돌린다.
APP_KEYS = ("NSRequiresAquaSystemAppearance", "ApplePersistenceIgnoreState")
BUNDLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]*$")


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
        raise DRError(f"이미 되돌린 실행입니다 — 다시 찍으려면 save부터: {run}", 6)
    return data


# ---------------------------------------------------------------- 시스템·앱 설정

def _osa(*lines: str, timeout: float = 30) -> str:
    cmd = ["osascript"]
    for ln in lines:
        cmd += ["-e", ln]
    cp = dr.run_cmd(cmd, timeout=timeout, check=False)
    if cp.returncode != 0:
        err = cp.stderr.strip()
        if dr._PERMISSION_RE.search(err):
            raise DRError("손쉬운 사용 권한이 없습니다(시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용)", 5)
        raise DRError(f"osascript 실패: {err[:300]}")
    return cp.stdout.strip()


def system_dark() -> bool:
    return _osa('tell application "System Events" to tell appearance preferences to get dark mode') == "true"


def set_system_dark(on: bool) -> None:
    _osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {"true" if on else "false"}')


def _defaults_read(bundle: str, key: str) -> str | None:
    cp = dr.run_cmd(["defaults", "read", bundle, key], timeout=10, check=False)
    return cp.stdout.strip() if cp.returncode == 0 else None


def _defaults_bool(bundle: str, key: str, value: bool | None) -> None:
    if value is None:
        dr.run_cmd(["defaults", "delete", bundle, key], timeout=10, check=False)
    else:
        dr.run_cmd(["defaults", "write", bundle, key, "-bool", "YES" if value else "NO"], timeout=10)


def _restore_key(bundle: str, key: str, orig: str | None) -> None:
    """원래 값으로. 없었으면 지운다. 불리언(1/0)이 아니었던 값은 문자열로 되돌린다."""
    if orig is None:
        dr.run_cmd(["defaults", "delete", bundle, key], timeout=10, check=False)
    elif orig in ("0", "1"):
        _defaults_bool(bundle, key, orig == "1")
    else:
        dr.run_cmd(["defaults", "write", bundle, key, orig], timeout=10)


def _domain(bundle: str) -> dict | None:
    """앱 설정 도메인 전체. 없으면 None."""
    cp = dr.run_cmd(["defaults", "export", bundle, "-"], timeout=10, check=False)
    if cp.returncode != 0 or not cp.stdout.strip():
        return None
    try:
        return dr.plistlib.loads(cp.stdout.encode()) or None  # 없는 도메인은 빈 plist로 나온다
    except Exception as e:
        raise DRError(f"앱 설정을 읽지 못했습니다: {bundle}: {e}") from e


def _forget_window_frames(bundle: str) -> None:
    for k in (_domain(bundle) or {}):
        if k.startswith("NSWindow Frame") or k.startswith("NSSplitView Subview Frames"):
            dr.run_cmd(["defaults", "delete", bundle, k], timeout=10, check=False)


def _pids(bundle: str) -> list[int]:
    out = _osa(f'tell application "System Events" to get unix id of every process whose bundle identifier is "{bundle}"')
    return [int(x) for x in re.findall(r"\d+", out)]


# ---------------------------------------------------------------- 명령

def save(run: Path, bundle: str) -> dict:
    """앱이 실행 중이 아니어야 한다(사용자의 창·데이터를 건드리지 않게). 시스템 다크 모드와 앱 설정 원래 값을 저장한다."""
    if not BUNDLE_RE.match(bundle):
        raise DRError(f"bundle ID 형식이 아닙니다: {bundle}", 2)
    dr.gui_check()
    if _state_path(run).exists() and not load(run).get("restored"):
        raise DRError(f"이 실행 폴더에 되돌리지 않은 macOS 상태가 있습니다 — 먼저 restore: {run}", 6)
    if _pids(bundle):
        raise DRError(f"앱이 이미 실행 중입니다 — 종료한 뒤 다시 하세요(사용 중인 창·데이터를 건드리지 않음): {bundle}", 6)
    dr.acquire_lock(f"mac-{bundle}", run)
    backup = run / DEFAULTS_BACKUP
    domain = _domain(bundle)
    if domain is not None:
        dr.run_cmd(["defaults", "export", bundle, str(backup)], timeout=10)
    data = {
        "had_domain": domain is not None,
        "bundle": bundle,
        "system_dark": system_dark(),
        "app_keys": {k: _defaults_read(bundle, k) for k in APP_KEYS},
        "changed": False, "pid": None, "app": None, "app_name": None, "mode": None,
        "default_size": None, "restored": False,
    }
    store(run, data)
    return data


def _wait_window(pid: int, timeout: float = 20) -> tuple[int, int, int]:
    end = time.monotonic() + timeout
    while True:
        cp = dr.run_cmd(["swift", str(HERE / "mac_window.swift"), "window", str(pid)], timeout=60, check=False)
        if cp.returncode == 0 and cp.stdout.strip():
            wid, w, h = (int(x) for x in cp.stdout.split()[:3])
            return wid, w, h
        if time.monotonic() > end:
            raise DRError("앱 창이 뜨지 않았습니다(화면이 잠겼거나, 앱이 창 없이 시작함)")
        time.sleep(1)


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
    data["pid"] = None
    store(run, data)


def launch(run: Path, app: str, mode: str) -> int:
    """그 모드로 앱을 새로 띄운다. 모드는 실행할 때 정해지므로 모드를 바꿀 때마다 다시 띄운다."""
    if mode not in MODES:
        raise DRError(f"모르는 모드: {mode} (light, dark)", 2)
    app_path = Path(app).expanduser().resolve()
    if not (app_path / "Contents" / "Info.plist").exists():
        raise DRError(f"앱 번들이 아닙니다: {app}", 2)
    data = _live(run)
    dr.gui_check()
    bundle = data["bundle"]
    quit_app(run)
    data = load(run)
    others = _pids(bundle)
    if others:
        raise DRError(f"이 실행이 띄우지 않은 같은 앱이 떠 있습니다 — 종료한 뒤 다시: {bundle} (pid {others})", 6)
    # 값을 바꾸기 전에 "바꿈" 표시를 남긴다(중단돼도 restore가 되돌리게)
    data["changed"] = True
    store(run, data)
    if not system_dark():
        set_system_dark(True)
    _defaults_bool(bundle, "NSRequiresAquaSystemAppearance", True if mode == "light" else None)
    _defaults_bool(bundle, "ApplePersistenceIgnoreState", True)
    if not data.get("default_size"):
        _forget_window_frames(bundle)  # 기억된 창 크기가 아니라 앱의 기본 크기로 연다
    dr.run_cmd(["open", "-n", str(app_path)], timeout=30)
    end = time.monotonic() + 20
    while True:
        pids = _pids(bundle)
        if pids:
            break
        if time.monotonic() > end:
            raise DRError(f"앱이 시작되지 않았습니다: {app_path.name}")
        time.sleep(0.5)
    pid = max(pids)
    data.update({"pid": pid, "app": str(app_path), "app_name": app_path.stem, "mode": mode})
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
        w, h = data["default_size"]
    else:
        cp = dr.run_cmd(["swift", str(HERE / "mac_window.swift"), "screen"], timeout=60)
        sw, sh = (int(x) for x in cp.stdout.split()[:2])
        w, h = int(sw * 0.9), int(sh * 0.9)
    _osa(f'tell application "System Events" to tell (first process whose unix id is {pid}) '
         f'to set size of window 1 to {{{w}, {h}}}')
    time.sleep(1)
    _, rw, rh = _wait_window(pid, timeout=5)
    data["size"] = which
    store(run, data)
    return rw, rh


def shot(run: Path, screen: str, state: str, size_name: str | None) -> dict:
    data = _live(run)
    dr.gui_check()
    pid = _require_pid(data)
    size_name = size_name or data.get("size") or "default"
    if size_name not in SIZES:
        raise DRError(f"모르는 창 크기: {size_name}", 2)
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
        raise DRError(f"창을 찍지 못했습니다 — 화면 기록 권한(시스템 설정 → 개인정보 보호 및 보안 → 화면 및 시스템 오디오 녹음)을 확인하세요: {item['error']}", 5)
    return item


def _jxa(pid: int, *args: str) -> str:
    cp = dr.run_cmd(["osascript", "-l", "JavaScript", str(HERE / "mac_ax.js"), str(pid), *args], timeout=60, check=False)
    if cp.returncode != 0:
        err = cp.stderr.strip()
        if dr._PERMISSION_RE.search(err):
            raise DRError("손쉬운 사용 권한이 없습니다(시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용)", 5)
        raise DRError(f"앱 창 조작 실패: {err[:300]}")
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


def restore(run: Path) -> list[str]:
    """앱 종료 → 앱 설정 원래 값 → 시스템 다크 모드 원래 값 → 잠금 풀기. 하나가 실패해도 나머지를 한다."""
    data = load(run)
    if data.get("restored"):
        return []
    failed = []
    try:
        quit_app(run)
    except DRError as e:
        failed.append(f"앱 종료: {e}")
    data = load(run)
    if data.get("changed"):
        try:
            backup = run / DEFAULTS_BACKUP
            if data.get("had_domain") and backup.exists():
                # import는 합치기라 검토 중 생긴 키가 남는다 → 지우고 가져온다
                dr.run_cmd(["defaults", "delete", data["bundle"]], timeout=10, check=False)
                dr.run_cmd(["defaults", "import", data["bundle"], str(backup)], timeout=10)
            elif not data.get("had_domain"):
                dr.run_cmd(["defaults", "delete", data["bundle"]], timeout=10, check=False)
            else:  # 백업 파일이 없어졌으면 넣었던 키만이라도 되돌린다
                for k, orig in data["app_keys"].items():
                    _restore_key(data["bundle"], k, orig)
        except DRError as e:
            failed.append(f"앱 설정: {e}")
        try:
            if system_dark() != bool(data["system_dark"]):
                set_system_dark(bool(data["system_dark"]))
        except DRError as e:
            failed.append(f"시스템 화면 모드: {e}")
    if not failed:
        data["restored"] = True
        store(run, data)
        dr.release_lock(f"mac-{data['bundle']}", run)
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
            it = shot(dr._run_path(pos[0]), opts["screen"], opts.get("state", "default"), opts.get("size"))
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
