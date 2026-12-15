---
name: orchestrate
description: 여러 이슈를 병렬로 진행합니다. 설계서의 태스크(또는 이슈 목록)를 이슈·의존 관계로 만들고 묶음으로 나눈 뒤, 이슈마다 별도 worktree에서 /pipeline 무인 실행 일꾼을 돌리고, 끝난 PR을 묶음마다 한 번 확인받아 차례로 병합합니다. v1.0 MVP처럼 이슈가 많은 작업에 씁니다.
argument-hint: "<설계서 경로 | --issues=N,N,... | --parent=N> [--parallel=N] [--dev-parallel=N] [--plan-only] [--retry=N,N,...] [--base=<branch>] [--no-codex] [-h|--help]"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, AskUserQuestion, Task, Skill
---

# /orchestrate

> **실행 환경** — 이 절차는 Claude Code와 Codex 모두에서 따른다. Claude Code가 아닌 환경(Codex 등)에서는:
> - 인자: 본문에서 인자 자리가 `$`로 시작하는 자리표시자 그대로 보이면, 사용자가 이 skill을 부른 메시지에서 skill 이름 뒤의 내용을 인자로 쓴다.
> - 경로: `$`로 시작하는 플러그인 루트 변수가 그대로 보이면, 이 `SKILL.md`가 있는 폴더의 두 단계 위(`../..`)를 플러그인 루트로 쓴다.
> - 사용자에게 묻기: `AskUserQuestion`이 없으면 같은 질문과 선택지를 번호 목록으로 보여 주고 답을 기다린다. 이 skill은 **사람과 대화하는 세션에서** 돌린다 — 대화할 수 없는 실행(예: `codex exec`)이면 시작하지 말고 그 사실을 보고한다. 무인으로 도는 것은 일꾼뿐이다.
> - 일꾼 실행은 아래 "일꾼 실행" 절의 환경별 방법을 따른다. 병렬로 돌릴 수단이 없으면 일꾼을 하나씩 차례로 돌린다(그 사실을 보고한다).
> - GitHub·`git fetch`/`push`는 네트워크가 필요하다. sandbox 때문에 실패하면 권한 상승 승인을 요청한다.

GitHub 작업은 `gh` CLI로 한다(`gh auth status`로 인증 확인). 의존 관계 기록에 gh 2.94 이상이 필요하다(`gh issue edit --add-blocked-by`·`--add-sub-issue`).

여러 이슈를 **계획 → 묶음별 병렬 구현 → 묶음별 차례 병합**으로 진행한다. 이슈 하나는 `/pipeline`이 맡고, 이 skill은 이슈들을 나누고 지휘하고 병합한다. 설계 근거: `docs/project/결정 기록/ADR-010 orchestrate 여러 이슈 병렬 진행.md`.

```
 0 준비          저장소·규약·게이트·worktree 드라이런
 1 계획          태스크 → 이슈·상위 이슈·의존(blocked-by)·라벨·브랜치 → 묶음 → 확인
 2 묶음 준비     이슈 상태 판정 · 기획서 PR 하나(필요할 때) · 디자인 확인
 3 일꾼 실행     이슈마다 worktree에서 /pipeline <N> --stop-at=12 --unattended
 4 병합          결과 표 → 묶음 단위 확인 → PR마다 base 따라잡기·게이트·Ready·CI·병합
 5 다음 묶음     막힘이 풀린 이슈로 2부터 반복 → 최종 보고
```

**`/pipeline`의 규약·원칙을 그대로 쓴다.** 규약 문서(라벨·실행 매트릭스·게이트·브랜치 규칙)는 `/pipeline` 0단계와 같은 방법으로 찾고, 원칙 A(Draft 유지)·B(실물로 판정, 상태 파일 없음)·C(게이트)를 따른다. 이 skill은 그 절차를 다시 구현하지 않는다.

한국어로 응답한다. 단계마다 결과를 한 줄로 보고하며 진행한다.

## 입력 인자

사용자가 넘긴 인자: `$ARGUMENTS`

