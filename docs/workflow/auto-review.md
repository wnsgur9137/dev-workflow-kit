---
title: /auto-review
tags: [workflow, command]
---

# /workflow:auto-review

상위: [Home](../Home.md) · [README](../../README.md) · 설계: [ADR-011](../project/결정%20기록/ADR-011%20auto-review%20자동%20PR%20리뷰.md)

지정한 저장소의 PR을 **이 기기(self-host)에서 자동으로 리뷰**합니다. launchd가 몇 분마다 `gh`로 PR을 확인해, 새 PR은 처음 한 번 리뷰하고, PR 코멘트 `/auto-review`로 추가 리뷰를 요청받습니다. 리뷰는 [`/pr-review --unattended`](pr-review.md)가 하고, 이 기기의 `gh` 계정 이름으로 COMMENT 리뷰를 게시합니다(승인하지 않음).

이 명령은 자동 리뷰를 **준비하고 살펴보는** 명령입니다. 실제 주기 실행은 스크립트가 하고, launchd 등록은 직접 합니다.

## 사용법

```
/workflow:auto-review [init [owner/repo ...] | status | reset <owner/repo#N | PR_URL> | run [--dry-run] [--now] [--since=<UTC>]]
```

| 하위 명령 | 하는 일 |
|---|---|
| `init owner/repo ...` | 설정(`~/.claude/auto-review/config.json`)을 만들거나 저장소를 더하고, 스크립트 사본과 launchd plist를 만듭니다. **등록은 하지 않고** 등록·해제 명령을 알려 줍니다 |
| `status` (기본) | launchd 등록 여부, 오늘 리뷰 수(상한이 있으면 함께), 저장소별 처리 기록, 최근 로그 |
| `reset owner/repo#N` | 그 PR의 처리 기록(리뷰함·포기)을 지워 다시 첫 리뷰 대상으로 |
| `run --dry-run [--since=…]` | 지금 한 번 조회해 무엇을 할지 판정만 보여 줍니다. 아무것도 바꾸지 않습니다 |
| `run` | 지금 한 번 실행합니다(확인 후). 리뷰가 돌면 Claude 사용량이 듭니다 |

## 언제 리뷰하나

| 상황 | 리뷰 |
|---|---|
| Ready PR이 새로 열리고 push가 5분(`settle_min`) 동안 멈춤 | ✅ 한 번 (전체) |
| Draft로 열렸다가 Ready로 바뀜 | ✅ 한 번 |
| 이미 자동 리뷰한 PR에 새 push | ❌ (코멘트로 요청) |
| Draft · 봇이 연 PR · 설정 이전에 열린 PR · 제외한 브랜치(`skip_base_branches`)로 병합될 PR | ❌ (코멘트로 요청하면 리뷰) |
| 리뷰를 게시하지 못하고 끝남 | 다음 조회에서 다시 시도, 3회 실패하면 포기 (`reset`) |
| Claude를 쓸 수 없음 (사용량 한도·로그인 만료 등) | 실패로 세지 않고 30분(이어지면 최대 4시간) 쉬었다가 이어서. 바로 하려면 `run --now` |
| 대기하는 동안 PR이 병합되거나 닫힘 | ❌ 리뷰 직전에 다시 확인해 건너뜀 (코멘트 요청이면 사유 답글) |
| 대기열이 김 | 한 번에 하나씩, 30분이 지나면 새 리뷰를 시작하지 않고 다음 조회에서 이어 감 |

## 리뷰 중 표시

리뷰를 시작할 때 **PR 설명(본문)에 👀 반응**을 달고, 끝나면 성공·실패와 관계없이 지웁니다. 첫 리뷰와 코멘트 요청 모두 같습니다. PR을 보는 사람은 👀가 있으면 리뷰를 작성하는 중이라고 알 수 있습니다.

- 대기 중(push가 멈추기를 기다리거나 앞 PR을 리뷰하는 중)에는 달지 않습니다.
- 반응은 이 기기의 `gh` 계정 이름으로 달립니다. 같은 계정으로 미리 달아 둔 👀는 지우지 않습니다.
- 리뷰 도중 기기가 꺼지면 👀가 남고, 다음 실행이 지웁니다.
- 달지 못해도(권한 부족 등) 로그에만 남기고 리뷰는 합니다.

## 코멘트로 추가 리뷰 요청

PR 코멘트의 **첫 줄**을 다음처럼 씁니다. 문장 중간의 `/auto-review`는 명령으로 보지 않습니다.

