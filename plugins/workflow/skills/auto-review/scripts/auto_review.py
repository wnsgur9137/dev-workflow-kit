#!/usr/bin/env python3
"""auto-review: 지정한 저장소의 PR을 주기적으로 확인해 `/workflow:pr-review --unattended`로 리뷰한다.

launchd가 몇 분마다 `run`을 부른다. 한 번 실행에서 하는 일:
  1. 저장소마다 열린 PR 목록과 새 이슈 코멘트를 gh로 조회한다 (Claude 사용량 없음)
  2. 처음 리뷰할 PR(Ready, push가 멈춘 지 settle_min 지남, 아직 리뷰 안 함)과
     `/auto-review` 코멘트 요청을 대기열에 넣는다
  3. 대기열을 하나씩 `claude -p "/workflow:pr-review <URL> --unattended ..."`로 처리한다

표준 라이브러리만 쓴다. 설정·처리 기록·로그는 AUTO_REVIEW_HOME(기본 ~/.claude/auto-review)에 둔다.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import fcntl
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LABEL = "com.dwk.auto-review"
MARKER = "<!-- dwk:auto-review -->"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DONE_REACTIONS = {"rocket", "confused"}  # 👀는 "받음"일 뿐 처리 완료가 아니다 (state.pending이 이어서 처리)
OPEN_PR_LIMIT = 1000
CODEX_TOOLS = [  # pr-review의 Codex 교차 리뷰 절차(templates/codex-review/procedure.md)가 쓰는 명령
    "Bash(command -v codex)", "Bash(codex login status)",
    "Bash(perl -e 'alarm 900; exec @ARGV' codex exec *)", "Bash(echo *)",
]

RUN_BUDGET_MIN = 30  # 한 실행에서 이 시간이 지나면 새 리뷰를 시작하지 않고 다음 조회로 넘긴다
PAUSE_MIN, PAUSE_MAX_MIN = 30, 240  # Claude를 쓸 수 없을 때 쉬는 시간 (연속이면 두 배씩)
MAX_UNAVAILABLE = 12  # 다른 리뷰로 확인하지 못한 채 같은 PR만 계속 실패할 때의 끝

DEFAULT_CONFIG: dict = {
    "repos": [],
    "repo_dirs": {},
    "interval_sec": 300,
    "initial_review": {
        "enabled": True,
        "skip_draft": True,
        "settle_min": 5,
        "only_new_prs": True,
        "max_attempts": 3,
        "skip_bot_authors": True,
        "skip_base_branches": [],  # 이 브랜치로 병합될 PR은 제외. "main"·"release/*"·"owner/repo:main"
    },
    "comment_trigger": {
        "enabled": True,
        "command": "/auto-review",
        "allowed_users": [],
        "allow_association": ["OWNER", "MEMBER", "COLLABORATOR"],
    },
    "limits": {"daily_reviews": None,  # None(null)이면 하루 상한 없음, 0이면 리뷰하지 않음
                "per_pr_cooldown_min": 10},
    "review": {
        "codex": False,
        "suggest": True,
        "model": "",
        "timeout_min": 30,
        "claude_bin": "claude",
        "allowed_tools": [
            "Read", "Grep", "Glob", "Write", "Task",
            "Bash(gh *)", "Bash(git *)", "Bash(mktemp *)", "Bash(ssh -G *)",
            "Bash(rm -rf *dwk-review.*)",
        ],
    },
}

# 코멘트로 넘길 수 있는 옵션 (허용 목록). 값이 있는 옵션은 값 형식까지 확인한다.
OPTION_PATTERNS = [
    re.compile(r"^full$"),
    re.compile(r"^--mode=(strict|normal|relaxed)$"),
    re.compile(r"^--focus=[a-z][a-z0-9-]*(,[a-z][a-z0-9-]*)*$"),
    re.compile(r"^--skip=[a-z][a-z0-9-]*(,[a-z][a-z0-9-]*)*$"),
    re.compile(r"^--no-suggest$"),
    re.compile(r"^--no-codex$"),
]


# ---------------------------------------------------------------- 공통

def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def home() -> Path:
    return Path(os.environ.get("AUTO_REVIEW_HOME", Path.home() / ".claude" / "auto-review"))


def cache_home() -> Path:
    """리뷰를 돌리는 폴더. ~/.claude 아래는 Claude Code가 쓰기를 막으므로 그 밖에 둔다."""
    return Path(os.environ.get("AUTO_REVIEW_CACHE", Path.home() / "Library" / "Caches" / "dwk-auto-review"))


def merge(base: dict, over: dict) -> dict:
    """기본값 위에 덮어쓴 새 dict. 기본값(DEFAULT_CONFIG)은 바꾸지 않는다."""
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else copy.deepcopy(v)
    return out


def load_config(path: Path) -> dict:
    cfg = merge(DEFAULT_CONFIG, json.loads(path.read_text(encoding="utf-8")))
    bad = [r for r in cfg["repos"] if not REPO_RE.match(r)]
    if bad:
        raise ValueError(f"repos 형식이 owner/repo가 아닙니다: {bad}")
    check_config(cfg)
    return cfg


def skips_base(cfg: dict, repo: str, base: str) -> bool:
    """첫 리뷰에서 뺄 base 브랜치인가. `owner/repo:패턴`은 그 저장소에만 적용한다."""
    for entry in cfg["initial_review"]["skip_base_branches"]:
        only, sep, pattern = entry.rpartition(":")
        if (not sep or only.lower() == repo.lower()) and fnmatch.fnmatchcase(base, pattern):
            return True
    return False


def check_config(cfg: dict) -> None:
    skip = cfg["initial_review"]["skip_base_branches"]
    if not isinstance(skip, list) or not all(isinstance(s, str) and s for s in skip):
        raise ValueError(f'initial_review.skip_base_branches는 ["main"] 같은 문자열 목록이어야 합니다: {skip!r}')
    if not isinstance(cfg["limits"], dict):
        raise ValueError("limits는 객체여야 합니다")
    limit = cfg["limits"]["daily_reviews"]
    if limit is not None and (type(limit) is not int or limit < 0):
        raise ValueError(f"limits.daily_reviews는 null(상한 없음)이나 0 이상의 정수여야 합니다: {limit!r}")


def write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


class Log:
    def __init__(self, path: Path | None, echo: bool = True):
        self.path, self.echo = path, echo
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, msg: str) -> None:
        line = f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        if self.echo:
            print(line)
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")


class GhError(RuntimeError):
    pass


class GitHub:
    """gh 호출. 테스트는 이 클래스를 가짜로 바꾼다."""

    def _run(self, args: list[str]) -> str:
        p = subprocess.run(["gh", *args], capture_output=True, text=True)
        if p.returncode != 0:
            raise GhError(f"gh {' '.join(args[:3])}: {p.stderr.strip()[:300]}")
        return p.stdout

    def me(self) -> str:
        return self._run(["api", "user", "--jq", ".login"]).strip()

    def open_prs(self, repo: str) -> list[dict]:
        out = self._run(["pr", "list", "-R", repo, "--state", "open", "--limit", str(OPEN_PR_LIMIT),
                         "--json", "number,url,isDraft,headRefOid,baseRefName,createdAt,author"])
        return json.loads(out or "[]")

    def pull(self, repo: str, number: int, strict: bool = False) -> dict | None:
        """열린 PR이면 open_prs와 같은 형태, 닫혔거나 없으면 None.

        strict면 조회 실패(네트워크·rate limit 등, 404 제외)를 닫힘으로 보지 않고 GhError로 올린다.
        """
        try:
            out = self._run(["api", f"repos/{repo}/pulls/{number}", "--jq",
                             "{state, url: .html_url, isDraft: .draft, headRefOid: .head.sha, baseRefName: .base.ref, "
                             "createdAt: .created_at, author: {login: .user.login, is_bot: (.user.type == \"Bot\")}}"])
        except GhError as e:
            if strict and "HTTP 404" not in str(e):
                raise
            return None
        pr = json.loads(out)
        if pr.pop("state", "") != "open":
            return None
        pr["number"] = number
        return pr

    def comments_since(self, repo: str, since: str) -> list[dict]:
        out = self._run(["api", f"repos/{repo}/issues/comments?since={since}&per_page=100",
                         "--paginate", "--jq", ".[]"])
        return [json.loads(x) for x in out.splitlines() if x.strip()]

    def reactions(self, repo: str, comment_id: int) -> list[dict]:
        out = self._run(["api", f"repos/{repo}/issues/comments/{comment_id}/reactions",
                         "--paginate", "--jq", ".[]"])
        return [json.loads(x) for x in out.splitlines() if x.strip()]

    def add_reaction(self, repo: str, comment_id: int, content: str) -> int | None:
        out = self._run(["api", "-X", "POST", f"repos/{repo}/issues/comments/{comment_id}/reactions",
                         "-f", f"content={content}", "--jq", ".id"])
        return int(out.strip()) if out.strip().isdigit() else None

    def delete_reaction(self, repo: str, comment_id: int, reaction_id: int) -> None:
        self._run(["api", "-X", "DELETE",
                   f"repos/{repo}/issues/comments/{comment_id}/reactions/{reaction_id}"])

    def add_pr_reaction(self, repo: str, number: int, content: str) -> int | None:
        """PR 설명에 반응을 단다. 새로 달았으면 반응 ID, 이 계정이 이미 달아 둔 것이면 None."""
        out = self._run(["api", "-i", "-X", "POST", f"repos/{repo}/issues/{number}/reactions",
                         "-f", f"content={content}", "--jq", ".id"])
        lines = out.split()
        return int(lines[-1]) if len(lines) > 1 and lines[1] == "201" and lines[-1].isdigit() else None

    def delete_pr_reaction(self, repo: str, number: int, reaction_id: int) -> None:
        self._run(["api", "-X", "DELETE", f"repos/{repo}/issues/{number}/reactions/{reaction_id}"])

    def reply(self, repo: str, number: int, body: str) -> None:
        self._run(["api", "-X", "POST", f"repos/{repo}/issues/{number}/comments", "-f", f"body={body}"])


def run_claude(cmd: list[str], cwd: Path, timeout_sec: int) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout_sec,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout + ("\n[stderr]\n" + p.stderr if p.stderr else "")
    except subprocess.TimeoutExpired:
        return 124, f"시간 초과({timeout_sec // 60}분)"
    except FileNotFoundError:
        return 127, f"claude 실행 파일을 찾을 수 없습니다: {cmd[0]}"


# ---------------------------------------------------------------- 코멘트 명령

def parse_command(body: str, command: str) -> list[str] | None:
    """첫 줄이 명령이면 뒤의 토큰 목록, 아니면 None. 형식이 틀린 옵션도 그대로 돌려준다(검증은 따로)."""
    first = (body or "").strip().splitlines()[0].strip() if (body or "").strip() else ""
    tokens = first.split()
    if not tokens or tokens[0] != command:
        return None
    return tokens[1:]


def invalid_options(tokens: list[str]) -> list[str]:
    return [t for t in tokens if not any(p.match(t) for p in OPTION_PATTERNS)]


def neutralize(text: str, limit: int = 300) -> str:
    """답글에 옮기는 사유: 멘션이 알림을 보내지 않게 하고 길이를 줄인다."""
    text = " ".join(text.split())[:limit]
    return text.replace("@", "@​")


# ---------------------------------------------------------------- 실행

class AutoReview:
    def __init__(self, cfg: dict, state: dict, gh, log, dry_run: bool = False,
                 claude_runner=run_claude, clock=now, home_dir: Path | None = None,
                 since: str | None = None, ignore_pause: bool = False):
        self.cfg, self.state, self.gh, self.log = cfg, state, gh, log
        self.since, self.ignore_pause = since, ignore_pause
        self.dry_run, self.claude_runner, self.clock = dry_run, claude_runner, clock
        self.home = home_dir or home()
        self.cache = home_dir / "cache" if home_dir else cache_home()
        self.me = ""

    # -------- 상태
    def repo_state(self, repo: str) -> dict:
        repos = self.state.setdefault("repos", {})
        if repo not in repos:
            t = self.since or iso(self.clock())
            repos[repo] = {"added_at": t, "comment_cursor": t, "last_comment_id": 0, "prs": {}}
            self.log(f"[{repo}] 처음 봄 — {t} 이후의 PR·코멘트부터 처리합니다")
        return repos[repo]

    def pr_state(self, repo: str, number: int) -> dict:
        return self.repo_state(repo)["prs"].setdefault(str(number), {})

    def daily(self) -> dict:
        today = dt.datetime.now().strftime("%Y-%m-%d")
        d = self.state.get("daily", {})
        if d.get("date") != today:
            d = {"date": today, "count": 0}
            self.state["daily"] = d
        return d

    # -------- 수집
    def collect(self) -> list[dict]:
        jobs: list[dict] = []
        for repo in self.cfg["repos"]:
            try:
                jobs.extend(self.collect_repo(repo))
            except GhError as e:
                self.log(f"[{repo}] 조회 실패: {e}")
        # 사람이 직접 요청한 것을 먼저
        jobs.sort(key=lambda j: 0 if j["kind"] == "comment" else 1)
        return jobs

    def collect_repo(self, repo: str) -> list[dict]:
        rs = self.repo_state(repo)
        t_now = self.clock()
        listed = self.gh.open_prs(repo)
        prs = {p["number"]: p for p in listed}
        complete = len(listed) < OPEN_PR_LIMIT
        jobs: list[dict] = []

        # 열린 PR: head가 바뀐 시각 기록
        for n, p in prs.items():
            ps = self.pr_state(repo, n)
            if ps.get("seen_head") != p["headRefOid"]:
                ps["seen_head"], ps["seen_at"] = p["headRefOid"], iso(t_now)
        # 닫힌 PR 중 리뷰 기록이 없는 것은 지운다 (다시 열리면 새로 판정)
        if complete:
            for key in [k for k, v in rs["prs"].items() if int(k) not in prs and not v.get("reviewed")]:
                del rs["prs"][key]

        cmd_jobs: dict[int, dict] = {}
        if self.cfg["comment_trigger"]["enabled"]:
            for job in self.collect_comments(repo, rs, prs, t_now):
                if job["number"] in cmd_jobs:
                    merge_job(cmd_jobs[job["number"]], job)
                else:
                    cmd_jobs[job["number"]] = job
            jobs.extend(cmd_jobs.values())

        ir = self.cfg["initial_review"]
        if ir["enabled"]:
            added_at = parse_iso(rs["added_at"])
            for n, p in prs.items():
                ps = self.pr_state(repo, n)
                if ps.get("reviewed") or ps.get("gave_up") or n in cmd_jobs:
                    continue
                if ir["skip_draft"] and p.get("isDraft"):
                    continue
                if ir["skip_bot_authors"] and (p.get("author") or {}).get("is_bot"):
                    continue
                if skips_base(self.cfg, repo, p["baseRefName"]):
                    continue
                if ir["only_new_prs"] and parse_iso(p["createdAt"]) < added_at:
                    continue
                if (t_now - parse_iso(ps["seen_at"])).total_seconds() < ir["settle_min"] * 60:
                    continue
                jobs.append({"kind": "initial", "repo": repo, "number": n, "url": p["url"],
                             "head": p["headRefOid"], "options": [], "comments": []})
        return jobs

    def collect_comments(self, repo: str, rs: dict, prs: dict, t_now: dt.datetime) -> list[dict]:
        ct = self.cfg["comment_trigger"]
        since = rs["comment_cursor"]
        comments = sorted(self.gh.comments_since(repo, since), key=lambda c: c["id"])
        # 다음 조회는 이번 조회 시작 1분 전부터 (시계 차이·같은 초 대비). 중복은 id로 거른다.
        rs["comment_cursor"] = iso(t_now - dt.timedelta(minutes=1))
        jobs = []
        for c in comments:
            if c["id"] <= rs.get("last_comment_id", 0):
                continue
            rs["last_comment_id"] = c["id"]
            if "/pull/" not in c.get("html_url", ""):
                continue
            tokens = parse_command(c.get("body", ""), ct["command"])
            if tokens is None or MARKER in (c.get("body") or ""):
                continue
            number = int(c["issue_url"].rsplit("/", 1)[1])
            user = c.get("user") or {}
            tag = f"[{repo}#{number}] 코멘트 {c['id']}({user.get('login')})"
            if user.get("type") == "Bot":
                self.log(f"{tag}: 봇 계정 — 무시")
                continue
            if c.get("created_at") != c.get("updated_at"):
                self.log(f"{tag}: 수정된 코멘트 — 무시")
                continue
            if not self.authorized(user.get("login", ""), c.get("author_association", "")):
                self.log(f"{tag}: 요청 권한 없음({c.get('author_association')}) — 무시")
                continue
            if self.already_handled(repo, c["id"]):
                self.log(f"{tag}: 이미 처리한 요청 — 건너뜀")
                continue
            job = {"kind": "comment", "repo": repo, "number": number, "comments": [c["id"]],
                   "url": f"https://github.com/{repo}/pull/{number}", "options": tokens}
            reason = self.reject_reason(job, prs, t_now)
            if reason:
                self.log(f"{tag}: 거절 — {reason}")
                self.finish_comments(job, ok=False, reason=reason)
                continue
            job["head"] = prs[number]["headRefOid"]
            self.log(f"{tag}: 요청 받음 {tokens or ''}")
            job["eyes"] = {str(cid): self.react(repo, cid, "eyes") for cid in job["comments"]}
            jobs.append(job)
        return jobs

    def authorized(self, login: str, association: str) -> bool:
        ct = self.cfg["comment_trigger"]
        return (login == self.me or login in ct["allowed_users"]
                or association in ct["allow_association"])

    def already_handled(self, repo: str, comment_id: int) -> bool:
        try:
            return any(r.get("content") in DONE_REACTIONS and (r.get("user") or {}).get("login") == self.me
                       for r in self.gh.reactions(repo, comment_id))
        except GhError:
            return False

    def reject_reason(self, job: dict, prs: dict, t_now: dt.datetime) -> str | None:
        bad = invalid_options(job["options"])
        if bad:
            return (f"쓸 수 없는 옵션입니다: {' '.join(bad)}. 사용법: `{self.cfg['comment_trigger']['command']}"
                    " [full] [--mode=strict|normal|relaxed] [--focus=항목,...] [--skip=항목,...]"
                    " [--no-suggest] [--no-codex]`")
        if job["number"] not in prs:
            pr = self.gh.pull(job["repo"], job["number"])  # 목록 상한 밖의 열린 PR일 수 있음
            if pr is None:
                return "닫혔거나 병합된 PR입니다."
            prs[job["number"]] = pr
        ps = self.pr_state(job["repo"], job["number"])
        cooldown = self.cfg["limits"]["per_pr_cooldown_min"]
        if ps.get("last_review_at"):
            left = cooldown * 60 - (t_now - parse_iso(ps["last_review_at"])).total_seconds()
            if left > 0:
                return f"같은 PR은 {cooldown}분에 한 번만 리뷰합니다. 약 {int(left // 60) + 1}분 뒤에 다시 요청하세요."
        if "full" not in job["options"] and ps.get("reviewed_head") == prs[job["number"]]["headRefOid"]:
            return (f"마지막 리뷰 이후 새 커밋이 없습니다. 전체를 다시 보려면 "
                    f"`{self.cfg['comment_trigger']['command']} full`로 요청하세요.")
        return None

    # -------- 처리
    def run(self) -> None:
        if not self.cfg["repos"]:
            self.log("설정에 repos가 비어 있습니다 — 할 일 없음")
            return
        self.me = self.gh.me()
        self.clear_marks()  # 지난 실행이 리뷰 도중 끝나 남은 👀
        # 지난 실행이 처리하지 못하고 끝난 코멘트 요청(👀만 달린 것)을 먼저 이어서 처리한다
        pending: dict[str, dict] = {pkey(j): j for j in self.state.get("pending", [])}
        if pending:
            self.log(f"지난 실행에서 남은 요청 {len(pending)}건을 이어서 처리합니다")
        initial = []
        for job in self.collect():
            if job["kind"] != "comment":
                if pkey(job) not in pending:  # 이어서 처리할 요청이 같은 PR을 리뷰한다
                    initial.append(job)
            elif pkey(job) in pending:
                merge_job(pending[pkey(job)], job)
            else:
                pending[pkey(job)] = job
        # 커서를 저장하기 전에 처리할 코멘트 요청을 함께 저장한다 (도중에 끝나도 다음 실행이 이어 감)
        for job in pending.values():  # 이어받은 요청의 head를 이번 조회 값으로
            job["head"] = self.pr_state(job["repo"], job["number"]).get("seen_head") or job.get("head")
        self.state["pending"] = list(pending.values())
        self.save()
        queue = list(pending.values()) + initial
        until = (self.state.get("pause") or {}).get("until")
        if queue and until and self.clock() < parse_iso(until) and not self.ignore_pause:
            self.log(f"Claude를 쓸 수 없어 {until}까지 쉽니다 — 대기 {len(queue)}건 (바로 하려면 `run --now`)")
            return
        self.process_queue(queue)

    def process_queue(self, queue: list[dict]) -> None:
        """차례로 리뷰한다. Claude를 쓸 수 없는 실패(사용량 한도·로그인 만료 등)는 PR 탓으로 세지 않는다.

        그런 실패가 나면 판단을 미루고 다음 리뷰를 해 본다. 다음 리뷰가 돌면 그 PR의 실패로 세고,
        다음도 같으면 남은 대기열을 두고 쉰다.
        """
        started = self.clock()
        held: tuple[dict, str, str] | None = None
        for i, job in enumerate(queue):
            if i and (self.clock() - started).total_seconds() >= RUN_BUDGET_MIN * 60:
                self.log(f"{RUN_BUDGET_MIN}분이 지나 남은 {len(queue) - i}건은 다음 조회에서 이어 갑니다")
                break
            result, public, logname = self.process(job)
            if result == "unavailable":
                if held:
                    self.pause()
                    return
                held = (job, public, logname)
                continue
            if result == "deferred":  # 코멘트 요청은 pending에 남긴다
                continue
            if held and result != "skipped":
                self.fail(*held)
                self.drop_pending(held[0])
                held = None
            self.drop_pending(job)
            self.save()
        if held:
            job, public, logname = held
            ps = self.pr_state(job["repo"], job["number"])
            ps["unavailable"] = ps.get("unavailable", 0) + 1
            if ps["unavailable"] >= MAX_UNAVAILABLE:
                ps.pop("unavailable")
                ps["attempts"] = self.cfg["initial_review"]["max_attempts"]
                self.fail(job, public, logname)
                self.drop_pending(job)
            self.pause()

    def pause(self) -> None:
        count = (self.state.get("pause") or {}).get("count", 0)
        minutes = min(PAUSE_MIN * 2 ** min(count, 10), PAUSE_MAX_MIN)
        self.state["pause"] = {"until": iso(self.clock() + dt.timedelta(minutes=minutes)), "count": count + 1}
        self.log(f"Claude를 쓸 수 없습니다(사용량 한도·로그인·실행 파일 확인) — {minutes}분 쉬고 이어 갑니다")
        self.save()

    def drop_pending(self, job: dict) -> None:
        if job["kind"] == "comment":
            self.state["pending"] = [j for j in self.state["pending"] if pkey(j) != pkey(job)]

    def process(self, job: dict) -> tuple[str, str, str]:
        """(결과, 공개 사유, 로그 이름). 결과: ok · failed · unavailable(Claude를 쓸 수 없음) · skipped · deferred(다음 조회에서 다시)."""
        repo, n = job["repo"], job["number"]
        tag = f"[{repo}#{n}] {'코멘트 요청' if job['kind'] == 'comment' else '첫 리뷰'}"
        d = self.daily()
        limit = self.cfg["limits"]["daily_reviews"]
        if limit is not None and d["count"] >= limit:
            if job["kind"] == "comment":
                self.log(f"{tag}: 하루 한도({limit}회) — 거절")
                self.finish_comments(job, ok=False,
                                     reason="리뷰를 돌리는 기기에서 자동 리뷰를 꺼 두었습니다." if limit == 0 else
                                     f"오늘 리뷰 한도({limit}회)를 넘었습니다. 내일 다시 요청하세요.")
            else:
                self.log(f"{tag}: 하루 한도({limit}회) — 미룸")
            return "skipped", "", ""
        if self.dry_run:
            self.log(f"{tag}: (dry-run) 실행하지 않음: {' '.join(self.claude_command(job)[:3])}")
            return "skipped", "", ""
        # 대기하는 동안 병합·닫힘·새 push가 있었을 수 있으니 Claude를 부르기 직전에 다시 본다
        try:
            pr = self.gh.pull(repo, n, strict=True)
        except GhError as e:
            self.log(f"{tag}: PR 상태를 확인하지 못해 다음 조회로 미룸 — {e}")
            return "deferred", "", ""
        if pr is None:
            self.log(f"{tag}: 그사이 병합되었거나 닫힘 — 리뷰하지 않음")
            if job["kind"] == "comment":
                self.finish_comments(job, ok=False, reason="닫혔거나 병합된 PR입니다.")
            return "skipped", "", ""
        if job["kind"] != "comment" and skips_base(self.cfg, repo, pr["baseRefName"]):
            self.log(f"{tag}: 병합 대상이 제외 브랜치({pr['baseRefName']})로 바뀜 — 리뷰하지 않음")
            return "skipped", "", ""
        job["head"] = pr["headRefOid"]
        cwd = self.work_dir(repo)
        tmp = self.make_tmp()
        self.log(f"{tag}: 리뷰 시작 (cwd={cwd})")
        try:
            self.mark_reviewing(repo, n)
            cmd = self.claude_command(job, tmp)
            code, out = self.claude_runner(cmd, cwd, self.cfg["review"]["timeout_min"] * 60)
        finally:
            self.remove_tmp(tmp, cwd)
            self.clear_marks()
        ok, summary, public = self.judge(code, out)
        logname = self.save_run(job, cmd, code, out)
        if not ok:
            self.log(f"{tag}: 실패 — {summary}")
            for d_ in denials(out):
                self.log(f"{tag}: 거부된 도구 — {d_}")
            if self.unavailable(code, public):
                return "unavailable", public, logname
        d["count"] += 1
        self.state.pop("pause", None)
        ps = self.pr_state(repo, n)
        ps.pop("unavailable", None)
        if ok:
            ps.update(reviewed=True, reviewed_head=job["head"], last_review_at=iso(self.clock()),
                      attempts=0)
            self.log(f"{tag}: 완료 — {summary}")
            if job["kind"] == "comment":
                self.finish_comments(job, ok=True)
            return "ok", "", logname
        self.fail(job, public, logname)
        return "failed", public, logname

    def fail(self, job: dict, public: str, logname: str) -> None:
        """이 PR의 실패로 센다."""
        if job["kind"] == "comment":
            self.finish_comments(job, ok=False, reason=(
                f"리뷰를 게시하지 못했습니다: {public}. 자세한 내용은 리뷰를 돌린 기기의 로그({logname})에 있습니다."))
            return
        ps = self.pr_state(job["repo"], job["number"])
        ps["attempts"] = ps.get("attempts", 0) + 1
        if ps["attempts"] >= self.cfg["initial_review"]["max_attempts"]:
            ps["gave_up"] = True
            self.log(f"[{pkey(job)}] 첫 리뷰: 여러 번 실패 — 자동 리뷰를 포기합니다 "
                     f"(`reset {pkey(job)}`로 다시 대상에 넣을 수 있음)")

    @staticmethod
    def unavailable(code: int, public: str) -> bool:
        """pr-review의 판단이 아니라 claude 자체가 돌지 못한 실패인가 (시간 초과는 아님)."""
        return code == 127 or public.startswith("claude 실행 오류")

    def claude_command(self, job: dict, tmp: Path | None = None) -> list[str]:
        rv = self.cfg["review"]
        opts = list(job["options"])
        args = [job["url"], "--unattended"]
        if "full" in opts:
            opts.remove("full")
            args.append("--full")
        if not rv["codex"] and "--no-codex" not in opts:
            opts.append("--no-codex")
        if not rv["suggest"] and "--no-suggest" not in opts:
            opts.append("--no-suggest")
        if tmp:
            opts.append(f"--work-dir={tmp}")
        prompt = "/workflow:pr-review " + " ".join(args + opts)
        tools = list(rv["allowed_tools"]) + ([t for t in CODEX_TOOLS if t not in rv["allowed_tools"]]
                                             if rv["codex"] else [])
        if tmp:
            tools.append(f"Edit(/{tmp}/**)")  # `//절대경로`. 셸의 `> 파일`도 이 규칙으로 허용된다
        cmd = [rv["claude_bin"], "-p", prompt, "--output-format", "json",
               "--permission-mode", "dontAsk", "--allowedTools", ",".join(tools),
               "--strict-mcp-config", "--no-session-persistence"]
        if tmp:
            cmd += ["--add-dir", str(tmp)]
        if rv["model"]:
            cmd += ["--model", rv["model"]]
        return cmd

    def work_dir(self, repo: str) -> Path:
        d = self.cfg["repo_dirs"].get(repo)
        if d and Path(d).expanduser().is_dir():
            return Path(d).expanduser()
        w = self.cache / "work"
        w.mkdir(parents=True, exist_ok=True)
        return w

    def make_tmp(self) -> Path:
        self.cache.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="dwk-review.", dir=self.cache)).resolve()

    @staticmethod
    def remove_tmp(tmp: Path, cwd: Path) -> None:
        """리뷰가 정리하지 못하고 끝났어도 임시 폴더와 PR head worktree를 남기지 않는다."""
        if (tmp / "tree").exists():
            subprocess.run(["git", "-C", str(cwd), "worktree", "remove", "--force", str(tmp / "tree")],
                           capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)

    @staticmethod
    def judge(code: int, out: str) -> tuple[bool, str, str]:
        """pr-review 무인 실행의 마지막 줄 `무인 실행: 게시함(...) | 중단(...)`으로 성패를 정한다.

        (성공 여부, 로컬 로그용 요약, PR 답글에 공개할 사유)를 돌려준다. 공개 사유는 정해진 문구와
        pr-review의 중단 지점(`Step 10.3` 형식)만 담는다 — 오류 본문·경로는 로컬 로그에만 남긴다.
        """
        if code == 124:
            return False, "시간 초과", "시간 초과"
        text = out
        try:
            data = json.loads(out.split("\n[stderr]\n", 1)[0])
            text = data.get("result") or ""
            if data.get("is_error"):
                return False, neutralize(f"claude 오류: {text or data.get('subtype', '')}"), "claude 실행 오류"
        except (json.JSONDecodeError, AttributeError):
            pass
        found = re.findall(r"무인 실행:\s*(게시함|중단)\(([^\n]*)\)", text)
        if found:
            kind, detail = found[-1]
            if kind == "게시함":
                return True, neutralize(f"{kind}({detail})"), ""
            m = re.match(r"\s*(Step [0-9][0-9.]*)", detail)
            return False, neutralize(f"{kind}({detail})"), f"pr-review가 중단함({m.group(1) if m else '지점 불명'})"
        if code != 0:
            return False, neutralize(f"종료 코드 {code}: {text[-200:]}"), f"claude 실행 오류(종료 코드 {code})"
        return False, "결과 줄(`무인 실행: …`)을 찾지 못했습니다", "결과를 확인하지 못함"

    def save_run(self, job: dict, cmd: list[str], code: int, out: str) -> str:
        d = self.home / "logs" / "runs"
        d.mkdir(parents=True, exist_ok=True)
        name = f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{job['repo'].replace('/', '_')}-{job['number']}.log"
        (d / name).write_text(f"$ {' '.join(cmd)}\nexit={code}\n\n{out}", encoding="utf-8")
        return name

    # -------- GitHub 표시
    def mark_reviewing(self, repo: str, number: int) -> None:
        """PR 설명에 👀를 달아 리뷰 중임을 알린다. 달지 못해도 리뷰는 한다.

        도중에 끝나도 다음 실행이 지울 수 있게 처리 기록에 바로 저장한다.
        """
        try:
            rid = self.gh.add_pr_reaction(repo, number, "eyes")
        except GhError as e:
            self.log(f"[{repo}#{number}] 리뷰 중 표시(👀) 실패: {e}")
            return
        if rid:  # 이 계정으로 사람이 미리 달아 둔 👀는 지우지 않는다
            self.state.setdefault("marks", []).append({"repo": repo, "number": number, "id": rid})
            self.save()

    def clear_marks(self) -> None:
        """리뷰 중 표시를 지운다. 지우지 못한 것은 남겨 다음에 다시 한다."""
        marks = self.state.get("marks")
        if not marks or self.dry_run:
            return
        left = []
        for m in marks:
            try:
                self.gh.delete_pr_reaction(m["repo"], m["number"], m["id"])
            except GhError as e:
                if "HTTP 404" not in str(e):  # 404면 이미 지워짐
                    self.log(f"[{m['repo']}#{m['number']}] 리뷰 중 표시(👀) 삭제 실패 — 다음에 다시: {e}")
                    left.append(m)
        self.state["marks"] = left
        self.save()

    def react(self, repo: str, comment_id: int, content: str) -> int | None:
        if self.dry_run:
            return None
        try:
            return self.gh.add_reaction(repo, comment_id, content)
        except GhError as e:
            self.log(f"[{repo}] 반응({content}) 실패: {e}")
            return None

    def finish_comments(self, job: dict, ok: bool, reason: str = "") -> None:
        repo = job["repo"]
        for cid in job["comments"]:
            eyes = (job.get("eyes") or {}).get(str(cid))
            if eyes and not self.dry_run:
                try:
                    self.gh.delete_reaction(repo, cid, eyes)
                except GhError as e:
                    self.log(f"[{repo}] 👀 반응 삭제 실패: {e}")
            self.react(repo, cid, "rocket" if ok else "confused")
        if not ok and not self.dry_run:
            body = f"{MARKER}\n😕 auto-review: {reason}"
            try:
                self.gh.reply(repo, job["number"], body)
            except GhError as e:
                self.log(f"[{repo}#{job['number']}] 답글 실패: {e}")

    def save(self) -> None:
        if not self.dry_run:
            write_json_atomic(self.home / "state.json", self.state)


def denials(out: str, limit: int = 5) -> list[str]:
    """claude 결과의 permission_denials를 로컬 로그용 한 줄씩으로 (허용 목록을 고칠 근거)."""
    try:
        items = json.loads(out.split("\n[stderr]\n", 1)[0]).get("permission_denials") or []
        lines = []
        for d in items[:limit]:
            given = d.get("tool_input") or {}
            lines.append(neutralize(f"{d.get('tool_name')}: {given.get('command') or given.get('file_path') or ''}", 200))
        return lines
    except (json.JSONDecodeError, AttributeError, TypeError):
        return []


def pkey(job: dict) -> str:
    return f"{job['repo']}#{job['number']}"


def merge_job(into: dict, other: dict) -> None:
    """같은 PR의 코멘트 요청을 하나로 합친다. `full`은 하나라도 있으면 유지, 👀 반응 ID도 합친다."""
    into["comments"] = into["comments"] + [c for c in other["comments"] if c not in into["comments"]]
    into.setdefault("eyes", {}).update(other.get("eyes") or {})
    if "full" in other["options"] and "full" not in into["options"]:
        into["options"] = into["options"] + ["full"]
    into["head"] = other.get("head", into.get("head"))


# ---------------------------------------------------------------- 하위 명령

def acquire_lock(h: Path):
    """run과 reset이 state.json을 함께 고치지 않게 잡는 잠금. 잡지 못하면 None."""
    h.mkdir(parents=True, exist_ok=True)
    lock = open(h / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    return lock


def cmd_run(args) -> int:
    h = home()
    cfg_path = h / "config.json"
    if not cfg_path.exists():
        print(f"설정 파일이 없습니다: {cfg_path} — 먼저 `init`을 실행하세요", file=sys.stderr)
        return 2
    lock = acquire_lock(h)
    if lock is None:
        print("이미 실행 중입니다 — 이번 차례는 건너뜁니다")
        return 0
    log = Log(h / "logs" / "auto-review.log")
    try:
        cfg = load_config(cfg_path)
    except (ValueError, json.JSONDecodeError) as e:
        log(f"설정 오류: {e}")
        return 2
    state_path = h / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    if args.dry_run:
        log("(dry-run) 처리 기록·반응·답글·리뷰 실행 없이 판정만 합니다")
    try:
        AutoReview(cfg, state, GitHub(), log, dry_run=args.dry_run, since=args.since,
                   ignore_pause=args.now).run()
    except GhError as e:
        log(f"중단: {e}")
        return 1
    return 0


def plist_text(python: str, script: Path, h: Path, interval: int, path_env: str) -> str:
    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{esc(python)}</string>
    <string>{esc(str(script))}</string>
    <string>run</string>
  </array>
  <key>StartInterval</key><integer>{interval}</integer>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>{esc(path_env)}</string>
    <key>AUTO_REVIEW_HOME</key><string>{esc(str(h))}</string>
  </dict>
  <key>StandardOutPath</key><string>{esc(str(h / 'logs' / 'launchd.out.log'))}</string>
  <key>StandardErrorPath</key><string>{esc(str(h / 'logs' / 'launchd.err.log'))}</string>
</dict>
</plist>
"""