- `<설계서 경로>`: `/analyze-prd`가 만든 설계서(또는 같은 형식의 문서). **8절 "개발 태스크" 표**에서 태스크를 읽는다
- `--issues=N,N,...`: 이미 있는 이슈들로 진행 (이슈 생성 생략, 의존은 이슈의 blocked-by를 읽음)
- `--parent=N`: 상위 이슈 N의 sub-issue들로 진행. **이어받기**도 이것으로 한다
- `--parallel=N`: 동시에 돌릴 일꾼 수 (기본 3, 1~5). 범위 밖이면 기본값을 쓰고 경고한다
- `--dev-parallel=N`: 일꾼마다 pipeline 8단계에서 동시에 돌릴 구현 일꾼 수 (기본 2, 1~5). 범위 밖이면 기본값을 쓰고 경고한 뒤 일꾼에게 넘긴다. 한꺼번에 도는 에이전트는 최대 `--parallel` × `--dev-parallel`개이므로(기본 6) 사용량·로컬 빌드 자원에 맞춰 줄인다. `1`이면 이슈 안 병렬 구현을 끈다
- `--plan-only`: 1단계(이슈·의존·묶음 생성과 확인)까지만 하고 멈춘다
- `--retry=N,N,...`: "중단(사람 대기)"으로 표시된 이슈 중 사람이 원인을 정리한 것을 다시 맡긴다(아래 "중단 표시")
- `--base=<branch>`: base 브랜치. 미지정 시 `/pipeline`과 같은 방법으로 추론
- `--no-codex`: 일꾼의 `/pr-review`에 그대로 넘긴다
- `-h`, `--help`: 도움말 출력 후 종료

설계서·`--issues`·`--parent` 중 **정확히 하나**가 있어야 한다. 없거나 둘 이상이면 도움말을 출력하고 멈춘다.

### Help Mode

`-h`/`--help`면 아래만 출력하고 아무것도 실행하지 않는다.

```
=== /orchestrate 도움말 ===

Usage: /orchestrate <설계서 경로 | --issues=N,N,... | --parent=N> [options]
Example: /orchestrate docs/design/v1.0-mvp.md
         /orchestrate docs/design/v1.0-mvp.md --plan-only    # 이슈·의존·묶음만 만들기
         /orchestrate --parent=40                            # 이어받기
         /orchestrate --parent=40 --retry=43                 # 중단된 #43을 정리한 뒤 다시 맡기기
         /orchestrate --issues=12,13,14 --parallel=2

-- 단계 --
  0 준비  1 계획  2 묶음 준비(기획서 PR·디자인)  3 일꾼 실행(병렬)  4 병합(묶음마다 확인)  5 다음 묶음

-- 옵션 --
  --issues=N,...  이미 있는 이슈로 진행        --parent=N     상위 이슈의 sub-issue로 진행·이어받기
  --parallel=N    동시 일꾼 수 (기본 3, 1~5)   --plan-only    계획까지만
  --retry=N,...   중단된 이슈 다시 맡기기      --base=<b>     base 브랜치
  --dev-parallel=N 일꾼 안의 병렬 구현 수 (기본 2, 1이면 끔)
  --no-codex      일꾼 리뷰의 Codex 교차 리뷰 끄기
  -h, --help      이 도움말

-- 사람이 확인하는 곳 --
  계획(이슈·의존·묶음) 1회 · 묶음마다 기획서 PR · 묶음마다 병합 1회
  일꾼은 묻지 않고 진행하다 판단이 필요하면 그 이슈만 멈춘다(/pipeline --unattended)
========================
```

---

## 용어