| 코멘트 | 리뷰 |
|---|---|
| `/auto-review` | 이전 리뷰 이후 바뀐 부분만 (이전 리뷰가 없으면 전체) |
| `/auto-review full` | 전체를 다시 (`/pr-review --full`) |
| `/auto-review --focus=security` | 옵션: `full` · `--mode=strict\|normal\|relaxed` · `--focus=…` · `--skip=…` · `--no-suggest` · `--no-codex` |

- **요청할 수 있는 사람**: 저장소 OWNER·MEMBER·COLLABORATOR, 이 기기의 `gh` 사용자, 설정의 `allowed_users`. 그 밖의 사람·봇·**수정된** 코멘트는 반응 없이 무시합니다.
- **진행 표시**: 받으면 👀, 게시하면 🚀. 거절·실패면 😕와 사유 답글. 실패 답글에는 정해진 사유(pr-review 중단 지점·실행 오류·시간 초과)와 로그 파일 이름만 쓰고, 오류 원문은 이 기기의 로그에만 남깁니다.
- **도중에 끝나도 이어서**: 받은 요청(👀)은 처리 기록에 저장해, 리뷰 중 재부팅·해제로 끝나도 다음 실행이 이어서 처리합니다.
- **거절되는 경우**: 허용 목록 밖 옵션(사용법 답글), 닫힌 PR, 같은 PR을 10분 안에 다시 요청, 마지막 리뷰 이후 새 커밋 없음(`full`이면 가능), (상한을 정했으면) 오늘 상한 초과.
- 같은 PR에 요청이 여러 개 쌓이면 한 번만 리뷰하고 모두 🚀를 답니다. 그중 `full`이 하나라도 있으면 전체를 리뷰합니다.

## 설정

`~/.claude/auto-review/config.json` (`init`이 만듭니다. 빠진 값은 기본값):

```json
{
  "repos": ["owner/app", "owner/web"],
  "repo_dirs": { "owner/app": "~/develop/app" },
  "interval_sec": 300,
  "initial_review": { "enabled": true, "skip_draft": true, "settle_min": 5,
                      "only_new_prs": true, "max_attempts": 3, "skip_bot_authors": true,
                      "skip_base_branches": [] },
  "comment_trigger": { "enabled": true, "command": "/auto-review", "allowed_users": [],
                       "allow_association": ["OWNER", "MEMBER", "COLLABORATOR"] },
  "limits": { "daily_reviews": null, "per_pr_cooldown_min": 10 },
  "review": { "codex": false, "suggest": true, "model": "", "timeout_min": 30,
              "claude_bin": "/절대/경로/claude", "allowed_tools": ["Read", "Grep", "Glob", "Write", "Task",
              "Bash(gh *)", "Bash(git *)", "Bash(mktemp *)", "Bash(ssh -G *)", "Bash(rm -rf *dwk-review.*)"] }
}
```

| 키 | 설명 |
|---|---|
| `repo_dirs` | 저장소의 로컬 clone. 있으면 그 폴더에서 리뷰해 PR head worktree로 코드를 읽습니다(호출부 추적 등이 정확해짐). 없으면 GitHub에서 diff·파일을 받아 리뷰합니다 |
| `interval_sec` | 조회 주기. 바꾸면 `init`을 다시 해 plist를 새로 만들고 다시 등록합니다 |
| `initial_review.only_new_prs` | 저장소를 처음 조회한 시각 이후에 열린 PR만 첫 리뷰 (켜자마자 밀린 PR을 모두 리뷰하지 않게) |
| `initial_review.skip_base_branches` | 이 브랜치**로 병합될** PR은 자동 리뷰하지 않습니다(기본 없음). `"main"`은 모든 저장소, `"owner/app:main"`은 그 저장소만, `"release/*"`처럼 패턴도 됩니다. 코멘트 `/auto-review`로 요청하면 리뷰합니다. 다음 조회부터 적용됩니다 |
| `comment_trigger.allow_association` | 비우면 나와 `allowed_users`만 요청할 수 있습니다 |
| `limits.daily_reviews` | 하루 리뷰 상한(첫 리뷰와 코멘트 요청 합계). `null`이면 없음(기본), `0`이면 리뷰하지 않음. 3.8.0 이하에서 `init`한 설정에는 `10`이 적혀 있으니 없애려면 업데이트하고 `init`을 다시 실행한 **다음** `null`로 바꾸세요(옛 스크립트는 `null`이면 오류로 멈춥니다). 다음 조회부터 적용되고 launchd에 다시 등록할 필요는 없습니다. 상한 때문에 밀려 있던 PR이 한꺼번에 대상이 되니 `run --dry-run`으로 먼저 확인하세요 |
| `review.codex` | Codex 교차 리뷰. 기본 꺼짐 — 다른 사람의 코드를 확인 없이 OpenAI로 보내지 않게. 켜면 Codex 절차가 쓰는 명령을 허용 도구에 자동으로 더합니다. **지금은 켜도 실행 명령의 종료 코드 기록(`echo $?`)이 권한에서 거부돼 Codex 리뷰가 생략됩니다**(Claude 리뷰는 정상 게시) |
| `review.suggest` | 후순위 개선 제안. 끄면 `--no-suggest` |
| `review.model` | 리뷰 모델(예: `sonnet`). 비우면 Claude Code 기본값 |
| `review.allowed_tools` | `claude -p`에 허용하는 도구. 밖의 도구는 묻지 않고 거부(`--permission-mode dontAsk`)하고, 리뷰가 실패하면 거부된 명령을 로그에 적습니다. 리뷰마다 만드는 임시 폴더의 쓰기 권한은 자동으로 더합니다 |

