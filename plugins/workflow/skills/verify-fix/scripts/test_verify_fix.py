#!/usr/bin/env python3
"""verify_fix.py 동작 테스트. 시뮬레이터·AXe는 가짜로 바꿔 기기 없이 돈다(git만 진짜를 쓴다).

실행: python3 -m unittest discover -s plugins/workflow/skills/verify-fix/scripts -v
"""
from __future__ import annotations

import contextlib
import copy
import io
import itertools
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_fix as vf  # noqa: E402

dr = vf.dr
UDID = "SIM-1"


def el(label="", id="", type="StaticText", value="", enabled=True, y=100.0):
    return {"type": type, "label": label, "id": id, "value": value, "enabled": enabled, "frame": [0.0, y, 100.0, 20.0]}


APP = {"type": "Application", "label": "App", "id": "", "value": "", "enabled": True, "frame": [0.0, 0.0, 400.0, 250.0]}
DEAD = {"type": "Application", "label": "", "id": "", "value": "", "enabled": True, "frame": [0.0, 0.0, 0.0, 0.0]}

CLAIM = {"id": "C1", "text": "지우면 사라진다", "steps": [{"tap": "열기", "expect": "목록"}], "on_screen": "목록",
         "symptom": [{"exists": {"id": "x"}}], "expected": [{"absent": {"id": "x"}}]}


def claim(**kw):
    c = copy.deepcopy(CLAIM)
    c.update(kw)
    return {k: v for k, v in c.items() if v is not None}


class FakeApp:
    """화면이 home → list로 가는 앱. rows는 목록 전체, 한 번에 3줄만 보인다."""

    def __init__(self, rows, crash_on=None, hang_on=None, stuck=False, side=None, side_stuck=False, on_fold=None):
        self.on_fold = on_fold  # 자세가 바뀔 때 앱에 생기는 일: 새 rows를 돌려주는 함수나 "crash"
        self.stuck = stuck  # 스크롤이 막힘
        self.side, self.side_stuck = side, side_stuck  # 옆에 있는 둘째 목록. --inside-id=side로만 밀린다
        self.rows, self.crash_on, self.hang_on = rows, crash_on, hang_on