- **완료**: 이슈가 닫혔거나, 그 이슈의 PR이 병합됨. base가 기본 브랜치가 아니면 `Closes #N`으로 이슈가 닫히지 않으므로 **PR 병합으로 판정**한다. 의존 판정("막는 이슈가 모두 완료")도 이 정의를 쓴다.
- **이슈의 브랜치·PR 찾기**: 이름을 다시 계산하지 않고 실물에서 찾는다.
  1. `gh pr list -R <owner>/<repo> --state all --search "<N> in:body" --limit 100 --json number,state,headRefName,baseRefName,body,isDraft`로 받아, 본문에 **닫는 키워드**(`(close[sd]?|fix(e[sd])?|resolve[sd]?) #<N>\b`, 대소문자 무시)가 있고 base가 `<base>`인 PR만 그 이슈의 PR로 본다. 일꾼의 PR은 `/create-pr`가 브랜치 이름의 번호로 `Closes #N`을 넣는다. `Refs #N`만 있는 PR(묶음 기획서 PR)은 그 이슈의 PR이 아니다. `closingIssuesReferences`는 기본 브랜치가 아닌 base에서 비어 있으므로 쓰지 않는다.
  2. PR이 없으면 `git ls-remote --heads origin`과 `git branch --list`에서 **번호 자리가 정확히 `<N>`인** 브랜치를 찾는다 — 기본 규칙이면 정규식 `(^|/)<N>(-|$)`, 규약 규칙이면 그 규칙의 번호 자리를 뽑아 비교한다(`feat/12-login`은 #1의 브랜치가 아니다).
  3. 병합되지 않고 닫힌(`CLOSED`) PR은 그 이슈의 PR로 세지 않는다(계획 표·보고에 참고로만 적는다). 그 PR의 head 브랜치가 원격에 남아 있으면 2에서 그 브랜치를 찾아 이어 쓴다 — 버린 작업이면 사람이 브랜치를 지운 뒤 `--retry`한다.
  4. 열린(`OPEN`) PR이나 브랜치가 둘 이상이면 그 이슈를 **중단(사람 대기)**으로 둔다. "브랜치 없음"은 로컬·원격 모두 없다는 뜻이다.
- **중단 표시**: 일꾼이나 병합 단계가 멈춘 이슈에는 규약의 "막힘" 라벨(예: `🚧Blocked`)을 붙이고, 규약에 없으면 첫 줄이 `<!-- dwk:orchestrate-stopped -->`인 이슈 코멘트를 남긴다. 코멘트에는 멈춘 단계·사유·사람이 정할 것·재개 방법(`/orchestrate --parent=<상위> --retry=<N>`)을 적는다. 표시된 이슈는 `--retry`로 지정되기 전까지 **다시 맡기지 않는다**(같은 실행 안에서도). `--retry`로 다시 맡길 때 "막힘" 라벨을 떼고 `<!-- dwk:orchestrate-retry -->` 코멘트를 남긴다 — 표시 판정은 두 표식 중 나중 것을 본다.
- **보류**: 막는 이슈가 완료되지 않았고 이번 실행에서 그 막는 이슈를 더 진행할 수 없는(중단·보류·병합 제외) 이슈. 디자인이 준비되지 않은 이슈도 보류다.

## 0단계: 준비

1. **저장소·규약** — `/pipeline` 0단계의 방법으로 저장소(`<owner>/<repo>`)·base·규약 문서를 정한다. 규약 문서가 없으면 **중단**한다(`/orchestrate`는 이슈·라벨 체계가 있어야 한다). 병합 방식 관례(`git log --merges`)를 확인한다. **rebase 병합 관례**면 4.2의 base 따라잡기(merge commit)와 맞지 않으므로 4.1 확인에서 이 묶음을 squash로 병합할지 함께 묻는다.
2. **메인 체크아웃** — 이 세션의 작업 폴더가 base 브랜치이고 워킹트리가 clean해야 한다. 아니면 **중단**하고 정리할 것을 알린다. `git fetch origin && git pull --ff-only`로 base를 최신으로 맞춘다. 4단계 병합은 이 체크아웃에서 한다.
3. **게이트** — `/pipeline` 원칙 C로 게이트 명령을 정한다. 원칙 C의 3번에서 **사용자에게 물어 정했으면** 그 명령을 일꾼에게 `--gate`로 넘긴다(일꾼은 무인이라 다시 묻지 못한다). 끝내 없으면 "게이트 없음"으로 진행하되 **4단계에서 병합하지 않는다** — 첫 묶음의 일꾼이 끝나면 결과 표를 보여 주고 최종 보고로 간다(다음 묶음은 앞 묶음 병합이 필요하다).
4. **worktree 드라이런** — `git worktree add --detach <W>/dryrun origin/<base>`로 깨끗한 폴더를 만들고 그 안에서 게이트를 한 번 돌린다. 메인 체크아웃에서는 통과하는데 여기서 실패하면 원인은 대개 커밋되지 않은 설정·의존성(`.env`·`local.properties`·`node_modules`·`Pods`·생성 코드)이다. 무엇이 필요한지 찾아 **일꾼 준비 명령**(복사·링크·설치)으로 정하고 다시 돌려 통과시킨다. 준비 명령이 만드는 파일은 `.gitignore`에 걸리는 것이어야 한다(아니면 일꾼의 pipeline 0단계 dirty 검사에 걸린다). 통과시키지 못하면 사용자에게 보고하고 멈춘다. 게이트 뒤 `git -C <W>/dryrun status --porcelain`이 비어 있어야 한다 — 게이트가 ignore되지 않은 산출물(리포트·스냅샷·생성 코드)을 남기면 일꾼의 재개와 4.2의 clean 검사가 매번 걸리므로, 그 경로를 보여 주고 `.gitignore`에 넣을지 사용자에게 정하게 한다. 끝나면 `git worktree remove --force <W>/dryrun`. 게이트가 포트·시뮬레이터·전역 락을 쓰면 병렬 실행이 서로 부딪히므로 `--parallel=1`을 권하고 그 이유를 알린다.
5. **gh 버전** — `gh --version`이 2.94 미만이면 **중단**하고 업그레이드를 안내한다.
6. **작업 폴더** — `mktemp -d "${TMPDIR:-/tmp}/dwk-orch.XXXXXX"`(이하 `<W>`, 4보다 먼저 만든다). 일꾼 결과 파일을 여기에 받는다. 셸 상태는 호출 사이에 유지되지 않으므로 출력된 경로를 그대로 쓴다. 결과 파일은 보조 자료다 — 판정은 GitHub 실물로 한다.
7. **권한 안내** — 일꾼(서브에이전트)의 권한 확인은 이 세션에 뜬다. 일꾼이 쓰는 명령(git·gh·게이트·준비 명령)과 `<W>` 쓰기가 허용돼 있지 않으면 자리를 비운 사이 일꾼이 멈출 수 있다고 한 줄로 알린다.

## 1단계: 계획

### 1.1 태스크 읽기

| 입력 | 읽는 것 |
|---|---|
| 설계서 | 8절 표의 행마다 `마일스톤 · 태스크 · 산출물 · 의존 · 복잡도`. 의존 칸은 같은 표의 태스크를 가리킨다 |
| `--issues` | 각 이슈를 `gh issue view <n> -R <owner>/<repo> --json title,body,labels,blockedBy,state,parent`로 읽는다 |
| `--parent` | `gh issue view <N> --json subIssues`의 이슈들. 각 이슈는 `--issues`와 같이 읽는다 |

완료(용어)인 이슈는 묶음에 넣지 않는다(의존 판정에는 쓴다).

### 1.2 이슈 정리

모든 이슈(만들 이슈와 있는 이슈)에 다음을 정한다.
- **type·area 라벨**: 있는 라벨을 쓰고, 없으면 **규약의 라벨 목록에서만** 추론한다(새로 만들지 않음). 일꾼에게 `--type`·`--area`로 넘긴다
- **브랜치 이름**: 이미 있으면(용어의 "찾기") 그 이름. 없으면 `/pipeline` 3단계의 순서(규약 규칙 → 병합 이력 패턴 → 기본 규칙)로 정하되 **이슈 번호를 반드시 넣는다**(원칙 B의 "진행 작업 확정"이 이슈 번호로 브랜치를 찾는다). 규약 규칙에 번호 자리가 없으면 기본 규칙(`<접두사>/<번호>-<slug>`)을 쓴다

설계서 입력이면 태스크마다 이슈 초안도 만든다.
- 제목: 태스크 이름. 규약에 이슈 제목 형식이 있으면 따른다
- 본문: 산출물, 설계서 링크(경로와 절), 의존 태스크, 복잡도
- 마일스톤: 마일스톤 칸이 저장소에 **이미 있는** GitHub milestone과 같으면 붙인다. 없으면 붙이지 않고 계획 표에 적는다(milestone을 만들지 않는다)
- **중복 확인**: 같은 제목의 열린 이슈가 있으면 새로 만들지 않고 그 이슈를 쓴다

### 1.3 예상 변경 파일과 묶음

1. **예상 변경 파일** — 이슈마다 산출물·본문과 저장소 구조로 고칠 파일(또는 폴더)을 추정한다. 라우팅 표·DI 등록·공용 상수처럼 여러 이슈가 함께 고치기 쉬운 파일(핫스팟)을 표시한다.
2. **의존 순서** — blocked-by(또는 의존 칸)로 위상 정렬한다. 순환이 있으면 **중단**하고 순환을 보여 준다.
3. **묶음 나누기** — 앞 묶음부터 채운다. 한 묶음에는 (a) 막는 이슈가 모두 완료됐거나 앞 묶음에 있고, (b) 예상 변경 파일이 묶음 안의 다른 이슈와 겹치지 않는 이슈만 넣는다. 겹치면 다음 묶음으로 미룬다. 묶음 크기에는 상한을 두지 않는다 — 동시에 도는 수는 `--parallel`이 정하고, 남은 이슈는 같은 묶음 안에서 순서를 기다린다.
4. **디자인** — 실행 매트릭스가 7단계(디자인)를 요구하는데 디자인이 규약 위치에 없으면 **보류**로 표시하고 묶음에 넣지 않는다.

### 1.4 계획 확인

다음 표를 보여 주고 `AskUserQuestion`으로 확인받는다 — **진행 (Recommended)** / **수정 후 다시** / **취소**.

```
| 묶음 | 이슈 | 제목 | type/area | 브랜치 | 막는 이슈 | 예상 변경 파일 | 기획서·디자인 | 기존 상위 |
```

- 보류 이슈와 사유, 핫스팟 때문에 뒤로 미룬 이슈, 중단 표시가 있는 이슈를 표 아래에 적는다.
- "기존 상위"는 다른 상위 이슈에 이미 속한 이슈다. 이 이슈는 새 상위로 옮기지 않는다(이슈의 상위는 하나뿐) — 이어받기 안내에 `--issues=…`를 쓴다.
- "수정 후 다시"면 사용자의 지시대로 고친 표로 다시 묻는다.

### 1.5 이슈·의존 기록

확인을 받은 뒤에만 GitHub에 쓴다.

```bash
gh issue create -R <owner>/<repo> --title "<제목>" --body-file <파일> --label "<type>,<area>" [--milestone "<이름>"]
gh issue edit <n> -R <owner>/<repo> --add-label "<type>,<area>"                          # 있는 이슈에 빠진 라벨
gh issue create -R <owner>/<repo> --title "<설계서 제목> 작업 묶음" --body-file <파일>       # 상위 이슈 (--parent가 없을 때)
gh issue edit <상위> -R <owner>/<repo> --add-sub-issue <n>                                 # 기존 상위가 없는 이슈마다
gh issue edit <n> -R <owner>/<repo> --add-blocked-by <m>                                   # 의존마다
```

- 상위 이슈 본문에는 설계서 링크와 묶음 표를 넣는다. 이어받기는 `--parent=<상위>`로 한다(기존 상위가 있는 이슈가 섞였으면 `--issues=…`).
- 실패한 호출은 조용히 넘기지 않고 보고한다. 이미 있는 관계는 성공으로 본다.

`--plan-only`면 여기서 최종 보고를 하고 끝낸다.

## 2단계: 묶음 준비

다음 묶음(맡길 이슈가 남은 가장 앞 묶음)을 정하고, 각 이슈의 상태를 **실물로** 판정한다(원칙 B).

| 상태 | 근거 | 처리 |
|---|---|---|
| 완료 | 용어의 "완료" | 건너뜀 |
| 중단(사람 대기) | 중단 표시가 있고 `--retry`에 없음 | 건너뜀(보고) |
| 보류 | 용어의 "보류" | 건너뜀(보고) |
| 병합 대기 | PR이 있고, **가장 최근** 리뷰 Summary(`## Review Summary`)보다 뒤에 `## 리뷰 반영 내역` 코멘트가 있고, 그 코멘트보다 뒤에 push된 커밋이 없음(PR head 커밋의 `committedDate` ≤ 코멘트 시각) | 4단계로 |
| 진행 중 | 브랜치나 PR이 있지만 병합 대기가 아님 | 3단계. 단 반영 내역 뒤에 커밋이 있으면(리뷰·확인을 거치지 않은 변경) 맡기지 않고 **중단 표시** |
| 시작 전 | 브랜치·PR 없음 | 3단계 |

**기획서** — 실행 매트릭스가 6단계(기획서)를 요구하는 이슈가 묶음에 있고 기획서가 아직 base에 없으면, 그 이슈들의 기획서를 **PR 하나**로 먼저 병합한다.
- `/pipeline` 6단계 절차를 이 세션에서 대화형으로 따른다. 기획서 파일은 이슈마다 규약 위치에 따로 쓰고, PR만 하나로 묶는다. 브랜치 이름에는 **이슈 번호를 넣지 않는다**(예: `docs/spec-<상위 이슈>-<묶음>`) — 넣으면 이슈의 브랜치 찾기에 걸린다.
- PR 본문에 `Refs #a, Refs #b, ...` (이슈는 구현이 끝나야 닫힌다).
- 병합 뒤 base를 다시 받는다.

## 3단계: 일꾼 실행

묶음의 시작 전·진행 중 이슈를 `--parallel`개씩 일꾼에게 맡긴다. 하나가 끝나면 같은 묶음의 다음 이슈를 바로 넣는다. 맡기기 직전마다:

1. `git fetch origin` (이 세션에서 한 번. worktree는 원격 ref를 공유하므로 일꾼은 fetch하지 않는다 — 동시에 fetch하면 ref 락이 부딪힌다).
2. **남은 worktree 정리** — `git worktree list --porcelain`에서 그 이슈의 브랜치가 체크아웃된 worktree가 있으면:
   - **오케스트레이터가 만든 worktree**(Claude Code 서브에이전트의 `<저장소>/.claude/worktrees/` 아래, Codex 경로의 `<W>/wt-<N>`)이고 clean하면 `git worktree remove <경로>`로 지운다.
   - dirty하거나, **그 밖의 경로**(사람이 직접 만든 worktree일 수 있다 — ignore된 `.env`·로컬 설정은 clean 판정에 들어가지 않아 지우면 함께 사라진다)면 지우지 않고 경로를 보고하며 그 이슈에 **중단 표시**를 한다.

### 일꾼 실행

| 환경 | 방법 |
|---|---|
| Claude Code | `Task`(Agent) 도구, `isolation: "worktree"`, `run_in_background: true`. 일꾼은 자기 worktree를 작업 폴더로 받는다. 끝나면 알림이 온다 |
| Codex | 이슈마다 `git worktree add <W>/wt-<N> origin/<base>` (진행 중 이슈는 `git worktree add <W>/wt-<N> <branch>`, 로컬에 없으면 `-b <branch> origin/<branch>`)로 폴더를 만들고, `codex exec -C <W>/wt-<N> -s workspace-write --add-dir <저장소>/.git --add-dir <W> "<지시>" > <W>/worker-<N>.log 2>&1; echo $? > <W>/worker-<N>.done`을 백그라운드로 실행한다. linked worktree의 커밋은 메인 저장소 `.git`에 쓰므로 `--add-dir`이 필요하다. 네트워크(gh·push)는 sandbox 설정(`sandbox_workspace_write.network_access = true`)을 미리 켜 둔다. 완료 알림이 없으므로 `.done` 파일을 5분 간격으로 확인한다 |
| 둘 다 안 됨 | 이 세션에서 일꾼 절차를 이슈마다 차례로 수행한다(병렬 아님) |

**일꾼에게 주는 지시** (그대로 쓰고 `<...>`만 채운다. `[...]`는 해당할 때만):

```
너는 /orchestrate의 일꾼이다. 사용자에게 묻지 말고(묻는 도구도 쓰지 않는다) 아래만 한다.
작업 폴더: 지금 너의 작업 폴더(worktree). 모든 git 명령은 이 폴더에서 실행하고, 이 폴더 밖의 파일은 고치지 않는다.
예외: 결과 파일 <W>/worker-<N>.md 하나만 이 폴더 밖에 쓴다.
아래 1·2에서는 git fetch를 하지 않는다(오케스트레이터가 했다). pipeline과 하위 skill이 하는 fetch는 그대로 두고, lock 오류로 실패하면 잠시 뒤 한 번 다시 시도한다.
1. 브랜치 준비 — git branch --show-current 가 이미 <branch>면 건너뛴다. 아니면:
   - 로컬에 <branch>가 있으면: git switch <branch>
   - 원격에만 있으면: git switch -c <branch> --track origin/<branch>
   - 어디에도 없으면: git switch -c <branch> origin/<base>
   실패하면 아무것도 고치지 말고 4로 간다.
2. [준비 명령: <0단계 4에서 정한 복사·링크·설치 명령>]
3. /workflow:pipeline skill(Codex는 $workflow:pipeline)을 다음 인자로 실행한다:
   <N> --stop-at=12 --unattended --type=<type> --area=<area> --branch=<branch> --base=<base> --dev-parallel=<dev-parallel> [--gate="<게이트>"] [--no-codex]
   게이트가 코드가 아닌 환경 문제(파일 없음·포트 사용 중·락·시뮬레이터)로 실패하면 코드를 고치지 말고 중단한다.
4. 끝나면(완료든 중단이든) pipeline의 최종 보고 전체를 <W>/worker-<N>.md 에 쓰고, 최종 답변에도 그대로 적는다.
force push·base 직접 커밋·병합은 하지 않는다. pipeline이 중단을 보고하면 그대로 멈춘다.
```

- 시작 전·진행 중 모두 `--from` 없이 부른다. pipeline이 원칙 B로 다음 단계를 정하고, 3단계(진행 중 라벨·라벨 확인)와 5단계(설계와 어긋나면 중단)를 일꾼 안에서 그대로 거친다. 진행 중 이슈는 끝난 단계를 건너뛴다.
- 서브에이전트의 최종 답변이 비거나 한 줄만 오는 일이 있다. 결과는 `<W>/worker-<N>.md`와 GitHub 실물로 판정한다.
- 일꾼이 끝났다는 알림(Codex는 `.done`)을 기다린다. 짧은 간격으로 폴링하지 않는다.
- 일꾼 결과를 이슈마다 한 줄로 알린다: `#N 완료(PR #P, 리뷰 C/W/S → 반영 a)` 또는 `#N 중단(<단계>: <사유>)`.
- 일꾼이 끝났는데 2단계 판정이 "병합 대기"가 아니면 중단으로 보고 **중단 표시**를 한다(사유는 결과 파일·pipeline 보고에서 옮긴다). 그 이슈에 막힌 이슈는 보류가 된다.

## 4단계: 병합

### 4.1 결과 표와 확인

묶음의 일꾼이 모두 끝나면(또는 이어받은 세션에서 병합 대기 이슈가 있으면) 표를 보여 준다.

```
| 이슈 | PR | head SHA | 상태 | 리뷰(C/W/S) | 미반영 CRITICAL·WARNING | 병합 순서 |
```

- **미반영 CRITICAL·WARNING**은 GitHub에서 센다(형식의 정본은 `templates/review/templates.md` > `comment_format`과 `templates/apply-review/templates.md` > `reply_applied`).
  - 인라인: 가장 최근 리뷰의 코멘트 중 본문에 `<!-- dwk:reviewer=` 표식과 `**[🚨 CRITICAL]**` 또는 `**[⚠️ WARNING]**`이 **들어 있는** 것마다, 그 스레드에 `✅ 반영했습니다`로 시작하는 답글이 없으면 미반영이다.
  - 인라인 불가: 리뷰 본문 `### 인라인 불가` 섹션의 CRITICAL·WARNING 항목은 스레드가 없으므로 `## 리뷰 반영 내역` 코멘트에 그 항목을 반영했다고 적혀 있지 않으면 미반영이다.
  - 셀 수 없으면(형식이 다름·조회 실패) 그 PR은 후보에서 뺀다.
- **병합 후보**: 병합 대기이고, 미반영 CRITICAL이 0이고 미반영 WARNING이 없는 PR(`/pipeline` 14단계 `critical` 기준). 후보가 아닌 PR은 이유와 함께 표에 남기고 병합하지 않는다(Draft로 두고 **중단 표시**).
- 병합 순서: 의존 순서, 같으면 이슈 번호 순.
- **head SHA**: 표를 만들 때의 PR head(`gh pr view <P> --json headRefOid`). 4.1의 확인은 **이 SHA에 대한** 확인이다.

`AskUserQuestion` — **후보 전체 병합 (Recommended)** / **일부 제외** / **병합하지 않고 멈춤**. "일부 제외"면 제외할 PR을 고르게 한다(4개 이하 개별, 넘으면 4개씩 나눠 묻는다). 제외한 PR에는 **중단 표시**(사유: 사용자가 병합에서 제외)를 한다. "병합하지 않고 멈춤"이면 병합 없이 최종 보고로 간다(다시 부르면 이어받기로 같은 표부터 본다). rebase 관례 저장소면 squash로 병합할지 같은 질문에서 정한다. **묶음마다 이 확인 한 번으로** 아래 4.2를 PR마다 진행한다.

### 4.2 PR마다 차례로 (메인 체크아웃에서)

시작 전과 PR마다 `git status --porcelain`이 비어 있는지 확인한다. 비어 있지 않으면 **병합 단계 전체를 멈추고**(다음 PR로 가지 않는다) 남은 변경 목록을 보고한다. 지우거나 stash하지 않는다.

1. **worktree 정리** — 그 PR 브랜치가 일꾼의 worktree에 체크아웃돼 있으면 3단계의 "남은 worktree 정리"와 같이 한다(dirty면 그 PR을 멈춘다).
2. **브랜치로 전환** — `git fetch origin`, `git switch <branch>`(로컬에 없으면 `git switch -c <branch> --track origin/<branch>`), `git pull --ff-only`. 그 뒤 `git rev-parse HEAD`가 4.1 표의 head SHA와 **같아야** 한다. 다르면(확인 뒤 새 커밋이 push됨) 병합하지 않고 그 PR을 멈춘다 — 새 커밋은 리뷰도 확인도 거치지 않았다.
3. **base 따라잡기** — `pre=$(git rev-parse HEAD)`를 출력해 두고 `git merge --no-edit origin/<base>`. 이미 최신이면 4·5를 건너뛴다. **충돌하면** `git merge --abort` 후 그 PR을 멈춘다.
4. **게이트** — 게이트를 다시 돌린다. 실패하면 `git rev-parse origin/<branch>`가 `<pre>`와 같은지(아직 push하지 않았는지) 확인하고 `git reset --hard <pre>`로 로컬 병합 커밋을 되돌린 뒤 그 PR을 멈춘다.
5. **push** — `git push origin <branch>` (fast-forward. force push 금지).
6. **Ready·CI** — `/workflow:pipeline <N> --from=13 --stop-at=13 --unattended --branch=<branch> --base=<base> [--gate="<게이트>"]`(0단계 3에서 사용자에게 받은 게이트가 있을 때). 13단계 절차(Ready 전환, CI 대기, PR이 늘린 경고 확인)를 그대로 쓴다. pipeline이 중단하면 그 PR을 멈춘다.
7. **병합** — 기준 SHA를 정한다: 13단계가 CI를 기다렸으면 성공한 CI 실행의 `headSha`, docs-only라 CI 실행 0건을 확인하고 넘어갔으면 그때 확인한 PR head. `gh pr view <P> --json headRefOid`가 기준 SHA와 같고, 그 SHA가 4.1의 head SHA이거나 그 위에 3의 base 병합 커밋 하나만 더한 것이어야 한다(다르면 그 PR을 멈춘다). `gh pr merge <P> -R <owner>/<repo> --merge|--squash|--rebase --match-head-commit <그 SHA>` (방식은 저장소 관례, 4.1에서 squash로 정했으면 squash). 4.1의 확인이 병합 동의다. 규약의 병합 정책이 PR마다 확인을 요구하면 그 정책을 따라 여기서 묻는다.
8. **정리** — `git switch <base> && git pull --ff-only`. `gh pr view <P> --json state`가 `MERGED`인지 확인한 뒤 원격 브랜치 삭제와 `git branch -D <branch>`(squash·rebase 병합은 `-d`가 거부한다). "진행 중" 라벨 제거. 이슈는 닫지 않는다 — 닫힘은 PR 본문(`Closes`)과 GitHub가 정한다(기본 브랜치가 아니면 열린 채 남고, 완료 판정은 PR 병합으로 한다).

**"그 PR을 멈춘다"**: `git switch <base>`로 돌아가고(워킹트리가 clean해야 한다 — 아니면 위의 병합 단계 전체 멈춤), PR 코멘트와 이슈의 **중단 표시**로 사유를 남긴 뒤 다음 PR로 간다. 멈춘 PR에 막힌 이슈는 보류가 된다.

## 5단계: 다음 묶음

막는 이슈가 모두 완료(용어)된 이슈로 다음 묶음을 다시 정한다(1.3의 규칙. 병합으로 base가 바뀌었으므로 예상 변경 파일 겹침도 다시 본다). 맡길 이슈(시작 전·진행 중·병합 대기)가 남아 있으면 2단계로 돌아간다. 다음 묶음의 시작에는 확인을 받지 않는다(계획을 1.4에서 확인했다). 단 기획서 PR은 2단계대로 대화형이다.

맡길 이슈가 없으면(남은 이슈가 모두 완료·중단·보류) 최종 보고를 한다.

## 이어받기

세션이 끊겼으면 `/orchestrate --parent=<상위 이슈>`(기존 상위가 있는 이슈가 섞였으면 `--issues=…`)로 다시 부른다. 상태 파일 없이 2단계의 표로 이슈마다 상태를 판정해 이어 간다. 남은 worktree는 3단계의 "남은 worktree 정리"로 처리한다. 중단된 이슈는 사람이 원인을 정리한 뒤 `--retry=<N>`으로 다시 맡긴다.

## 최종 보고

```
=== /orchestrate 완료 ===
- 저장소   : <owner>/<repo> (base: <base>, 규약: <경로>)
- 상위 이슈: #<N> <URL>
- 입력     : <설계서 경로> | --issues | --parent
- 묶음     : 총 W개 · 끝난 묶음 w개
- 이슈     : 총 n · 병합 m · 중단 s · 보류 h · 남음 r
- 동시 실행: <parallel> (병렬 수단: Task 서브에이전트 | codex exec | 없음(차례로))
- 게이트   : <명령> | 없음(병합 안 함) · 일꾼 준비 명령: <있으면>
- 기획서 PR: #NN, ... | 없음

| 묶음 | 이슈 | PR | 결과 | 사유·사람이 정할 것 |

다음 할 일
- <중단 이슈마다: 사람이 정할 것 · 재개: /orchestrate --parent=<N> --retry=<이슈>>
- <보류 이슈와 풀리는 조건>
- <미반영 리뷰 지적, 미수행 검증(실기기 등)>
```

## 안전 규칙

- **force push · base 브랜치 직접 커밋 · 다른 사람의 PR 수정을 하지 않는다.** 4.2의 `git reset --hard <pre>`는 push하지 않은 로컬 병합 커밋을 되돌릴 때만 쓴다.
- 일꾼에게 병합을 맡기지 않는다. 병합은 4단계에서 확인을 받은 뒤 이 세션이 차례로 한다.
- 같은 체크아웃에서 일꾼을 둘 이상 돌리지 않는다(worktree 격리). 일꾼 안의 pipeline 8.3 구현 일꾼은 git 상태를 바꾸지 않고 서로 다른 파일만 고치므로 그 일꾼의 worktree를 함께 쓴다(예외). dirty한 worktree·체크아웃은 지우거나 stash하지 않고 멈춘다.
- 규약에 없는 라벨·milestone을 만들지 않는다.
- 일꾼의 무인 실행은 게이트·리뷰 기준을 낮추지 않는다. 중단은 실패가 아니라 "사람이 정할 것"이다 — 기본값을 골라 넘기지 않고, `--retry` 전에는 다시 맡기지 않는다.
- 검증하지 않은 것을 검증했다고 보고하지 않는다. 자가 리뷰에는 작성자=리뷰어 사각이 있다.