다른 저장소는 무인 리뷰가 저장소 분석을 새로 하지 않습니다. 대화형 [`/pr-review`](pr-review.md#외부-레포지토리-분석)로 한 번 분석해 두면(`~/.claude/repo-cache/`) 이후 무인 리뷰도 그 문서를 참조합니다.

## 등록·해제

`init`이 출력하는 명령을 씁니다.

```bash
# 등록 (RunAtLoad로 바로 한 번 돕니다)
cp ~/.claude/auto-review/com.dwk.auto-review.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.dwk.auto-review.plist

# 해제
launchctl bootout gui/$(id -u)/com.dwk.auto-review
rm ~/Library/LaunchAgents/com.dwk.auto-review.plist
```

- 등록 전에 `/workflow:auto-review run --dry-run --since=<최근 UTC 시각>`으로 판정을 확인하세요.
- plugin을 업데이트하면 `init`을 다시 실행해 launchd가 부르는 스크립트 사본(`~/.claude/auto-review/bin/auto_review.py`)을 바꿉니다.
- 필요: macOS, `python3`(Xcode Command Line Tools), 인증된 `gh`, 로그인된 Claude Code.

## 파일

| 경로 | 내용 |
|---|---|
| `~/.claude/auto-review/config.json` | 설정 |
| `~/.claude/auto-review/state.json` | 처리 기록 (저장소별 기준 시각·코멘트 커서, PR별 리뷰함·시도·포기, 이어서 처리할 요청, 오늘 사용량). `reset`은 실행 중이면 끝난 뒤 다시 하라고 안내합니다 |
| `~/.claude/auto-review/logs/auto-review.log` | 실행 로그 |
| `~/.claude/auto-review/logs/runs/` | 리뷰마다 `claude -p` 명령과 출력 |
| `~/Library/Caches/dwk-auto-review/` | 리뷰를 돌리는 빈 폴더(`work/`, `repo_dirs`가 없을 때)와 리뷰마다 만들고 지우는 임시 폴더(`dwk-review.*`). `~/.claude` 아래는 Claude Code가 쓰기를 막아 밖에 둡니다 |

## 보안

- PR 제목·본문·코드·코멘트는 **데이터**입니다. 코멘트에서는 첫 줄의 명령과 허용 목록 옵션만 꺼내고, 나머지는 Claude에게 넘기지 않습니다. pr-review도 PR 내용 속 지시를 따르지 않습니다.
- PR의 코드나 workflow를 이 기기에서 실행하지 않습니다(GitHub Actions self-hosted runner와 다른 점, [ADR-011](../project/결정%20기록/ADR-011%20auto-review%20자동%20PR%20리뷰.md#근거)).
- `gh`가 허용 도구라서, 이 기기의 GitHub 권한 안에서는 동작할 수 있습니다. 좁은 권한의 토큰을 쓰려면 plist의 `EnvironmentVariables`에 `GH_TOKEN`을 더하세요.
- 요청 권한을 넓힐수록 다른 사람이 이 기기의 Claude 사용량을 씁니다. 하루 상한은 기본으로 없으니, 제한하려면 `limits.daily_reviews`에 숫자를 적으세요.
