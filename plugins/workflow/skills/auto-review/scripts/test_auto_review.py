#!/usr/bin/env python3
"""auto_review.py 동작 테스트. gh·claude는 가짜로 바꿔 네트워크·Claude 사용 없이 돈다.

실행: python3 -m unittest discover -s plugins/workflow/skills/auto-review/scripts -v
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_review as ar  # noqa: E402

REPO = "octo/app"
T0 = dt.datetime(2026, 12, 15, 0, 0, 0, tzinfo=dt.timezone.utc)


class Clock:
    def __init__(self, t: dt.datetime):
        self.t = t

    def __call__(self) -> dt.datetime:
        return self.t

    def advance(self, minutes: int) -> None:
        self.t += dt.timedelta(minutes=minutes)


class FakeGitHub:
    def __init__(self):
        self.prs: list[dict] = []
        self.comments: list[dict] = []
        self.reactions_by: dict[int, list[dict]] = {}
        self.added: list[tuple[int, str]] = []
        self.deleted: list[tuple[int, int]] = []
        self.replies: list[tuple[int, str]] = []
        self.next_reaction = 1000

        self.closed: set[int] = set()
        self.pull_error = False
        self.marked: dict[int, int] = {}  # PR 설명의 👀
        self.mark_error = False

    def me(self):
        return "me"

    def pull(self, repo, n, strict=False):
        if strict and self.pull_error:
            raise ar.GhError("gh api: HTTP 502")
        if n in self.closed:
            return None
        return next((p for p in self.prs if p["number"] == n), None) or pr(n, head=f"h{n}")

    def open_prs(self, repo):
        return list(self.prs)

    def comments_since(self, repo, since):
        return [c for c in self.comments if c["updated_at"] >= since]

    def reactions(self, repo, cid):
        return self.reactions_by.get(cid, [])

    def add_reaction(self, repo, cid, content):
        self.next_reaction += 1
        self.added.append((cid, content))
        self.reactions_by.setdefault(cid, []).append({"content": content, "user": {"login": "me"}})
        return self.next_reaction

    def delete_reaction(self, repo, cid, rid):
        self.deleted.append((cid, rid))

    def add_pr_reaction(self, repo, n, content):
        if self.mark_error:
            raise ar.GhError("gh api: HTTP 403")
        if n in self.marked:
            return None
        self.next_reaction += 1
        self.marked[n] = self.next_reaction
        return self.next_reaction

    def delete_pr_reaction(self, repo, n, rid):
        if self.mark_error:
            raise ar.GhError("gh api: HTTP 502")
        if self.marked.get(n) != rid:
            raise ar.GhError("gh api: HTTP 404")
        del self.marked[n]

    def reply(self, repo, number, body):
        self.replies.append((number, body))


def pr(n=1, head="h1", draft=False, created=T0 + dt.timedelta(minutes=1), bot=False,
       base="develop"):
    return {"number": n, "url": f"https://github.com/{REPO}/pull/{n}", "isDraft": draft,
            "headRefOid": head, "baseRefName": base, "createdAt": ar.iso(created),
            "author": {"login": "alice", "is_bot": bot}}


_cid = [100]


def comment(n=1, body="/auto-review", login="alice", assoc="COLLABORATOR", at=None, edited=False,
            utype="User"):
    _cid[0] += 1
    at = at or T0 + dt.timedelta(minutes=2)
    return {"id": _cid[0], "html_url": f"https://github.com/{REPO}/pull/{n}#issuecomment-{_cid[0]}",
            "issue_url": f"https://api.github.com/repos/{REPO}/issues/{n}", "body": body,
            "created_at": ar.iso(at),
            "updated_at": ar.iso(at + dt.timedelta(minutes=1) if edited else at),
            "author_association": assoc, "user": {"login": login, "type": utype}}


POSTED = json.dumps({"type": "result", "is_error": False,
                     "result": "...\n무인 실행: 게시함(COMMENT, 코멘트 2)"})
STOPPED = json.dumps({"type": "result", "is_error": False,
                      "result": "무인 실행: 중단(Step 10.3: head가 바뀜)"})


class Harness:
    def __init__(self, tmp: Path, cfg_over: dict | None = None, outputs=None):
        self.cfg = ar.merge(ar.DEFAULT_CONFIG, cfg_over or {})
        self.cfg["repos"] = [REPO]
        self.state: dict = {}
        self.gh = FakeGitHub()
        self.clock = Clock(T0)
        self.calls: list[list[str]] = []
        self.outputs = list(outputs or [])
        self.logs: list[str] = []
        self.tmp = tmp

    def claude(self, cmd, cwd, timeout):
        self.calls.append(cmd)
        return 0, (self.outputs.pop(0) if self.outputs else POSTED)

    def run(self, dry_run=False):
        app = ar.AutoReview(self.cfg, self.state, self.gh, self.logs.append, dry_run=dry_run,
                            claude_runner=self.claude, clock=self.clock, home_dir=self.tmp)
        app.run()
        return app

    def prompt(self, i=-1):
        return self.calls[i][2]


class BaseCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def harness(self, **kw):
        h = Harness(self.tmp, **kw)
        h.run()  # 첫 조회: 저장소 기준 시각만 남김
        return h


class InitialReviewTest(BaseCase):
    def test_first_run_only_records_baseline(self):
        h = Harness(self.tmp)
        h.gh.prs = [pr(created=T0 - dt.timedelta(days=1))]
        h.run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.state["repos"][REPO]["added_at"], ar.iso(T0))

    def test_new_ready_pr_reviewed_once_after_settle(self):
        h = self.harness()
        h.gh.prs = [pr()]
        h.clock.advance(1)
        h.run()
        self.assertEqual(h.calls, [], "push가 멈춘 지 settle_min이 지나기 전에는 리뷰하지 않음")
        h.clock.advance(5)
        h.run()
        self.assertEqual(len(h.calls), 1)
        self.assertIn(f"/workflow:pr-review https://github.com/{REPO}/pull/1 --unattended", h.prompt())
        self.assertIn("--no-codex", h.prompt())
        self.assertNotIn("--full", h.prompt())
        cmd = h.calls[0]
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertTrue(h.state["repos"][REPO]["prs"]["1"]["reviewed"])
        h.gh.prs = [pr(head="h2")]  # 새 커밋이 와도 다시 리뷰하지 않음
        h.clock.advance(30)
        h.run()
        self.assertEqual(len(h.calls), 1)

    def test_skips_draft_old_and_bot_prs(self):
        h = self.harness()
        h.gh.prs = [pr(1, draft=True), pr(2, created=T0 - dt.timedelta(hours=1)), pr(3, bot=True)]
        h.run()
        h.clock.advance(10)
        h.run()
        self.assertEqual(h.calls, [])

    def test_draft_to_ready_reviewed(self):
        h = self.harness()
        h.gh.prs = [pr(draft=True)]
        h.clock.advance(10)
        h.run()
        self.assertEqual(h.calls, [])
        h.gh.prs = [pr(draft=False)]
        h.clock.advance(5)
        h.run()
        self.assertEqual(len(h.calls), 1)

    def test_gives_up_after_max_attempts(self):
        h = self.harness(outputs=[STOPPED] * 5)
        h.gh.prs = [pr()]
        h.run()  # 처음 봄
        h.clock.advance(10)
        for _ in range(4):
            h.run()
        self.assertEqual(len(h.calls), 3)
        self.assertTrue(h.state["repos"][REPO]["prs"]["1"]["gave_up"])

    def test_daily_limit_defers_initial(self):
        h = self.harness(cfg_over={"limits": {"daily_reviews": 1}})
        h.gh.prs = [pr(1), pr(2)]
        h.run()  # 처음 봄
        h.clock.advance(10)
        h.run()
        self.assertEqual(len(h.calls), 1)
        self.assertFalse(h.state["repos"][REPO]["prs"].get("2", {}).get("reviewed", False))

    def test_no_daily_limit_by_default(self):
        self.assertIsNone(ar.DEFAULT_CONFIG["limits"]["daily_reviews"])
        h = self.harness()
        h.gh.prs = [pr(n) for n in range(1, 16)]
        h.run()  # 처음 봄
        h.clock.advance(10)
        h.run()
        self.assertEqual(len(h.calls), 15)

    def test_since_sets_baseline_for_new_repo(self):
        h = Harness(self.tmp)
        h.gh.prs = [pr(created=T0 - dt.timedelta(hours=2))]
        app = ar.AutoReview(h.cfg, h.state, h.gh, h.logs.append, dry_run=True, claude_runner=h.claude,
                            clock=h.clock, home_dir=self.tmp, since=ar.iso(T0 - dt.timedelta(hours=3)))
        app.run()
        self.assertEqual(h.state["repos"][REPO]["added_at"], ar.iso(T0 - dt.timedelta(hours=3)))

    def test_dry_run_calls_nothing(self):
        h = self.harness()
        h.gh.prs = [pr()]
        h.run()
        h.clock.advance(10)
        h.run(dry_run=True)
        self.assertEqual(h.calls, [])


class CommentTriggerTest(BaseCase):
    def setUp(self):
        super().setUp()
        # 첫 리뷰는 꺼서 코멘트 요청만 본다
        self.h = self.harness(cfg_over={"initial_review": {"enabled": False}})
        self.h.gh.prs = [pr()]

    def test_authorized_comment_runs_review_and_marks_rocket(self):
        c = comment()
        self.h.gh.comments = [c]
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertEqual(self.h.gh.added, [(c["id"], "eyes"), (c["id"], "rocket")])
        self.assertEqual(len(self.h.gh.deleted), 1)
        self.assertEqual(self.h.gh.replies, [])
        self.h.run()  # 같은 코멘트를 다시 처리하지 않음
        self.assertEqual(len(self.h.calls), 1)

    def test_full_and_options_passed(self):
        self.h.gh.comments = [comment(body="/auto-review full --focus=security --no-suggest\n설명")]
        self.h.run()
        p = self.h.prompt()
        self.assertIn("--unattended --full", p)
        self.assertIn("--focus=security", p)
        self.assertIn("--no-suggest", p)
        self.assertNotIn(" full", p.replace("--full", ""))

    def test_ignored_comments(self):
        self.h.gh.comments = [
            comment(login="stranger", assoc="CONTRIBUTOR"),
            comment(assoc="NONE", login="x"),
            comment(edited=True),
            comment(utype="Bot", login="ci[bot]"),
            comment(body="리뷰 부탁해요 /auto-review"),
            comment(body=f"/auto-review\n{ar.MARKER}"),
            comment(body="/auto-reviewx"),
        ]
        self.h.run()
        self.assertEqual(self.h.calls, [])
        self.assertEqual(self.h.gh.added, [])
        self.assertEqual(self.h.gh.replies, [])

    def test_me_and_allowed_users_authorized(self):
        self.h.cfg["comment_trigger"]["allow_association"] = []
        self.h.cfg["comment_trigger"]["allowed_users"] = ["bob"]
        self.h.gh.prs = [pr(1), pr(2)]
        self.h.gh.comments = [comment(1, login="me", assoc="NONE"), comment(2, login="bob", assoc="NONE"),
                              comment(2, login="carol", assoc="OWNER")]
        self.h.run()
        self.assertEqual(len(self.h.calls), 2)

    def test_invalid_option_rejected_with_reply(self):
        c = comment(body="/auto-review --approve")
        self.h.gh.comments = [c]
        self.h.run()
        self.assertEqual(self.h.calls, [])
        self.assertEqual(self.h.gh.added, [(c["id"], "confused")])
        self.assertIn("--approve", self.h.gh.replies[0][1])
        self.assertTrue(self.h.gh.replies[0][1].startswith(ar.MARKER))

    def test_closed_pr_rejected(self):
        self.h.gh.closed.add(9)
        self.h.gh.comments = [comment(n=9)]
        self.h.run()
        self.assertEqual(self.h.calls, [])
        self.assertIn("닫혔거나", self.h.gh.replies[0][1])

    def test_no_new_commits_then_full_allowed(self):
        self.h.gh.comments = [comment()]
        self.h.run()
        self.h.clock.advance(30)
        self.h.gh.comments.append(comment(at=self.h.clock.t))
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertIn("새 커밋이 없습니다", self.h.gh.replies[-1][1])
        self.h.gh.comments.append(comment(body="/auto-review full", at=self.h.clock.t))
        self.h.run()
        self.assertEqual(len(self.h.calls), 2)

    def test_cooldown(self):
        self.h.gh.comments = [comment()]
        self.h.run()
        self.h.gh.prs = [pr(head="h2")]
        self.h.clock.advance(3)
        self.h.gh.comments.append(comment(at=self.h.clock.t))
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertIn("10분에 한 번", self.h.gh.replies[-1][1])

    def test_daily_limit_rejects_comment(self):
        self.h.cfg["limits"]["daily_reviews"] = 0
        self.h.gh.comments = [comment()]
        self.h.run()
        self.assertEqual(self.h.calls, [])
        self.assertIn("꺼 두었습니다", self.h.gh.replies[-1][1])
        self.h.cfg["limits"]["daily_reviews"] = 1
        self.h.state["daily"]["count"] = 1
        self.h.gh.comments.append(comment())
        self.h.run()
        self.assertEqual(self.h.calls, [])
        self.assertIn("한도(1회)", self.h.gh.replies[-1][1])

    def test_duplicate_requests_coalesced(self):
        c1, c2 = comment(), comment()
        self.h.gh.comments = [c1, c2]
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertIn((c1["id"], "rocket"), self.h.gh.added)
        self.assertIn((c2["id"], "rocket"), self.h.gh.added)

    def test_already_reacted_skipped(self):
        c = comment()
        self.h.gh.reactions_by[c["id"]] = [{"content": "rocket", "user": {"login": "me"}}]
        self.h.gh.comments = [c]
        self.h.run()
        self.assertEqual(self.h.calls, [])

    def test_failure_reports_reason(self):
        self.h.outputs = [STOPPED]
        c = comment()
        self.h.gh.comments = [c]
        self.h.run()
        self.assertIn((c["id"], "confused"), self.h.gh.added)
        self.assertIn("pr-review가 중단함(Step 10.3)", self.h.gh.replies[-1][1])
        self.assertNotIn("head가 바뀜", self.h.gh.replies[-1][1], "사유 원문은 로컬 로그에만")

    def test_comment_beats_initial_in_same_tick(self):
        self.h.cfg["initial_review"]["enabled"] = True
        self.h.clock.advance(10)
        self.h.gh.comments = [comment(at=self.h.clock.t, body="/auto-review --mode=strict")]
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertIn("--mode=strict", self.h.prompt())


class ReviewFixesTest(BaseCase):
    """PR #68 리뷰 반영: 남은 요청 이어 처리·공개 사유·목록 밖 PR·요청 합치기·Codex 도구."""

    def setUp(self):
        super().setUp()
        self.h = self.harness(cfg_over={"initial_review": {"enabled": False}})
        self.h.gh.prs = [pr(1), pr(2)]

    def test_pending_survives_crash_and_resumes(self):
        c1, c2 = comment(1), comment(2)
        self.h.gh.comments = [c1, c2]
        calls = []

        def crash_on_second(cmd, cwd, timeout):
            calls.append(cmd)
            if len(calls) == 2:
                raise KeyboardInterrupt  # 처리 중 프로세스가 끝남
            return 0, POSTED

        self.h.claude = crash_on_second
        with self.assertRaises(KeyboardInterrupt):
            self.h.run()
        saved = json.loads((self.tmp / "state.json").read_text())
        self.assertEqual([j["number"] for j in saved["pending"]], [2])
        # 다음 실행: 새 코멘트가 없어도 남은 요청을 처리한다
        self.h.state = saved
        self.h.claude = Harness.claude.__get__(self.h)
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertIn("/pull/2 ", self.h.prompt() + " ")
        self.assertEqual(self.h.state["pending"], [])
        self.assertIn((c2["id"], "rocket"), self.h.gh.added)

    def test_eyes_only_is_not_done(self):
        c = comment()
        self.h.gh.reactions_by[c["id"]] = [{"content": "eyes", "user": {"login": "me"}}]
        self.h.gh.comments = [c]
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)

    def test_failure_reply_hides_raw_output(self):
        self.h.outputs = [json.dumps({"is_error": True, "result": "auth failed at /Users/me/.config/gh"})]
        self.h.gh.comments = [comment(1), comment(2)]  # 2번이 성공하므로 1번은 그 PR의 실패
        self.h.run()
        reply = self.h.gh.replies[-1][1]
        self.assertNotIn("/Users/me", reply)
        self.assertIn("claude 실행 오류", reply)
        self.assertIn(".log", reply)

    def test_pr_outside_list_checked_individually(self):
        self.h.gh.comments = [comment(n=500)]
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertIn("/pull/500", self.h.prompt())

    def test_merge_keeps_full_and_eyes(self):
        c1, c2 = comment(), comment(body="/auto-review full")
        self.h.gh.comments = [c1, c2]
        self.h.run()
        self.assertEqual(len(self.h.calls), 1)
        self.assertIn("--full", self.h.prompt())
        self.assertEqual(len(self.h.gh.deleted), 2, "두 코멘트의 👀를 모두 지움")

    def test_codex_tools_added_only_when_enabled(self):
        self.h.gh.comments = [comment()]
        self.h.run()
        tools = self.h.calls[-1][self.h.calls[-1].index("--allowedTools") + 1]
        self.assertNotIn("codex", tools)
        self.h.cfg["review"]["codex"] = True
        self.h.clock.advance(30)
        self.h.gh.comments.append(comment(body="/auto-review full", at=self.h.clock.t))
        self.h.run()
        cmd = self.h.calls[-1]
        self.assertNotIn("--no-codex", cmd[2])
        self.assertIn("Bash(codex login status)", cmd[cmd.index("--allowedTools") + 1])