def limit_text(cfg: dict) -> str:
    limit = cfg["limits"]["daily_reviews"]
    return "회 (하루 상한 없음)" if limit is None else f"/{limit}회"


def cmd_init(args) -> int:
    h = home()
    (h / "bin").mkdir(parents=True, exist_ok=True)
    (h / "logs").mkdir(parents=True, exist_ok=True)
    cfg_path = h / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else copy.deepcopy(DEFAULT_CONFIG)
    created = not cfg_path.exists()
    for r in args.repos:
        if not REPO_RE.match(r):
            print(f"owner/repo 형식이 아닙니다: {r}", file=sys.stderr)
            return 2
        if r not in cfg.setdefault("repos", []):
            cfg["repos"].append(r)
    claude = shutil.which(merge(DEFAULT_CONFIG, cfg)["review"]["claude_bin"])
    if claude and cfg.get("review", {}).get("claude_bin", "claude") == "claude":
        cfg.setdefault("review", {})["claude_bin"] = claude
    try:
        check_config(merge(DEFAULT_CONFIG, cfg))
    except ValueError as e:
        print(f"설정 오류: {e} ({cfg_path})", file=sys.stderr)
        return 2
    write_json_atomic(cfg_path, cfg)
    script = h / "bin" / "auto_review.py"
    shutil.copy2(Path(__file__).resolve(), script)
    dirs = [str(Path(p).parent) for p in (shutil.which("gh"), claude, sys.executable) if p]
    path_env = ":".join(dict.fromkeys(dirs + ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]))
    interval = int(merge(DEFAULT_CONFIG, cfg)["interval_sec"])
    plist = h / f"{LABEL}.plist"
    plist.write_text(plist_text(sys.executable, script, h, interval, path_env), encoding="utf-8")
    print(f"설정   : {cfg_path} ({'새로 만듦' if created else '갱신'}) — 대상 저장소 {len(cfg['repos'])}개")
    limit = merge(DEFAULT_CONFIG, cfg)["limits"]["daily_reviews"]
    print("하루 상한: " + ("없음" if limit is None else f"{limit}회 — 없애려면 설정의 limits.daily_reviews를 null로 바꾸세요"))
    print(f"스크립트: {script}")
    print(f"plist  : {plist} (등록하지 않았습니다)")
    print(f"claude : {claude or '찾지 못함 — 설정의 review.claude_bin에 절대 경로를 적으세요'}")
    print("\n등록하려면:")
    print(f"  cp '{plist}' ~/Library/LaunchAgents/ && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/{LABEL}.plist")
    print("해제하려면:")
    print(f"  launchctl bootout gui/$(id -u)/{LABEL} && rm ~/Library/LaunchAgents/{LABEL}.plist")
    return 0


