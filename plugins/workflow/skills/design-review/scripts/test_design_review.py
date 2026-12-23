#!/usr/bin/env python3
"""design_review.py·contrast.py 동작 테스트. simctl·osascript·AXe는 가짜로 바꿔 시뮬레이터·GUI 없이 돈다.

실행: python3 -m unittest discover -s plugins/workflow/skills/design-review/scripts -v
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import getpass
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contrast  # noqa: E402
import design_review as dr  # noqa: E402

PRO = "AAAA-PRO"
DUO = "BBBB-DUO"
OLD = "CCCC-OLD"
AXE = "/fake/axe"


def png_bytes(w: int, h: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


class FakeSim:
    """simctl·osascript 호출을 받아 상태를 흉내 낸다."""

    def __init__(self, root: Path):
        self.calls: list[list[str]] = []
        self.state = {PRO: "Booted", DUO: "Shutdown", OLD: "Shutdown", "DDDD-DUO2": "Shutdown"}
        self.ui = {u: {"appearance": "light", "content_size": "large"} for u in self.state}
        self.ui[PRO] = {"appearance": "dark", "content_size": "extra-large"}
        self.ui[DUO] = {"appearance": "dark", "content_size": "small"}  # 꺼져 있어도 설정은 남는다
        self.extra_duo = False
        self.status = {u: "" for u in self.state}
        self.fail_screens: set[str] = set()
        # Duo 흉내: 펼침 여부·안쪽 방향(0 가로, 1 세로)
        self.duo_open = False
        self.duo_orient = 1
        self.orient_glitch: list[int] = []  # 돌아가는 도중처럼 한 번씩 다르게 읽히는 방향
        self.outer_landscape = False
        self.buttons = ["Closed", "Partially Open", "Open", "Rotate Right", "Home"]
        self.osa_error = ""
        self.session = "Aqua"
        self.console = None  # None이면 ioreg 실패를 흉내 낸다
        self.locked = False
        # 가짜 AXe(AXE 경로로 불림)
        self.axe_version = "v2.3.0"
        self.axe_missing = False
        self.axe_error: dict[str, tuple[str, str]] = {}  # 명령 → (오류 코드, 문구)
        self.axe_rotate_broken = False
        self.axe_active: str | None = None  # 정하면 displays의 켜진 화면을 이 값으로
        self.axe_lag = 0  # 이 횟수만큼 displays가 이전 화면을 알려 준다(화면 전환이 늦는 경우)
        self.axe_garbage = False
        self.page = "home"
        self.scrolls_left = 2
        self.tap_dead = False
        self.late_tree = False  # 누른 뒤 화면은 그대로인데 트리만 다듬어지는 경우
        self.ui_reads = 0
        self.on_read = lambda: None  # 요소를 읽을 때마다(시간이 가거나 화면이 저절로 바뀌는 흉내)
        self.read_timeout = False  # 누른 뒤 첫 읽기가 시간 초과된다
        self.type_ready = lambda: True  # False인 동안 '통계'는 아직 StaticText다
        self.tap_breaks_reads = 0  # 누른 뒤 이만큼 읽기가 실패한다
        self.ui_result = None  # 정하면 describe-ui가 이 값을 돌려준다
        self.read_errors = 0
        self.angle = 0.0
        types = root / "types"
        self.bundles = {}
        for tid, displays in {
            "pro": [{"deviceName": "primary", "displayType": "integrated", "width": 1206, "height": 2622, "scale": 3.0},
                    {"deviceName": "external-0", "displayType": "tvOut", "width": 720, "height": 480, "scale": 1.0}],
            "duo": [{"deviceName": "primary", "displayType": "integrated", "width": 1398, "height": 2034, "scale": 3.0},
                    {"deviceName": "primary-1", "displayType": "integrated", "width": 2007, "height": 2853, "scale": 3.0}],
        }.items():
            b = types / f"{tid}.simdevicetype"
            (b / "Contents/Resources").mkdir(parents=True)
            with open(b / "Contents/Resources/capabilities.plist", "wb") as f:
                plistlib.dump({"capabilities": {"displays": displays}}, f)
            self.bundles[tid] = str(b)

    def cp(self, cmd, out="", err="", rc=0):
        return subprocess.CompletedProcess(cmd, rc, out, err)

    def __call__(self, cmd: list[str], timeout: float = 120, check: bool = True):
        self.calls.append(cmd)
        if cmd[0] == "launchctl":
            return self.cp(cmd, out=self.session + "\n")
        if cmd[0] == "ioreg":
            if self.console is None:  # ioreg를 못 읽음 → launchctl 판정으로
                return self.cp(cmd, rc=1)
            if self.console == "garbage":
                return self.cp(cmd, out="not a plist")
            if self.console == "":  # 화면 앞 세션 없음(로그인 창·사용자 전환 중)
                users = [{"kCGSSessionOnConsoleKey": False, "kCGSSessionUserIDKey": os.getuid()}]
            else:
                uid = os.getuid() if self.console == "me" else os.getuid() + 1
                users = [{"kCGSSessionOnConsoleKey": True, "kCGSSessionUserIDKey": uid,
                          "kCGSSessionUserNameKey": self.console, "CGSSessionScreenIsLocked": self.locked}]
                if self.console == "nouid":  # uid 키 없음 → 이름(getpass)으로 비교
                    users = [{"kCGSSessionOnConsoleKey": True, "kCGSSessionUserNameKey": getpass.getuser(),
                              "CGSSessionScreenIsLocked": False}]
            if self.console == "nokey":  # IOConsoleUsers 키가 없음 → launchctl 대비책
                return self.cp(cmd, out=plistlib.dumps({"Other": 1}).decode())
            return self.cp(cmd, out=plistlib.dumps({"IOConsoleUsers": users}).decode())
        if cmd[0] == AXE:
            res = self.axe(cmd)
        elif cmd[0] == "osascript":
            res = self.osa(cmd)
        else:
            res = self.simctl(cmd, cmd[2:])
        if check and res.returncode != 0:
            raise dr.DRError(f"실패: {cmd}")
        return res

    def osa(self, cmd):
        if self.osa_error:
            return self.cp(cmd, err=self.osa_error, rc=1)
        action = cmd[5]
        if action == "list":
            return self.cp(cmd, out="\n".join(self.buttons) + "\n")
        btn = cmd[6]
        if btn == "Open":
            self.duo_open = True
        elif btn == "Closed":
            self.duo_open = False
        elif btn == "Rotate Right":
            self.duo_orient = 1 - self.duo_orient
        return self.cp(cmd, out="ok")

    def axe(self, cmd):
        if self.axe_missing:
            raise FileNotFoundError(cmd[0])
        if cmd[1] == "--version":
            return self.cp(cmd, out=self.axe_version + "\n")
        assert cmd[1:3] == ["--output", "json"] and cmd[-2] == "--udid", cmd
        args = cmd[3:-2]
        if self.axe_garbage:
            return self.cp(cmd, out="Segmentation fault", rc=139)

        def fail(code, msg):
            return self.cp(cmd, out=json.dumps({"didError": True, "data": {}, "error": {"code": code, "message": msg}}), rc=1)

        def ok(result):
            return self.cp(cmd, out=json.dumps({"didError": False, "data": {"result": result}}))

        op = args[0]
        if op in self.axe_error:
            if op == "hinge" and args[1] == "set":  # 각도는 바뀌었지만 화면이 늦는 실패
                self.angle = float(args[2])
                self.duo_open = self.angle > 30
            return fail(*self.axe_error[op])
        if op == "hinge":
            if args[1] == "set":
                self.angle = float(args[2])
                self.duo_open = self.angle > 30
            return ok({"hinge": {"degrees": self.angle}})
        if op == "rotate":
            if not self.axe_rotate_broken:
                self.duo_orient = 1 - self.duo_orient
            return ok({"direction": args[1]})
        if op == "displays":
            role = self.axe_active or ("inner" if self.duo_open else "outer")
            if self.axe_lag:
                self.axe_lag -= 1
                role = "outer" if role == "inner" else "inner"
            return ok({"activeScreen": {"role": role, "orientation": "landscape" if self.duo_orient == 0 else "portrait"}})
        if op == "describe-ui":
            self.ui_reads += 1
            self.on_read()
            if self.read_errors:
                self.read_errors -= 1
                return fail("commandFailed", "Timed out creating the simulator remote automation session")
            if self.read_timeout and any("tap" in c for c in self.calls):
                self.read_timeout = False
                raise dr.DRError("시간 초과(60초): axe")
            if self.ui_result is not None:
                return ok(self.ui_result)
            fr = {"x": 0, "y": 10.04, "width": 40, "height": 44}
            kids = [{"type": "Button", "AXLabel": None, "AXUniqueId": None, "frame": fr, "children": []},
                    {"type": "Group", "AXLabel": None, "frame": fr, "children": [
                        {"type": "Button", "AXLabel": "통계", "AXUniqueId": "tab.stats", "AXValue": 1, "enabled": False,
                         "frame": fr, "children": []}]},
                    {"type": "Heading", "AXLabel": self.page, "frame": fr, "children": []}]
            if self.late_tree and any("tap" in c for c in self.calls):
                kids[2].update(type="Button", AXUniqueId="late")
                kids.reverse()
            if not self.type_ready():
                kids[1]["children"][0]["type"] = "StaticText"
            return ok({"roots": [{"type": "Application", "AXLabel": "앱", "frame": fr, "children": kids}]})
        if op == "tap":
            self.read_errors = self.tap_breaks_reads
            if args[1] == "--label=없음":
                return fail("elementNotFound", "No accessibility element matched")
            if not self.tap_dead:
                self.page = "stats"
            return ok({"outcome": "completed"})
        if op == "gesture":
            if self.scrolls_left:
                self.scrolls_left -= 1
                self.page = f"scrolled {self.scrolls_left}"
            return ok({"outcome": "completed"})
        raise AssertionError(f"모르는 AXe 호출: {args}")

    def simctl(self, cmd, a):
        if a[:2] == ["list", "devices"]:
            devs = {
                "com.apple.CoreSimulator.SimRuntime.iOS-27-2": [
                    {"name": "iPhone 18 Pro", "udid": PRO, "state": self.state[PRO],
                     "deviceTypeIdentifier": "t.pro"}],
                "com.apple.CoreSimulator.SimRuntime.iOS-27-2-iPhone19-4": [
                    {"name": "iPhone Duo", "udid": DUO, "state": self.state[DUO], "deviceTypeIdentifier": "t.duo"}],
                "com.apple.CoreSimulator.SimRuntime.iOS-26-0": [
                    {"name": "iPhone 18 Pro", "udid": OLD, "state": self.state[OLD], "deviceTypeIdentifier": "t.pro"}],
                "com.apple.CoreSimulator.SimRuntime.iOS-27-3": [
                    {"name": "iPhone Duo", "udid": "DDDD-DUO2", "state": "Shutdown", "deviceTypeIdentifier": "t.duo"}]
                if self.extra_duo else [],
                "com.apple.CoreSimulator.SimRuntime.watchOS-12-0": [
                    {"name": "Apple Watch", "udid": "W", "state": "Shutdown", "deviceTypeIdentifier": "t.w"}],
            }
            return self.cp(cmd, out=json.dumps({"devices": devs}))
        if a[:2] == ["list", "devicetypes"]:
            return self.cp(cmd, out=json.dumps({"devicetypes": [
                {"identifier": "t.pro", "name": "iPhone 18 Pro", "productFamily": "iPhone", "bundlePath": self.bundles["pro"]},
                {"identifier": "t.duo", "name": "iPhone Duo", "productFamily": "iPhone", "bundlePath": self.bundles["duo"]},
            ]}))
        if a[0] == "ui":
            u, key = a[1], a[2]
            if self.state[u] != "Booted":
                return self.cp(cmd, err="Unable to lookup in current state: Shutdown", rc=149)
            if len(a) == 4:
                self.ui[u][key] = a[3]
                return self.cp(cmd)
            return self.cp(cmd, out=self.ui[u][key] + "\n")
        if a[0] == "status_bar":
            u, op = a[1], a[2]
            if op == "list":
                body = self.status[u]
                return self.cp(cmd, out="Current Status Bar Overrides:\n=============================\n" + body)
            if op == "override":
                self.status[u] = "Time: 09:41\n"
            elif op == "clear":
                self.status[u] = ""
            return self.cp(cmd)
        if a[0] == "boot":
            self.state[a[1]] = "Booted"
            return self.cp(cmd)
        if a[0] == "bootstatus":
            return self.cp(cmd)
        if a[0] == "shutdown":
            if self.state[a[1]] == "Shutdown":
                return self.cp(cmd, err="Unable to shutdown device in current state: Shutdown", rc=149)
            self.state[a[1]] = "Shutdown"
            return self.cp(cmd)
        if a[0] == "io" and a[2] == "screenshot":
            u, out = a[1], Path(a[-1])
            display = next((x.split("=", 1)[1] for x in a if x.startswith("--display=")), "primary")
            if u in self.fail_screens:
                return self.cp(cmd, err="boom", rc=1)
            if u == DUO and display == "primary-1":
                o = self.orient_glitch.pop(0) if self.orient_glitch else self.duo_orient
                w, h = (2853, 2007) if o == 0 else (2007, 2853)
            elif u == DUO:
                w, h = (2034, 1398) if self.outer_landscape else (1398, 2034)
            else:
                w, h = 1206, 2622
            out.write_bytes(png_bytes(w, h))
            return self.cp(cmd, out=f"Wrote screenshot to: {out}")
        raise AssertionError(f"모르는 simctl 호출: {a}")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = {k: os.environ.get(k) for k in ("DR_STATE_DIR", "DR_NO_WAIT_UI", "DR_POSTURE_WAIT", "DR_RETENTION_DAYS",
                                                   "DR_DUO_BACKEND", "DR_AXE", "PATH")}
        os.environ["DR_STATE_DIR"] = str(self.root / "state")
        os.environ["DR_NO_WAIT_UI"] = "1"
        os.environ["DR_POSTURE_WAIT"] = "0"
        os.environ.pop("DR_RETENTION_DAYS", None)
        os.environ["DR_DUO_BACKEND"] = "devicehub"  # 이 Mac에 AXe가 깔려 있어도 Device Hub 테스트가 그대로 돌게
        os.environ.pop("DR_AXE", None)
        os.environ["PATH"] = str(self.root / "empty")  # 깔린 AXe를 찾지 않게
        dr._axe_versions.clear()
        self.sim = FakeSim(self.root)
        self._orig_run = dr.run_cmd
        self._orig_sleep = dr.time.sleep
        dr.run_cmd = self.sim
        dr.time.sleep = lambda s: None

    def tearDown(self):
        dr.run_cmd = self._orig_run
        dr.time.sleep = self._orig_sleep
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def newrun(self) -> Path:
        return dr.make_rundir("octo/app")


class DevicesTest(Base):
    def test_list_reads_displays_and_skips_non_ios(self):
        devs = dr.list_devices()
        self.assertEqual({d["udid"] for d in devs}, {PRO, DUO, OLD})
        duo = next(d for d in devs if d["udid"] == DUO)
        self.assertTrue(duo["foldable"])
        self.assertEqual([(x["name"], x["width_pt"], x["height_pt"]) for x in duo["displays"]],
                         [("primary", 466, 678), ("primary-1", 669, 951)])
        pro = next(d for d in devs if d["udid"] == PRO)
        self.assertFalse(pro["foldable"])  # tvOut 화면은 세지 않는다
        self.assertEqual(devs[0]["state"], "Booted")  # 켜진 기기가 먼저

    def test_resolve_ambiguous_name_is_refused(self):
        with self.assertRaises(dr.DRError) as e:
            dr.resolve(["iPhone 18 Pro"])
        self.assertEqual(e.exception.code, 3)

    def test_resolve_by_version_udid_and_booted(self):
        self.assertEqual([d["udid"] for d in dr.resolve(["iPhone 18 Pro@26.0"])], [OLD])
        self.assertEqual([d["udid"] for d in dr.resolve([DUO.lower(), "booted"])], [DUO, PRO])
        self.assertEqual([d["udid"] for d in dr.resolve(["booted", PRO])], [PRO])  # 중복 제거

    def test_resolve_missing_device(self):
        with self.assertRaises(dr.DRError) as e:
            dr.resolve(["iPhone 99"])
        self.assertEqual(e.exception.code, 4)


class RunDirTest(Base):
    def test_rundir_collision_and_layout(self):
        a = self.newrun()
        b = self.newrun()
        self.assertNotEqual(a, b)
        self.assertEqual(a.parent.name, "octo-app")
        self.assertTrue((b / "shots").is_dir() and (b / "ax").is_dir() and (b / "sheets").is_dir())

    def test_cleanup_only_old_named_runs(self):
        base = self.root / "state" / "octo-app"
        old = base / "20200101-0000"
        keep = base / dr.now().strftime("%Y%m%d-%H%M")
        other = base / "notes"
        for p in (old, keep, other):
            p.mkdir(parents=True)
        target = self.root / "outside" / "20200101-0001"
        target.mkdir(parents=True)
        (base / "20200101-0001").symlink_to(target)
        (self.root / "state" / "locks" / "20200101-0000").mkdir(parents=True)
        removed = dr.cleanup()
        self.assertEqual(removed, ["octo-app/20200101-0000"])
        self.assertTrue(keep.exists() and other.exists() and target.exists())
        self.assertTrue((self.root / "state" / "locks" / "20200101-0000").exists())

    def test_cleanup_respects_days_env_and_zero(self):
        base = self.root / "state" / "r"
        run = base / (dr.now() - dt.timedelta(days=3)).strftime("%Y%m%d-%H%M")
        run.mkdir(parents=True)
        self.assertEqual(dr.cleanup(0), [])
        os.environ["DR_RETENTION_DAYS"] = "2"
        self.assertEqual(len(dr.cleanup()), 1)


class LockTest(Base):
    def test_device_lock_follows_run_lifetime(self):
        r1, r2 = self.newrun(), self.newrun()
        dr.state_save(r1, [PRO])
        dr.state_save(r1, [PRO])  # 같은 실행은 다시 잡아도 된다
        with self.assertRaises(dr.DRError) as e:
            dr.state_save(r2, [PRO])
        self.assertEqual(e.exception.code, 6)
        dr.state_restore(r1)
        dr.state_save(r2, [PRO])  # 되돌린 뒤에는 잡힌다

    def test_lock_of_deleted_run_is_stale(self):
        import shutil
        r1, r2 = self.newrun(), self.newrun()
        dr.state_save(r1, [PRO])
        shutil.rmtree(r1)
        dr.state_save(r2, [PRO])

    def test_lock_before_record_is_not_stolen(self):
        # 잠금만 잡고 기록을 쓰기 전(state_save 도중)인 실행의 기기를 빼앗지 않는다 (리뷰 W3a)
        r1, r2 = self.newrun(), self.newrun()
        dr.acquire_lock(PRO, r1)
        with self.assertRaises(dr.DRError) as e:
            dr.state_save(r2, [PRO])
        self.assertEqual(e.exception.code, 6)

    def test_restore_twice_does_not_touch_next_run(self):
        # A 되돌림 → B가 잡고 준비 → A를 다시 되돌려도 B의 값·잠금은 그대로 (리뷰 W1)
        ra, rb = self.newrun(), self.newrun()
        dr.state_save(ra, [PRO]); dr.state_prepare(ra); dr.state_restore(ra)
        dr.state_save(rb, [PRO]); dr.state_prepare(rb)
        before = dict(self.sim.ui[PRO]), self.sim.status[PRO]
        self.assertEqual(dr.state_restore(ra), [])
        self.assertEqual((dict(self.sim.ui[PRO]), self.sim.status[PRO]), before)
        self.assertEqual(dr._owner_of(dr.lock_path(PRO)), f"run:{rb}")

    def test_resave_after_restore_relocks(self):
        # 같은 실행 폴더로 다시 쥐면 다른 실행이 빼앗지 못한다 (리뷰 W5)
        ra, rb = self.newrun(), self.newrun()
        dr.state_save(ra, [PRO]); dr.state_restore(ra)
        dr.state_save(ra, [PRO])
        with self.assertRaises(dr.DRError):
            dr.state_save(rb, [PRO])

    def test_release_only_own_lock(self):
        ra, rb = self.newrun(), self.newrun()
        dr.state_save(rb, [PRO])
        dr.release_lock(PRO, ra)
        self.assertTrue(dr.lock_path(PRO).exists())

    def test_partial_lock_failure_releases_taken_locks(self):
        r1, r2 = self.newrun(), self.newrun()
        dr.state_save(r1, [DUO])
        with self.assertRaises(dr.DRError):
            dr.state_save(r2, [PRO, DUO])
        dr.state_save(self.newrun(), [PRO])  # r2가 잡았던 PRO는 풀려 있어야 한다

    def test_pid_lock(self):
        dr.acquire_lock("devicehub")
        dr.acquire_lock("devicehub")  # 같은 프로세스
        p = dr.lock_path("devicehub")
        (p / "owner").write_text("pid:999999999\n")  # 죽은 프로세스
        dr.acquire_lock("devicehub")
        self.assertEqual((p / "owner").read_text().strip(), f"pid:{os.getpid()}")
        dr.release_lock("devicehub")
        self.assertFalse(p.exists())


class StateTest(Base):
    def test_save_prepare_restore_roundtrip(self):
        run = self.newrun()
        dr.state_save(run, [PRO, DUO])
        st = dr.load_state(run)["devices"]
        self.assertEqual(st[PRO]["appearance"], "dark")
        self.assertFalse(st[DUO]["was_booted"])
        dr.state_prepare(run)
        self.assertEqual(self.sim.state[DUO], "Booted")
        self.assertEqual(self.sim.ui[PRO], {"appearance": "light", "content_size": "large"})
        self.assertIn("09:41", self.sim.status[PRO])
        self.assertEqual(dr.state_restore(run), [])
        self.assertEqual(self.sim.ui[PRO], {"appearance": "dark", "content_size": "extra-large"})
        self.assertEqual(self.sim.status[PRO], "")
        self.assertEqual(self.sim.state[DUO], "Shutdown")  # 꺼져 있던 기기만 끈다
        self.assertEqual(self.sim.ui[DUO], {"appearance": "dark", "content_size": "small"})  # 끄기 전에 값도 되돌림 (W4)
        self.assertEqual(self.sim.state[PRO], "Booted")
        self.assertEqual(dr.state_restore(run), [])  # 두 번 불러도 된다

    def test_existing_status_bar_override_is_kept(self):
        self.sim.status[PRO] = "Time: 10:10\n"
        run = self.newrun()
        dr.state_save(run, [PRO])
        dr.state_prepare(run)
        self.assertEqual(self.sim.status[PRO], "Time: 10:10\n")
        dr.state_restore(run)
        self.assertEqual(self.sim.status[PRO], "Time: 10:10\n")
        self.assertIn("status_bar_warning", dr.load_state(run)["devices"][PRO])

    def test_save_does_not_overwrite_original_values(self):
        run = self.newrun()
        dr.state_save(run, [PRO])
        dr.state_prepare(run)
        dr.state_save(run, [PRO])  # 준비 뒤 다시 저장해도 원래 값(dark)이 남는다
        self.assertEqual(dr.load_state(run)["devices"][PRO]["appearance"], "dark")

    def test_failed_restore_keeps_lock_and_retries(self):
        run = self.newrun()
        dr.state_save(run, [PRO]); dr.state_prepare(run)
        orig = self.sim.simctl
        self.sim.simctl = lambda cmd, a: self.sim.cp(cmd, rc=1) if a[:3] == ["ui", PRO, "appearance"] else orig(cmd, a)
        self.assertEqual(len(dr.state_restore(run)), 1)
        self.assertTrue(dr.lock_path(PRO).exists())
        self.assertNotIn("restored", dr.load_state(run)["devices"][PRO])
        self.sim.simctl = orig
        self.assertEqual(dr.state_restore(run), [])
        self.assertFalse(dr.lock_path(PRO).exists())

    def test_prepare_failure_still_clears_status_bar(self):
        run = self.newrun()
        dr.state_save(run, [PRO])
        orig = self.sim.simctl
        self.sim.simctl = lambda cmd, a: self.sim.cp(cmd, rc=1) if a[:4] == ["ui", PRO, "appearance", "light"] else orig(cmd, a)
        with self.assertRaises(dr.DRError):
            dr.state_prepare(run)
        self.sim.simctl = orig
        dr.state_restore(run)
        self.assertEqual(self.sim.status[PRO], "")  # (S3)

    def test_save_failure_before_record_releases_lock(self):
        # 기록 전에 실패하면 잠금을 풀어 다른 실행이 쓸 수 있다 (r2 R1)
        ra, rb = self.newrun(), self.newrun()
        orig = self.sim.simctl
        self.sim.simctl = lambda cmd, a: self.sim.cp(cmd, rc=1) if a[:3] == ["ui", PRO, "appearance"] else orig(cmd, a)
        with self.assertRaises(dr.DRError):
            dr.state_save(ra, [PRO])
        self.sim.simctl = orig
        self.assertFalse(dr.lock_path(PRO).exists())
        dr.state_save(rb, [PRO])

    def test_restore_releases_orphan_lock(self):
        # 강제 종료 등으로 기록 없이 남은 이 실행의 잠금은 restore가 푼다 (r2 R1)
        ra, rb = self.newrun(), self.newrun()
        dr.acquire_lock(PRO, ra)
        self.assertEqual(dr.state_restore(ra), [])
        dr.state_save(rb, [PRO])

    def test_reprepare_overrides_status_bar_again(self):
        # 되돌린 뒤 같은 폴더로 다시 준비해도 9:41로 고정한다 (r2 R2)
        run = self.newrun()
        dr.state_save(run, [PRO]); dr.state_prepare(run); dr.state_restore(run)
        self.assertEqual(self.sim.status[PRO], "")
        dr.state_save(run, [PRO]); dr.state_prepare(run)
        self.assertIn("09:41", self.sim.status[PRO])

    def test_device_shut_down_midway_is_booted_to_restore(self):
        # 원래 꺼진 기기가 도중에 꺼져도 켜서 값을 되돌린 뒤 끈다 (r2 S-a)
        run = self.newrun()
        dr.state_save(run, [DUO]); dr.state_prepare(run)
        self.sim.state[DUO] = "Shutdown"
        self.assertEqual(dr.state_restore(run), [])
        self.assertEqual(self.sim.ui[DUO], {"appearance": "dark", "content_size": "small"})
        self.assertEqual(self.sim.state[DUO], "Shutdown")

    def test_restore_before_prepare_does_not_boot(self):
        run = self.newrun()
        dr.state_save(run, [DUO])
        dr.state_restore(run)
        self.assertFalse(any(c[2:3] == ["boot"] for c in self.sim.calls if len(c) > 2))

    def test_missing_lock_is_warning_not_failure(self):
        run = self.newrun()
        dr.state_save(run, [PRO]); dr.state_prepare(run)
        import shutil
        shutil.rmtree(dr.lock_path(PRO))
        self.assertEqual(dr.main(["state", "restore", str(run)]), 0)

    def test_restore_timeout_on_one_device_continues_others(self):
        # 한 기기의 시간 초과가 다른 기기 되돌리기를 막지 않는다 (r3 W-1)
        run = self.newrun()
        dr.state_save(run, [DUO, PRO]); dr.state_prepare(run)
        self.sim.state[DUO] = "Shutdown"
        orig = self.sim.simctl
        def slow(cmd, a):
            if a[0] == "bootstatus":
                raise dr.DRError("시간 초과(600초)")
            return orig(cmd, a)
        self.sim.simctl = slow
        problems = dr.state_restore(run)
        st = dr.load_state(run)["devices"]
        self.assertTrue(st[PRO].get("restored"))
        self.assertIn("restore_failed", st[DUO])
        self.assertEqual(len(problems), 1)
        self.assertTrue(dr.lock_path(DUO).exists())

    def test_booted_device_shut_down_midway_is_rebooted(self):
        # 원래 켜진 기기를 누가 껐어도 켜서 되돌리고 켠 채로 둔다 (r3 S-1)
        run = self.newrun()
        dr.state_save(run, [PRO]); dr.state_prepare(run)
        self.sim.state[PRO] = "Shutdown"
        self.assertEqual(dr.state_restore(run), [])
        self.assertEqual(self.sim.state[PRO], "Booted")
        self.assertEqual(self.sim.ui[PRO], {"appearance": "dark", "content_size": "extra-large"})

    def test_resave_without_prepare_does_not_boot(self):
        # 되돌린 뒤 다시 쥐기만 하고 되돌리면 꺼진 기기를 켜지 않는다 (r3 S-2)
        run = self.newrun()
        dr.state_save(run, [DUO]); dr.state_prepare(run); dr.state_restore(run)
        n = len(self.sim.calls)
        dr.state_save(run, [DUO]); dr.state_restore(run)
        self.assertFalse(any(len(c) > 2 and c[2] == "boot" for c in self.sim.calls[n:]))

    def test_shot_without_prepare_is_restored(self):
        # prepare 없이 찍어도 바꾼 모드를 되돌린다 (r4 R4-1)
        run = self.newrun()
        dr.state_save(run, [PRO])
        dr.shot(run, "S-1", "d", ["dark", "ax"], None, None, None, 1, 10)
        self.assertEqual(dr.state_restore(run), [])
        self.assertEqual(self.sim.ui[PRO], {"appearance": "dark", "content_size": "extra-large"})
        self.sim.ui[PRO] = {"appearance": "light", "content_size": "medium"}
        # 되돌린 뒤 다시 쥐고 prepare 없이 찍은 경우
        run2 = self.newrun()
        dr.state_save(run2, [PRO]); dr.state_prepare(run2); dr.state_restore(run2)
        dr.state_save(run2, [PRO])
        dr.shot(run2, "S-1", "d", ["dark"], None, None, None, 1, 10)
        dr.state_restore(run2)
        self.assertEqual(self.sim.ui[PRO], {"appearance": "light", "content_size": "medium"})

    def test_cleanup_keeps_unrestored_run(self):
        base = self.root / "state" / "octo-app"
        old = base / "20200101-0000"
        old.mkdir(parents=True)
        (old / "device-state.json").write_text(json.dumps({"devices": {PRO: {"name": "x"}}}))
        self.assertEqual(dr.cleanup(), [])

    def test_no_erase_ever(self):
        run = self.newrun()
        dr.state_save(run, [PRO, DUO])
        dr.state_prepare(run)
        dr.state_restore(run)
        self.assertFalse(any("erase" in c for c in self.sim.calls))


class ShotTest(Base):
    def test_modes_across_devices(self):
        run = self.newrun()
        dr.state_save(run, [PRO, OLD])
        dr.state_prepare(run)
        res = dr.shot(run, "S-20", "empty", ["light", "dark", "ax"], [PRO, OLD], None, None, 2, 10)
        self.assertEqual(len(res), 6)
        self.assertTrue(all(r["ok"] for r in res))
        self.assertTrue((run / "shots/iPhone-18-Pro/S-20-empty.ax.png").exists())
        self.assertEqual(len({r["file"] for r in res}), 6)  # 이름이 같은 기기도 다른 파일 (W2)
        self.assertTrue((run / "shots/iPhone-18-Pro-26.0/S-20-empty.ax.png").exists())
        pro_dark = next(r for r in res if r["udid"] == PRO and r["mode"] == "dark")
        self.assertEqual((pro_dark["width"], pro_dark["height"]), (1206, 2622))
        self.assertEqual(self.sim.ui[PRO], {"appearance": "light", "content_size": "large"})  # 다음 이동은 기본 모드
        ax_calls = [c for c in self.sim.calls if c[-2:] == ["content_size", "accessibility-extra-extra-extra-large"]]
        self.assertEqual(len(ax_calls), 2)
        lines = (run / "shots/index.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 6)

    def test_posture_folder_and_display(self):
        run = self.newrun()
        dr.state_save(run, [DUO])
        dr.state_prepare(run)
        res = dr.shot(run, "S-30", "default", ["light"], [DUO], "primary-1", "rotopen", 1, 10)
        self.assertEqual(res[0]["file"], "shots/iPhone-Duo/rotopen/S-30-default.light.png")
        self.assertTrue(any("--display=primary-1" in c for c in self.sim.calls))

    def test_failure_is_reported_not_raised(self):
        run = self.newrun()
        dr.state_save(run, [PRO, DUO])
        dr.state_prepare(run)
        self.sim.fail_screens.add(OLD)
        dr.state_save(run, [OLD])
        dr.state_prepare(run)
        res = dr.shot(run, "S-1", "default", ["light"], None, None, None, 2, 10)
        self.assertEqual(sorted(r["ok"] for r in res), [False, True])
        self.assertEqual(self.sim.ui[OLD]["appearance"], "light")

    def test_default_targets_split_foldables(self):
        run = self.newrun()
        dr.state_save(run, [PRO, DUO])
        dr.state_prepare(run)
        res = dr.shot(run, "S-1", "default", ["light"], None, None, None, 2, 10)
        self.assertEqual({r["udid"] for r in res}, {PRO})  # 자세가 없으면 일반 기기만
        res = dr.shot(run, "S-1", "default", ["light"], None, "primary", "closed", 2, 10)
        self.assertEqual({r["udid"] for r in res}, {DUO})  # 자세가 있으면 접이식만
        with self.assertRaises(dr.DRError):
            dr.shot(run, "S-1", "default", ["light"], [DUO], None, None, 1, 10)  # 접이식은 화면을 정해야 함
        with self.assertRaises(dr.DRError):
            dr.shot(run, "S-1", "default", ["light"], [PRO], "primary-1", "open", 1, 10)

    def test_unsaved_device_and_bad_mode_are_refused(self):
        run = self.newrun()
        dr.state_save(run, [PRO])
        with self.assertRaises(dr.DRError):
            dr.shot(run, "S-1", "default", ["light"], [DUO], None, None, 1, 10)
        with self.assertRaises(dr.DRError):
            dr.shot(run, "S-1", "default", ["sepia"], None, None, None, 1, 10)

    def test_one_device_error_does_not_lose_others(self):
        # 한 기기의 예외가 다른 기기 기록을 지우지 않는다 (W8)
        run = self.newrun()
        dr.state_save(run, [PRO, OLD]); dr.state_prepare(run)
        orig = self.sim.simctl
        def flaky(cmd, a):
            if a[:3] == ["ui", OLD, "appearance"] and len(a) == 4 and a[3] == "dark":
                return self.sim.cp(cmd, rc=1)
            return orig(cmd, a)
        self.sim.simctl = flaky
        res = dr.shot(run, "S-1", "d", ["light", "dark"], None, None, None, 2, 10)
        self.assertEqual(sum(r["ok"] for r in res), 3)
        self.assertEqual(len((run / "shots/index.jsonl").read_text().splitlines()), 4)

    def test_shot_refuses_restored_device(self):
        run = self.newrun()
        dr.state_save(run, [PRO]); dr.state_prepare(run); dr.state_restore(run)
        with self.assertRaises(dr.DRError):
            dr.shot(run, "S-1", "d", ["light"], [PRO], None, None, 1, 10)
        self.assertEqual(self.sim.ui[PRO]["appearance"], "dark")  # 되돌린 값을 바꾸지 않음 (S4)

    def test_restored_device_shot_code(self):
        run = self.newrun()
        dr.state_save(run, [PRO]); dr.state_restore(run)
        with self.assertRaises(dr.DRError) as e:
            dr.shot(run, "S-1", "d", ["light"], [PRO], None, None, 1, 10)
        self.assertEqual(e.exception.code, 6)  # (r2 S-b)

    def test_device_dir_case_insensitive(self):
        others = [{"name": "iPhone Test", "dir": "iPhone-Test", "runtime": "1.0", "udid": "X"}]
        d = dr._device_dir({"name": "iphone test", "runtime": "2.0", "udid": "Y"}, others)
        self.assertNotEqual(d.lower(), "iphone-test")

    def test_parallel_range(self):
        run = self.newrun()
        dr.state_save(run, [PRO]); dr.state_prepare(run)
        with self.assertRaises(dr.DRError):
            dr.shot(run, "S-1", "d", ["light"], None, None, None, 0, 10)

    def test_screen_id_cannot_escape_folder(self):
        run = self.newrun()
        dr.state_save(run, [PRO])
        dr.state_prepare(run)
        res = dr.shot(run, "../../evil", "x/y", ["light"], None, None, None, 1, 10)
        self.assertTrue((run / res[0]["file"]).resolve().is_relative_to(run.resolve()))
        self.assertNotIn("/", res[0]["file"].split("shots/iPhone-18-Pro/")[1])
        for bad in ("..", ".", "../..", "..."):
            self.assertNotIn(dr.slug(bad), ("", ".", ".."))  # (S1)
        self.assertEqual(dr.make_rundir("..").parent.parent, dr.state_root())


class DuoTest(Base):
    def setUp(self):
        super().setUp()
        self.run_dir = self.newrun()
        dr.state_save(self.run_dir, [DUO])
        dr.state_prepare(self.run_dir)

    def presses(self):
        return [c[6] for c in self.sim.calls if c[0] == "osascript" and c[5] == "press"]

    def test_closed(self):
        self.assertEqual(dr.duo_set(self.run_dir, DUO, "closed"), "primary")
        self.assertFalse(self.sim.duo_open)
        self.assertEqual(self.sim.duo_orient, 0)  # 닫기 전에 가로로 맞춘다
        self.assertEqual(self.presses(), ["Open", "Rotate Right", "Closed"])

    def test_rotated_half(self):
        self.sim.duo_orient = 0
        self.assertEqual(dr.duo_set(self.run_dir, DUO, "rothalf"), "primary-1")
        self.assertEqual(self.sim.duo_orient, 1)
        self.assertEqual(self.presses(), ["Open", "Rotate Right", "Partially Open"])

    def test_open_already_landscape_needs_no_rotation(self):
        self.sim.duo_orient = 0
        dr.duo_set(self.run_dir, DUO, "open")
        self.assertEqual(self.presses(), ["Open"])

    def test_rotation_that_never_takes_effect_fails(self):
        self.sim.osa = lambda cmd: self.sim.cp(cmd, out="ok")  # 눌러도 바뀌지 않음
        with self.assertRaises(dr.DRError):
            dr.duo_set(self.run_dir, DUO, "open")
        self.assertFalse(dr.lock_path("devicehub").exists())  # 실패해도 잠금을 푼다

    def test_orientation_glitch_is_ignored(self):
        # 한 번 틀리게 읽힌 방향(애니메이션 도중)으로 버튼을 누르지 않는다
        dr.state_save(self.run_dir, [DUO]); dr.state_prepare(self.run_dir)
        self.sim.duo_orient = 0
        self.sim.orient_glitch = [1]
        self.assertEqual(dr.duo_set(self.run_dir, DUO, "open"), "primary-1")
        self.assertNotIn("Rotate Right", self.presses())

    def test_undetermined_bar_fails_buttons_check(self):
        # 막대를 정하지 못한 진단 목록은 사전 점검을 통과시키지 않는다 (PR #70 S10)
        self.sim.buttons = ["(막대 미확정)"] + list(dr.DUO_BUTTONS)
        self.assertEqual(dr.main(["duo", "buttons", DUO]), 1)

    def test_closed_outer_landscape_refused(self):
        # 닫힘 뒤 바깥 화면이 가로면 찍지 않고 멈춘다 (2026-12-18 실측: 검은 가로 사진)
        dr.state_save(self.run_dir, [DUO]); dr.state_prepare(self.run_dir)
        self.sim.outer_landscape = True
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, DUO, "closed")
        self.assertIn("가로", str(e.exception))

    def test_restore(self):
        self.sim.duo_orient = 1
        dr.duo_restore(self.run_dir, DUO)
        self.assertTrue(self.sim.duo_open)
        self.assertEqual(self.sim.duo_orient, 0)

    def test_buttons_and_permission_errors(self):
        self.assertIn("Partially Open", dr.duo_buttons(DUO))
        self.sim.osa_error = "execution error: System Events got an error: osascript is not allowed assistive access. (-1719)"
        with self.assertRaises(dr.DRError) as e:
            dr.duo_buttons(DUO)
        self.assertEqual(e.exception.code, 5)
        self.sim.osa_error = ""
        self.sim.session = "Background"
        with self.assertRaises(dr.DRError) as e:
            dr.duo_buttons(DUO)
        self.assertEqual(e.exception.code, 5)
        self.assertFalse(any(c[0] == "osascript" for c in self.sim.calls[-2:]))  # GUI가 아니면 누르지 않는다
        self.sim.session = "Aqua"

    def test_gui_check_console_and_lock(self):
        # 백그라운드 세션이어도 화면 앞 사용자가 나면 GUI를 다룰 수 있다 (2026-12-18 실측)
        self.sim.session = "Background"
        self.sim.console = "me"
        self.assertIn("Partially Open", dr.duo_buttons(DUO))
        for console, locked, word in (("someone", False, "다른 사용자"), ("me", True, "잠겨"), ("", False, "로그인한 사용자가 없")):
            self.sim.console, self.sim.locked = console, locked
            n = len(self.sim.calls)
            with self.assertRaises(dr.DRError) as e:
                dr.duo_buttons(DUO)
            self.assertEqual(e.exception.code, 5)
            self.assertIn(word, str(e.exception))
            self.assertFalse(any(c[0] == "osascript" for c in self.sim.calls[n:]))  # 누르지 않는다
            if console == "":  # 화면 앞 세션이 없으면 Aqua 세션이어도 launchctl로 넘어가지 않는다 (PR #70 W2)
                self.sim.session = "Aqua"
                with self.assertRaises(dr.DRError):
                    dr.duo_buttons(DUO)
                self.sim.session = "Background"

    def test_gui_check_falls_back_to_launchctl(self):
        # ioreg를 읽지 못하거나 plist가 깨지면 예전 판정(Aqua 세션)으로 (PR #70 S6)
        for console in (None, "garbage", "nokey"):
            self.sim.console = console
            self.sim.session = "Aqua"
            self.assertIn("Partially Open", dr.duo_buttons(DUO))
            self.sim.session = "Background"
            with self.assertRaises(dr.DRError) as e:
                dr.duo_buttons(DUO)
            self.assertEqual(e.exception.code, 5)

    def test_window_missing_is_not_permission(self):
        # -1719는 권한 없음과 "유효하지 않은 인덱스"(창 없음)가 함께 쓴다 — 창 없음을 권한으로 안내하지 않는다
        self.sim.osa_error = "duo_posture.js: execution error: Error: Error: 유효하지 않은 인덱스입니다. (-1719)"
        with self.assertRaises(dr.DRError) as e:
            dr.duo_buttons(DUO)
        self.assertEqual(e.exception.code, 5)
        self.assertIn("Device Hub 창", str(e.exception))
        self.assertNotIn("권한", str(e.exception))

    def test_korean_permission_error(self):
        # 한국어 System Events의 권한 문구는 "assistive"·"손쉬운 사용"이 없다 (PR #70 W1)
        for err in ("execution error: System Events에 오류 발생: osascript에 보조 접근이 허용되지 않습니다. (-1719)",
                    "execution error: 보조 기기에 대한 연결이 비활성화되었습니다. (-25211)"):
            self.sim.osa_error = err
            with self.assertRaises(dr.DRError) as e:
                dr.duo_buttons(DUO)
            self.assertEqual(e.exception.code, 5)
            self.assertIn("권한", str(e.exception))

    def test_generic_not_allowed_is_not_permission(self):
        # "접근이 허용되지 않습니다"(-10003)·"사용자 상호 작용이 허용되지 않습니다"(-1713)는 권한 문제가 아니다 (PR #70 W5)
        for err in ("execution error: Error: Error: Can’t set rows.at(3).selected to true. Access not allowed. (-10003)",
                    "execution error: 행을 true(으)로 설정할 수 없습니다. 접근이 허용되지 않습니다. (-10003)",
                    "execution error: 사용자 상호 작용이 허용되지 않습니다. (-1713)"):
            self.sim.osa_error = err
            with self.assertRaises(dr.DRError) as e:
                dr.duo_buttons(DUO)
            self.assertNotIn("권한", str(e.exception))

    def test_name_fallback_without_uid(self):
        # ioreg에 uid 키가 없으면 이름으로 본다
        self.sim.session = "Background"
        self.sim.console = "nouid"
        self.assertIn("Partially Open", dr.duo_buttons(DUO))

    def test_osa_server_error(self):
        self.sim.osa_error = "execution error: (-10810)"
        with self.assertRaises(dr.DRError) as e:
            dr.duo_buttons(DUO)
        self.assertEqual(e.exception.code, 5)

    def test_non_foldable_and_duplicate_names_refused(self):
        dr.state_save(self.run_dir, [PRO]); dr.state_prepare(self.run_dir)
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, PRO, "open")
        self.assertEqual(e.exception.code, 2)  # (S11)
        self.sim.extra_duo = True
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, DUO, "open")
        self.assertEqual(e.exception.code, 3)  # 이름이 같은 Duo가 있으면 누르지 않음 (W6)
        self.assertEqual(self.presses(), [])

    def test_buttons_takes_devicehub_lock(self):
        other = dr.lock_path("devicehub")
        other.mkdir(parents=True)
        (other / "owner").write_text(f"pid:{os.getppid()}\n")  # 살아 있는 다른 프로세스 (W7)
        with self.assertRaises(dr.DRError) as e:
            dr.duo_buttons(DUO)
        self.assertEqual(e.exception.code, 6)

    def test_unknown_button_is_never_pressed(self):
        with self.assertRaises(dr.DRError):
            dr._press("iPhone Duo", "Home")
        self.assertEqual(self.presses(), [])


class AxeBase(Base):
    devices = [DUO]

    def setUp(self):
        super().setUp()
        os.environ["DR_DUO_BACKEND"] = "auto"
        os.environ["DR_AXE"] = AXE
        self.run_dir = self.newrun().resolve()  # CLI는 경로를 풀어 쓴다(/var → /private/var) — 잠금 주인이 같게
        dr.state_save(self.run_dir, self.devices)
        dr.state_prepare(self.run_dir)

    def set_version(self, ver):
        self.sim.axe_version = ver
        dr._axe_versions.clear()

    def axe_ops(self, op=None):
        ops = [c[3:-2] for c in self.sim.calls if c[0] == AXE and c[1] == "--output"]
        return [o for o in ops if o[0] == op] if op else ops


class AxeDuoTest(AxeBase):
    """AXe(HID 이벤트)로 자세를 바꾸는 경로."""

    def no_devicehub(self):
        self.assertFalse(any(c[0] in ("osascript", "ioreg", "launchctl") for c in self.sim.calls))

    def test_backend_auto_picks_axe(self):
        self.assertEqual(dr.duo_backend(), ("axe", "2.3.0"))

    def test_old_foreign_or_missing_axe_falls_back(self):
        for ver in ("1.8.0", "v2.2.9", "4.10.3-deque (axe-core)", ""):
            self.set_version(ver)
            self.assertEqual(dr.duo_backend(), ("devicehub", ""), ver)
        self.set_version("v2.3.0")
        self.sim.axe_missing = True
        self.assertEqual(dr.duo_backend(), ("devicehub", ""))

    def test_forced_axe_without_axe_is_code_5(self):
        os.environ["DR_DUO_BACKEND"] = "axe"
        self.set_version("1.8.0")
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, DUO, "open")
        self.assertEqual(e.exception.code, 5)
        self.assertIn("2.3.0 이상", str(e.exception))

    def test_unknown_and_removed_backend_are_argument_errors(self):
        for name in ("magic", "hinge"):
            os.environ["DR_DUO_BACKEND"] = name
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(dr.main(["duo", "check", DUO]), 2)
        self.assertIn("빠졌습니다", err.getvalue())

    def test_all_postures(self):
        for posture, display, orient, angle in (("open", "primary-1", 0, 180), ("half", "primary-1", 0, 130),
                                                ("rotopen", "primary-1", 1, 180), ("rothalf", "primary-1", 1, 130),
                                                ("closed", "primary", 0, 0)):
            self.assertEqual(dr.duo_set(self.run_dir, DUO, posture), display, posture)
            self.assertEqual((self.sim.duo_orient, self.sim.angle), (orient, angle), posture)
        self.no_devicehub()

    def test_rotation_goes_back_the_way_it_came(self):
        # 같은 방향으로만 돌리면 가로가 거꾸로(180°)가 된다 — 세로로는 왼쪽, 가로로는 오른쪽
        self.sim.duo_orient = 0
        dr.duo_set(self.run_dir, DUO, "rotopen")
        dr.duo_set(self.run_dir, DUO, "open")
        self.assertEqual(self.axe_ops("rotate"), [["rotate", "left"], ["rotate", "right"]])

    def test_waits_for_late_screen_switch(self):
        self.sim.axe_lag = 5
        self.assertEqual(dr.duo_set(self.run_dir, DUO, "open"), "primary-1")
        self.assertGreaterEqual(len(self.axe_ops("displays")), 6)

    def test_unsettled_hinge_error_is_waited_out_but_others_fail(self):
        self.sim.axe_error["hinge"] = ("screensDidNotSettle", "The screens did not settle")
        self.assertEqual(dr.duo_set(self.run_dir, DUO, "half"), "primary-1")
        self.sim.axe_error["hinge"] = ("hingeUnavailable", "no hinge service")
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, DUO, "open")
        self.assertIn("no hinge service", str(e.exception))

    def test_same_name_duo_and_devicehub_lock_do_not_matter(self):
        # UDID로 정하므로 이름이 같은 Duo가 있어도 되고, Device Hub 전역 잠금도 쓰지 않는다
        self.sim.extra_duo = True
        other = dr.lock_path("devicehub")
        other.mkdir(parents=True)
        (other / "owner").write_text(f"pid:{os.getppid()}\n")
        self.assertEqual(dr.duo_set(self.run_dir, DUO, "half"), "primary-1")

    def test_locked_screen_does_not_matter(self):
        self.sim.session, self.sim.console, self.sim.locked = "Background", "me", True
        self.assertEqual(dr.duo_set(self.run_dir, DUO, "open"), "primary-1")

    def test_wrong_active_display_fails(self):
        self.sim.axe_active = "outer"
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, DUO, "half")
        self.assertIn("primary-1", str(e.exception))

    def test_closed_outer_landscape_refused(self):
        self.sim.outer_landscape = True
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, DUO, "closed")
        self.assertIn("가로", str(e.exception))

    def test_rotation_that_never_takes_effect_fails(self):
        self.sim.duo_orient = 1
        self.sim.axe_rotate_broken = True
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, DUO, "open")
        self.assertIn("방향", str(e.exception))

    def test_restore(self):
        dr.duo_set(self.run_dir, DUO, "rothalf")
        dr.duo_restore(self.run_dir, DUO)
        self.assertEqual((self.sim.angle, self.sim.duo_orient), (180, 0))
        self.no_devicehub()

    def test_device_must_be_owned_and_foldable(self):
        with self.assertRaises(dr.DRError):
            dr.duo_set(self.newrun(), DUO, "open")  # 이 실행이 잠그지 않은 기기
        dr.state_save(self.run_dir, [PRO]); dr.state_prepare(self.run_dir)
        with self.assertRaises(dr.DRError) as e:
            dr.duo_set(self.run_dir, PRO, "open")
        self.assertEqual(e.exception.code, 2)

    def test_check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(dr.main(["duo", "check", DUO]), 0)
        self.assertEqual(out.getvalue().strip(), "backend: axe 2.3.0")
        self.no_devicehub()
        os.environ["DR_DUO_BACKEND"] = "devicehub"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(dr.main(["duo", "check", DUO]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "backend: devicehub")
        self.assertIn("Partially Open", lines)
        self.sim.buttons = ["Closed", "Open"]  # Device Hub 방식은 버튼이 빠지면 실패
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(dr.main(["duo", "check", DUO]), 1)


class UiTest(AxeBase):
    """화면 요소 읽기·누르기·촬영 때 요소 목록 저장."""
    devices = [PRO]

    def setUp(self):
        super().setUp()
        self.clock = [0.0]
        self.read_cost = 0.05
        self._mono = dr.time.monotonic
        dr.time.monotonic = lambda: self.clock[0]
        dr.time.sleep = self.tick
        self.sim.on_read = lambda: self.tick(self.read_cost)

    def tearDown(self):
        dr.time.monotonic = self._mono
        super().tearDown()

    def tick(self, s):
        self.clock[0] += s

    def tap(self, *opts):
        return self.cli("tap", str(self.run_dir), PRO, *opts)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = dr.main(["ui", *args])
        return rc, out.getvalue(), err.getvalue()

    def test_elements_keep_unlabelled_buttons_and_drop_groups(self):
        els = dr.ui_elements(PRO)
        self.assertEqual([(e["type"], e["label"]) for e in els],
                         [("Application", "앱"), ("Button", ""), ("Button", "통계"), ("Heading", "home")])
        self.assertEqual(els[2], {"type": "Button", "label": "통계", "id": "tab.stats", "value": "1", "enabled": False,
                                  "frame": [0.0, 10.0, 40.0, 44.0]})

    def test_check(self):
        self.assertEqual(self.cli("check")[:2], (0, "axe 2.3.0\n"))
        self.set_version("1.8.0")
        rc, _, err = self.cli("check")
        self.assertEqual(rc, 5)
        self.assertIn(dr.AXE_INSTALL, err)

    def test_tap_confirms_change(self):
        rc, out, _ = self.cli("tap", str(self.run_dir), PRO, "--label=통계", "--type=Button", "--expect=stats")
        self.assertEqual((rc, out), (0, "누름 — 도착 확인함\n"))
        self.assertEqual(self.axe_ops("tap"), [["tap", "--label=통계", "--element-type=Button"]])

    def test_tap_without_effect_fails(self):
        # AXe 1.8.0이 펼친 Duo에서 하던 "성공이라고 알리고 아무 일도 없음"을 잡는다
        self.sim.tap_dead = True
        rc, _, err = self.cli("tap", str(self.run_dir), PRO, "--id=tab.stats")
        self.assertEqual(rc, 1)
        self.assertIn("그대로", err)

    def test_expect_already_visible_is_refused_before_tapping(self):
        rc, _, err = self.tap("--id=tab.stats", "--expect=통계")
        self.assertEqual(rc, 2)
        self.assertIn("누르기 전부터", err)
        self.assertEqual(self.axe_ops("tap"), [])

    def loading(self, until):
        """until초까지 읽을 때마다 화면이 저절로 바뀐다."""
        def on_read():
            self.tick(self.read_cost)
            if self.clock[0] < until:
                self.sim.page = f"로딩 {self.clock[0]:.2f}"
        self.sim.on_read = on_read

    def test_dead_tap_on_loading_screen_is_not_success(self):
        # 읽기가 느려도(0.5초) 저절로 바뀐 것을 누른 결과로 보지 않는다
        self.sim.tap_dead, self.read_cost = True, 0.5
        self.loading(until=3)
        rc, _, err = self.tap("--id=tab.stats")
        self.assertEqual(rc, 1)
        self.assertIn("그대로", err)

    def test_restless_screen_needs_expect(self):
        self.loading(until=10 ** 6)
        rc, _, err = self.tap("--id=tab.stats")
        self.assertEqual((rc, self.axe_ops("tap")), (1, []))
        self.assertIn("--expect", err)
        self.sim.tap_dead = True
        self.assertEqual(self.tap("--id=tab.stats", "--expect=stats")[0], 1)

    def test_unreadable_after_tap_is_reported_as_unknown(self):
        self.sim.tap_breaks_reads = 2  # 한 번 못 읽어도(다시 읽기 포함) 이어서 확인한다
        self.assertEqual(self.tap("--id=tab.stats")[0], 0)
        self.sim.page, self.sim.tap_breaks_reads = "home", 999
        rc, _, err = self.tap("--id=tab.stats")
        self.assertEqual(rc, 1)
        self.assertIn("결과를 모릅니다", err)

    def test_timeout_after_tap_does_not_hide_success(self):
        self.sim.read_timeout = True
        self.assertEqual(self.tap("--id=tab.stats", "--expect=stats")[0], 0)

    def test_waits_for_requested_type(self):
        self.sim.type_ready = lambda: self.clock[0] > 3
        self.assertEqual(self.tap("--label=통계", "--type=Button", "--expect=stats")[0], 0)
        self.assertGreater(self.clock[0], 3)

    def test_ticking_timer_needs_expect(self):
        def on_read():
            self.tick(self.read_cost)
            self.sim.page = f"{int(self.clock[0])}초"
        self.sim.on_read = on_read
        rc, _, err = self.tap("--id=tab.stats")
        self.assertEqual((rc, self.axe_ops("tap")), (1, []))
        self.assertIn("--expect", err)

    def test_missing_value_and_unknown_option_are_refused(self):
        for opts in (["--id"], ["--label"], ["--id=a", "--expct=설정"], ["--id=a", "--expect"]):
            self.assertEqual(self.tap(*opts)[0], 2, opts)
        self.assertEqual(self.cli("scroll", str(self.run_dir), PRO, "--to-end=1")[0], 2)
        self.assertEqual(self.cli("list", str(self.run_dir), PRO, "--al")[0], 2)
        self.assertEqual(self.sim.ui_reads, 0)

    def test_restored_device_is_refused(self):
        dr.state_restore(self.run_dir)
        for cmd in (["list"], ["scroll"], ["tap"]):
            extra = {"list": [], "scroll": ["--to-end"], "tap": ["--id=a"]}[cmd[0]]
            self.assertEqual(self.cli(*cmd, str(self.run_dir), PRO, *extra)[0], 6, cmd)
        self.assertEqual(self.sim.ui_reads, 0)

    def test_late_tree_refinement_is_not_a_change(self):
        self.sim.tap_dead = self.sim.late_tree = True
        self.assertEqual(self.cli("tap", str(self.run_dir), PRO, "--id=tab.stats")[0], 1)

    def test_tap_wrong_destination_and_missing_element(self):
        self.assertIn("설정", self.cli("tap", str(self.run_dir), PRO, "--id=tab.stats", "--expect=설정")[2])
        self.assertIn("No accessibility element", self.cli("tap", str(self.run_dir), PRO, "--label=없음")[2])

    def test_tap_needs_one_selector_and_owned_device(self):
        self.assertEqual(self.cli("tap", str(self.run_dir), PRO)[0], 2)
        self.assertEqual(self.cli("tap", str(self.run_dir), PRO, "--id=a", "--label=b")[0], 2)
        self.assertEqual(self.cli("tap", str(self.run_dir), DUO, "--id=a")[0], 6)
        self.assertEqual(self.axe_ops("tap"), [])

    def test_scroll(self):
        self.assertEqual(self.cli("scroll", str(self.run_dir), PRO, "--to-label=약관", "--inside-id=list")[0], 0)
        self.assertEqual(self.axe_ops("gesture"), [["gesture", "scroll-up", "--inside-id=list", "--until-label=약관"]])
        self.assertEqual(self.cli("scroll", str(self.run_dir), PRO, "--to-id=a", "--direction=sideways")[0], 2)

    def test_scroll_to_end(self):
        self.assertEqual(self.cli("scroll", str(self.run_dir), PRO, "--to-end")[:2], (0, "끝\n"))
        self.assertEqual(len(self.axe_ops("gesture")), 3)  # 두 번 움직이고 한 번은 그대로
        self.assertEqual(self.cli("scroll", str(self.run_dir), PRO, "--to-end")[0], 1)  # 처음부터 움직이지 않으면 실패
        self.sim.scrolls_left = 99
        self.assertIn("30번", self.cli("scroll", str(self.run_dir), PRO, "--to-end")[2])
        self.assertEqual(self.cli("scroll", str(self.run_dir), PRO, "--to-end", "--to-id=a")[0], 2)

    def test_list(self):
        rc, out, _ = self.cli("list", str(self.run_dir), PRO)
        self.assertEqual(rc, 0)
        self.assertIn("Button\t통계\ttab.stats\t1\t0,10,40,44", out)
        self.assertNotIn("Application", out)

    def test_read_is_retried_once(self):
        self.sim.read_errors = 1
        self.assertTrue(dr.ui_elements(PRO))
        self.sim.read_errors = 2
        with self.assertRaises(dr.AxeError):
            dr.ui_elements(PRO)

    def test_unreadable_output_is_an_error(self):
        self.sim.axe_garbage = True
        with self.assertRaises(dr.AxeError) as e:
            dr.axe(PRO, "displays")
        self.assertIn("Segmentation", str(e.exception))

    def shot(self, modes=("ax", "light", "dark"), udid=PRO, display=None, posture=None):
        return dr.shot(self.run_dir, "S-1", "empty", list(modes), [udid], display, posture, 1, 10)

    def test_shot_saves_elements_once_at_default_text_size(self):
        res = self.shot()
        self.assertEqual([r.get("ax") for r in res], [None, "ax/iPhone-18-Pro/S-1-empty.json", None])
        data = json.loads((self.run_dir / res[1]["ax"]).read_text())
        self.assertEqual((data["screen"], data["state"], data["posture"]), ("S-1", "empty", None))
        self.assertIn("통계", [e["label"] for e in data["elements"]])
        self.assertNotIn("ax", self.shot(["ax"])[0])

    def test_shot_posture_folder(self):
        dr.state_save(self.run_dir, [DUO]); dr.state_prepare(self.run_dir)
        res = self.shot(["light"], DUO, "primary-1", "half")
        self.assertEqual(res[0]["ax"], "ax/iPhone-Duo/half/S-1-empty.json")

    def test_shot_survives_element_failure_and_missing_axe(self):
        self.shot(["light"])
        self.sim.read_errors = 99
        res = self.shot(["light"])
        self.assertTrue(res[0]["ok"])
        self.assertIn("Timed out", res[0]["ax_error"])
        self.assertFalse((self.run_dir / "ax/iPhone-18-Pro/S-1-empty.json").exists())  # 이전 목록을 새것처럼 남기지 않는다
        self.set_version("1.8.0")
        res = self.shot(["light"])
        self.assertTrue(res[0]["ok"])
        self.assertFalse({"ax", "ax_error"} & set(res[0]))

    def test_shot_survives_changed_output_format(self):
        frame = {"x": "넓음", "y": 0, "width": 1, "height": 1}
        for bad in ([{"type": "Button", "frame": frame}], [], {"nodes": []}):
            self.sim.ui_result = bad
            res = self.shot(["light"])
            self.assertTrue(res[0]["ok"], bad)
            self.assertIn("describe-ui", res[0]["ax_error"])
        self.assertEqual(len((self.run_dir / "shots/index.jsonl").read_text().splitlines()), 3)

    def test_error_given_as_text(self):
        orig = dr.run_cmd
        dr.run_cmd = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, json.dumps({"didError": True, "error": "boom"}), "")
        try:
            with self.assertRaises(dr.AxeError) as e:
                dr.axe(PRO, "displays")
        finally:
            dr.run_cmd = orig
        self.assertIn("boom", str(e.exception))

    def test_settled_compares_even_when_reads_are_slow(self):
        self.read_cost = 2
        self.assertTrue(dr._settled(PRO, 0.3)[1])
        self.assertGreaterEqual(self.sim.ui_reads, 2)

    def test_wait_ui(self):
        os.environ.pop("DR_NO_WAIT_UI")
        slept = []
        clock = [0.0]
        dr.time.sleep = lambda s: (slept.append(s), clock.__setitem__(0, clock[0] + s))
        orig, dr.time.monotonic = dr.time.monotonic, lambda: clock[0]
        try:
            dr._wait_ui(PRO, 1000)
            self.assertGreaterEqual(clock[0], 1.0)  # 요소가 그대로여도 전환 애니메이션 동안은 기다린다
            pages = iter(range(10 ** 6))
            real = dr.ui_elements
            dr.ui_elements = lambda u: [{"label": str(next(pages)), "value": "", "enabled": True, "frame": [0, 0, 1, 1]}]  # 계속 움직이는 화면은 8초에서 끊는다
            clock[0] = 0.0
            dr._wait_ui(PRO, 1000)
            dr.ui_elements = real
            self.assertTrue(8 <= clock[0] < 9)
            self.set_version("1.8.0")
            slept.clear()
            dr._wait_ui(PRO, 700)
            self.assertEqual(slept, [0.7])
        finally:
            dr.time.monotonic = orig


class ReportTest(Base):
    def test_report_escapes_and_links_relative(self):
        run = self.newrun()
        (run / "findings.md").write_text("<script>alert(1)</script> P1")
        (run / "shots/index.jsonl").write_text(json.dumps({
            "ok": True, "screen": "S-1", "state": "default", "device": "iPhone <b>", "posture": None,
            "mode": "dark", "file": "shots/iPhone/S-1-default.dark.png"}) + "\n{broken\n")
        html_text = dr.report(run).read_text()
        self.assertNotIn("<script>", html_text)
        self.assertIn("&lt;script&gt;", html_text)
        self.assertIn("src='shots/iPhone/S-1-default.dark.png'", html_text)
        self.assertIn("iPhone &lt;b&gt;", html_text)

    def test_report_keeps_last_shot_only(self):
        run = self.newrun()
        line = {"ok": True, "screen": "S-1", "state": "d", "device": "P", "posture": None, "mode": "light",
                "file": "shots/P/S-1-d.light.png"}
        (run / "shots/index.jsonl").write_text(json.dumps(line) + "\n" + json.dumps(line) + "\n")
        self.assertEqual(dr.report(run).read_text().count("<figure>"), 1)


class CliTest(Base):
    def test_exit_codes(self):
        self.assertEqual(dr.main(["resolve", "iPhone 18 Pro"]), 3)
        self.assertEqual(dr.main(["resolve", "nope"]), 4)
        self.assertEqual(dr.main(["state", "save", str(self.root / "none"), PRO]), 2)
        self.assertEqual(dr.main(["bogus"]), 2)
        self.assertEqual(dr.main(["--help"]), 0)
        run = self.newrun()
        self.assertEqual(dr.main(["shot", str(run), "--screen=S-1", "--parallel=two"]), 2)
        self.assertEqual(dr.main(["shot", str(run), "--screen="]), 2)
        os.environ["DR_RETENTION_DAYS"] = "abc"
        self.assertEqual(dr.cleanup(), [])
        self.assertEqual([d["udid"] for d in dr.resolve(["iPhone 18 Pro@26"])], [OLD])


class ContrastTest(unittest.TestCase):
    def test_known_values(self):
        self.assertAlmostEqual(contrast.ratio("#000", "#fff"), 21.0, places=2)
        self.assertAlmostEqual(contrast.ratio("#fff", "#fff"), 1.0, places=2)
        self.assertEqual(round(contrast.ratio("#767676", "#ffffff"), 2), 4.54)

    def test_threshold_uses_unrounded_value(self):
        # #118a11 on white = 4.4994 → 표시는 4.5지만 AA(4.5) 미달이어야 한다
        r = contrast.judge("#118a11", "#ffffff")
        self.assertEqual(r["ratio"], 4.5)
        self.assertFalse(r["aa"])
        self.assertTrue(contrast.judge("#777777", "#ffffff", large=True)["aa"])

    def test_alpha_and_formats(self):
        self.assertAlmostEqual(contrast.ratio("rgba(0,0,0,0.5)", "#fff"), contrast.ratio("#808080", "#fff"), places=1)
        self.assertAlmostEqual(contrast.ratio("#00000080", "#fff"), contrast.ratio("rgba(0,0,0,0.502)", "#fff"), places=2)
        self.assertEqual(contrast.parse("0xFF0000"), (255, 0, 0, 1.0))
        with self.assertRaises(ValueError):
            contrast.ratio("#000", "rgba(255,255,255,0.5)")  # 배경이 투명하면 계산하지 않는다
        with self.assertRaises(ValueError):
            contrast.parse("rgb(300,0,0)")

    def test_cli(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump([{"name": "본문", "fg": "#000", "bg": "#fff"}, {"name": "보조", "fg": "#999", "bg": "#fff"}], f)
        try:
            self.assertEqual(contrast.main([f"--pairs={f.name}", "--json"]), 1)
        finally:
            os.unlink(f.name)
        self.assertEqual(contrast.main(["#000", "#fff"]), 0)
        self.assertEqual(contrast.main(["#000"]), 2)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(["#000", {"fg": "#000", "bg": "#fff", "large": "false"}], f)
        try:
            self.assertEqual(contrast.main([f"--pairs={f.name}"]), 2)  # 형식 오류는 traceback 대신 2 (S5·N2)
        finally:
            os.unlink(f.name)



@unittest.skipUnless(sys.platform == "darwin" and shutil.which("osascript"), "osascript(JXA)가 있는 macOS에서만")
class DuoPostureJXATest(unittest.TestCase):
    """duo_posture.js의 판정(pickIndex·barHelps)을 실제 osascript로 부른다. System Events는 쓰지 않는다 (PR #70 S5)."""

    BAR = [0, 0, 0, 0, 3]

    def jxa(self, action, help_, buttons):
        cmd = ["osascript", "-l", "JavaScript", str(Path(__file__).resolve().parent / "duo_posture.js"), "-", action, help_, json.dumps(buttons)]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)

    def b(self, path, help_):
        return {"path": path, "help": help_}

    def real(self):  # 2026-12-18 실측 구조
        return [self.b(self.BAR + [i], h) for i, h in
                ((2, "Home"), (3, "Screenshot"), (4, "Record Screen"), (5, "Rotate Right"),
                 (7, "Closed"), (8, "Partially Open"), (9, "Open"))]

    def test_real_layout(self):
        btns = self.real()
        for i, x in enumerate(btns):
            if x["help"] in ("Closed", "Partially Open", "Open", "Rotate Right"):
                cp = self.jxa("pick", x["help"], btns)
                self.assertEqual(cp.stdout.strip(), str(i), cp.stderr)
        cp = self.jxa("bar", "-", btns)
        self.assertEqual(cp.stdout.split(), "Home Screenshot Record Screen Rotate Right Closed Partially Open Open".split())

    def test_two_bars_refused(self):
        other = [self.b([0, 0, 0, 1, 0, i], h) for i, h in ((0, "Closed"), (1, "Open"))]
        cp = self.jxa("pick", "Open", self.real() + other)
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("하나로 정하지 못했습니다", cp.stderr)

    def test_duplicate_target_refused(self):
        cp = self.jxa("pick", "Open", self.real() + [self.b(self.BAR + [12], "Open")])
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("Open (2개", cp.stderr)

    def test_missing_target_refused(self):
        btns = [x for x in self.real() if x["help"] != "Rotate Right"]
        cp = self.jxa("pick", "Rotate Right", btns)
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("찾지 못했습니다", cp.stderr)

    def test_split_groups_widen(self):
        # Home·Rotate Right 묶음과 자세 묶음이 그룹으로 나뉜 레이아웃: Rotate Right는 한 단계 넓혀 찾는다 (PR #70 S1)
        btns = [self.b(self.BAR + [0, i], h) for i, h in ((0, "Home"), (1, "Rotate Right"))] + \
               [self.b(self.BAR + [1, i], h) for i, h in ((0, "Closed"), (1, "Partially Open"), (2, "Open"))]
        cp = self.jxa("pick", "Rotate Right", btns)
        self.assertEqual(cp.stdout.strip(), "1", cp.stderr)
        cp = self.jxa("pick", "Closed", btns)
        self.assertEqual(cp.stdout.strip(), "2", cp.stderr)

    def test_bar_list_excludes_same_depth_neighbors(self):
        # 같은 깊이의 다른 영역 버튼(Library)은 duo buttons에 섞지 않는다 (PR #70 S6')
        cp = self.jxa("bar", "-", self.real() + [self.b([0, 0, 0, 1, 0, 0], "Library")])
        self.assertNotIn("Library", cp.stdout, cp.stderr)
        self.assertIn("Rotate Right", cp.stdout)

    def test_far_target_refused(self):
        # 막대에서 Rotate Right가 숨었을 때 먼 곳의 같은 이름 버튼을 누르지 않는다 (PR #70 S7)
        btns = [x for x in self.real() if x["help"] != "Rotate Right"] + [self.b([0, 0, 0, 2, 1, 4], "Rotate Right")]
        cp = self.jxa("pick", "Rotate Right", btns)
        self.assertNotEqual(cp.returncode, 0, cp.stdout)

    def test_screen_sibling_target_refused(self):
        # 막대에서 Rotate Right가 숨었을 때, 같은 부모 아래 기기 화면(앱) 트리의 같은 이름 버튼을 누르지 않는다 (PR #70 S11)
        btns = [x for x in self.real() if x["help"] != "Rotate Right"] + \
               [self.b([0, 0, 0, 0, 2, 4], "Rotate Right"), self.b([0, 0, 0, 0, 2, 5], "Like")]
        cp = self.jxa("pick", "Rotate Right", btns)
        self.assertNotEqual(cp.returncode, 0, cp.stdout)
        cp = self.jxa("bar", "-", btns)
        self.assertNotIn("Rotate Right", cp.stdout.split("\n"))

    def test_lone_screen_target_refused(self):
        # 형제 없이 혼자인 앱 화면 버튼(help가 Rotate Right)도 누르지 않는다 (PR #70 S12)
        btns = [x for x in self.real() if x["help"] != "Rotate Right"] + [self.b([0, 0, 0, 0, 2, 4], "Rotate Right")]
        cp = self.jxa("pick", "Rotate Right", btns)
        self.assertNotEqual(cp.returncode, 0, cp.stdout)
        cp = self.jxa("bar", "-", btns)
        self.assertNotIn("Rotate Right", cp.stdout.split("\n"))

    def test_bar_list_undetermined_still_lists(self):
        # 막대를 정하지 못해도 진단용으로 이름을 보여 준다 (PR #70 N7)
        cp = self.jxa("bar", "-", [self.b(self.BAR + [7], "Closed"), self.b(self.BAR + [5], "Rotate Right")])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("막대 미확정", cp.stdout)

    def test_each_button_wrapped_in_group(self):
        btns = [self.b(self.BAR + [i, 0], h) for i, h in ((5, "Rotate Right"), (7, "Closed"), (9, "Open"))]
        cp = self.jxa("pick", "Open", btns)
        self.assertEqual(cp.stdout.strip(), "2", cp.stderr)

if __name__ == "__main__":
    unittest.main()