LIMIT_HIT = json.dumps({"is_error": True, "result": "usage limit reached"})


class UnavailableTest(BaseCase):
    """Claude를 쓸 수 없는 동안(사용량 한도 등) 대기 중인 PR을 포기하지 않는다."""

    def ready(self, n, **kw):
        h = self.harness(**kw)
        h.gh.prs = [pr(i) for i in range(1, n + 1)]
        h.run()
        h.clock.advance(10)
        return h

    def prs(self, h):
        return h.state["repos"][REPO]["prs"]

    def test_outage_pauses_then_resumes_without_giving_up(self):
        h = self.ready(5, outputs=[LIMIT_HIT] * 6)
        h.run()
        self.assertEqual(len(h.calls), 2, "두 번 연속이면 남은 대기열을 두고 쉼")
        h.clock.advance(5)
        h.run()
        self.assertEqual(len(h.calls), 2, "쉬는 동안 부르지 않음")
        h.clock.advance(30)
        h.run()
        self.assertEqual(len(h.calls), 4)
        h.clock.advance(35)
        h.run()
        self.assertEqual(len(h.calls), 4, "두 번째는 60분 쉼")
        h.clock.advance(30)
        h.run()
        h.clock.advance(121)
        h.run()
        self.assertTrue(all(p.get("reviewed") and not p.get("gave_up") for p in self.prs(h).values()))
        self.assertEqual(len(self.prs(h)), 5)
        self.assertNotIn("pause", h.state)

    def test_error_on_one_pr_counts_as_its_failure(self):
        h = self.ready(2)
        h.claude = lambda cmd, cwd, t: (h.calls.append(cmd), (1, LIMIT_HIT) if "/pull/1 " in cmd[2] else (0, POSTED))[1]
        h.run()
        self.assertEqual(self.prs(h)["1"]["attempts"], 1)
        self.assertTrue(self.prs(h)["2"]["reviewed"])
        self.assertNotIn("pause", h.state)

    def test_lone_pr_survives_outage_but_not_forever(self):
        h = self.ready(1, outputs=[LIMIT_HIT] * 50)
        for _ in range(ar.MAX_UNAVAILABLE - 1):
            h.run()
            h.clock.advance(ar.PAUSE_MAX_MIN + 1)
        self.assertNotIn("gave_up", self.prs(h)["1"])
        h.run()
        self.assertTrue(self.prs(h)["1"]["gave_up"])

    def test_comment_request_waits_instead_of_failing(self):
        h = self.harness(cfg_over={"initial_review": {"enabled": False}}, outputs=[LIMIT_HIT])
        h.gh.prs = [pr()]
        c = comment()
        h.gh.comments = [c]
        h.run()
        self.assertEqual(h.gh.replies, [])
        self.assertEqual(len(h.state["pending"]), 1)
        h.gh.prs = [pr(head="new")]
        h.clock.advance(31)
        h.run()
        self.assertIn((c["id"], "rocket"), h.gh.added)
        self.assertEqual(h.state["pending"], [])
        self.assertEqual(self.prs(h)["1"]["reviewed_head"], "new")

    def test_now_ignores_pause(self):
        h = self.ready(1, outputs=[LIMIT_HIT])
        h.run()
        ar.AutoReview(h.cfg, h.state, h.gh, h.logs.append, claude_runner=h.claude, clock=h.clock,
                      home_dir=self.tmp, ignore_pause=True).run()
        self.assertTrue(self.prs(h)["1"]["reviewed"])

    def test_missing_claude_binary_is_unavailable(self):
        self.assertTrue(ar.AutoReview.unavailable(127, ar.AutoReview.judge(127, "없음")[2]))
        self.assertFalse(ar.AutoReview.unavailable(124, ar.AutoReview.judge(124, "")[2]))
        self.assertFalse(ar.AutoReview.unavailable(0, ar.AutoReview.judge(0, STOPPED)[2]))

    def test_long_queue_continues_next_run(self):
        h = self.ready(5)

        def slow(cmd, cwd, timeout):
            h.calls.append(cmd)
            h.clock.advance(20)
            return 0, POSTED

        h.claude = slow
        h.run()
        self.assertEqual(len(h.calls), 2, "30분이 지나면 새 리뷰를 시작하지 않음")
        h.run()
        h.run()
        self.assertEqual(len(h.calls), 5)

    def test_limit_can_be_changed_with_existing_state(self):
        h = self.ready(3, cfg_over={"limits": {"daily_reviews": 0}})
        h.run()
        self.assertEqual(h.calls, [], "0이면 첫 리뷰도 하지 않음")
        h.state["daily"]["count"] = 10
        h.cfg["limits"]["daily_reviews"] = None
        h.run()
        self.assertEqual(len(h.calls), 3)
        self.assertEqual(h.state["daily"]["count"], 13)


