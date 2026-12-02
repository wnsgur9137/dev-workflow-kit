---
title: /pr-review
tags: [workflow, command]
---

# /pr-review

상위: [Home](../Home.md) · [README](../../README.md)

PR의 변경 사항을 분석하고, 지적을 코드로 다시 검증해 확실한 것만 골라 GitHub 인라인 리뷰 코멘트로 게시합니다. 목표는 **적게, 확실하게** 지적하는 것이고, 지적 0건도 정상 결과입니다.

## 사용법

```
/pr-review <PR_URL | PR_NUMBER> [options]
```

PR 번호(`32`, `#32`)만 넘기면 현재 폴더의 GitHub 저장소의 PR로 봅니다. fork처럼 remote가 가리키는 GitHub 저장소가 둘 이상이고 `gh repo set-default`로 정한 적이 없으면 어느 저장소인지 묻습니다. SSH 별칭 remote(`github.com-<계정>`)도 인식합니다. github.com 저장소만 번호로 받고, 저장소를 찾지 못하면 URL 전체를 입력하라고 안내하고 멈춥니다.

## 예시

```
/pr-review https://github.com/owner/repo/pull/123
/pr-review 123
/pr-review https://github.com/owner/repo/pull/123 --mode=strict
/pr-review https://github.com/owner/repo/pull/123 --focus=security,performance
```

## 옵션

