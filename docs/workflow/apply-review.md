---
title: /apply-review
tags: [workflow, command]
---

# /apply-review

상위: [Home](../Home.md) · [README](../../README.md)

PR에 달린 리뷰 코멘트를 분석하여 로컬 코드에 자동으로 반영합니다.

## 사용법

```
/apply-review <PR_NUMBER_OR_URL> [options]
```

## 예시

```
/apply-review 32
/apply-review https://github.com/owner/repo/pull/32
/apply-review 32 --reviewer=octocat
/apply-review 32 --auto-commit
```

## 옵션

| 옵션 | 설명 |
|------|------|
| `--reviewer=username` | 특정 리뷰어의 코멘트만 반영 |
| `--auto-commit` | 확인 없이 자동 커밋 (push는 여전히 확인) |
| `--branch=name` | 변경 사항을 새 브랜치에 적용 |
| `--unattended` | 무인 실행: 확인 없이 AGREE·PARTIAL 반영 → 자동 메시지 커밋 → push → 답글. 이전 기록이 있으면 증분 반영. 닫힌 PR·다른 사용자의 PR·브랜치 불일치·커밋 안 한 변경·push 안 한 로컬 커밋(로컬 HEAD ≠ PR head)·fast-forward 불가·민감 파일·push 거부·`--branch` 동시 사용은 중단. [`/pipeline --unattended`](pipeline.md#무인-실행)가 넘기는 옵션이며, 없으면 모든 확인을 그대로 함 |
| `--help` | `/apply-review` 도움말 표시 |

## 반영 프로세스

1. PR 정보 수집 + 브랜치/레포지토리 검증
2. 이전 반영 기록 확인 (증분/전체/제외항목 재확인)
3. 리뷰 코멘트 수집 및 분류 (`/pr-review`가 남긴 `<!-- dwk:reviewer=... -->` 표식 코멘트는 본인 계정이어도 포함 — Claude·Codex 지적)
4. AI 합당성 판단
5. 사용자 확인 (전체 진행/전체 취소/개별 선택)
6. 대규모 변경 감지 + 브랜치 분리 제안
7. 코멘트 반영 (병렬 agent 활용)
8. 반영 결과 검증
9. 커밋 / Push / PR 생성 옵션
10. 리뷰 코멘트별 답글 작성 옵션 (초안 확인 후 게시)
11. 반영 기록 저장

## 리뷰 코멘트 답글

반영 결과를 PR 전체 코멘트 하나로 모으지 않고, **원래 리뷰 코멘트 스레드에 답글**로 남깁니다.

| 경우 | 답글 내용 |
|------|----------|
| 반영함 | ✅ 반영 내용 1~2줄 + 커밋 링크 |
| 반영하지 않음 | ⏭️ 이유 1~2줄 |
| 질문 | 💬 코드 컨텍스트 기반 답변 |

- 게시 전 답글 초안을 표로 보여주고 확인받습니다. INFO·칭찬 코멘트에는 답글을 달지 않습니다.
- 인라인 코멘트는 `gh api`로 스레드 답글을 게시하고, 답글 스레드가 없는 리뷰 본문·일반 코멘트는 원문 인용과 함께 PR 코멘트로 게시합니다.
- 반영 기록은 `~/.claude/review-history/{owner}/{repo}/apply-review-pr-{number}.json`에 저장됩니다.

## AI 판정

| 판정         | 설명                       |
| ---------- | ------------------------ |
| ✅ AGREE    | 동의 — 코멘트대로 반영            |
| 🔶 PARTIAL | 부분 동의 — AI 대안으로 반영       |
| ❌ DISAGREE | 반대 — 반영 비추천 (사용자가 강제 가능) |
| ⏭️ SKIP    | 건너뜀 — 질문/정보성 코멘트         |

## 증분 반영

동일 PR에 대해 `/apply-review`를 재실행하면 이전 반영 기록을 감지하여 옵션을 제시합니다:

- **증분 반영**: 이전 반영 이후 새로 추가된 코멘트만 반영
- **처음부터 다시 확인**: 모든 코멘트를 대상으로 전체 프로세스 진행
- **이전 제외 항목만 재확인**: DISAGREE/SKIP이었던 코멘트만 재판단