class RecheckBeforeReviewTest(BaseCase):
    """대기하는 동안 바뀐 PR 상태를 리뷰 직전에 다시 본다."""

    def ready(self):
        h = self.harness()
        h.gh.prs = [pr(1), pr(2, head="h2")]
        h.run()
        h.clock.advance(10)
        return h

    def test_pr_merged_while_waiting_is_not_reviewed(self):
        h = self.ready()

        def claude(cmd, cwd, timeout):
            h.calls.append(cmd)
            h.gh.closed.add(2)  # 1번을 리뷰하는 동안 2번이 병합됨
            return 0, POSTED

        h.claude = claude
        h.run()
        self.assertEqual(len(h.calls), 1)
        self.assertTrue(any("#2" in line and "병합" in line for line in h.logs))
        self.assertEqual(h.gh.replies, [], "첫 리뷰는 답글 없이 건너뜀")
        self.assertEqual(h.state["daily"]["count"], 1)

    def test_comment_request_on_merged_pr_gets_reason(self):
        h = self.ready()
        c = comment()
        h.state["pending"] = [{"kind": "comment", "repo": REPO, "number": 1, "comments": [c["id"]], "head": "h1",
                               "url": f"https://github.com/{REPO}/pull/1", "options": [], "eyes": {}}]
        h.gh.prs, h.gh.closed = [], {1}
        h.run()
        self.assertEqual(h.calls, [])
        self.assertIn("병합된 PR", h.gh.replies[-1][1])
        self.assertEqual(h.state["pending"], [])

    def test_lookup_error_defers_and_keeps_request(self):
        h = self.ready()
        c = comment(at=h.clock.t)
        h.gh.comments, h.gh.pull_error = [c], True
        h.run()
        self.assertEqual((h.calls, h.gh.replies), ([], []))
        self.assertEqual(len(h.state["pending"]), 1)
        h.gh.pull_error = False
        h.run()
        self.assertEqual(len(h.calls), 2)
        self.assertIn((c["id"], "rocket"), h.gh.added)

    def test_new_push_while_waiting_updates_head(self):
        h = self.ready()

        def claude(cmd, cwd, timeout):
            h.calls.append(cmd)
            h.gh.prs = [pr(1), pr(2, head="h2b")]
            return 0, POSTED

        h.claude = claude
        h.run()
        self.assertEqual(h.state["repos"][REPO]["prs"]["2"]["reviewed_head"], "h2b")

    def test_strict_pull_raises_only_on_real_errors(self):
        gh = ar.GitHub()
        for msg, strict, raises in (("HTTP 404", True, False), ("HTTP 502", True, True), ("HTTP 502", False, False)):
            def fail(args, m=msg):
                raise ar.GhError(m)
            gh._run = fail
            if raises:
                with self.assertRaises(ar.GhError):
                    gh.pull(REPO, 1, strict=strict)
            else:
                self.assertIsNone(gh.pull(REPO, 1, strict=strict))