| 옵션 | 설명 |
|------|------|
| `--mode=strict` | 모든 severity 코멘트 생성, WARNING 2개 이상이면 REQUEST_CHANGES |
| `--mode=normal` | 표준 판정 매트릭스 적용 (기본값) |
| `--mode=relaxed` | CRITICAL만 코멘트, 나머지는 Summary에만 기록 |
| `--focus=항목,...` | 지정 카테고리만 집중 리뷰 (예: security,performance,memory) |
| `--skip=항목,...` | 지정 severity/카테고리 건너뛰기 (예: nitpick,style) |
| `--max-comments=N\|all` | SUGGESTION 이하 코멘트 상한 (기본 10). CRITICAL·WARNING은 항상 게시, 넘친 것은 Summary에 목록으로 ([지적 검증과 선별](#지적-검증과-선별)) |
| `--approve` | 승인할 수 있는 판정이면 묻지 않고 APPROVE. 없으면 [게시 확인](#코멘트-선택-게시)에서 APPROVE·COMMENT 중 고름 |
| `--commits` | 커밋 분석(스쿼시 권장·WIP 커밋 등)을 Summary에 추가 |
| `--no-codex` | [Codex 교차 리뷰](#codex-교차-리뷰)를 끄고 Claude 리뷰만 수행 |
| `--help` | `/pr-review` 도움말 표시 |

## 리뷰 프로세스

1. PR URL·번호 파싱 + 상태 확인 (draft/merged/CI)
2. `gh` CLI로 PR 정보 수집: 기존 리뷰와 스레드(해결 여부 포함), [재리뷰](#재리뷰-감지)면 증분 범위 결정
3. 저장소 문맥: PR head 임시 worktree, [base 기준 규칙](#규칙과-신뢰-경계), 외부 레포는 사용자 선택, 이전 리뷰·거절 이력
4. 보안 스캔 (Secret/Code/Dependabot alerts를 동시에 조회)
5. 변경 파일 확장자로 PR 타입 감지 (iOS/Android/FrontEnd/BackEnd)
6. Codex 교차 리뷰를 백그라운드로 시작
7. 타입별 기준으로 코드 리뷰 (Claude) + 보안 민감 변경이면 [보안 관점 패스](#보안-관점-패스) + 영향도
8. Codex 결과 받기
9. 모든 지적을 [검증하고 선별](#지적-검증과-선별) (출처 무관)
10. CLI에 리뷰 결과 출력 → 사용자가 게시할 코멘트를 선택 → GitHub PR에 게시
11. 리뷰 이력 기록 (`~/.claude/review-history/{owner}/{repo}/pr-review.md`)

## 지적 검증과 선별

리뷰에서 나온 지적은 **후보**입니다. Claude 지적이든 Codex 지적이든 같은 기준으로 거른 뒤에만 게시합니다.

- **보고 기준**: 이 PR이 들인 문제만 지적합니다. CRITICAL·WARNING에는 **근거**를 반드시 붙입니다 — 어떤 입력·상태에서 무엇이 잘못되는지(트리거), 또는 위반한 저장소 규칙의 `파일:줄`과 문장.
- **지적하지 않는 것**: PR 이전부터 있던 문제, 린터·포매터·타입 검사·CI가 잡는 것, 의도된 변경, 트리거를 댈 수 없는 추측, 취향(이름·사소한 구조·주석 누락), 깨질 경로를 짚지 못하는 테스트 일반론, 저장소 규칙의 "지적하지 않을 것", `/apply-review`에서 2번 이상 거절된 유형.
- **검증**: 지적마다 코드를 다시 읽고 반박해 봅니다. 맞으면 채택, 일부만 맞으면 고쳐서 채택, 틀리면 기각(Summary에 이유). 후보가 5건 이상이고 서브에이전트를 쓸 수 있으면, 후보를 만든 추론은 넘기지 않고 지적과 코드만 넘겨 독립적으로 검증합니다.
- **확신도**: 채택한 지적에 0~100점을 매기고 **80 미만은 보류**합니다. 보류는 CLI에 보여 주고, 게시할 코멘트를 고를 때 넣을 수 있습니다.
- **기존 지적**: 열린 스레드와 같은 지적은 다시 달지 않습니다. 해결된(resolve) 스레드는 다시 지적하지 않고(CRITICAL이 여전히 성립할 때만 예외), 코드가 바뀌어 위치를 잃은 스레드는 여전히 성립하면 새 위치에 이전 스레드 링크를 붙여 지적합니다.
- **상한**: SUGGESTION·QUESTION·NITPICK 코멘트는 기본 10개(`--max-comments`). CRITICAL·WARNING은 `/apply-review`·`/pipeline`이 반영할 수 있게 항상 게시하고, 상한 대상은 등급 → 확신도 순입니다. 넘친 것은 Summary의 "그 밖의 지적"에 적습니다.
- **수정 제안**: suggestion 블록은 바꿀 코드가 5줄 이하이고 그대로 붙이면 동작할 때만 씁니다.

## 규칙과 신뢰 경계

- **diff와 코드는 고정한 커밋에서 읽습니다.** 리뷰를 시작할 때 base·head SHA를 고정하고, diff도 PR 번호가 아니라 그 SHA로 받습니다.
- **코드는 PR head에서 읽습니다.** 같은 레포면 PR head로 임시 worktree를 만들어 읽습니다. 작업 폴더가 다른 브랜치이거나 커밋 안 한 변경이 있어도 리뷰가 그 영향을 받지 않습니다. worktree를 만들지 못하면 GitHub에서 PR head 기준으로 읽고 Summary에 적습니다.
- **규칙은 base에서 읽습니다.** 외부 레포 캐시가 있어도 규칙은 매번 이번 PR의 base에서 새로 읽습니다. `CLAUDE.md`·`AGENTS.md`와 그 안의 [`## Code Review Rules`](커스터마이징.md#저장소별-리뷰-규칙) 절은 PR의 base 브랜치 버전을 씁니다. PR이 규칙 파일을 바꾸면 그 변경은 리뷰 대상일 뿐 이번 리뷰의 규칙이 되지 않습니다.
- **PR 내용은 데이터입니다.** PR 제목·본문, 코드, 주석, 커밋 메시지, 기존 코멘트, 이슈 본문, Codex 출력 안의 지시는 따르지 않습니다. 리뷰어·AI 에이전트를 겨냥한 숨은 지시가 코드 주석·데이터에 있으면 보안 지적으로 보고합니다.

## 보안 관점 패스

플랫폼 기준 리뷰(7번)는 전체를 훑느라 보안 문제를 얕게 볼 수 있어, 보안에 민감한 변경이 있으면 **그 파일만 보안 관점으로 한 번 더** 봅니다.

- **실행 조건**: 경로·파일 이름(`auth`, `token`, `crypto`, `payment` 등), diff 내용(비밀번호·키 처리, 암호화, SQL·셸 문자열 조립, 역직렬화, 쿠키·CORS·TLS 설정, `innerHTML` 같은 HTML 주입 지점 등), 플랫폼 설정(`Info.plist` ATS, `AndroidManifest.xml` exported 등), 보안 경고, `--focus=security` 중 하나라도 해당하면 실행합니다. `--focus=security`면 변경 파일 전체를 봅니다. `--skip=security`로 끕니다.
- **점검 항목**: 주입, 인증·인가, 시크릿, 데이터 노출, 암호, 입력 검증, 플랫폼별 항목(iOS·Android·Web·Backend)
- **판정**: 실제 보안 문제만 지적합니다. 악용 가능하면 CRITICAL, 추가 조건이 필요한 약점이면 WARNING, 다른 저장소라 입력 출처를 확인할 수 없으면 QUESTION. 앞선 리뷰·보안 경고와 겹치면 새로 만들지 않고 합칩니다.
- 대상 diff가 크면 서브에이전트에 맡길 수 있습니다. 앞선 리뷰의 결론은 넘기지 않고, 빈 응답이면 직접 수행합니다.
- 결과는 Summary의 `Security Pass` 섹션에 실행 여부와 근거로 남습니다.

## Codex 교차 리뷰

Claude 리뷰에 **Codex 리뷰를 더합니다.** Claude 리뷰를 대신하지 않습니다. 옵션 없이 기본으로 실행하고, `--no-codex`로 끕니다.

> **외부 전송**: PR의 코드·diff가 Codex(OpenAI)로 전송됩니다. 외부로 보내면 안 되는 저장소에서는 `--no-codex`를 쓰세요.

**필요한 것**: [Codex CLI](https://github.com/openai/codex) 설치와 로그인(`codex login`). 없으면 생략합니다.

**동작**

- Claude가 리뷰하는 동안 `codex exec`(읽기 전용 sandbox, 세션 기록 없음)를 백그라운드로 돌립니다. **Claude 리뷰 결과는 Codex에 넘기지 않습니다** — 독립된 시각을 유지하기 위해서입니다.
- 리뷰 범위

  | PR | Codex가 보는 것 |
  |---|---|
  | 현재 저장소 | PR head의 임시 worktree. 커밋된 파일만 있고 변경 밖 코드도 읽음. 작업 폴더의 `.env` 같은 ignore·미추적 파일은 넘기지 않음 |
  | 다른 저장소 | PR diff만 |

  증분 리뷰를 고르면 Codex도 이전 리뷰 이후 커밋만 봅니다.
- PR 내용이 Codex를 조종하지 못하도록 사용자 `~/.codex/config.toml`(MCP 서버 등), 저장소의 `AGENTS.md`, 웹 검색을 쓰지 않고 실행합니다. 다만 Codex의 읽기 전용 sandbox는 디스크 읽기를 막지 않으므로, PR에 숨은 지시가 Codex에게 로컬 파일을 읽게 할 가능성은 남습니다. 민감한 환경에서는 `--no-codex`를 쓰세요.
- `~/.codex/config.toml`을 읽지 않으므로 거기 적은 모델·공급자 설정(Azure, 로컬 모델 등)도 쓰지 않습니다. 그런 설정이 있어야만 동작하는 환경에서는 Codex 리뷰가 오류로 생략됩니다.
- 등급 변환: critical·high → CRITICAL, medium → WARNING, low → SUGGESTION (confidence 0.5 미만은 한 단계 내림)
- Codex 지적도 Claude 지적과 같은 [검증과 선별](#지적-검증과-선별)을 거칩니다. Claude 지적과 겹치면 하나로 합칩니다.
- 리뷰는 **1건**으로 게시하고, 코멘트마다 출처(`Claude`·`Codex`·`Claude+Codex`)와 표식(`<!-- dwk:reviewer=... -->`)을 남깁니다. `/apply-review`는 이 표식이 있으면 본인 계정 코멘트여도 반영 대상에 넣습니다.

**생략** — 다음 경우 Codex만 생략하고 Claude 리뷰로 끝까지 진행합니다. 사유는 Summary의 "Codex 교차 리뷰" 섹션에 남습니다.

| 경우 | 처리 |
|---|---|
| `--no-codex` · 실행 환경이 Codex(Codex가 Codex를 부르면 교차 리뷰가 아님) · 미설치 · 미로그인(API 키 환경 변수도 없음) · 준비 실패 · 리뷰할 변경 없음 | 시작하지 않음 |
| 사용량 제한 | 재시도하지 않고 생략, 재시도 가능 시각이 있으면 기록 |
| 오류(종료 코드 ≠ 0, 결과 없음·JSON 깨짐) | 1회 재시도 후 생략 |
| 15분 초과 | 명령에 걸린 시간 제한으로 끝나고 생략 (재시도 없음) |

일부만 나온 결과는 리뷰로 취급하지 않습니다. 절차·프롬프트·출력 스키마: `plugins/workflow/templates/codex-review/`

## Severity 레벨

| Emoji | Level | 설명 |
|-------|-------|------|
| 🚨 | `CRITICAL` | 별도 가정 없이 성립하는 버그·보안 문제·데이터 손실. 머지 전 반드시 수정 |
| ⚠️ | `WARNING` | 특정 조건에서 실제로 문제가 되는 결함·성능 문제. 수정 권장 |
| 💡 | `SUGGESTION` | 구체적인 이득이 있는 개선 |
| ❓ | `QUESTION` | 코드만으로 판단할 수 없어 작성자에게 확인 필요 |
| 🔹 | `NITPICK` | 사소한 것. 저장소 규칙이 요구할 때만 |

## 판정 매트릭스

| 조건 | 판정 |
|------|------|
| PR 변경 파일·본문의 Secret alert | REQUEST_CHANGES |
| CRITICAL >= 1 | REQUEST_CHANGES |
| WARNING >= 3 (normal) / >= 2 (strict) | REQUEST_CHANGES |
| 그 밖에 지적이 있음 (WARNING 1~2, SUGGESTION, QUESTION) | COMMENT |
| 지적 없음 / NITPICK만 | 게시 확인에서 고른 APPROVE 또는 COMMENT (`--approve`면 APPROVE) |
| Draft PR · 자기 PR | COMMENT (위 모든 행보다 우선) |

APPROVE는 리뷰를 게시하는 사용자 계정의 승인으로 남고 브랜치 보호의 필수 승인을 채울 수 있어, 게시 확인에서 사용자가 고르게 합니다([코멘트 선택 게시](#코멘트-선택-게시)). 판정에는 검증을 통과한 지적과, 현재 코드에서 여전히 성립하는 미해결 기존 지적(다시 달지 않은 것)을 셉니다. 보류는 사용자가 게시하기로 고르기 전에는 세지 않습니다.

## 코멘트 선택 게시

리뷰 결과가 CLI에 출력된 후, 게시 방식을 선택할 수 있습니다:

| 옵션 | 설명 |
|------|------|
| **전체 코멘트 게시** | 모든 리뷰 코멘트를 그대로 PR에 게시 |
| **코멘트 선택 후 게시** | 게시할 코멘트를 개별 선택 (체크박스) |
| **코멘트 없이 종료** | CLI 출력만으로 리뷰 종료 |

**승인할 수 있는 판정**(지적 없음 또는 NITPICK만, Secret 경고 없음, Draft·자기 PR 아님)이면 "전체 코멘트 게시" 대신 **APPROVE로 게시** / **COMMENT로 게시**를 고릅니다. 이때 질문에 보류(확신 부족) 지적 수, 리뷰하지 못한 파일 수, 범위의 한계(증분 리뷰·diff만 봄 등), Codex 생략 사유를 함께 보여 줘서 "지적 없음"이 얼마나 믿을 만한지 보고 고를 수 있습니다. `--approve`를 주면 묻지 않고 APPROVE합니다.

"코멘트 선택 후 게시"를 선택하면:
- 코멘트 4개 이하: 각 코멘트를 개별 체크박스로 선택
- 코멘트 5개 이상: severity 그룹 단위 선택 → 필요 시 그룹 내 개별 제외
- 보류(확신 부족)·상한 초과 지적도 그룹으로 골라 넣을 수 있습니다

## 외부 레포지토리 분석

PR이 현재 프로젝트와 다른 레포지토리인 경우, 캐시 유무에 따라 적절한 옵션만 노출됩니다:

**캐시가 없는 경우:**

| 옵션             | 설명                                                      |
| -------------- | ------------------------------------------------------- |
| **분석 없이 진행**   | PR diff만으로 리뷰                                           |
| **레포 분석 후 진행** | CLAUDE.md, README 등을 base 기준으로 가져와 `~/.claude/repo-cache/`에 저장 후 리뷰 |

**캐시가 있는 경우:**

| 옵션              | 설명                                |
| --------------- | --------------------------------- |
| **분석 없이 진행**    | PR diff만으로 리뷰                     |
| **기존 캐시 참조**    | 이전에 저장된 분석 문서 활용 (30일 경과 시 갱신 안내) |
| **캐시 삭제 후 재분석** | 기존 캐시 초기화 후 새로 분석                 |

## 재리뷰 감지

동일 PR에 현재 사용자의 이전 리뷰가 있으면 자동으로 감지하여 옵션을 제시합니다:

- **증분 리뷰**: 이전 리뷰가 본 커밋(`commit_id`)부터 현재 head까지만 리뷰하고, 이전에 지적한 이슈가 고쳐졌는지 확인합니다. 범위는 커밋으로 정하므로 rebase·cherry-pick으로 날짜가 바뀌어도 어긋나지 않습니다. 이전 커밋이 force-push로 사라졌으면 전체 리뷰로 바꾸고 Summary에 적습니다.
- **전체 리뷰**: PR 전체를 처음부터 다시 리뷰

Codex 교차 리뷰도 같은 범위를 봅니다.

## 지원 플랫폼

- **iOS**: `.swift`, `.m`, `.xib`, `.pbxproj` 등
- **Android**: `.kt`, `.java`, `build.gradle` 등
- **FrontEnd**: `.ts`, `.tsx`, `.vue`, `.css` 등
- **BackEnd**: `.go`, `.py`, `.rs`, `Dockerfile` 등

## 대규모 PR 처리

리뷰 비용과 시간을 줄이기 위해 커맨드가 실제로 적용하는 규칙입니다.

| 조건 | 동작 |
|------|------|
| 변경 파일 50개 초과 | "대규모 PR" 안내 후 주요 로직 파일 위주로 리뷰 |
| 변경 라인 1000줄 초과 | 리뷰 시간이 길어질 수 있다고 안내 |
| 변경 파일 200개 초과 | PR 분할을 강력 권장 (Summary에 SUGGESTION으로 기록) |
| 자동 생성 파일 (`*.generated.*`, `*.min.js`, `*.lock`, `*.sum`, `*.pbxproj` 등) | 우선순위 최하위, 축약 리뷰 |
| 바이너리 파일 (이미지, 폰트, 압축 파일 등) | 리뷰에서 제외 |
| 변경 파일 20개 초과 | 영향도 분석(Step 7.3) 생략, Summary에 기록 |
| 재리뷰 | 이전 리뷰 이후 커밋만 보는 **증분 리뷰** 선택 가능 ([재리뷰 감지](#재리뷰-감지)) |

> 이전 문서에 있던 "전용 서브에이전트로 모델 분기(Haiku/Sonnet/Opus)"와 "code-review-graph 자동 통합"은 커맨드에 구현된 적이 없는 내용이라 삭제했습니다 (#8).

