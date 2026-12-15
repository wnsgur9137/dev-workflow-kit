---
title: /orchestrate
tags: [workflow, command]
---

# /workflow:orchestrate

상위: [Home](../Home.md) · [README](../../README.md) · 설계: [ADR-010](../project/결정%20기록/ADR-010%20orchestrate%20여러%20이슈%20병렬%20진행.md)

v1.0 MVP처럼 **이슈가 많은 작업을 병렬로** 진행합니다. 설계서의 태스크(또는 이슈 목록)를 이슈·의존 관계로 만들고 묶음으로 나눈 뒤, 이슈마다 별도 git worktree에서 [`/pipeline --unattended`](pipeline.md#무인-실행) 일꾼을 돌립니다. 끝난 PR은 묶음마다 한 번 확인을 받아 차례로 병합합니다.

이슈 하나는 `/pipeline`이 맡고, `/orchestrate`는 나누고 지휘하고 병합합니다. 이름은 GitHub milestone과 헷갈리지 않게 정했습니다 — 이 명령은 milestone을 만들지 않습니다(설계서의 마일스톤이 저장소에 이미 있으면 이슈에 붙이기만 합니다).

## 사용법

```
/workflow:orchestrate <설계서 경로 | --issues=N,N,... | --parent=N> [options]
```

## 예시

```
/workflow:orchestrate docs/design/v1.0-mvp.md               # 설계서 8절 태스크로 이슈를 만들고 진행
/workflow:orchestrate docs/design/v1.0-mvp.md --plan-only   # 이슈·의존·묶음까지만
/workflow:orchestrate --parent=40                           # 상위 이슈 #40의 sub-issue로 진행·이어받기
/workflow:orchestrate --issues=12,13,14 --parallel=2        # 있는 이슈로, 동시 2개
```

## 옵션

| 옵션 | 설명 |
|------|------|
| `<설계서 경로>` | [`/analyze-prd`](analyze-prd.md) 설계서. 8절 "개발 태스크" 표를 읽음 |
| `--issues=N,...` | 이미 있는 이슈로 진행 (의존은 이슈의 blocked-by) |
| `--parent=N` | 상위 이슈의 sub-issue로 진행. 끊긴 작업 이어받기도 이것으로 |
| `--parallel=N` | 동시 일꾼 수 (기본 3, 1~5) |
| `--dev-parallel=N` | 일꾼 안의 [병렬 구현](pipeline.md#8단계-병렬-구현) 수 (기본 2, 1~5, `1`이면 끔). 한꺼번에 도는 에이전트는 최대 `--parallel` × `--dev-parallel`개 |
| `--plan-only` | 이슈·의존·묶음을 만들고 확인받은 뒤 멈춤 |
| `--retry=N,...` | 중단 표시된 이슈를 (원인을 정리한 뒤) 다시 맡김 |
| `--base=<branch>` | base 브랜치 |
| `--no-codex` | 일꾼 리뷰의 Codex 교차 리뷰 끄기 |
| `-h`, `--help` | 도움말 |

## 흐름

| 단계 | 하는 일 | 사람 확인 |
|---|---|---|
| 0 준비 | 규약·게이트·gh 버전(2.94+) 확인, 메인 체크아웃이 clean한 base인지 확인, 깨끗한 worktree에서 게이트 드라이런(빠진 설정·의존성은 일꾼 준비 명령으로) | — |
| 1 계획 | 태스크 → 이슈 초안(라벨·브랜치) → 예상 변경 파일 → 의존 순서 → 묶음. 표로 보여 준 뒤 이슈·상위 이슈·sub-issue·blocked-by를 만듦 | **계획 1회** |
| 2 묶음 준비 | 이슈 상태를 실물로 판정, 필요한 기획서를 **PR 하나로** 먼저 병합(파일은 이슈마다), 디자인 없는 이슈는 보류 | **기획서 PR** |
| 3 일꾼 | 이슈마다 worktree에서 `/pipeline <N> --stop-at=12 --unattended --type --area --branch --dev-parallel` (동시 `--parallel`개, 일꾼 안에서 독립 하위 작업은 다시 병렬 구현) | — |
| 4 병합 | 결과 표 → **묶음마다 한 번** 확인 → PR마다 base 따라잡기 · 게이트 · Ready·CI(`/pipeline --from=13 --stop-at=13`) · 병합 | **묶음마다 1회** |
| 5 다음 묶음 | 막힘이 풀린 이슈로 2부터 반복 → 최종 보고 | — |

- **묶음**: 서로 의존이 없고, 예상 변경 파일(라우팅 표·DI 등록 같은 핫스팟 포함)이 겹치지 않는 이슈들입니다. 겹치면 다음 묶음으로 미룹니다.
- **일꾼이 멈추면** 그 이슈에 규약의 "막힘" 라벨(없으면 표식 코멘트)을 붙이고 사유·사람이 정할 것을 남깁니다. 그 이슈에 막힌 이슈는 보류됩니다. 멈춘 이슈는 자동으로 다시 돌리지 않고, 원인을 정리한 뒤 `--retry=<N>`으로 다시 맡깁니다.
- **병합은 일꾼이 하지 않습니다.** 동시에 병합하면 뒤 PR이 앞 PR을 반영하지 않은 채 CI를 통과할 수 있어, 이 세션이 한 번에 하나씩 base를 따라잡은 뒤 병합합니다. 개인 저장소는 GitHub merge queue를 쓸 수 없습니다.
- **상태 파일이 없습니다.** 이어받을 때는 상위 이슈의 sub-issue·라벨·PR·리뷰 코멘트·worktree 목록으로 어디까지 했는지 판정합니다. 완료는 "이슈 닫힘 또는 PR 병합"입니다(기본 브랜치가 아닌 base로 병합하면 이슈가 자동으로 닫히지 않습니다).
- **게이트**: 사용자에게 물어 정한 게이트는 일꾼에게 `pipeline --gate`로 넘깁니다. 게이트를 끝내 정하지 못하면 병합하지 않습니다.

## 일꾼 실행 방법

| 환경 | 방법 |
|---|---|
| Claude Code | 서브에이전트(`Task`), worktree 격리, 백그라운드 |
| Codex | 이슈마다 `git worktree add`로 폴더를 만들고 `codex exec -C <폴더> --add-dir <저장소>/.git`으로 실행, 끝남은 `.done` 파일로 확인 |
| 둘 다 안 됨 | 이 세션에서 차례로 (병렬 아님) |

> [!WARNING]
> 서브에이전트의 권한 확인은 메인 세션에 뜹니다. 일꾼이 쓰는 명령(git·gh·게이트)을 미리 허용해 두지 않으면 자리를 비운 사이 일꾼이 멈출 수 있습니다. Codex 일꾼은 승인이 필요한 명령에서 실패하므로 sandbox·네트워크 설정을 미리 맞추세요.

## 관련

- [pipeline](pipeline.md) — 이슈 하나의 14단계, 무인 실행
- [analyze-prd](analyze-prd.md) — 설계서(8절 개발 태스크) 만들기