class ReviewingMarkTest(BaseCase):
    """리뷰하는 동안만 PR 설명에 👀를 단다."""

    def ready(self, during=None, outputs=None):
        h = self.harness(outputs=outputs)
        h.gh.prs = [pr()]
        h.run()
        h.clock.advance(10)
        h.seen = []
        plain = h.claude

        def claude(cmd, cwd, timeout):
            h.seen.append(dict(h.gh.marked))
            if during:
                during(h)
            return plain(cmd, cwd, timeout)

        h.claude = claude
        return h

    def test_marked_only_while_reviewing(self):
        for outputs in ([POSTED], [STOPPED], [LIMIT_HIT]):
            h = self.ready(outputs=outputs)
            self.assertEqual(h.gh.marked, {}, "기다리는 동안에는 달지 않음")
            h.run()
            self.assertEqual([list(s) for s in h.seen], [[1]])
            self.assertEqual((h.gh.marked, h.state["marks"]), ({}, []))

    def test_dry_run_does_not_mark(self):
        h = self.ready()
        h.state["marks"] = [{"repo": REPO, "number": 1, "id": 5}]
        h.gh.marked = {1: 5}
        h.run(dry_run=True)
        self.assertEqual(h.gh.marked, {1: 5})

    def test_own_existing_reaction_is_kept(self):
        h = self.ready()
        h.gh.marked = {1: 7}
        h.run()
        self.assertEqual((len(h.calls), h.gh.marked), (1, {1: 7}))

    def test_mark_failure_does_not_stop_review(self):
        h = self.ready()
        h.gh.mark_error = True
        h.run()
        self.assertEqual(len(h.calls), 1)
        self.assertTrue(h.state["repos"][REPO]["prs"]["1"]["reviewed"])

    def test_left_mark_cleared_by_next_run(self):
        h = self.ready(during=lambda h: setattr(h.gh, "mark_error", True))
        h.run()
        saved = json.loads((self.tmp / "state.json").read_text())
        self.assertEqual(len(saved["marks"]), 1, "지우지 못한 표시는 기록에 남음")
        h.gh.mark_error = False
        h.run()
        self.assertEqual((h.gh.marked, h.state["marks"]), ({}, []))

    def test_mark_saved_before_review_and_404_dropped(self):
        def during(h):
            h.saved = json.loads((self.tmp / "state.json").read_text())["marks"]
            h.gh.marked.clear()  # 사람이 먼저 지움

        h = self.ready(during=during)
        h.run()
        self.assertEqual(len(h.saved), 1)
        self.assertEqual(h.state["marks"], [])

    def test_only_new_reaction_returns_id(self):
        gh = ar.GitHub()
        for status, want in (("201 Created", 42), ("200 OK", None)):
            gh._run = lambda args, s=status: f"HTTP/2.0 {s}\r\nContent-Type: application/json\r\n\r\n42\n"
            self.assertEqual(gh.add_pr_reaction(REPO, 1, "eyes"), want)


