"""mac_review.py 동작 테스트. osascript·defaults·open·swift·screencapture·kill은 가짜로 바꿔 GUI 없이 돈다."""
from __future__ import annotations

import json
import os
import plistlib
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import design_review as dr  # noqa: E402
import mac_review as mr  # noqa: E402

BUNDLE = "dev.example.App"
OTHER = "dev.example.Other"


def png_bytes(w: int, h: int) -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00")) + chunk(b"IEND", b""))


class FakeMac:
    """macOS 명령을 흉내 낸다: 시스템 다크 모드, 앱 설정 도메인, 실행 중인 프로세스, 창 크기."""

    def __init__(self):
        self.dark = False
        self.domains: dict[str, dict] = {BUNDLE: {"NSWindow Frame Main": "0 0 300 200", "UserKey": "keep"}}
        self.procs: dict[int, str] = {}
        self.next_pid = 500
        self.window = (900, 600)
        self.min_size = (400, 300)
        self.screen = (2000, 1200)
        self.calls: list[list[str]] = []
        self.capture_fails = False
        self.capture_access = True
        self.window_shows = True
        self.launch_shows_process = True
        self.export_fails = False
        self.import_fails = False
        self.automation_denied = False
        self.ignore_term: set[int] = set()
        self.ignore_kill: set[int] = set()
        self.jxa_out = ""
        self.capture_helper_broken = False
        self.entitlements: dict | None = None
        self.launched_keys: list[dict] = []

    def cp(self, cmd, out="", err="", rc=0):
        return subprocess.CompletedProcess(cmd, rc, out, err)

    def __call__(self, cmd, timeout=120, check=True):
        self.calls.append(cmd)
        res = self.dispatch(cmd)
        if check and res.returncode != 0:
            raise dr.DRError(f"실패: {cmd}")
        return res

    def dispatch(self, cmd):
        c = cmd[0]
        if c == "ioreg":
            users = [{"kCGSSessionOnConsoleKey": True, "kCGSSessionUserIDKey": os.getuid(), "CGSSessionScreenIsLocked": False}]
            return self.cp(cmd, out=plistlib.dumps({"IOConsoleUsers": users}).decode())
        if c == "osascript":
            if cmd[1] == "-l":  # mac_ax.js
                return self.cp(cmd, out=self.jxa_out)
            script = " ".join(cmd[2::2])
            if self.automation_denied:
                return self.cp(cmd, err="execution error: Not authorized to send Apple events to System Events. (-1743)", rc=1)
            if "get dark mode" in script:
                return self.cp(cmd, out="true\n" if self.dark else "false\n")
            m = re.search(r"set dark mode to (true|false)", script)
            if m:
                self.dark = m.group(1) == "true"
                return self.cp(cmd)
            m = re.search(r'bundle identifier is "([^"]+)"', script)
            if m:
                pids = [p for p, b in self.procs.items() if b == m.group(1)]
                return self.cp(cmd, out=", ".join(map(str, pids)) + "\n")
            m = re.search(r"set size of window 1 to \{(\d+), (\d+)\}", script)
            if m:
                w, h = int(m.group(1)), int(m.group(2))
                self.window = (max(w, self.min_size[0]), max(h, self.min_size[1]))
                return self.cp(cmd)
            raise AssertionError(f"모르는 osascript: {script}")
        if c == "defaults":
            op, dom = cmd[1], cmd[2]
            d = self.domains.get(dom)
            if op == "export":
                if self.export_fails:
                    return self.cp(cmd, err="Could not export domain", rc=1)
                if cmd[3] == "-":
                    return self.cp(cmd, out=plistlib.dumps(d or {}).decode())
                Path(cmd[3]).write_bytes(plistlib.dumps(d or {}))
                return self.cp(cmd)
            if op == "import":
                if self.import_fails:
                    return self.cp(cmd, err="Could not import", rc=1)
                self.domains.setdefault(dom, {}).update(plistlib.loads(Path(cmd[3]).read_bytes()))
                return self.cp(cmd)
            if op == "write":
                v = cmd[5] == "YES" if len(cmd) > 5 and cmd[4] == "-bool" else cmd[4]
                self.domains.setdefault(dom, {})[cmd[3]] = v
                return self.cp(cmd)
            if op == "delete":
                if len(cmd) == 3:
                    self.domains.pop(dom, None)
                elif d is not None:
                    d.pop(cmd[3], None)
                return self.cp(cmd)
        if c == "open":
            app = Path(cmd[-1])
            bundle = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())["CFBundleIdentifier"]
            self.launched_keys.append(dict(self.domains.get(bundle, {})))
            if not any(k.startswith("NSWindow Frame") for k in self.domains.get(bundle, {})):
                self.window = (900, 600)  # 기본 크기
            if self.launch_shows_process:
                self.procs[self.next_pid] = bundle
                self.next_pid += 1
            return self.cp(cmd)
        if c == "kill":
            pid = int(cmd[2])
            if (cmd[1] == "-TERM" and pid not in self.ignore_term) or (cmd[1] == "-KILL" and pid not in self.ignore_kill):
                self.procs.pop(pid, None)
            return self.cp(cmd)
        if c == "swift":
            sub = cmd[2]
            if sub == "screen":
                return self.cp(cmd, out=f"{self.screen[0]}\t{self.screen[1]}\n")
            if sub == "capture-access":
                if self.capture_helper_broken:
                    return self.cp(cmd, err="error: compile failed", rc=1)
                return self.cp(cmd, out="granted\n" if self.capture_access else "denied\n")
            if self.window_shows and int(cmd[3]) in self.procs:
                return self.cp(cmd, out=f"77\t{self.window[0]}\t{self.window[1]}\n")
            return self.cp(cmd, rc=1)
        if c == "codesign":
            if self.entitlements is None:
                return self.cp(cmd, out="", rc=0)
            return self.cp(cmd, out="Executable=/x\n" + plistlib.dumps(self.entitlements).decode())
        if c == "screencapture":
            if self.capture_fails:
                return self.cp(cmd, err="could not create image from window", rc=1)
            Path(cmd[-1]).write_bytes(png_bytes(*self.window))
            return self.cp(cmd)
        raise AssertionError(f"모르는 명령: {cmd}")


class MacTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name)
        self.env = os.environ.get("DR_STATE_DIR")
        os.environ["DR_STATE_DIR"] = str(self.tmp / "state")
        self.mac = FakeMac()
        self._saved = (dr.run_cmd, mr.time.sleep, mr.time.monotonic, mr._helper, mr._has_container)
        dr.run_cmd = self.mac
        mr.time.sleep = lambda s: None
        clock = iter(range(0, 10 ** 6))
        mr.time.monotonic = lambda: next(clock)  # 호출마다 1초씩 흐른다
        mr._helper = lambda: ["swift", "mac_window.swift"]
        mr._has_container = lambda b: False
        self.run_dir = self._mk_run("run")
        self.app = self._mk_app("App", BUNDLE)

    def _mk_run(self, name: str) -> Path:
        r = self.tmp / name
        (r / "shots").mkdir(parents=True)
        return r

    def _mk_app(self, name: str, bundle: str) -> Path:
        app = self.tmp / f"{name}.app"
        (app / "Contents").mkdir(parents=True)
        (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle}))
        return app

    def tearDown(self):
        dr.run_cmd, mr.time.sleep, mr.time.monotonic, mr._helper, mr._has_container = self._saved
        if self.env is None:
            os.environ.pop("DR_STATE_DIR", None)
        else:
            os.environ["DR_STATE_DIR"] = self.env
        self.td.cleanup()

    def start(self, mode="dark"):
        mr.save(self.run_dir, BUNDLE)
        mr.launch(self.run_dir, str(self.app), mode)

    # ---------------------------------------------------------- 정상 흐름

    def test_full_flow_restores_system_and_domain(self):
        before = dict(self.mac.domains[BUNDLE])
        self.start("dark")
        self.assertTrue(self.mac.dark)  # 검토 중엔 시스템 다크
        self.assertNotIn("NSRequiresAquaSystemAppearance", self.mac.launched_keys[-1])
        self.assertNotIn("NSWindow Frame Main", self.mac.launched_keys[-1])  # 첫 실행은 기본 크기로
        self.assertEqual(mr.load(self.run_dir)["default_size"], [900, 600])
        self.assertEqual(mr.size(self.run_dir, "min"), (400, 300))
        self.assertEqual(mr.size(self.run_dir, "wide"), (1800, 1080))
        self.assertEqual(mr.size(self.run_dir, "default"), (900, 600))
        it = mr.shot(self.run_dir, "S-10", "default")
        self.assertTrue(it["ok"])
        self.assertEqual(it["file"], "shots/App/default/S-10-default.dark.png")
        mr.launch(self.run_dir, str(self.app), "light")
        self.assertIs(self.mac.launched_keys[-1]["NSRequiresAquaSystemAppearance"], True)
        self.assertEqual(len(self.mac.procs), 1)  # 앞 실행은 종료
        self.mac.domains[BUNDLE]["NSWindow Frame Main"] = "0 0 1800 1080"  # 앱이 바뀐 창 크기를 기억
        self.assertEqual(mr.restore(self.run_dir), [])
        self.assertFalse(self.mac.dark)
        self.assertEqual(self.mac.domains[BUNDLE], before)  # 검토 중 생긴 키·창 크기까지 원래대로
        self.assertEqual(self.mac.procs, {})
        self.assertEqual(mr.restore(self.run_dir), [])  # 두 번 불러도 된다
        index = [json.loads(x) for x in (self.run_dir / "shots" / "index.jsonl").read_text().splitlines()]
        self.assertEqual(index[0]["posture"], "default")

    def test_domain_that_did_not_exist_is_removed(self):
        self.mac.domains.pop(BUNDLE)
        self.start("light")
        mr.restore(self.run_dir)
        self.assertNotIn(BUNDLE, self.mac.domains)

    def test_system_dark_kept_when_already_dark(self):
        self.mac.dark = True
        self.start("dark")
        mr.restore(self.run_dir)
        self.assertTrue(self.mac.dark)
        self.assertFalse(any("set dark mode" in " ".join(c) for c in self.mac.calls))

    def test_restore_without_launch_touches_nothing(self):
        mr.save(self.run_dir, BUNDLE)
        n = len(self.mac.calls)
        mr.restore(self.run_dir)
        self.assertFalse(any(c[0] == "defaults" and c[1] in ("write", "delete", "import") for c in self.mac.calls[n:]))

    def test_ax_and_press(self):
        self.start()
        self.mac.jxa_out = '{"role":"AXButton","name":"설정"}\n'
        out = mr.ax(self.run_dir, "S-10", "default")
        self.assertEqual(json.loads(out.read_text())[0]["name"], "설정")
        self.mac.jxa_out = "pressed\n"
        self.assertEqual(mr.press(self.run_dir, "설정"), "pressed")
        jxa = [c for c in self.mac.calls if c[:3] == ["osascript", "-l", "JavaScript"]][-1]
        self.assertEqual(jxa[-2:], ["press", "설정"])

    # ---------------------------------------------------------- save 거부

    def test_save_refuses_running_app(self):
        self.mac.procs[42] = BUNDLE
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 6)

    def test_save_refuses_bad_bundle(self):
        for bad in ('x"; do shell script "rm', "com.x\n"):
            with self.assertRaises(dr.DRError) as e:
                mr.save(self.run_dir, bad)
            self.assertEqual(e.exception.code, 2)

    def test_save_refuses_bundle_with_container(self):
        mr._has_container = lambda b: True
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 2)
        self.assertIn("남아 있습니다", str(e.exception))

    def test_has_container_real(self):
        mr._has_container = self._saved[4]
        home = self.tmp / "home"
        (home / "Library" / "Containers" / BUNDLE).mkdir(parents=True)
        orig = mr.Path.home
        mr.Path.home = staticmethod(lambda: home)
        try:
            self.assertTrue(mr._has_container(BUNDLE))
            self.assertFalse(mr._has_container(OTHER))
        finally:
            mr.Path.home = orig

    def test_launch_refuses_sandboxed_app(self):
        # W8: 컨테이너가 아직 없는 첫 실행도 entitlements로 거부한다
        mr.save(self.run_dir, BUNDLE)
        self.mac.entitlements = {"com.apple.security.app-sandbox": True}
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self.app), "light")
        self.assertEqual(e.exception.code, 2)
        self.assertFalse(any(c[0] == "open" for c in self.mac.calls))
        self.assertNotIn("NSRequiresAquaSystemAppearance", self.mac.domains[BUNDLE])
        self.mac.entitlements = {"com.apple.security.get-task-allow": True}
        mr.launch(self.run_dir, str(self.app), "light")  # 샌드박스가 아니면 된다

    def test_lock_not_stolen_while_saving(self):
        # W6: 다른 실행이 상태를 저장하는 동안(잠금만 잡힘) 잠금을 빼앗지 않는다
        other = self._mk_run("run2")
        mr.store(other, {"bundle": OTHER, "saving": True, "saver_pid": os.getpid(), "restored": False})
        dr.acquire_lock(mr.LOCK_NAME, other)
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 6)
        self.assertFalse((self.run_dir / mr.STATE_FILE).exists())
        # 저장하던 프로세스가 죽었으면 놓아 준다
        mr.store(other, {"bundle": OTHER, "saving": True, "saver_pid": 999999, "restored": False})
        orig = dr._pid_alive
        dr._pid_alive = lambda pid: pid != 999999
        try:
            mr.save(self.run_dir, BUNDLE)
        finally:
            dr._pid_alive = orig

    def test_save_refuses_used_run_dir(self):
        mr.save(self.run_dir, BUNDLE)
        mr.restore(self.run_dir)
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 6)

    def test_partial_restore_blocks_relaunch(self):
        # W7: 일부만 되돌린 실행으로 다시 찍지 않는다(다음 restore가 건너뛴 단계를 놓친다)
        self.start("light")
        self.mac.import_fails = True
        self.assertTrue(mr.restore(self.run_dir))
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self.app), "light")
        self.assertEqual(e.exception.code, 6)
        self.mac.import_fails = False
        self.assertEqual(mr.restore(self.run_dir), [])
        self.assertNotIn("NSRequiresAquaSystemAppearance", self.mac.domains[BUNDLE])

    def test_capture_helper_failure_is_not_permission(self):
        # S10
        self.mac.capture_helper_broken = True
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 1)
        self.assertIn("도우미", str(e.exception))

    def test_save_export_failure_changes_nothing_and_frees_lock(self):
        # C1: 설정을 읽지 못하면 "없음"으로 보지 않고 멈춘다 — 되돌릴 때 사용자 설정을 지우지 않게
        self.mac.export_fails = True
        with self.assertRaises(dr.DRError):
            mr.save(self.run_dir, BUNDLE)
        self.assertFalse((self.run_dir / mr.STATE_FILE).exists())
        self.assertEqual(self.mac.domains[BUNDLE]["UserKey"], "keep")
        self.mac.export_fails = False
        mr.save(self._mk_run("run2"), BUNDLE)  # W5: 잠금이 남지 않았다

    def test_save_without_capture_permission(self):
        self.mac.capture_access = False
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 5)
        self.mac.capture_access = True
        mr.save(self._mk_run("run2"), BUNDLE)

    def test_automation_denied_is_permission_code(self):
        self.mac.automation_denied = True
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 5)

    def test_one_macos_review_at_a_time(self):
        # W1: 시스템 화면 모드가 전역이라 다른 앱이어도 동시에 돌지 않는다
        mr.save(self.run_dir, BUNDLE)
        other = self._mk_run("run2")
        with self.assertRaises(dr.DRError) as e:
            mr.save(other, OTHER)
        self.assertEqual(e.exception.code, 6)
        self.assertIn("mac_review.py restore", str(e.exception))
        mr.restore(self.run_dir)
        mr.save(other, OTHER)  # 되돌린 뒤에는 된다

    # ---------------------------------------------------------- launch

    def test_launch_refuses_other_instance(self):
        mr.save(self.run_dir, BUNDLE)
        self.mac.procs[42] = BUNDLE  # 사용자가 도중에 띄움
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self.app), "dark")
        self.assertEqual(e.exception.code, 6)
        self.assertIn(42, self.mac.procs)  # 남의 프로세스는 건드리지 않음

    def test_launch_refuses_app_with_other_bundle(self):
        # W4
        mr.save(self.run_dir, BUNDLE)
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self._mk_app("Other", OTHER)), "dark")
        self.assertEqual(e.exception.code, 2)
        self.assertFalse(any(c[0] == "open" for c in self.mac.calls))

    def test_window_never_shows(self):
        mr.save(self.run_dir, BUNDLE)
        self.mac.window_shows = False
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self.app), "dark")
        self.assertIn("창이 뜨지", str(e.exception))
        self.assertEqual(mr.restore(self.run_dir), [])  # 중단돼도 되돌린다
        self.assertEqual(self.mac.procs, {})
        self.assertFalse(self.mac.dark)

    def test_late_launch_blocks_domain_restore(self):
        # W2: 앱이 기다리는 동안 뜨지 않아 pid를 모르는데 나중에 떴다 → 설정을 되돌리지 않고 알린다
        mr.save(self.run_dir, BUNDLE)
        self.mac.launch_shows_process = False
        with self.assertRaises(dr.DRError):
            mr.launch(self.run_dir, str(self.app), "light")
        self.mac.procs[777] = BUNDLE  # 늦게 뜸
        with self.assertRaises(dr.DRError) as e:  # N6: 다시 띄우려 하면 늦게 뜬 앱이라고 알린다
            mr.launch(self.run_dir, str(self.app), "light")
        self.assertIn("늦게", str(e.exception))
        failed = mr.restore(self.run_dir)
        self.assertTrue(any("떠 있습니다" in f for f in failed), failed)
        self.assertIn(777, self.mac.procs)  # 끄지 않는다
        self.assertIn("NSRequiresAquaSystemAppearance", self.mac.domains[BUNDLE])  # 아직 되돌리지 않음
        self.assertFalse(self.mac.dark)  # 시스템 모드는 되돌린다
        self.mac.procs.pop(777)  # 사람이 끔
        self.assertEqual(mr.restore(self.run_dir), [])
        self.assertNotIn("NSRequiresAquaSystemAppearance", self.mac.domains[BUNDLE])

    def test_after_restore_refuses(self):
        mr.save(self.run_dir, BUNDLE)
        mr.restore(self.run_dir)
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self.app), "dark")
        self.assertEqual(e.exception.code, 6)

    # ---------------------------------------------------------- size·shot

    def test_shot_requires_size_after_launch(self):
        # S2: 다시 띄운 뒤에는 크기를 다시 정해야 한다(앱이 기억한 크기로 뜨므로)
        self.start()
        mr.size(self.run_dir, "wide")
        mr.launch(self.run_dir, str(self.app), "light")
        with self.assertRaises(dr.DRError) as e:
            mr.shot(self.run_dir, "S-10", "default")
        self.assertEqual(e.exception.code, 2)

    def test_default_size_unknown(self):
        # S3
        mr.save(self.run_dir, BUNDLE)
        self.mac.window_shows = False
        with self.assertRaises(dr.DRError):
            mr.launch(self.run_dir, str(self.app), "dark")
        with self.assertRaises(dr.DRError) as e:
            mr.size(self.run_dir, "default")
        self.assertEqual(e.exception.code, 2)
        mr.restore(self.run_dir)

    def test_capture_failure_with_permission_is_plain_failure(self):
        self.start()
        mr.size(self.run_dir, "default")
        self.mac.capture_fails = True
        with self.assertRaises(dr.DRError) as e:
            mr.shot(self.run_dir, "S-10", "default")
        self.assertEqual(e.exception.code, 1)
        self.mac.capture_access = False
        with self.assertRaises(dr.DRError) as e:
            mr.shot(self.run_dir, "S-10", "default")
        self.assertEqual(e.exception.code, 5)
        last = json.loads((self.run_dir / "shots" / "index.jsonl").read_text().splitlines()[-1])
        self.assertFalse(last["ok"])

    # ---------------------------------------------------------- restore 내성

    def test_restore_skips_domain_when_user_reopened_app(self):
        # W3: 검토 앱을 끈 뒤 사용자가 같은 앱을 다시 띄웠으면 설정을 밑에서 바꾸지 않는다
        self.start("light")
        mr.quit_app(self.run_dir)
        self.mac.procs[900] = BUNDLE
        failed = mr.restore(self.run_dir)
        self.assertTrue(any("앱이 떠 있어" in f for f in failed), failed)
        self.assertIn(900, self.mac.procs)
        self.assertIn("NSRequiresAquaSystemAppearance", self.mac.domains[BUNDLE])

    def test_quit_falls_back_to_kill_and_reports_survivor(self):
        self.start()
        pid = mr.load(self.run_dir)["pid"]
        self.mac.ignore_term.add(pid)
        mr.quit_app(self.run_dir)
        self.assertNotIn(pid, self.mac.procs)
        self.assertTrue(any(c[:2] == ["kill", "-KILL"] for c in self.mac.calls))
        mr.launch(self.run_dir, str(self.app), "dark")
        pid = mr.load(self.run_dir)["pid"]
        self.mac.ignore_term.add(pid)
        self.mac.ignore_kill.add(pid)
        failed = mr.restore(self.run_dir)
        self.assertTrue(any("앱 종료" in f for f in failed), failed)
        self.assertTrue(any("앱 설정" in f for f in failed), failed)  # 떠 있으니 설정은 그대로

    def test_restore_retries_only_unfinished_steps(self):
        # S1: 설정 가져오기가 실패하면 다시 부를 때 그 단계만 다시 한다. 백업은 남아 있다
        before = dict(self.mac.domains[BUNDLE])
        self.start("light")
        self.mac.import_fails = True
        failed = mr.restore(self.run_dir)
        self.assertTrue(any("앱 설정" in f for f in failed), failed)
        self.assertFalse(self.mac.dark)  # 시스템 모드는 되돌림
        self.assertTrue((self.run_dir / mr.DEFAULTS_BACKUP).exists())
        self.mac.import_fails = False
        self.mac.dark = True  # 그 사이 사용자가 다크로 바꿈 — 끝난 단계라 다시 건드리지 않는다
        self.assertEqual(mr.restore(self.run_dir), [])
        self.assertEqual(self.mac.domains[BUNDLE], before)
        self.assertTrue(self.mac.dark)

    def test_missing_backup_is_not_deleted(self):
        self.start("light")
        (self.run_dir / mr.DEFAULTS_BACKUP).unlink()
        failed = mr.restore(self.run_dir)
        self.assertTrue(any("백업" in f for f in failed), failed)
        self.assertEqual(self.mac.domains[BUNDLE]["UserKey"], "keep")

    def test_helper_cache(self):
        # S9: 컴파일이 되면 확인 뒤 캐시, 안 되면 해석 실행. 임시 파일은 남기지 않는다
        mr._helper = self._saved[3]
        compiled = []

        def fake(cmd, timeout=120, check=True):
            if cmd[0] == "swiftc":
                Path(cmd[3]).write_text("bin")
                compiled.append(cmd[3])
                return subprocess.CompletedProcess(cmd, 0 if self.compile_ok else 1, "", "")
            if cmd[0].endswith(".tmp"):
                return subprocess.CompletedProcess(cmd, 0, "granted\n", "")
            raise AssertionError(cmd)
        dr.run_cmd = fake
        self.compile_ok = False
        self.assertEqual(mr._helper()[0], "swift")
        self.assertEqual(mr._helper()[0], "swift")  # S13: 같은 프로세스에서는 다시 컴파일하지 않는다
        self.assertEqual(len(compiled), 1)
        mr._HELPER_FALLBACK.clear()
        self.compile_ok = True
        first = mr._helper()
        self.assertTrue(first[0].startswith(str(dr.state_root())))
        self.assertEqual(mr._helper(), first)  # 다시 컴파일하지 않는다
        self.assertEqual(len(compiled), 2)
        self.assertEqual(list((dr.state_root() / "bin").glob("*.tmp")), [])

    def test_restore_while_saving(self):
        # S12: 저장하는 프로세스가 살아 있으면 restore가 잠금을 풀지 않는다
        mr.store(self.run_dir, {"bundle": BUNDLE, "saving": True, "saver_pid": os.getpid(), "restored": False})
        dr.acquire_lock(mr.LOCK_NAME, self.run_dir)
        with self.assertRaises(dr.DRError) as e:
            mr.restore(self.run_dir)
        self.assertEqual(e.exception.code, 6)
        self.assertTrue(dr.lock_path(mr.LOCK_NAME).exists())
        mr.store(self.run_dir, {"bundle": BUNDLE, "saving": True, "saver_pid": 999999, "restored": False})
        orig = dr._pid_alive
        dr._pid_alive = lambda pid: pid != 999999
        try:
            self.assertEqual(mr.restore(self.run_dir), [])
        finally:
            dr._pid_alive = orig
        self.assertFalse(dr.lock_path(mr.LOCK_NAME).exists())

    def test_restore_without_state_frees_own_lock(self):
        # N8
        dr.acquire_lock(mr.LOCK_NAME, self.run_dir)
        self.assertEqual(mr.restore(self.run_dir), [])
        self.assertFalse(dr.lock_path(mr.LOCK_NAME).exists())

    def test_cleanup_keeps_unrestored_mac_run(self):
        # S14
        repo = dr.state_root() / "o-r"
        old = repo / "20200101-0000"
        old.mkdir(parents=True)
        mr.store(old, {"bundle": BUNDLE, "restored": False})
        done = repo / "20200102-0000"
        done.mkdir()
        mr.store(done, {"bundle": BUNDLE, "restored": True})
        dr.cleanup()
        self.assertTrue(old.exists())
        self.assertFalse(done.exists())

    def test_cli_codes(self):
        mr.save(self.run_dir, BUNDLE)
        self.assertEqual(mr.main(["shot", str(self.run_dir)]), 2)
        self.assertEqual(mr.main(["launch", str(self.run_dir), str(self.app), "--mode=ax"]), 2)
        self.assertEqual(mr.main(["launch", str(self.run_dir), str(self.tmp / "nope.app"), "--mode=dark"]), 2)
        self.assertEqual(mr.main(["launch", str(self.run_dir), str(self.app), "--mode=dark"]), 0)
        self.assertEqual(mr.main(["size", str(self.run_dir), "huge"]), 2)
        self.mac.import_fails = True
        self.assertEqual(mr.main(["restore", str(self.run_dir)]), 1)


if __name__ == "__main__":
    unittest.main()