def cmd_status(args) -> int:
    h = home()
    cfg_path, state_path = h / "config.json", h / "state.json"
    if not cfg_path.exists():
        print(f"설정 파일이 없습니다: {cfg_path} — `init`을 먼저 실행하세요")
        return 0
    try:
        cfg = load_config(cfg_path)
    except ValueError as e:  # JSON 형식 오류 포함
        print(f"설정 오류: {e} ({cfg_path}) — 고칠 때까지 리뷰하지 않습니다")
        return 2
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    loaded = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
                            capture_output=True).returncode == 0
    d = state.get("daily", {})
    print(f"launchd : {'등록됨' if loaded else '등록 안 됨'} ({LABEL}), 주기 {cfg['interval_sec']}초")
    print(f"오늘    : 리뷰 {d.get('count', 0) if d.get('date') == dt.datetime.now().strftime('%Y-%m-%d') else 0}"
          f"{limit_text(cfg)}")
    if cfg["initial_review"]["skip_base_branches"]:
        print(f"제외    : {', '.join(cfg['initial_review']['skip_base_branches'])}(으)로 병합될 PR은 자동 리뷰하지 않음")
    until = (state.get("pause") or {}).get("until")
    if until and now() < parse_iso(until):
        print(f"쉬는 중 : {until}까지 (Claude 사용량 한도·로그인 확인, 바로 하려면 run --now)")
    for repo in cfg["repos"]:
        rs = state.get("repos", {}).get(repo)
        if not rs:
            print(f"- {repo}: 아직 조회하지 않음")
            continue
        prs = rs.get("prs", {})
        done = sorted(int(k) for k, v in prs.items() if v.get("reviewed"))
        gave = sorted(int(k) for k, v in prs.items() if v.get("gave_up"))
        print(f"- {repo}: 리뷰함 {done or '없음'} · 포기 {gave or '없음'} · 기준 시각 {rs.get('added_at')}")
    log = h / "logs" / "auto-review.log"
    if log.exists():
        print("\n최근 로그:")
        for line in log.read_text(encoding="utf-8").splitlines()[-10:]:
            print("  " + line)
    return 0