class SkipBaseBranchTest(BaseCase):
    def ready(self, skip, prs):
        h = self.harness(cfg_over={"initial_review": {"skip_base_branches": skip}})
        h.gh.prs = prs
        h.run()
        h.clock.advance(10)
        return h

    def test_only_excluded_base_is_skipped(self):
        h = self.ready(["main", "release/*"], [pr(1, base="main"), pr(2, base="develop"),
                                                pr(3, base="release/1.0"), pr(4, base="main-next")])
        h.run()
        self.assertEqual(sorted(c[2].split("/pull/")[1].split()[0] for c in h.calls), ["2", "4"])

    def test_repo_scoped_entry(self):
        cfg = ar.merge(ar.DEFAULT_CONFIG, {"initial_review": {"skip_base_branches": ["octo/app:main"]}})
        self.assertTrue(ar.skips_base(cfg, "Octo/App", "main"))
        self.assertFalse(ar.skips_base(cfg, "octo/web", "main"))
        self.assertFalse(ar.skips_base(cfg, "octo/app", "develop"))
        self.assertFalse(ar.skips_base(ar.DEFAULT_CONFIG, "octo/app", "main"), "기본은 제외 없음")

    def test_comment_request_still_reviews(self):
        h = self.ready(["main"], [pr(base="main")])
        h.gh.comments = [comment(at=h.clock.t)]
        h.run()
        self.assertEqual(len(h.calls), 1)

    def test_retargeted_while_waiting(self):
        h = self.ready(["main"], [pr(1), pr(2, head="h2")])

        def claude(cmd, cwd, timeout):
            h.calls.append(cmd)
            h.gh.prs = [pr(1), pr(2, head="h2", base="main")]
            return 0, POSTED

        h.claude = claude
        h.run()
        self.assertEqual(len(h.calls), 1)

    def test_bad_value_rejected(self):
        for value in ("main", [1], [""], None):
            ar.write_json_atomic(self.tmp / "config.json", {"initial_review": {"skip_base_branches": value}})
            with self.assertRaises(ValueError):
                ar.load_config(self.tmp / "config.json")