class FakeDevice:
    def __init__(self):
        self.apps: dict[str, FakeApp] = {}
        self.calls: list[tuple] = []
        self.now = 0.0
        self.app = None
        self.up = False
        self.screen = "home"
        self.pos = self.side_pos = 0
        self.shown = None
        self.ignore_taps = False
        self.start = 0        # 목록에 들어갔을 때의 위치
        self.up_works = True
        self.toast_until = 0  # 이 시각까지 알림이 떠 있다
        self.title_moves = False
        self.degrees = None   # Duo의 경첩 각도. None이면 보통 iPhone
        self.drift = None     # 이 명령 뒤에 밖에서 자세를 바꾼다
        self.reads = 0
        self.blank = 0    # 앱을 켠 뒤 이만큼 읽을 때까지 막대의 자리가 비어 있다
        self.bars = True  # 스크롤 막대가 요소로 나오는지
        self.stride = 2  # 한 번에 넘어가는 줄 수. 0이면 미는 자리가 목록이 아닌 것

    def sleep(self, s):
        self.now += s

    def simctl(self, *a, timeout=0, check=True):
        self.calls.append(a)
        out = ""
        if a[0] == "install":
            self.app = self.apps[Path(a[2]).parent.name]
            self.up = False
        elif a[0] == "terminate":
            self.up = False
        elif a[:2] == ("io", UDID):
            if self.degrees is None or f"--display={'primary-1' if self.degrees else 'primary'}" in a:
                Path(a[-1]).write_bytes(b"png")
        elif a[0] == "list" and a[1] == "runtimes":
            types = [{"name": n, "identifier": n} for n in ("iPhone 17 Pro", "iPhone 18", "iPhone 18 Pro", "iPhone 18 Pro Max", "iPhone Duo")]
            out = json.dumps({"runtimes": [
                {"identifier": "x.iOS-26-0", "version": "26.0", "supportedDeviceTypes": types[:1]},
                {"identifier": "x.iOS-27-2", "version": "27.2", "supportedDeviceTypes": types}]})
        elif a[0] == "create":
            out = "NEW-SIM\n"
        return subprocess.CompletedProcess(a, 0, out, "")

    def run_cmd(self, cmd, timeout=0, check=True):
        if "launch" in cmd:
            self.up, self.screen, self.pos, self.side_pos, self.shown = True, "home", 0, 0, None
            self.up, self.screen, self.pos, self.side_pos = True, "home", 0, 0
            self.reads = 0
            self.hit("launch")
            return subprocess.CompletedProcess(cmd, 0, "b: 42\n", "")
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0 if self.up else 1, "S /x/Exe\n" if self.up else "", "")
        return REAL_RUN(cmd, timeout=timeout or 60, check=check)

    def hit(self, what):
        if self.app.crash_on == what:
            self.up = False

    def axe(self, udid, *a, timeout=0):
        self.calls.append(a)
        if a[0] == "displays":
            w, h = (951, 669) if self.degrees else (466, 678)
            return {"activeScreen": {"role": "inner" if self.degrees else "outer", "orientation": "landscape" if w > h else "portrait", "width": w, "height": h},
                    "hinge": {"degrees": self.degrees}}
        if a[:2] == ("hinge", "set"):
            if self.degrees != int(a[2]) and self.up and self.app.on_fold == "crash":
                self.up = False
            elif self.degrees != int(a[2]) and self.up and self.app.on_fold:
                self.shown = self.app.on_fold(int(a[2]))
            self.degrees = int(a[2])
        if a[0] == self.drift:
            self.degrees = 180 - self.degrees
        if a[0] == "tap" and not self.ignore_taps:
            self.screen, self.pos = "list", self.start
            self.hit("open")
        elif a[0] == "gesture" and "--inside-id=side" in a:
            by = 0 if self.app.side_stuck else 2 if a[1] == "scroll-up" else -2
            self.side_pos = max(0, min(len(self.app.side) - 3, self.side_pos + by))
        elif a[0] == "gesture" and self.screen == "list" and not self.app.stuck:
            top = max(0, len(self.app.rows) - 3)
            self.pos = min(top, self.pos + self.stride) if a[1] == "scroll-up" else max(0, self.pos - self.stride * self.up_works)

    def ui(self, udid):
        self.now += 0.1
        if not self.up:
            return [el("홈 화면 아이콘")]
        if self.screen == "list" and self.app.hang_on == "open":
            return [DEAD]
        if self.screen == "home":
            return [APP, el("열기", type="Button")]
        extra = [el("지웠습니다", y=230)] if self.now < self.toast_until else []
        extra += [el("큰 제목", y=60 if self.pos else 90)] if self.title_moves else []
        rows = self.app.rows if self.shown is None else self.shown
        if self.app.side is not None:
            at = lambda e, x: dict(e, frame=[x, *e["frame"][1:]])
            extra += [dict(el(id="side", type="Group"), frame=[250.0, 90.0, 150.0, 160.0]), dict(el(id="main", type="Group"), frame=[0.0, 90.0, 240.0, 160.0])]
            n = len(self.app.side)
            if self.bars:
                extra += [dict(el("Vertical scroll bar, %d pages" % (-(-n // 3)), type="Slider", value=f"{round(100 * self.side_pos / max(1, n - 3))}%"), frame=[370.0, 90.0, 30.0, 160.0])] * 2
                self.reads += 1
                if self.reads <= self.blank:
                    extra[-2:] = [dict(el("0 pages", type="Slider", value="0%"), frame=[0.0] * 4)] * 2
            extra += [at(el(f"옆 {r}", id=r, y=100 + 50 * i), 260.0) for i, r in enumerate(self.app.side[self.side_pos:self.side_pos + 3])]
        return [APP, el("목록", y=20)] + extra + [el(f"줄 {r}", id=r, y=100 + 50 * i) for i, r in enumerate(rows[self.pos:self.pos + 3])]


REAL_RUN = dr.run_cmd
REAL_CLIP = vf.clip_save, vf.clip_restore


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.dev = FakeDevice()
        env = {"VF_STATE_DIR": str(self.root / "vf"), "DR_STATE_DIR": str(self.root / "dr"), "DR_AXE": "/fake/axe"}
        devices = [{"udid": UDID, "name": vf.SIM_NAME, "runtime": "27.2", "state": "Shutdown", "family": "iPhone", "displays": [], "foldable": False}]
        self.clip = []  # 테스트가 진짜 Mac 클립보드를 건드리지 않게 한다
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(vf, "clip_save", lambda: self.clip.append("save") or ["원래"]),
                  mock.patch.object(vf, "clip_restore", lambda items, text: self.clip.append((items, text)) or True), mock.patch.object(dr, "simctl", self.dev.simctl),
                  mock.patch.object(dr, "run_cmd", self.dev.run_cmd), mock.patch.object(dr, "axe", self.dev.axe),
                  mock.patch.object(dr, "ui_elements", self.dev.ui), mock.patch.object(dr, "axe_require", lambda: "2.3.0"),
                  mock.patch.object(dr, "list_devices", lambda: devices),
                  mock.patch.object(vf, "sleep", self.dev.sleep), mock.patch.object(vf, "clock", lambda: self.dev.now)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.devices = devices

    def cli(self, *a):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = vf.main([str(x) for x in a])
        return rc, out.getvalue(), err.getvalue()

    def make_app(self, name, content):
        app = self.root / name / "X.app"
        app.mkdir(parents=True)
        (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "b", "CFBundleExecutable": "Exe"}))
        (app / "Exe").write_text(content)
        return app

    def ready(self, before: FakeApp, after: FakeApp, claims) -> Path:
        vf.root().mkdir(parents=True, exist_ok=True)
        vf.write_json(vf.sims_file(), {"sims": {UDID: {"type": "iPhone 18 Pro", "runtime": "27.2"}}})
        run = Path(self.cli("rundir", "o/r")[1].strip())
        self.assertEqual(self.cli("begin", run, UDID)[0], 0)
        self.dev.apps = {"before": before, "after": after}
        src = self.root / "src"
        if not src.exists():
            subprocess.run(["git", "init", "-q", str(src)], check=True)
            subprocess.run(["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1", "--allow-empty"], check=True)
        vf.write_json(run / "code.json", {"repo": str(src), "code": vf.code_hash(src)})
        for side in vf.SIDES:
            self.assertEqual(self.cli("app", run, side, self.make_app(f"{run.name}-{side}", side))[0], 0)
        vf.write_json(run / "scenario.json", {"claims": claims})
        return run

    def verdict(self, before, after, claims, *opts):
        run = self.ready(before, after, claims)
        rc, out, err = self.cli("run", run, *opts)
        self.assertEqual(rc, 0, err)
        res = self.cli("verdict", run)[:2]
        self.assertEqual(self.cli("finish", run)[0], 0)
        return (*res, run)


GOOD, BUG = ["a", "b", "c", "d", "e", "f"], ["a", "b", "c", "d", "e", "f", "x"]


class EndToEnd(Base):
    def test_fixed(self):
        rc, out, _ = self.verdict(FakeApp(["x", *GOOD]), FakeApp(GOOD), [claim()])
        self.assertEqual(rc, 0)
        self.assertIn("✅ 고쳐짐", out)

    def test_item_moved_below_the_fold_is_not_fixed(self):
        rc, out, _ = self.verdict(FakeApp(["x", *GOOD]), FakeApp(BUG), [claim()])
        self.assertEqual(rc, 1)
        self.assertIn("❌ 안 고쳐짐", out)

    def test_never_reproduced(self):
        rc, out, _ = self.verdict(FakeApp(GOOD), FakeApp(GOOD), [claim()])
        self.assertEqual(rc, 3)
        self.assertIn("재현 안 됨", out)

    def test_newly_broken(self):
        rc, out, _ = self.verdict(FakeApp(GOOD), FakeApp(BUG), [claim()])
        self.assertEqual(rc, 1)
        self.assertIn("새로 깨짐", out)

    def test_crash_shows_home_screen_but_is_not_absent(self):
        rc, out, _ = self.verdict(FakeApp(BUG), FakeApp(GOOD, crash_on="open"), [claim(steps=[{"tap": "열기"}])])
        self.assertEqual(rc, 1)
        self.assertIn("다른 문제: 수정 후 앱이 꺼짐", out)

    def test_hang_is_not_absent(self):
        rc, out, _ = self.verdict(FakeApp(BUG), FakeApp(GOOD, hang_on="open"), [claim()])
        self.assertEqual(rc, 1)
        self.assertIn("다른 문제: 수정 후 앱이 멈춤", out)

    def test_hang_that_times_out_is_a_hang(self):
        real, slow = self.dev.ui, []

        def ui(u):
            if self.dev.up and self.dev.screen == "list" and self.dev.app is self.dev.apps["after"]:
                raise vf.DRError("시간 초과(60초)")
            self.dev.now += 20 if slow and not self.dev.up else 0
            return real(u)
        with mock.patch.object(dr, "ui_elements", ui):
            rc, out, _ = self.verdict(FakeApp(BUG), FakeApp(GOOD), [claim()])
            self.assertEqual((rc, "다른 문제: 수정 후 앱이 멈춤" in out), (1, True))
            slow.append(1)  # 앱을 꺼도 느리면 시뮬레이터 탓
            self.assertEqual(self.verdict(FakeApp(BUG), FakeApp(GOOD), [claim()])[0], 3)

    def test_wrong_screen_is_unknown(self):
        rc, out, _ = self.verdict(FakeApp(BUG), FakeApp(GOOD), [claim(steps=[])])
        self.assertEqual(rc, 3)
        self.assertIn("확인 못 함", out)

    def test_wrong_symptom_is_unknown(self):
        rc, out, _ = self.verdict(FakeApp(BUG), FakeApp(GOOD), [claim(symptom=[{"exists": {"id": "zzz"}}])])
        self.assertEqual(rc, 3)
        self.assertIn("증상을 잘못 적었을 수 있음", out)

    def test_crash_bug_fixed_and_crash_elsewhere(self):
        c = claim(steps=[{"tap": "열기"}], symptom=[{"alive": False}], expected=[{"alive": True}])
        rc, out, _ = self.verdict(FakeApp(GOOD, crash_on="open"), FakeApp(GOOD), [c])
        self.assertEqual((rc, "✅ 고쳐짐" in out), (0, True))
        rc, out, _ = self.verdict(FakeApp(GOOD, crash_on="launch"), FakeApp(GOOD), [c])
        self.assertEqual((rc, "확인 못 함" in out), (3, True))

    def test_new_and_no_before(self):
        c = claim(symptom=None)
        self.assertIn("✅ 동작함", self.verdict(FakeApp(BUG), FakeApp(GOOD), [c], "--new")[1])
        rc, out, _ = self.verdict(FakeApp(BUG), FakeApp(GOOD), [claim()], "--no-before")
        self.assertEqual((rc, "동작함(재현 안 함)" in out), (3, True))

    def test_same_steps_share_one_visit_but_look_only_does_not_lend_unscanned_screen(self):
        around = {"id": "C2", "text": "나머지는 남는다", "kind": "around", "steps": CLAIM["steps"], "on_screen": "목록",
                  "expected": [{"exists": {"id": "f"}}]}
        _, _, run = self.verdict(FakeApp(["x", *GOOD]), FakeApp(GOOD), [claim(), around])
        self.assertEqual([p.name for p in (run / "runs").iterdir()], ["C1"])
        look = claim(id="L", symptom=[{"look": "빨간가?"}], expected=[{"look": "초록인가?"}])
        self.assertNotEqual(vf.visit_key(look), vf.visit_key(claim()))

    def test_look_must_be_answered(self):
        run = self.ready(FakeApp(GOOD), FakeApp(GOOD), [claim(symptom=[{"look": "빨간가?"}], expected=[{"look": "초록인가?"}])])
        self.cli("run", run)
        self.assertEqual(self.cli("verdict", run)[0], 2)
        for side, n, name in itertools.product(vf.SIDES, (1, 2), ("symptom", "expected")):
            yes = (side == "before") == (name == "symptom")
            self.assertEqual(self.cli("look", run, f"C1/{side}/{n}/{name}/0", "yes" if yes else "no", "색을", "봄")[0], 0)
        rc, out, _ = self.cli("verdict", run)
        self.assertEqual(rc, 0)
        self.assertIn("고쳐짐 (눈으로 판단)", out)

    def test_changed_scenario_or_app_needs_rerun(self):
        _, _, run = self.verdict(FakeApp(BUG), FakeApp(GOOD), [claim()])
        vf.write_json(run / "scenario.json", {"claims": [claim(text="다른 말")]})
        self.assertEqual(self.cli("verdict", run)[0], 1)
        vf.write_json(run / "scenario.json", {"claims": [claim()]})
        self.assertEqual(self.cli("verdict", run)[0], 0)
        self.cli("app", run, "after", self.make_app("again", "new build"))
        self.assertEqual(self.cli("verdict", run)[0], 1)

    def test_tap_that_does_nothing_is_noted_not_blocked(self):
        self.dev.ignore_taps = True
        c = claim(steps=[{"tap": "열기"}], on_screen="열기", symptom=[{"exists": "열기"}], expected=[{"exists": "목록"}], scan=False)
        rc, out, _ = self.verdict(FakeApp(BUG), FakeApp(GOOD), [c])
        self.assertEqual(rc, 1)
        self.assertIn("눌렀지만 화면이 그대로", out)

    def test_korean_goes_through_clipboard_menu(self):
        s = vf.Session(UDID, {"exe": "Exe", "bundle": "b"}, self.root, {}, self.root / "s", {"b"})
        s.pid, self.dev.up = 42, True
        fld, box = el(id="f", type="TextField"), {"n": 0}

        def paste(cmd, text):
            self.assertIn("--stdin", cmd)  # 없으면 AXe가 거부한다
            box["clip"] = text
            return subprocess.CompletedProcess(cmd, 0, "", "")

        def axe(udid, *a, timeout=0):
            if "--hold=1" in a:
                box["menu"] = True
            if a[:2] == ("tap", "-x"):  # 이름이 같은 요소가 둘이라 좌표로 눌러야 한다
                fld["value"], box["menu"] = box["clip"], False
        with mock.patch.object(vf, "subprocess_input", paste), mock.patch.object(dr, "axe", axe), \
                mock.patch.object(dr, "ui_elements", lambda u: [APP, dict(fld)] + ([el("Paste", type="MenuItem"), el("Paste")] if box.get("menu") else [])):
            s.type_text("홍길동", {"id": "f"})
            self.assertEqual(self.clip, ["save", (["원래"], "홍길동")])
            fld["value"] = ""
            with mock.patch.object(vf, "subprocess_input", lambda cmd, text: subprocess.CompletedProcess(cmd, 1, "", "x")), self.assertRaises(vf.Blocked):
                s.type_text("김", {"id": "f"})
        self.assertEqual(self.clip[-1], (["원래"], "김"))  # 붙여넣지 못해도 되돌린다

    def test_leading_dash_is_typed_through_stdin(self):
        s = vf.Session(UDID, {"exe": "Exe", "bundle": "b"}, self.root, {}, self.root / "s", {"b"})
        s.pid, self.dev.up, self.dev.ignore_taps, fld = 42, True, True, el(id="f", type="TextField")

        def feed(cmd, text):
            self.assertEqual((cmd[1:3], text in cmd), (["type", "--stdin"], False))
            fld["value"] = text
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(vf, "subprocess_input", feed), mock.patch.object(dr, "ui_elements", lambda u: [APP, dict(fld)]):
            s.type_text("-5", {"id": "f"})
        self.assertEqual((fld["value"], self.clip), ("-5", []))

    def test_scroll_that_never_moves_is_unknown(self):
        self.dev.stride = 0
        rc, out, _ = self.verdict(FakeApp(["x", *GOOD]), FakeApp(BUG), [claim()])
        self.assertEqual((rc, "scan: false" in out), (3, True))
        self.assertEqual(self.verdict(FakeApp(["x", "a"]), FakeApp(["a"]), [claim(scan=False)])[0], 0)

    def test_list_that_became_short_is_still_checked(self):
        self.assertEqual(self.verdict(FakeApp(["x", *GOOD]), FakeApp(["a"]), [claim()])[0], 0)

    def test_stuck_long_list_is_unknown_even_if_other_side_scrolls(self):
        rc, out, _ = self.verdict(FakeApp(["x", *GOOD]), FakeApp(BUG, stuck=True), [claim()])
        self.assertEqual((rc, "움직이지 않음" in out), (3, True))

    def test_list_beside_the_scrolled_one_must_be_seen_too(self):
        side = ["s1", "s2", "s3", "s4", "x"]
        apps = lambda **kw: (FakeApp(["x", *GOOD], side=side[:4]), FakeApp(GOOD, side=side, **kw))
        for inside in (None, "main"):  # 옆 목록의 맨 아래에 x가 남아 있다
            rc, out, _ = self.verdict(*apps(), [claim(scroll_inside=inside)])
            self.assertEqual((rc, "끝까지 보지 않은 목록" in out), (3, True), out)
        both = claim(scroll_inside=["main", "side"])
        self.assertEqual(self.verdict(*apps(), [both])[0], 1)
        self.assertEqual(self.verdict(*apps(side_stuck=True), [both])[0], 3)
        self.assertEqual(self.verdict(FakeApp(["x", *GOOD], side=side[:4]), FakeApp(GOOD, side=side[:4]), [both])[0], 0)
        for blank, why in ((8, "끝까지 보지 않은 목록"), (10**6, "막대의 자리를 읽지 못해")):  # 막대의 자리가 늦게 채워지거나 끝내 비어 있다
            self.dev.blank = blank
            rc, out, _ = self.verdict(*apps(), [claim(scroll_inside="list")])
            self.assertEqual((rc, why in out), (3, True), out)
        self.dev.blank = 0
        self.dev.bars = False  # 막대를 숨기면 화면이 작아(3줄) 보조 확인도 못 한다 — 모두 적어야 한다
        self.assertEqual(self.verdict(*apps(), [both])[0], 1)
        self.dev.bars = True
        # 모두 적었는데 한쪽이 짧은 목록이다
        self.assertEqual(self.verdict(FakeApp(["x", *GOOD], side=["m1"]), FakeApp(GOOD, side=["m1"]), [both])[0], 0)
        # 아래까지 차지 않는 옆 메뉴는 막지 않는다
        self.assertEqual(self.verdict(FakeApp(["x", *GOOD], side=["m1"]), FakeApp(GOOD, side=["m1"]), [claim()])[0], 0)

    def test_count_adds_up_lists(self):
        app = FakeApp(["a", "x", "b", "c", "d"], side=["s1", "s2", "s3", "x", "s4"])
        for n, want in ((2, 0), (1, 1)):
            c = claim(symptom=None, expected=[{"count": {"id": "x"}, "equals": n}], scroll_inside=["main", "side"])
            self.assertEqual(self.verdict(app, app, [c], "--new")[0], want)

    def test_top_that_cannot_be_reached_is_unknown(self):
        self.dev.start, self.dev.up_works = 2, False
        rc, out, _ = self.verdict(FakeApp(["a", "b", "x", *GOOD[2:]]), FakeApp(["x", *GOOD]), [claim()])
        self.assertEqual((rc, "맨 위를 보지 못함" in out), (3, True))
        self.dev.up_works = True
        self.assertEqual(self.verdict(FakeApp(["a", "b", "x", *GOOD[2:]]), FakeApp(["x", *GOOD]), [claim()])[0], 1)

    def test_collapsing_title_does_not_hide_a_skip(self):
        self.dev.stride, self.dev.title_moves = 5, True
        rows = [f"r{i}" for i in range(12)]
        self.assertEqual(self.verdict(FakeApp(["x", *rows]), FakeApp([*rows[:4], "x", *rows[4:]]), [claim()])[0], 3)
        self.dev.stride = 2
        self.assertEqual(self.verdict(FakeApp(["x", *rows]), FakeApp(rows), [claim()])[0], 0)

    def test_toast_that_vanishes_is_not_a_skip(self):
        app = FakeApp(GOOD)
        self.dev.app, self.dev.up, self.dev.screen = app, True, "list"
        s = vf.Session(UDID, {"exe": "Exe", "bundle": "b"}, self.root, {}, self.root / "s", {"b"})
        for t in (1, 2, 3, 5, 8, 11, 14, 17):
            s.pid, self.dev.pos, self.dev.toast_until = 42, 0, self.dev.now + t
            got = s.scan(claim())
            self.assertEqual((got["ended"], got["moved"]), (True, True), (t, got["why"]))

    def test_skipped_rows_are_unknown(self):
        self.dev.stride = 5
        rows = [f"r{i}" for i in range(12)]
        rc, out, _ = self.verdict(FakeApp(["x", *rows]), FakeApp([*rows[:4], "x", *rows[4:]]), [claim()])
        self.assertEqual((rc, "건너뛴 곳" in out), (3, True))

    def test_duplicates_far_apart_are_not_one(self):
        c = claim(symptom=None, expected=[{"count": {"id": "a"}, "equals": 1}])
        self.assertEqual(self.verdict(FakeApp(BUG), FakeApp(GOOD), [c], "--new")[0], 0)
        self.assertEqual(self.verdict(FakeApp(BUG), FakeApp([*GOOD, "a"]), [c], "--new")[0], 3)

    def test_every_attempt_starts_clean(self):
        self.verdict(FakeApp(BUG), FakeApp(GOOD), [claim()])
        names = [c[0] for c in self.dev.calls]
        self.assertEqual([names.count(k) for k in ("uninstall", "keychain", "privacy", "install")], [4, 4, 4, 4])


class Duo(Base):
    def setUp(self):
        super().setUp()
        self.dev.degrees = 0
        self.devices[0]["foldable"] = True
        p = mock.patch.object(dr, "_duo_set_axe", lambda run, udid, posture: self.dev.axe(udid, "hinge", "set", str(vf.POSTURES[posture][2])))
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def folding(start, to, **kw):
        return claim(postures=[start], scan=False, steps=[{"tap": "열기", "expect": "목록"}, {"fold": to}], **kw)

    def test_state_lost_while_folding(self):
        lost, kept = FakeApp(["a"], on_fold=lambda d: ["a", "x"]), FakeApp(["a"])
        half = FakeApp(["a"], on_fold=lambda d: ["a", "x"] if d else ["a"])  # 닫을 때만 고침
        both = [self.folding("open", "closed"), self.folding("closed", "open", id="C2")]
        rc, out, _ = self.verdict(lost, kept, both)
        self.assertEqual((rc, "| C1 | 펼침 → 닫힘 |" in out), (0, True), out)
        rc, out, _ = self.verdict(lost, half, both)
        self.assertEqual((rc, out.count("✅ 고쳐짐"), out.count("❌ 안 고쳐짐")), (1, 1, 1), out)
        self.assertEqual(self.verdict(lost, FakeApp(["a"], on_fold="crash"), both[:1])[0], 1)

    def test_each_posture_has_its_own_row(self):
        c = claim(postures=["closed", "open"], scan=False)
        rc, out, run = self.verdict(FakeApp(["x"]), FakeApp(["a"]), [c])
        self.assertEqual((rc, "| C1 | 닫힘 |" in out, "| C1 | 펼침 |" in out), (0, True, True), out)
        self.assertTrue((run / "runs/C1@open/after-2/final.png").exists())
        self.assertNotIn("스크린샷을 찍지 못함", out)

    def test_start_posture_is_retried_once_but_fold_is_not(self):
        real, fails = dr._duo_set_axe, [1]
        def once(run, udid, posture):
            if fails:
                fails.pop()
                raise vf.DRError("켜지지 않음")
            real(run, udid, posture)
        with mock.patch.object(dr, "_duo_set_axe", once):
            self.assertEqual(self.verdict(FakeApp(["x"]), FakeApp(["a"]), [claim(postures=["open"], scan=False)])[0], 0)
        run = self.ready(FakeApp(["a", "x"]), FakeApp(["a"]), [self.folding("open", "closed")])
        with mock.patch.object(dr, "_axe_hinge", side_effect=vf.DRError("멈춤")) as hinge, mock.patch.object(vf.Session, "app_was_stuck", lambda s: False):
            self.assertEqual(self.cli("run", run)[0], 1)  # 두 번 잇달아 읽지 못해 멈춘다
        self.assertEqual(hinge.call_count, 2)

    def test_not_the_apps_fault(self):
        """앱의 화면은 읽히는데 자세를 못 읽거나 접지 못하면, 앱이 멈춘 것(❌)이 아니라 확인 못 함이다."""
        real, on = dr.axe, []

        def broken(udid, *a, **k):
            if a[0] == "displays" and self.dev.up and self.dev.app is self.dev.apps["after"]:
                raise vf.DRError("못 읽음")
            return real(udid, *a, **k)
        run = self.ready(FakeApp(["x"]), FakeApp(["a"]), [claim(postures=["open"], scan=False)])
        with mock.patch.object(dr, "axe", broken):
            self.cli("run", run)
        self.assertEqual(self.cli("verdict", run)[0], 3)
        self.assertEqual(self.cli("finish", run)[0], 0)
        run = self.ready(FakeApp(["a", "x"]), FakeApp(["a"]), [self.folding("open", "closed")])
        hinge = dr._axe_hinge

        def stuck(udid, degrees, display):
            if self.dev.up and self.dev.app is self.dev.apps["after"]:
                raise vf.DRError("켜지지 않음")
            return hinge(udid, degrees, display)
        with mock.patch.object(dr, "_axe_hinge", stuck):
            self.cli("run", run)
        self.assertEqual(self.cli("verdict", run)[0], 3)

    def test_read_failure_while_turning_is_not_fatal(self):
        """방향을 기다리다 읽기가 실패해도 실행이 끊기거나 앱이 멈춘 것(❌)으로 세지 않는다. 두 번 모두 그래도 같다."""
        real, ui, late, launch, ready = dr.axe, dr.ui_elements, [], dr.run_cmd, []

        def run_cmd(cmd, *a, **k):
            if "launch" in cmd:
                late[:] = [1]
                ready.append(1)
            return launch(cmd, *a, **k)

        def turned(udid, *a, **k):
            r = real(udid, *a, **k)
            if a[0] == "displays" and self.dev.up and self.dev.app is self.dev.apps["after"] and late == [1]:
                late.append(2)
                r = {**r, "activeScreen": {**r["activeScreen"], "orientation": "portrait"}}
            return r

        def read(udid):
            if late == [1, 2]:
                late.append(3)
                raise vf.DRError("시간 초과")
            return ui(udid)
        run = self.ready(FakeApp(["x"]), FakeApp(["a"]), [claim(postures=["open"], scan=False)])
        with mock.patch.object(dr, "axe", turned), mock.patch.object(dr, "ui_elements", read), mock.patch.object(dr, "run_cmd", run_cmd):
            self.assertEqual(self.cli("run", run)[0], 0)
        self.assertEqual((late, len(ready)), ([1, 2, 3], 4))
        self.assertEqual(self.cli("verdict", run)[0], 3)

    def test_other_orientation_is_unknown(self):
        real = dr.axe

        def turned(udid, *a, **k):
            r = real(udid, *a, **k)
            if a[0] == "displays" and self.dev.up and self.dev.app is self.dev.apps["after"]:
                r = {**r, "activeScreen": {**r["activeScreen"], "orientation": "portrait"}}
            return r
        with mock.patch.object(dr, "axe", turned):
            rc, out, _ = self.verdict(FakeApp(["x"]), FakeApp(["a"]), [claim(postures=["open"], scan=False)])
        self.assertEqual((rc, "화면 방향이 다름" in out), (3, True), out)

    def test_posture_changed_from_outside_is_unknown(self):
        self.dev.drift = "tap"
        rc, out, _ = self.verdict(FakeApp(["x"]), FakeApp(["a"]), [claim(postures=["open"], scan=False)])
        self.assertEqual((rc, "바뀌어 있음" in out), (3, True), out)

    def test_posture_is_required_on_duo_and_refused_elsewhere(self):
        run = self.ready(FakeApp(["x"]), FakeApp(["a"]), [claim()])
        self.assertEqual([self.cli(k, run)[0] for k in ("scenario", "run", "try")], [2, 2, 2])
        self.assertEqual(self.cli("open", run, "after")[0], 2)
        self.assertEqual(self.cli("open", run, "after", "--posture=open")[0], 0)
        self.assertEqual(self.dev.degrees, 180)
        self.devices[0]["foldable"] = False
        vf.write_json(run / "scenario.json", {"claims": [claim(postures=["open"])]})
        self.assertEqual(self.cli("run", run)[0], 2)
        self.assertEqual(self.cli("open", run, "after", "--posture=open")[0], 2)

    def test_posture_errors(self):
        for c in (claim(postures=[]), claim(postures=["half"]), claim(postures=["open", "open"]), claim(postures="open"), claim(steps=[{"fold": "open"}]),
                  claim(postures=["open"], steps=[{"fold": "flat"}]), claim(postures=["open", "closed"], steps=[{"fold": "closed"}])):
            with self.assertRaises(vf.DRError, msg=str(c)):
                vf.check_scenario({"claims": [c]})
        vf.check_scenario({"claims": [claim(postures=["open"], steps=[{"fold": "closed"}, {"fold": "open"}])]})

    def test_app_size_follows_the_screen(self):
        s = vf.Session(UDID, {}, self.root, {}, self.root / "s", set(), "open")
        self.dev.degrees = 180
        self.assertEqual(s.fit([dict(APP, frame=[0.0, 0.0, 669.0, 951.0])])[0]["frame"], [0.0, 0.0, 951.0, 669.0])
        self.assertEqual(s.fit([dict(APP, frame=[0.0, 0.0, 475.0, 669.0])])[0]["frame"], [0.0, 0.0, 475.0, 669.0])

    def test_plain_ensure_does_not_return_a_duo(self):
        vf.root().mkdir(parents=True, exist_ok=True)
        vf.write_json(vf.sims_file(), {"sims": {UDID: {"type": "iPhone Duo", "runtime": "27.2"}}})
        self.assertEqual(self.cli("sim", "ensure", "--device=iPhone Duo")[1].strip(), UDID)
        self.assertEqual(self.cli("sim", "ensure")[1].strip(), "NEW-SIM")

    def test_look_without_a_picture_is_unknown(self):
        with mock.patch.object(vf.Session, "shot", lambda self, name: ""):
            rc, out, _ = self.verdict(FakeApp(["x"]), FakeApp(["a"]), [claim(postures=["open"], expected=[{"look": "초록색인가"}], symptom=[{"exists": {"id": "x"}}])])
        self.assertEqual((rc, "스크린샷이 없어" in out), (3, True), out)


class Device(Base):
    def test_only_own_sim(self):
        run = Path(self.cli("rundir", "o/r")[1].strip())
        self.assertEqual(self.cli("begin", run, UDID)[0], 2)
        self.assertEqual(self.dev.calls, [])

    def test_ensure_picks_latest_plain_pro_and_reuses(self):
        rc, out, _ = self.cli("sim", "ensure")
        self.assertEqual((rc, out.strip()), (0, "NEW-SIM"))
        self.assertIn(("create", vf.SIM_NAME, "iPhone 18 Pro", "x.iOS-27-2"), self.dev.calls)
        self.devices.append(dict(self.devices[0], udid="NEW-SIM"))
        self.dev.calls.clear()
        self.assertEqual(self.cli("sim", "ensure")[1].strip(), "NEW-SIM")
        self.assertEqual(self.dev.calls, [])
        self.assertEqual(self.cli("sim", "ensure", "--device=iPhone 99")[0], 4)

    def test_lock_and_finish(self):
        run = self.ready(FakeApp(BUG), FakeApp(GOOD), [claim()])
        other = Path(self.cli("rundir", "o/r")[1].strip())
        self.assertEqual(self.cli("begin", other, UDID)[0], 6)
        (run / "build/before").mkdir(parents=True)
        self.assertEqual(self.cli("finish", run)[0], 0)
        self.assertFalse((run / "build").exists())
        self.assertTrue((run / "apps/before/X.app").is_dir())
        self.assertIn(("shutdown", UDID), self.dev.calls)
        self.assertEqual(self.cli("run", run)[0], 6)
        self.assertEqual(self.cli("begin", other, UDID)[0], 0)

    def test_begin_waits_until_screen_is_readable(self):
        vf.root().mkdir(parents=True, exist_ok=True)
        vf.write_json(vf.sims_file(), {"sims": {UDID: {"type": "t", "runtime": "27.2"}}})
        run, left = Path(self.cli("rundir", "o/r")[1].strip()), [5]

        def slow(udid):
            left[0] -= 1
            if left[0] >= 0:
                raise vf.DRError("timed out")
            return [APP]
        with mock.patch.object(dr, "ui_elements", slow):
            self.assertEqual(self.cli("begin", run, UDID)[0], 0)
        self.cli("finish", run)
        self.dev.calls.clear()
        run = Path(self.cli("rundir", "o/r")[1].strip())
        with mock.patch.object(dr, "ui_elements", mock.Mock(side_effect=vf.DRError("timed out"))):
            self.assertEqual(self.cli("begin", run, UDID)[0], 1)
        self.assertEqual([c[0] for c in self.dev.calls].count("boot"), 2)
        self.assertEqual(self.cli("finish", run)[0], 0)  # 실패해도 기기를 놓을 수 있다

    def test_run_stops_when_simulator_is_unreadable(self):
        run = self.ready(FakeApp(BUG), FakeApp(GOOD), [claim()])
        with mock.patch.object(dr, "ui_elements", mock.Mock(side_effect=vf.DRError("timed out"))):
            rc, _, err = self.cli("run", run)
        self.assertEqual((rc, "두 번 잇달아" in err), (1, True))
        self.assertEqual(self.cli("verdict", run)[0], 2)

    def test_identical_apps_refused_and_from(self):
        run = self.ready(FakeApp(BUG), FakeApp(GOOD), [claim()])
        self.assertEqual(self.cli("app", run, "after", self.make_app("same", "before"))[0], 1)
        new = Path(self.cli("rundir", "o/r")[1].strip())
        self.assertIn("수정 전 앱", self.cli("from", new, run)[1])
        self.assertTrue((new / "scenario.json").exists())
        self.assertFalse((new / "results.json").exists())


    def test_only_rundirs_are_accepted(self):
        keep = self.root / "repo2" / "build"
        keep.mkdir(parents=True)
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(keep.parent)
        vf.root().mkdir(parents=True, exist_ok=True)
        for bad in ("", ".", str(keep.parent), str(vf.root())):
            self.assertEqual(self.cli("finish", bad)[0], 2, bad)
        self.assertTrue(keep.is_dir())

    def test_second_command_on_same_rundir_is_refused(self):
        run = self.ready(FakeApp(BUG), FakeApp(GOOD), [claim()])
        with vf.only_one(run):
            self.assertEqual(self.cli("try", run)[0], 6)
        self.assertEqual(self.cli("try", run)[0], 0)

    def test_clipboard_that_cannot_be_read_is_not_replaced(self):
        with mock.patch.object(vf, "subprocess_input", lambda c, t: subprocess.CompletedProcess(c, 1, "", "unreadable")):
            with self.assertRaises(vf.Blocked):
                REAL_CLIP[0]()
            self.assertFalse(REAL_CLIP[1]([], "x"))
        for word, ok in (("restored", True), ("other", True), ("unreadable", False), ("failed", False)):
            with mock.patch.object(vf, "subprocess_input", lambda c, t: subprocess.CompletedProcess(c, 0, word + "\n", "")):
                self.assertEqual(REAL_CLIP[1]([], "x"), ok)

    def test_app_without_code_record_is_refused(self):
        run = Path(self.cli("rundir", "o/r")[1].strip())
        self.assertEqual(self.cli("app", run, "after", self.make_app("a", "a"))[0], 2)

    @staticmethod
    def screen(rows, y=100, h=50, *extra):
        """402×874 화면. 탭 막대가 있고, 줄은 (이름, 화면에서의 세로 위치)로 놓는다."""
        def at(label, y, h, **kw):
            return dict(el(label, y=y, **kw), frame=[0.0, float(y), 402.0, float(h)])
        return [dict(APP, frame=[0.0, 0.0, 402.0, 874.0]), at("목록", 60, 30), at("탭", 800, 50, type="Button")] + [
            at(r, y + h * i, h) for i, r in enumerate(rows)] + list(extra)

    def test_off_screen_is_not_seen(self):
        app = dict(APP, frame=[0.0, 0.0, 400.0, 800.0])
        def look(kind, *frames):
            return vf.judge({kind: {"id": "x"}}, [[app, *[dict(el("x", id="x"), frame=f) for f in frames]]], True)[0]
        self.assertEqual((look("exists", [0.0, 790.0, 80.0, 40.0]), look("absent", [0.0, 790.0, 80.0, 40.0])), (True, False))
        self.assertEqual((look("exists", [500.0, 90.0, 80.0, 40.0]), look("absent", [500.0, 90.0, 80.0, 40.0])), (None, None))
        self.assertEqual((look("exists"), look("absent")), (False, True))
        away = [app, dict(el("x", id="x"), frame=[500.0, 90.0, 80.0, 40.0])]
        self.assertIsNone(vf.judge({"count": {"id": "x"}, "equals": 1}, [away], True)[0])
        self.assertIsNone(vf.judge({"value": {"id": "x"}, "equals": ""}, [away], True)[0])
        s = self.session_like([away])
        with self.assertRaises(vf.Blocked):
            vf.Session.wait_for(s, {"id": "x"}, 0, shown=True)
        self.assertTrue(vf.Session.wait_for(s, {"id": "x"}, 0))

    @staticmethod
    def session_like(pages):
        s = mock.Mock()
        s.read = lambda: pages[0]
        return s

    def test_unfinished_bar(self):
        def bar(n, at, x=370.0, y=60.0, h=750.0):
            return dict(el(f"Vertical scroll bar, {n} pages", type="Slider", value=f"{at}%"), frame=[x, y, 30.0, h])
        moved = [[bar(3, a)] for a in (0, 50, 100)]
        self.assertIsNone(vf.unfinished_bar(moved))
        self.assertIsNone(vf.unfinished_bar([[bar(3, 0)], [bar(3, 50, y=20.0, h=790.0)], [bar(3, 100, y=20.0, h=790.0)]]))  # 제목이 접힘
        self.assertIsNone(vf.unfinished_bar([p + [bar(1, 0, 160.0)] for p in moved]))
        # 펼친 직후 목록이 넓어지며 막대가 옮겨 간다. 막대에 닿은 줄이 같을 때만 같은 목록이다(옆 메뉴가 닫히고 본문이 나온 것일 수 있다)
        def rows(name, right):
            return [dict(el(f"{name}{i}"), frame=[200.0, 100.0 + 50 * i, right - 200, 40.0]) for i in range(8)]
        self.assertIsNone(vf.unfinished_bar([[bar(3, 0, 834.0), *rows("a", 867)], [bar(3, 0, 918.0), *rows("a", 951)], [bar(3, 100, 918.0), *rows("b", 951)]], True))
        for x in (834.0, 290.0, 913.0):
            self.assertTrue(vf.unfinished_bar([[bar(3, 0, x), *rows("m", x + 33)], [bar(3, 0, 927.0), *rows("a", 951)], [bar(3, 100, 927.0), *rows("b", 951)]], True), x)
        self.assertTrue(vf.unfinished_bar([[bar(3, 0, 918.0)], [bar(3, 0, 918.0)], [bar(3, 100, 834.0)]]))
        # 줄 묶음의 번호 식별자만 같고 안의 글자가 다르면 다른 목록이다
        def cells(name, right):
            return [e for i in range(8) for e in (dict(el(id=f"row-{i}", type="Cell"), frame=[200.0, 100.0 + 50 * i, right - 200, 40.0]),
                                                  dict(el(f"{name} {i}"), frame=[210.0, 105.0 + 50 * i, 60.0, 20.0]))]
        for name, same in (("본문", True), ("메뉴", False)):
            got = vf.unfinished_bar([[bar(3, 0, 834.0), *cells(name, 867)], [bar(3, 0, 918.0), *cells("본문", 951)], [bar(3, 100, 918.0)]], True)
            self.assertEqual(got is None, same, name)
        self.assertTrue(vf.unfinished_bar([p + [bar(4, 0, 160.0)] for p in moved]))
        self.assertTrue(vf.unfinished_bar([[bar(3, a, h=380.0), bar(3, 0, y=450.0, h=360.0)] for a in (0, 50, 100)]))  # 위아래
        self.assertEqual(vf.scroll_bars([dict(bar(0, 0), frame=[0.0] * 4), el("Volume", type="Slider", value="30%")]), [])

    def test_bars_of_other_lists(self):
        def bar(n, at, x=370.0, y=60.0, h=750.0):
            return dict(el(f"Vertical scroll bar, {n} pages", type="Slider", value=f"{at}%"), frame=[x, y, 30.0, h])
        app = dict(APP, frame=[0.0, 0.0, 402.0, 874.0])
        # 입력란이나 옆 메뉴의 한 쪽짜리 막대는 민 목록이 짧다는 증거가 아니다
        whole = [0.0, 60.0, 402.0, 750.0]
        self.assertTrue(vf.one_page([app, bar(1, 0)], whole))
        self.assertFalse(vf.one_page([app, bar(1, 0)], None))
        self.assertFalse(vf.one_page([app, bar(1, 0, y=300.0, h=80.0)], whole))
        self.assertFalse(vf.one_page([app, bar(1, 0), bar(2, 0, x=100.0)], whole))
        # 바깥 목록 안에 든 목록
        self.assertTrue(vf.unfinished_bar([[app, bar(3, a), bar(3, 0, y=300.0, h=300.0)] for a in (0, 50, 100)]))
        # 화면 밖의 막대, 쉼표가 있는 쪽수
        self.assertIsNone(vf.unfinished_bar([[app, bar(3, 0, x=774.0)]]))
        duo = dict(APP, frame=[0.0, 0.0, 669.0, 951.0])  # 펼친 Duo의 앱 크기는 뒤바뀌어 온다
        self.assertTrue(vf.unfinished_bar([[duo, bar(3, 0, x=900.0)]]))
        self.assertTrue(vf.unfinished_bar([[app, bar("1,024", 0)]]))
        # 막대가 있는 짧은 옆 메뉴는 아래까지 차도 막지 않는다. 막대 없는 옆 목록은 민 목록의 막대로 가려지지 않는다
        menu = [dict(el(f"m{i}"), frame=[0.0, 100.0 + 44 * i, 140.0, 44.0]) for i in range(17)]
        self.assertIsNone(vf.unseen_list([[app, bar(1, 0, x=120.0, y=100.0, h=774.0), *menu]] * 3, [(160.0, 402.0)]))
        self.assertTrue(vf.unseen_list([[app, bar(3, 100, y=100.0, h=774.0), *menu]] * 3, [(160.0, 402.0)]))
        # 글자 폭만큼만 잡히는 줄은 막대에 닿지 않는다. 짧다고 확인한 목록이면 막지 않는다
        narrow = [dict(e, frame=[0.0, e["frame"][1], 60.0, 44.0]) for e in menu]
        page = [app, bar(1, 0, x=120.0, y=100.0, h=774.0), *narrow]
        self.assertTrue(vf.unseen_list([page] * 3, [(160.0, 402.0)]))
        self.assertIsNone(vf.unseen_list([page] * 3, [(160.0, 402.0)], [[0.0, 100.0, 150.0, 774.0]]))
        # 사이에 낀 다른 목록의 막대로도 가려지지 않는다
        self.assertTrue(vf.unseen_list([[app, bar(1, 0, x=330.0, y=100.0, h=774.0), *menu]] * 3, [(400.0, 800.0)]))

    def test_hidden_bar_fallback(self):
        """막대를 숨긴 옆 목록. 줄은 (왼쪽 0~150), 민 목록은 160~402."""
        def page(pitch, h=20.0, bottom=874, extra=(), **kw):
            return [dict(APP, frame=[0.0, 0.0, 402.0, 874.0])] + [dict(el(f"s{i}", **kw), frame=[0.0, 100.0 + pitch * i, 150.0, h])
                                                                  for i in range(40) if 100 + pitch * i < bottom] + list(extra)
        spans = [(160.0, 402.0)]
        for pitch in (44, 72, 82, 100):
            self.assertTrue(vf.unseen_list([page(pitch)] * 3, spans), pitch)
        self.assertTrue(vf.unseen_list([page(44), [dict(e, value="새로") if e["label"] == "s16" else e for e in page(44)]], spans))
        wide = dict(el("장바구니"), frame=[0.0, 774.0, 402.0, 100.0])
        self.assertTrue(vf.unseen_list([page(44, bottom=774, extra=[wide])] * 3, spans))
        self.assertIsNone(vf.unseen_list([page(44, bottom=400)] * 3, spans))
        floating = [dict(el(n), frame=[x, y, 40.0, 40.0]) for n, x, y in (("재생", 340.0, 700.0), ("글쓰기", 340.0, 750.0), ("검색", 320.0, 810.0))]
        self.assertIsNone(vf.unseen_list([page(44, bottom=0, extra=floating)] * 3, [(0.0, 120.0)]))

    def test_stacked_lists_are_counted_once(self):
        def part(i, rows):
            page = [APP, *[el(r, id=r, y=y) for r, y in rows]]
            return {"pages": [page], "top": 0, "inside": None, "box": [[0.0, 0.0, 400.0, 150.0], [0.0, 150.0, 400.0, 100.0]][i]}
        rows = [("a", 20.0), ("x", 60.0), ("b", 200.0)]
        self.assertEqual(vf.count_in({"id": "x"}, [part(0, rows), part(1, rows)]), 1)
        self.assertIsNone(vf.count_in({"id": "x"}, [part(0, rows), dict(part(1, rows), box=[0.0, 0.0, 400.0, 250.0])]))
        self.assertIsNone(vf.count_in({"id": "x"}, [part(0, rows), dict(part(1, rows), box=None)]))
        self.assertIsNone(vf.count_in({"id": "x"}, [part(0, rows), part(1, [("x", 200.0)])]))

    def test_count_never_drops_a_row(self):
        """실제 2개를 1개로 세지 않는다. 나란한 두 목록은 x 0~200과 200~400."""
        boxes = [[0.0, 100.0, 200.0, 400.0], [200.0, 100.0, 200.0, 400.0]]
        big = dict(APP, frame=[0.0, 0.0, 400.0, 600.0])

        def x(left, y, w=200.0, h=40.0):
            return dict(el("x", id="x"), frame=[left, y, w, h])

        def count(*els):
            return vf.count_in({"id": "x"}, [{"pages": [[big, *els]], "top": 0, "inside": None, "box": b} for b in boxes])
        self.assertEqual(count(x(0.0, 200.0)), 1)
        self.assertEqual(count(x(0.0, 200.0), x(198.0, 300.0, w=204.0)), 2)  # 목록보다 조금 넓은 줄
        self.assertEqual(count(x(0.0, 200.0), x(200.0, 400.0, h=320.0)), 2)  # 온전히 보이는 적이 없는 큰 카드
        self.assertIsNone(count(x(15.0, 200.0, w=370.0)))                    # 두 목록에 걸쳐 떠 있는 버튼
        self.assertEqual(count(x(0.0, 480.0)), 1)                            # 가장자리에 잘린 줄
        self.assertIsNone(count(x(0.0, 200.0), x(0.0, 40.0, w=400.0)))       # 목록 밖의 머리말

    def test_count_follows_a_growing_list(self):
        """제목이 접혀 목록이 위로 넓어진다. 처음 자리로만 보면 위쪽 줄이 목록 밖이 된다."""
        def page(top, y):
            return [APP, dict(el("", id="L"), frame=[0.0, top, 200.0, 250.0 - top]), dict(el("", id="R"), frame=[200.0, 0.0, 200.0, 250.0]),
                    *[dict(el(n, id=n), frame=[0.0, y + 30 * i, 200.0, 20.0]) for i, n in enumerate("abxcd")]]
        pages = [page(100.0, 110.0), page(20.0, 30.0)]
        parts = [{"pages": pages, "top": 0, "inside": "L", "box": [0.0, 100.0, 200.0, 150.0]},
                 {"pages": pages[-1:], "top": 0, "inside": "R", "box": [200.0, 0.0, 200.0, 250.0]}]
        self.assertEqual(vf.count_in({"id": "a"}, parts), 1)

    def test_short_list_needs_room_below(self):
        ten, S = [f"r{i}" for i in range(20)], self.screen
        moving = [S(ten[:14]), S(ten[6:])]
        self.assertTrue(vf.short_list(S(ten[:3]), moving))
        self.assertTrue(vf.short_list(S([]), moving))
        self.assertFalse(vf.short_list(S(ten[:14]), moving))
        badge = [[dict(e, value=str(i)) if e["label"] == "탭" else e for e in p] for i, p in enumerate([S(ten[:3]), *moving])]
        self.assertTrue(vf.short_list(badge[0], badge[1:]))
        # 화면 가운데에서 끝나는 목록
        box = dict(el(id="box", type="ScrollArea"), frame=[0.0, 200.0, 402.0, 300.0])
        mid = [S(ten[:6], 200, 50, box), S(ten[6:12], 200, 50, box)]
        self.assertFalse(vf.short_list(mid[0], mid, "box"))
        self.assertTrue(vf.short_list(S(ten[:2], 200, 50, box), mid, "box"))
        # 화면 절반보다 큰 카드가 아래에 걸침
        self.assertFalse(vf.short_list(S(ten[:2], 100, 500), [S(ten[:2], 100, 500), S(ten[1:3], 40, 500)]))

    def test_shift_tells_scroll_from_skip(self):
        S, rows = self.screen, [f"r{i}" for i in range(40)]
        top = dict(el("맨 위로"), frame=[300.0, 700.0, 80.0, 40.0])
        self.assertEqual(vf.shift(S(rows), S(rows, -200, 50, top)), -300)  # 화면 밖 줄까지 모두 나오는 화면에 버튼이 뜸
        self.assertIsNone(vf.shift(S(rows[:14]), S(rows[20:34])))
        last, prev = S(rows[26:40]), S(rows[14:28])
        self.assertTrue(vf.in_place([prev, last], S(["방금" if r == "r30" else r for r in rows[26:40]])))
        self.assertFalse(vf.in_place([prev, S(rows[10:12], 100, 300)], S(rows[20:22], 100, 300)))
        self.assertFalse(vf.in_place([prev], last))

    def test_stride_follows_small_list(self):
        small = dict(el(id="list", type="ScrollArea"), frame=[0.0, 100.0, 400.0, 200.0])
        self.assertEqual(vf.Session.stride("down", "list", [APP, small]), 0.4)
        self.assertEqual(vf.Session.stride("down", None, [APP, small]), 0.5)
        self.assertEqual([vf.Session.stride("down", x, [APP, small], True) for x in ("list", None)], [0.32000000000000006, 0.3])


class Code(Base):
    def git(self, *a):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("old")
        self.git("add", ".")
        self.git("commit", "-qm", "1")

    def test_worktree_leaves_working_copy_alone_and_is_removed(self):
        run = Path(self.cli("rundir", "o/r")[1].strip())
        self.assertEqual(self.cli("code", run, f"--repo={self.repo}", "--base=main")[0], 2)  # 바뀐 것이 없다
        (self.repo / "a.txt").write_text("new")
        rc, _, err = self.cli("code", run, f"--repo={self.repo}", "--base=main")
        self.assertEqual(rc, 0, err)
        self.assertEqual((run / "before-src/a.txt").read_text(), "old")
        self.assertEqual((self.repo / "a.txt").read_text(), "new")
        self.assertEqual(self.cli("code", run, f"--repo={self.repo}", "--new")[0], 2)  # 꺼낸 기록을 덮어쓰지 않는다
        self.assertEqual(self.cli("finish", run)[0], 0)
        self.assertNotIn("before-src", vf.git(self.repo, "worktree", "list"))

    def test_code_changed_after_build_is_not_a_pass(self):
        run = self.ready(FakeApp(BUG), FakeApp(GOOD), [claim()])
        (self.repo / "a.txt").write_text("new")
        self.assertEqual(self.cli("code", run, f"--repo={self.repo}", "--base=main")[0], 0)
        self.assertEqual(self.cli("app", run, "after", self.make_app("built", "after"))[0], 0)
        self.assertEqual(self.cli("run", run)[0], 0)
        self.assertEqual(self.cli("verdict", run)[0], 0)
        (self.repo / "a.txt").write_text("newer")
        rc, out, _ = self.cli("verdict", run)
        self.assertEqual((rc, "확인한 코드와 다름" in out, "모두 확인됨" in out), (3, True, False))
        self.cli("finish", run)
        self.assertEqual(self.cli("code", run, f"--repo={self.repo}", "--base=main")[0], 0)  # 기록만 새로 해도 통과가 되지 않는다
        self.assertEqual(self.cli("verdict", run)[0], 3)

    def test_finish_keeps_other_worktrees_and_cleans_interrupted_one(self):
        away = self.root / "away"
        self.git("worktree", "add", "--detach", str(away))
        away.rename(self.root / "unplugged")
        (self.repo / "a.txt").write_text("new")
        run, real = Path(self.cli("rundir", "o/r")[1].strip()), dr.run_cmd

        def slow(cmd, timeout=0, check=True):
            cp = real(cmd, timeout=timeout, check=check)
            if "add" in cmd:
                raise vf.DRError("시간 초과")
            return cp
        with mock.patch.object(dr, "run_cmd", slow):
            self.assertEqual(self.cli("code", run, f"--repo={self.repo}", "--base=main")[0], 1)
        self.assertEqual(self.cli("finish", run)[0], 0)
        left = vf.git(self.repo, "worktree", "list")
        self.assertEqual(("before-src" in left, "away" in left), (False, True))

    def test_hash_reads_other_encodings_and_submodules(self):
        (self.repo / "a.txt").write_bytes("한글".encode("cp949"))
        vf.code_hash(self.repo)
        sub = self.root / "sub"
        subprocess.run(["git", "clone", "-q", str(self.repo), str(sub)], check=True, capture_output=True)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "lib")
        (self.repo / "lib/a.txt").write_text("1")
        one = vf.code_hash(self.repo)
        (self.repo / "lib/a.txt").write_text("2")
        self.assertNotEqual(one, vf.code_hash(self.repo))

    def test_hash_sees_untracked_and_edits(self):
        seen = {vf.code_hash(self.repo)}
        (self.repo / "new.txt").write_text("1")
        seen.add(vf.code_hash(self.repo))
        (self.repo / "new.txt").write_text("2")
        seen.add(vf.code_hash(self.repo))
        (self.repo / "a.txt").write_text("x")
        seen.add(vf.code_hash(self.repo))
        self.assertEqual(len(seen), 4)


class Rules(unittest.TestCase):
    def test_only_two_ways_to_pass_when_comparing(self):
        """판정표 전체를 훑는다. 통과는 증상→기대(고친 것)와 기대→기대(주변 동작)뿐이다."""
        outcomes = list(vf.OUTCOME_KO)
        for kind, b, a in itertools.product(("fix", "around"), outcomes, outcomes):
            if kind == "around" and b == "symptom":
                continue  # 주변 동작에는 증상이 없다(check_scenario가 막는다)
            level, text = vf.verdict_of({"kind": kind}, "fix", b, a)
            want = (b, a) == (("symptom", "expected") if kind == "fix" else ("expected", "expected"))
            self.assertEqual(level == vf.OK, want, (kind, b, a, text))
        for mode, a in itertools.product(("new", "no-before"), outcomes):
            level, _ = vf.verdict_of({}, mode, None, a)
            self.assertEqual(level == vf.OK, mode == "new" and a == "expected")

    def test_table(self):
        for b, a, want in (("symptom", "symptom", "안 고쳐짐"), ("expected", "expected", "재현 안 됨"), ("expected", "crashed", "새로 깨짐"),
                           ("symptom", "neither", "다른 문제"), ("neither", "expected", "확인 못 함"), ("symptom", "flaky", "확인 못 함"),
                           ("flaky", "expected", "확인 못 함"), ("symptom", "blocked", "확인 못 함")):
            self.assertIn(want, vf.verdict_of({}, "fix", b, a)[1])

    def test_overall_is_worst(self):
        self.assertEqual(vf.overall(["ok", "warn", "fail"]), "fail")
        self.assertEqual(vf.overall(["ok", "warn"]), "warn")
        self.assertEqual(vf.overall(["ok"]), "ok")

    def test_different_attempts_are_flaky(self):
        def res(v):
            return {"state": "done", "step": 0, "symptom": [{"value": v}], "expected": [{"value": not v}]}
        self.assertEqual(vf.side_outcome(CLAIM, [res(True), res(False)]), "flaky")
        self.assertEqual(vf.side_outcome(CLAIM, [res(True), res(True)]), "symptom")
        self.assertEqual(vf.classify(CLAIM, {"state": "done", "step": 0, "symptom": [{"value": None}], "expected": [{"value": True}]}), "unknown")

    def test_judge_unknown_when_list_never_ends(self):
        page = [el("a", id="a")]
        self.assertIsNone(vf.judge({"absent": "x"}, [page], False)[0])
        self.assertIsNone(vf.judge({"exists": "x"}, [page], False)[0])
        self.assertTrue(vf.judge({"exists": "a"}, [page], False)[0])
        self.assertFalse(vf.judge({"absent": "a"}, [page], False)[0])

    def test_judge_value_count_enabled(self):
        p = [[el("n", id="n", value="3"), el("b", type="Button", enabled=False)]]
        self.assertTrue(vf.judge({"value": {"id": "n"}, "equals": "3"}, p, True)[0])
        self.assertFalse(vf.judge({"value": {"id": "n"}, "equals": "4"}, p, True)[0])
        self.assertTrue(vf.judge({"enabled": "b", "equals": False}, p, True)[0])
        rows = [[el(str(i), id="row") for i in r] for r in ((1, 2), (2, 3))]
        self.assertTrue(vf.judge({"count": {"id": "row"}, "equals": 3}, rows, True)[0])
        self.assertIsNone(vf.judge({"count": {"id": "row"}, "equals": 2}, [[el("s", id="row")] * 2, [el("s", id="row")]], True)[0])

    def test_scenario_errors(self):
        vf.check_scenario({"claims": [claim()]})
        for broken in (claim(on_screen=None), claim(expected=[]), claim(expected=None), claim(symptom=[]), claim(id="../x"), claim(steps=[{"sleep": 3}]),
                       claim(steps=[{"tap": {"id": "a", "label": "b"}}]), claim(steps=[{"tap": "a", "wait": "b"}]), claim(typo=1),
                       claim(expected=[{"value": "a"}]), claim(expected=[{"count": "a", "equals": True}]), claim(expected=[{"alive": False}]),
                       claim(symptom=[{"alive": False}, {"exists": "a"}]), claim(symptom=CLAIM["expected"]), claim(kind="around"), claim(crash_at=5),
                       claim(expected=[{"absent": "a", "exists": "b"}]), claim(scroll_inside=[]), claim(scroll_inside=["a", "a"]), claim(scroll_inside=3)):
            with self.assertRaises(vf.DRError, msg=str(broken)) as e:
                vf.check_scenario({"claims": [broken]})
            self.assertEqual(e.exception.code, 2)
        with self.assertRaises(vf.DRError):
            vf.check_scenario({"claims": [claim(), claim(id="c1")]})
        with self.assertRaises(vf.DRError):
            vf.need_symptom({"claims": [claim(symptom=None)]}, "fix")


if __name__ == "__main__":
    unittest.main()
