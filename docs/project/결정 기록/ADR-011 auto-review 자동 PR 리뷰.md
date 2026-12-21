---
title: ADR-011 auto-review 자동 PR 리뷰
tags: [adr]
status: accepted
date: 2026-12-15
---

# ADR-011 auto-review 자동 PR 리뷰

상위: [[Home]] · 관련: [[pr-review]] · [[auto-review]]

## 맥락

다른 프로젝트에 PR이 생기면 이 기기(self-host)에서 `/workflow:pr-review`로 리뷰를 남기고 싶다. pr-review에는 3.2.0부터 `--unattended`(무인 실행)가 있어 리뷰 자체는 사람 없이 돌릴 수 있다. 남은 문제는 다음이다.

- PR이 생긴 것을 무엇이 감지해 리뷰를 시작할지.
- 리뷰 한 번은 Claude 사용량이 크므로 언제, 몇 번 돌릴지.
- 사람이 추가로 리뷰를 요청할 길(이 기기에 접속하지 않고).
- 무인 pr-review가 다른 저장소의 PR에서 Step 3.4(다른 레포 분석 옵션)에서 멈춘다.

## 결정

1. **감지: launchd 주기 확인** — 기본 5분마다 `gh`로 대상 저장소의 열린 PR과 새 이슈 코멘트(`issues/comments?since=`)를 조회한다. 저장소당 2회 호출이고 Claude를 쓰지 않는다. 실측: `gh pr list` 1회 CPU 약 0.05초.
2. **대상: 설정에 적은 저장소의 모든 PR** (`~/.claude/auto-review/config.json`).
3. **첫 리뷰: PR마다 처음 한 번만** — Ready PR의 head가 `settle_min`(기본 5분) 동안 바뀌지 않으면 리뷰한다. 이후 push는 자동으로 리뷰하지 않는다. Draft·봇 PR·설정 이전에 열린 PR은 제외한다. 게시하지 못하고 끝나면 다음 조회에서 다시 시도하고 3회 실패하면 포기한다(`reset`으로 되살림).
4. **추가 리뷰: PR 코멘트 `/auto-review`** — 첫 줄이 정확히 이 명령으로 시작하는 새 코멘트만 본다. 옵션은 허용 목록(`full`·`--mode`·`--focus`·`--skip`·`--no-suggest`·`--no-codex`)만 받고 값 형식까지 확인한다. 코멘트의 나머지 내용은 Claude에게 넘기지 않는다. `full`은 pr-review `--full`(새 옵션)로, 없으면 증분 리뷰다.
5. **요청 권한: 저장소 권한자** — 코멘트의 `author_association`이 OWNER·MEMBER·COLLABORATOR이거나, 이 기기의 `gh` 사용자이거나, `allowed_users`에 있으면 받는다. 그 밖·봇·수정된 코멘트는 반응 없이 무시한다. auto-review가 쓰는 답글에는 표식(`<!-- dwk:auto-review -->`)을 넣어 다시 명령으로 읽지 않는다.
6. **처리 표시: 반응** — 받으면 👀, 게시하면 👀를 지우고 🚀, 거절·실패면 😕와 사유 답글. 내가 단 🚀·😕가 있는 코멘트는 처리한 것으로 보므로 로컬 기록이 지워져도 두 번 처리하지 않는다. 받은 요청(👀)은 코멘트 커서와 함께 처리 기록의 `pending`에 저장해, 리뷰 도중 프로세스가 끝나도 다음 실행이 이어서 처리한다. 실패 답글에는 정해진 사유(pr-review 중단 지점·실행 오류·시간 초과)와 로그 파일 이름만 쓰고, 오류 원문은 로컬 로그에만 남긴다.
7. **사용량 제한** — 같은 PR은 `per_pr_cooldown_min`(기본 10분)에 한 번, 하루 상한 `daily_reviews`는 기본으로 없고(`null`), 숫자를 적으면 첫 리뷰와 코멘트 요청이 나눠 쓴다(2026-12-22 변경 — 처음 기본값 10회는 저장소를 여러 개 등록하면 금방 닿아 리뷰가 다음 날로 밀렸다). 마지막 리뷰 이후 새 커밋이 없으면 `full`이 아닌 요청은 거절한다. 같은 PR에 쌓인 요청은 하나로 합치고, `full`이 하나라도 있으면 전체 리뷰한다. 리뷰는 한 번에 하나씩 돌고, `run`과 `reset`은 같은 잠금 파일로 처리 기록을 함께 고치지 않는다.
8. **실행: `claude -p "/workflow:pr-review <URL> --unattended …"`** — `--permission-mode dontAsk`와 허용 도구 목록, `--strict-mcp-config`, `--no-session-persistence`. 성패는 pr-review 무인 실행의 마지막 줄(`무인 실행: 게시함(…) | 중단(…)`)로 정한다. Codex 교차 리뷰는 기본으로 끈다(다른 사람의 코드를 확인 없이 외부로 보내지 않음). 켜면 Codex 절차가 쓰는 명령(`codex`·`perl … codex exec`·`echo`)을 허용 도구에 더한다.
9. **pr-review 무인 Step 3.4: 중단 → 캐시 참조 또는 분석 없이** — 저장된 분석 문서가 있으면 참조하고, 없으면 diff만으로 리뷰한다. 새 분석·캐시 삭제는 하지 않는다(사람이 대화형으로 고른다). `repo_dirs`에 로컬 clone이 있으면 그 폴더에서 돌려 같은 레포 경로(PR head worktree)를 쓴다.
10. **이번 범위는 만들기까지** — `init`은 설정·스크립트 사본·plist를 만들고 launchd에 등록하지 않는다. 등록·해제 명령은 출력만 한다.