class WorkDirTest(BaseCase):
    """~/.claude 아래는 쓰기가 막히므로 작업·임시 폴더를 밖에 두고 경로를 넘긴다."""

    def test_tmp_dir_passed_and_removed(self):
        h = self.harness()
        h.gh.prs = [pr()]
        h.run()
        h.clock.advance(10)
        seen = {}

        def claude(cmd, cwd, timeout):
            tmp = Path(cmd[cmd.index("--add-dir") + 1])
            seen.update(tmp=tmp, existed=tmp.is_dir(), cwd=cwd, cmd=cmd)
            (tmp / "review.json").write_text("{}")
            return 0, POSTED

        h.claude = claude
        h.run()
        self.assertTrue(seen["existed"])
        self.assertTrue(seen["tmp"].name.startswith("dwk-review."))
        self.assertIn(f"--work-dir={seen['tmp']}", seen["cmd"][2])
        self.assertIn(f"Edit(/{seen['tmp']}/**)", seen["cmd"][seen["cmd"].index("--allowedTools") + 1])
        self.assertFalse(seen["tmp"].exists(), "끝나면 지움")

    def test_tmp_and_worktree_removed_on_crash(self):
        repo = self.tmp / "clone"
        run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
        h = self.harness(cfg_over={"repo_dirs": {REPO: str(repo)}})
        h.gh.prs = [pr()]
        h.run()
        h.clock.advance(10)

        def claude(cmd, cwd, timeout):
            run("worktree", "add", "--detach", str(Path(cmd[cmd.index("--add-dir") + 1]) / "tree"), "HEAD")
            raise KeyboardInterrupt

        h.claude = claude
        with self.assertRaises(KeyboardInterrupt):
            h.run()
        self.assertEqual(len(run("worktree", "list").strip().splitlines()), 1)
        self.assertEqual(list((self.tmp / "cache").glob("dwk-review.*")), [])

    def test_default_cache_is_outside_claude_dir(self):
        self.assertNotIn(".claude", ar.cache_home().parts)

    def test_denials_logged(self):
        out = json.dumps({"is_error": False, "result": "무인 실행: 중단(Step 10.3: 쓰기 거부)", "permission_denials": [
            {"tool_name": "Bash", "tool_input": {"command": "mktemp -d \"$X\""}},
            {"tool_name": "Write", "tool_input": {"file_path": "/a/review.json", "content": "비공개"}}]})
        h = self.harness(outputs=[out])
        h.gh.prs = [pr()]
        h.run()
        h.clock.advance(10)
        h.run()
        logs = "\n".join(h.logs)
        self.assertIn("거부된 도구 — Bash: mktemp", logs)
        self.assertIn("거부된 도구 — Write: /a/review.json", logs)
        self.assertNotIn("비공개", logs)
        self.assertEqual(ar.denials("깨진 출력"), [])