def cmd_reset(args) -> int:
    m = re.match(r"^(?:https://github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:#|/pull/)(\d+)$", args.target)
    if not m:
        print("형식: owner/repo#N 또는 https://github.com/owner/repo/pull/N", file=sys.stderr)
        return 2
    repo, n = m.group(1), m.group(2)
    lock = acquire_lock(home())
    if lock is None:
        print("auto-review가 지금 실행 중입니다 — 끝난 뒤 다시 실행하세요 (`status`의 최근 로그로 확인)")
        return 1
    state_path = home() / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    ps = state.get("repos", {}).get(repo, {}).get("prs", {}).get(n)
    if not ps:
        print(f"{repo}#{n}: 처리 기록이 없습니다")
        return 0
    for k in ("reviewed", "reviewed_head", "attempts", "gave_up", "unavailable"):
        ps.pop(k, None)
    write_json_atomic(state_path, state)
    print(f"{repo}#{n}: 처리 기록을 지웠습니다 — 다음 조회 때 첫 리뷰 대상으로 다시 판정합니다")
    return 0


def since_arg(s: str) -> str:
    try:
        return iso(parse_iso(s))
    except ValueError:
        raise argparse.ArgumentTypeError("형식: YYYY-MM-DDTHH:MM:SSZ (UTC)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="auto_review.py", description="지정 저장소 PR 자동 리뷰 (pr-review --unattended)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="한 번 조회하고 대기열을 처리 (launchd가 부름)")
    p.add_argument("--dry-run", action="store_true", help="기록·반응·답글·리뷰 없이 판정만 출력")
    p.add_argument("--now", action="store_true", help="Claude를 쓸 수 없어 쉬는 중이어도 바로 처리")
    p.add_argument("--since", type=since_arg,
                   help="처음 보는 저장소의 기준 시각(UTC, 예: 2026-12-15T00:00:00Z). 기본은 지금")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("init", help="설정·스크립트·plist 만들기 (launchd 등록은 하지 않음)")
    p.add_argument("repos", nargs="*", help="대상 저장소 owner/repo")
    p.set_defaults(fn=cmd_init)
    sub.add_parser("status", help="설정·처리 기록·최근 로그").set_defaults(fn=cmd_status)
    p = sub.add_parser("reset", help="PR의 처리 기록을 지워 다시 첫 리뷰 대상으로")
    p.add_argument("target", help="owner/repo#N 또는 PR URL")
    p.set_defaults(fn=cmd_reset)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