## 근거

- **launchd vs Actions self-hosted runner**: runner는 몇 초 안에 반응하고 PR 화면에 check가 남지만, 개인 계정은 저장소마다 runner·workflow 파일을 둬야 하고, `pull_request` 이벤트는 PR 브랜치의 workflow를 돌리므로 fork PR이 이 기기에서 명령을 실행할 수 있다. launchd는 저장소에 아무것도 두지 않고 PR의 코드·workflow를 이 기기에서 실행하지 않는다. 몇 분 늦는 것은 리뷰 용도에 문제가 되지 않는다.
- **첫 리뷰 한 번만**: push마다 리뷰하면 사용량이 push 수만큼 는다. 더 필요한 리뷰는 사람이 코멘트로 고른다.
- **반응 기반 표시**: 답글은 PR을 시끄럽게 만든다. 성공은 반응으로 충분하고, 사람이 읽어야 할 거절·실패만 답글로 남긴다.
- **상태 파일**: pipeline·orchestrate는 실물로 진행을 판정하지만, 여기서는 "이 PR을 이미 자동 리뷰했는가"·"어디까지 코멘트를 읽었는가"를 GitHub만으로 싸게 알 수 없다. 처리 기록(`state.json`)을 두되, 코멘트 요청의 중복 방지는 GitHub의 반응으로도 확인한다.

## 결과 / 트레이드오프

- 리뷰는 이 기기의 `gh` 계정 이름으로 게시되고 승인하지 않는다. 다른 사람이 요청한 리뷰도 내 사용량과 이름으로 남는다.
- `gh`를 허용 도구로 주므로, 프롬프트 인젝션이 pr-review의 신뢰 경계를 넘으면 이 기기의 GitHub 권한 안에서 동작할 수 있다. 좁은 권한의 `GH_TOKEN`을 launchd 환경에 두면 줄일 수 있다.
- 다른 레포를 clone 없이 리뷰하면 PR head worktree가 없어 호출부 추적 등이 GitHub 조회로 제한된다.
- 기기가 꺼져 있던 동안의 PR·코멘트는 다시 켜졌을 때 처리한다(코멘트 커서·처리 기록).
- plugin 업데이트 뒤 `init`을 다시 해야 launchd가 부르는 스크립트 사본이 바뀐다.

## 재검토 조건

- 바로 반응하는 것이 필요해지거나, 대상 저장소가 모두 조직의 비공개 저장소가 되면 Actions runner(`pull_request_target`)를 다시 본다.
- 첫 리뷰가 자주 포기로 끝나면(예: 무인 중단 지점) pr-review 무인 결정표를 다시 본다.
- Claude 사용량이 너무 많이 들면 하루 상한을 정하거나 요청 권한 기본값(저장소 권한자)을 "나만"으로 좁히는 것을 검토한다.