class HelperTest(unittest.TestCase):
    def test_judge(self):
        self.assertEqual(ar.AutoReview.judge(0, POSTED)[0], True)
        ok, _, public = ar.AutoReview.judge(1, json.dumps({"is_error": True, "result": "/Users/me/secret 경로 오류"}))
        self.assertFalse(ok)
        self.assertEqual(public, "claude 실행 오류")
        ok, _, public = ar.AutoReview.judge(1, "Traceback /Users/me/x\n[stderr]\nboom")
        self.assertNotIn("/Users", public)
        self.assertEqual(ar.AutoReview.judge(124, "")[2], "시간 초과")
        self.assertEqual(ar.AutoReview.judge(0, STOPPED)[2], "pr-review가 중단함(Step 10.3)")
        self.assertEqual(ar.AutoReview.judge(0, STOPPED)[0], False)
        self.assertFalse(ar.AutoReview.judge(1, json.dumps({"is_error": True, "result": "x"}))[0])
        self.assertFalse(ar.AutoReview.judge(0, "아무 출력")[0])
        self.assertTrue(ar.AutoReview.judge(0, "무인 실행: 게시함(COMMENT, 코멘트 0)")[0])

    def test_parse_and_validate(self):
        self.assertEqual(ar.parse_command("/auto-review full\nx", "/auto-review"), ["full"])
        self.assertIsNone(ar.parse_command("", "/auto-review"))
        self.assertEqual(ar.invalid_options(["--focus=a,b", "--mode=lax", "--skip=nitpick;rm"]),
                         ["--mode=lax", "--skip=nitpick;rm"])

    def test_neutralize(self):
        self.assertNotIn("@alice", ar.neutralize("ping @alice"))

    def test_plist_is_valid(self):
        text = ar.plist_text("/usr/bin/python3", Path("/x/a&b.py"), Path("/h"), 300, "/usr/bin")
        data = plistlib.loads(text.encode())
        self.assertEqual(data["Label"], ar.LABEL)
        self.assertEqual(data["ProgramArguments"][1], "/x/a&b.py")
        self.assertEqual(data["StartInterval"], 300)


