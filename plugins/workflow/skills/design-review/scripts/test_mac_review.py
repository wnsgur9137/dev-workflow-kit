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


def png_bytes(w: int, h: int) -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x00" * (w * 3) for _ in range(1))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class FakeMac:
    """macOS 명령을 흉내 낸다: 시스템 다크 모드, 앱 설정 도메인, 실행 중인 프로세스, 창 크기."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.dark = False
        self.domains: dict[str, dict] = {BUNDLE: {"NSWindow Frame Main": "0 0 300 200", "UserKey": "keep"}}
        self.procs: dict[int, str] = {}
        self.next_pid = 500
        self.window = (900, 600)
        self.min_size = (400, 300)
        self.screen = (2000, 1200)
        self.calls: list[list[str]] = []
        self.capture_fails = False
        self.window_shows = True
        self.jxa_out = ""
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
                if cmd[3] == "-":
                    return self.cp(cmd, out=plistlib.dumps(d or {}).decode())
                Path(cmd[3]).write_bytes(plistlib.dumps(d or {}))
                return self.cp(cmd)
            if op == "import":
                self.domains.setdefault(dom, {}).update(plistlib.loads(Path(cmd[3]).read_bytes()))
                return self.cp(cmd)
            if op == "read":
                if d is None or cmd[3] not in d:
                    return self.cp(cmd, err="does not exist", rc=1)
                v = d[cmd[3]]
                return self.cp(cmd, out=("1" if v is True else "0" if v is False else str(v)) + "\n")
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
            self.procs[self.next_pid] = bundle
            self.next_pid += 1
            return self.cp(cmd)
        if c == "kill":
            self.procs.pop(int(cmd[2]), None)
            return self.cp(cmd)
        if c == "swift":
            if cmd[2] == "screen":
                return self.cp(cmd, out=f"{self.screen[0]}\t{self.screen[1]}\n")
            if self.window_shows and int(cmd[3]) in self.procs:
                return self.cp(cmd, out=f"77\t{self.window[0]}\t{self.window[1]}\n")
            return self.cp(cmd, rc=1)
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
        self.mac = FakeMac(self.tmp)
        self._run, self._sleep = dr.run_cmd, mr.time.sleep
        dr.run_cmd = self.mac
        mr.time.sleep = lambda s: None
        self.run_dir = dr.new_run_dir("owner/repo") if hasattr(dr, "new_run_dir") else self._mk_run()
        self.app = self.tmp / "App.app"
        (self.app / "Contents").mkdir(parents=True)
        (self.app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": BUNDLE}))

    def _mk_run(self) -> Path:
        r = self.tmp / "run"
        (r / "shots").mkdir(parents=True)
        return r

    def tearDown(self):
        dr.run_cmd, mr.time.sleep = self._run, self._sleep
        if self.env is None:
            os.environ.pop("DR_STATE_DIR", None)
        else:
            os.environ["DR_STATE_DIR"] = self.env
        self.td.cleanup()

    def test_full_flow_restores_system_and_domain(self):
        before = dict(self.mac.domains[BUNDLE])
        mr.save(self.run_dir, BUNDLE)
        mr.launch(self.run_dir, str(self.app), "dark")
        self.assertTrue(self.mac.dark)  # 검토 중엔 시스템 다크
        self.assertNotIn("NSRequiresAquaSystemAppearance", self.mac.launched_keys[-1])
        self.assertNotIn("NSWindow Frame Main", self.mac.launched_keys[-1])  # 첫 실행은 기본 크기로
        self.assertEqual(mr.load(self.run_dir)["default_size"], [900, 600])
        self.assertEqual(mr.size(self.run_dir, "min"), (400, 300))
        self.assertEqual(mr.size(self.run_dir, "wide"), (1800, 1080))
        self.assertEqual(mr.size(self.run_dir, "default"), (900, 600))
        it = mr.shot(self.run_dir, "S-10", "default", None)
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
        mr.save(self.run_dir, BUNDLE)
        mr.launch(self.run_dir, str(self.app), "light")
        mr.restore(self.run_dir)
        self.assertNotIn(BUNDLE, self.mac.domains)

    def test_system_dark_kept_when_already_dark(self):
        self.mac.dark = True
        mr.save(self.run_dir, BUNDLE)
        mr.launch(self.run_dir, str(self.app), "dark")
        mr.restore(self.run_dir)
        self.assertTrue(self.mac.dark)
        self.assertFalse(any("set dark mode" in " ".join(c) for c in self.mac.calls))

    def test_save_refuses_running_app(self):
        self.mac.procs[42] = BUNDLE
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, BUNDLE)
        self.assertEqual(e.exception.code, 6)

    def test_save_refuses_bad_bundle(self):
        with self.assertRaises(dr.DRError) as e:
            mr.save(self.run_dir, 'x"; do shell script "rm')
        self.assertEqual(e.exception.code, 2)

    def test_launch_refuses_other_instance(self):
        mr.save(self.run_dir, BUNDLE)
        self.mac.procs[42] = BUNDLE  # 사용자가 도중에 띄움
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self.app), "dark")
        self.assertEqual(e.exception.code, 6)
        self.assertIn(42, self.mac.procs)  # 남의 프로세스는 건드리지 않음

    def test_restore_without_launch_touches_nothing(self):
        mr.save(self.run_dir, BUNDLE)
        n = len(self.mac.calls)
        mr.restore(self.run_dir)
        self.assertFalse(any(c[0] == "defaults" and c[1] in ("write", "delete", "import") for c in self.mac.calls[n:]))

    def test_capture_failure_is_permission_code(self):
        mr.save(self.run_dir, BUNDLE)
        mr.launch(self.run_dir, str(self.app), "dark")
        self.mac.capture_fails = True
        with self.assertRaises(dr.DRError) as e:
            mr.shot(self.run_dir, "S-10", "default", None)
        self.assertEqual(e.exception.code, 5)
        last = json.loads((self.run_dir / "shots" / "index.jsonl").read_text().splitlines()[-1])
        self.assertFalse(last["ok"])

    def test_window_never_shows(self):
        mr.save(self.run_dir, BUNDLE)
        self.mac.window_shows = False
        orig = mr.time.monotonic
        t = iter(range(0, 1000, 5))
        mr.time.monotonic = lambda: next(t)
        try:
            with self.assertRaises(dr.DRError) as e:
                mr.launch(self.run_dir, str(self.app), "dark")
        finally:
            mr.time.monotonic = orig
        self.assertIn("창이 뜨지", str(e.exception))
        mr.restore(self.run_dir)  # 중단돼도 되돌린다
        self.assertEqual(self.mac.procs, {})
        self.assertFalse(self.mac.dark)

    def test_after_restore_refuses(self):
        mr.save(self.run_dir, BUNDLE)
        mr.restore(self.run_dir)
        with self.assertRaises(dr.DRError) as e:
            mr.launch(self.run_dir, str(self.app), "dark")
        self.assertEqual(e.exception.code, 6)

    def test_lock_blocks_second_run(self):
        mr.save(self.run_dir, BUNDLE)
        other = self._mk_other()
        with self.assertRaises(dr.DRError) as e:
            mr.save(other, BUNDLE)
        self.assertEqual(e.exception.code, 6)
        mr.restore(self.run_dir)
        mr.save(other, BUNDLE)  # 되돌린 뒤에는 된다

    def _mk_other(self) -> Path:
        r = self.tmp / "run2"
        (r / "shots").mkdir(parents=True)
        return r

    def test_ax_and_press(self):
        mr.save(self.run_dir, BUNDLE)
        mr.launch(self.run_dir, str(self.app), "dark")
        self.mac.jxa_out = '{"role":"AXButton","name":"설정"}\n'
        out = mr.ax(self.run_dir, "S-10", "default")
        self.assertEqual(json.loads(out.read_text())[0]["name"], "설정")
        self.mac.jxa_out = "pressed\n"
        self.assertEqual(mr.press(self.run_dir, "설정"), "pressed")
        jxa = [c for c in self.mac.calls if c[:3] == ["osascript", "-l", "JavaScript"]][-1]
        self.assertEqual(jxa[-2:], ["press", "설정"])

    def test_bad_args(self):
        mr.save(self.run_dir, BUNDLE)
        with self.assertRaises(dr.DRError):
            mr.launch(self.run_dir, str(self.app), "ax")
        with self.assertRaises(dr.DRError):
            mr.launch(self.run_dir, str(self.tmp / "nope.app"), "dark")
        mr.launch(self.run_dir, str(self.app), "dark")
        with self.assertRaises(dr.DRError):
            mr.size(self.run_dir, "huge")
        self.assertEqual(mr.main(["shot", str(self.run_dir)]), 2)


if __name__ == "__main__":
    unittest.main()