class CliTest(BaseCase):
    def setUp(self):
        super().setUp()
        os.environ["AUTO_REVIEW_HOME"] = str(self.tmp)

    def tearDown(self):
        os.environ.pop("AUTO_REVIEW_HOME", None)
        super().tearDown()

    def test_init_and_reset(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ar.main(["init", "octo/app", "octo/web"]), 0)
            self.assertEqual(ar.main(["init", "octo/app"]), 0)  # 다시 해도 중복 추가 안 함
        cfg = json.loads((self.tmp / "config.json").read_text())
        self.assertEqual(cfg["repos"], ["octo/app", "octo/web"])
        self.assertIsNone(cfg["limits"]["daily_reviews"])
        self.assertTrue((self.tmp / "bin" / "auto_review.py").exists())
        plistlib.loads((self.tmp / f"{ar.LABEL}.plist").read_bytes())
        ar.write_json_atomic(self.tmp / "state.json", {"repos": {"octo/app": {"prs": {
            "3": {"reviewed": True, "gave_up": True, "seen_head": "x"}}}}})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ar.main(["reset", "https://github.com/octo/app/pull/3"]), 0)
        ps = json.loads((self.tmp / "state.json").read_text())["repos"]["octo/app"]["prs"]["3"]
        self.assertEqual(ps, {"seen_head": "x"})

    def test_reset_waits_for_running_lock(self):
        ar.write_json_atomic(self.tmp / "state.json", {"repos": {"octo/app": {"prs": {"3": {"reviewed": True}}}}})
        lock = ar.acquire_lock(self.tmp)
        try:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(ar.main(["reset", "octo/app#3"]), 1)
        finally:
            lock.close()
        ps = json.loads((self.tmp / "state.json").read_text())["repos"]["octo/app"]["prs"]["3"]
        self.assertTrue(ps["reviewed"], "실행 중에는 고치지 않음")

    def test_init_rejects_bad_repo(self):
        with redirect_stdout(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(ar.main(["init", "not a repo"]), 2)

    def test_daily_limit_config_values(self):
        path = self.tmp / "config.json"
        for value in (None, 0, 3):
            ar.write_json_atomic(path, {"limits": {"daily_reviews": value}})
            self.assertEqual(ar.load_config(path)["limits"]["daily_reviews"], value)
        for value in ("10", -1, True, 1.5):
            ar.write_json_atomic(path, {"limits": {"daily_reviews": value}})
            with self.assertRaises(ValueError):
                ar.load_config(path)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(ar.main(["status"]), 2)
                self.assertEqual(ar.main(["init", "octo/app"]), 2)
            self.assertIn("설정 오류", out.getvalue())

    def test_init_and_status_show_daily_limit(self):
        for value, init_text, status_text in ((None, "하루 상한: 없음", "리뷰 0회 (하루 상한 없음)"),
                                              (10, "하루 상한: 10회", "리뷰 0/10회")):
            ar.write_json_atomic(self.tmp / "config.json", {"limits": {"daily_reviews": value}})
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(ar.main(["init", "octo/app"]), 0)
                self.assertEqual(ar.main(["status"]), 0)
            self.assertIn(init_text, out.getvalue())
            self.assertIn(status_text, out.getvalue())
            kept = json.loads((self.tmp / "config.json").read_text())["limits"]["daily_reviews"]
            self.assertEqual(kept, value, "init은 적어 둔 상한을 바꾸지 않음")

    def test_run_without_config(self):
        self.assertEqual(ar.main(["run"]), 2)


if __name__ == "__main__":
    unittest.main()
