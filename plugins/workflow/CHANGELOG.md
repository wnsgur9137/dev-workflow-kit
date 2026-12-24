# workflow 변경 이력

이 플러그인의 주요 변경을 버전별로 적습니다. 형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 따르고, 버전은 [유의적 버전](https://semver.org/lang/ko/)을 따릅니다.
태그는 `workflow--v<버전>`이며, 같은 이름의 [GitHub Release](https://github.com/wnsgur9137/dev-workflow-kit/releases?q=workflow--v&expanded=true)가 있습니다.

## [Unreleased]

## [4.2.0] - 2026-12-24

### 추가
- `verify-fix`: **iPhone Duo의 자세별 확인.** `--device="iPhone Duo"`로 전용 Duo 시뮬레이터를 만들고, 시나리오의 `postures`(닫힘·펼침)마다 수정 전과 후를 비교해 판정을 따로 냅니다. 조작 `fold`로 앱을 쓰는 도중에 접고 펴서, 이때 내용이 사라지거나 앱이 꺼지는 버그도 확인합니다.

### 변경
- `verify-fix`: `--device`를 주지 않으면 전용 기기 가운데 Duo는 고르지 않습니다.
- `verify-fix`: 스크린샷을 찍지 못하면 실행 기록에 남기고, 그 사진으로 눈으로 판단할 것은 확인 못 함으로 둡니다.

### 수정
- `verify-fix`: 목록을 둘 이상 적고 개수를 셀 때, 내리면서 제목이 접히는 화면에서 세지 못하고 ⚠️가 되던 문제를 고쳤습니다.
- `verify-fix`: 요소 목록에는 있지만 화면 밖에 있는 요소로 "보임"·개수·`on_screen`을 통과시킬 수 있던 문제를 고쳤습니다. 이제 확인 못 함으로 둡니다. 내리면 함께 사라지는 요소를 `on_screen`에 적은 옛 시나리오는 `--from`으로 다시 돌릴 때 ⚠️가 될 수 있습니다.

## [4.1.1] - 2026-12-24

### 수정
- `verify-fix`: **한 화면에 목록이 둘 있을 때, 한쪽만 끝까지 보고 다른 쪽에 있는 항목을 "없음"으로 통과시킬 수 있던 문제**를 고쳤습니다. 이제 스크롤 막대의 위치로 목록마다 처음과 끝을 보았는지 확인하고, 다 보지 않은 목록이 있으면 "없음"과 개수를 확인 못 함으로 둡니다. 막대를 숨긴 목록은 알아채지 못할 수 있으므로 시나리오에 모두 적어야 합니다.
- `verify-fix`: `scroll_inside`에 적은 목록이 한 화면에 다 보이면, 짧은 목록을 ⚠️로 두던 경우를 줄였습니다.

### 추가
- `verify-fix`: 시나리오의 `scroll_inside`에 목록의 식별자를 여러 개 적을 수 있습니다. 적은 목록을 하나씩 끝까지 훑습니다.

## [4.1.0] - 2026-12-24

### 추가
- 새 skill `verify-fix`: 수정사항 하나가 고친 대로 동작하는지 iOS 시뮬레이터에서 확인합니다. 수정 전 앱과 수정 후 앱을 따로 빌드해 같은 시나리오를 두 번씩 돌리고, 정해진 표로 고쳐짐·안 고쳐짐·새로 깨짐·다른 문제·재현 안 됨·확인 못 함을 판정합니다. [AXe](https://github.com/cameroncooke/AXe) 2.3.0 이상이 필요하고, 전용 시뮬레이터 `dwk-verify`를 하나 만들어 씁니다.

## [4.0.0] - 2026-12-23

> [!IMPORTANT]
> `design-review`로 iOS 앱을 검토한다면 [AXe](https://github.com/cameroncooke/AXe) 2.3.0 이상을 설치하세요: `brew install cameroncooke/axe/axe`. MobileBuildMCP와 hinge는 더 쓰지 않습니다. 다른 skill은 바뀌지 않았습니다.

### 변경
- **BREAKING** `design-review`: iOS 화면 이동·화면 안정 대기·접근성 요소 목록을 MobileBuildMCP 대신, iPhone Duo 자세를 hinge 대신 **AXe**로 합니다. AXe가 없으면 데모 훅·딥 링크·사람 이동과 Device Hub 방식으로 돕니다. `DR_HINGE`·`DR_MOBILEBUILDMCP`·`DR_DUO_BACKEND=hinge`는 없어졌고 `DR_AXE`·`DR_DUO_BACKEND=axe`가 생겼습니다.
- `design-review`: 앱 빌드는 저장소의 방법이나 `xcodebuild`로 합니다.
- `design-review`: 접근성 요소 목록을 `shot`이 함께 저장합니다. 종류·이름·식별자·값과 위치(pt)가 들어가 터치 영역 크기를 잴 수 있고, 접이식 기기는 자세 폴더로 나뉩니다.

### 추가
- `design-review`: `design_review.py ui check|list|tap|scroll`. `tap`은 누른 뒤 화면이 정말 바뀌었는지 확인하고, 그대로면 실패로 알립니다. `scroll`은 정한 요소가 보일 때까지나 끝까지(`--to-end`) 갑니다.

### 수정
- `design-review`: **펼친 iPhone Duo에서 누르기·스크롤이 안쪽 화면에 닿지 않던 문제**를 고쳤습니다. MobileBuildMCP에 든 AXe 1.8.0은 성공했다고 알리면서 아무 일도 하지 않아, 이동하지 않은 화면이 찍힐 수 있었습니다.

## [3.8.5] - 2026-12-22

> [!IMPORTANT]
> `auto-review`를 쓰는 기기는 업데이트한 뒤 `/workflow:auto-review init`을 다시 실행하세요.

### 추가
- `auto-review`: 리뷰하는 동안 PR 설명에 👀 반응을 달아 다른 사람이 리뷰 중임을 알 수 있습니다. 끝나면 성공·실패와 관계없이 지우고, 도중에 기기가 꺼져 남은 것은 다음 실행이 지웁니다.

## [3.8.4] - 2026-12-22

> [!IMPORTANT]
> `auto-review`를 쓰는 기기는 업데이트한 뒤 `/workflow:auto-review init`을 다시 실행하세요.

### 추가
- `auto-review`: `initial_review.skip_base_branches` — 정한 브랜치로 병합될 PR은 자동 리뷰하지 않습니다. `["main"]`은 모든 저장소, `["owner/app:main"]`은 그 저장소만이고 `release/*` 같은 패턴도 됩니다. 기본은 제외 없음이며, 코멘트 `/auto-review`로 요청하면 리뷰합니다. `status`가 제외한 브랜치를 보여 줍니다.

## [3.8.3] - 2026-12-22

> [!IMPORTANT]
> `auto-review`를 쓰는 기기는 업데이트한 뒤 `/workflow:auto-review init`을 다시 실행하세요.

### 수정
- `auto-review`: 대기열에서 기다리는 동안 병합되거나 닫힌 PR은 리뷰하지 않습니다. Claude를 부르기 직전에 PR 상태를 다시 확인하며, 확인하지 못하면(GitHub 일시 오류) 다음 조회로 미룹니다. 그사이 새로 push된 커밋도 리뷰한 커밋으로 바르게 기록합니다.

## [3.8.2] - 2026-12-22

> [!IMPORTANT]
> `auto-review`를 쓰는 기기는 업데이트한 뒤 `/workflow:auto-review init`을 다시 실행하세요. launchd가 부르는 스크립트 사본이 새 버전으로 바뀝니다.

### 수정
- `auto-review`: 리뷰를 끝내고도 **권한 거부로 게시하지 못하던 문제**를 고쳤습니다. 자동 리뷰의 권한 방식(`dontAsk`)에서 `~/.claude` 아래 쓰기, 셸 변수가 든 `mktemp`, 본문을 붙인 `gh` 명령이 거부됐습니다. 작업 폴더를 `~/Library/Caches/dwk-auto-review/`로 옮기고, 리뷰마다 임시 폴더를 스크립트가 만들어 넘기고 지웁니다.
- `pr-review`: 무인 실행에서 거부되지 않는 명령 형태를 정했습니다. Step 4의 보안 경고 조회도 묶음 명령 대신 하나씩 합니다. 거부되면 한 번만 다시 하고 우회를 찾지 않습니다.
- 알려진 한계: `auto-review`에서 `review.codex`를 켜면 Codex 실행 명령이 거부돼 Codex 교차 리뷰만 생략됩니다(기본은 꺼짐).

### 추가
- `pr-review`: `--work-dir=<경로>` — 임시 폴더로 쓸 폴더를 받습니다(`auto-review`가 씀). 이때 리뷰 이력(`~/.claude/review-history/`)은 쓰지 않습니다.
- `auto-review`: 리뷰가 실패하면 거부된 명령을 로그에 적습니다.

## [3.8.1] - 2026-12-22

### 변경
- `auto-review`: **하루 리뷰 상한을 기본으로 없앴습니다.** `limits.daily_reviews`의 기본값이 `10`에서 `null`(상한 없음)로 바뀌었고, 숫자를 적으면 예전처럼 제한합니다(`0`이면 리뷰하지 않음). 3.8.0 이하에서 `init`한 설정 파일에는 `10`이 적혀 있어 그대로 적용됩니다 — 없애려면 업데이트 뒤 **`init`을 다시 실행해 스크립트 사본을 새 버전으로 바꾼 다음** `~/.claude/auto-review/config.json`에서 `null`로 바꾸세요(3.8.0 이하 스크립트는 `null`이면 오류로 멈춥니다). `init`과 `status`가 지금 상한을 보여 줍니다. 같은 PR 재요청 대기(`per_pr_cooldown_min`)는 그대로입니다.
- `auto-review`: Claude를 쓸 수 없는 동안(사용량 한도·로그인 만료·실행 파일 없음) PR을 포기하지 않습니다. 실패로 세지 않고 30분(이어지면 최대 4시간) 쉬었다가 이어 가며, 코멘트 요청도 남겨 둡니다. 쉬는 중에 바로 하려면 `run --now`입니다.
- `auto-review`: 대기열이 길면 30분 뒤에는 새 리뷰를 시작하지 않고 다음 조회에서 이어 갑니다. 그사이 바뀐 PR·새 코멘트 요청·설정이 반영됩니다.
- `auto-review`: 설정값이 잘못되면 `init`·`status`가 무엇이 틀렸는지 알려 줍니다.

## [3.8.0] - 2026-12-21

### 추가
- `design-review`: iPhone Duo 자세를 [hinge](https://github.com/artemnovichkov/hinge)(0.3.0 이상)가 있으면 그것으로 바꿉니다. Device Hub가 보내는 HID 이벤트를 시뮬레이터 안에서 직접 보내므로 GUI 세션·손쉬운 사용 권한·Device Hub 창이 필요 없고, 기기를 UDID로 정해 이름이 같은 Duo도 찍을 수 있으며, 접이식 기기마다 따로(동시에) 자세를 바꿉니다. 바꾼 뒤 UI가 뜬 화면(`hinge posture`)과 이미지 방향으로 결과를 확인하고, 경첩은 0.5초에 걸쳐 옮깁니다(iOS 27.1 런타임의 화면 전환 멈춤 회피). hinge가 없으면 지금처럼 Device Hub 버튼을 누릅니다 — skill은 hinge를 설치하지 않습니다. `DR_DUO_BACKEND=auto|hinge|devicehub`로 방식을 고정할 수 있습니다. 점검 명령 `duo check <UDID>`가 어느 방식인지 알려 줍니다. 설계: ADR-014.

## [3.7.0] - 2026-12-18

### 추가
- `design-review`: `--platform=macos` — 이 Mac에서 macOS 앱 창을 창 크기(`min` 앱의 최소 · `default` 처음 여는 크기 · `wide` 화면의 90%, `--window-sizes`)마다 라이트·다크로 찍습니다. 검토하는 동안 시스템을 다크로 두고 라이트는 그 앱 설정(`NSRequiresAquaSystemAppearance`)으로 다시 띄워 찍습니다(실행 인자로는 앱만 바꿀 수 없음). 창만 그림자 없이 찍고(`screencapture -l`), 접근성 요소 목록을 남기고, 정한 이름의 요소 하나만 누를 수 있습니다. 끝날 때·중단될 때 앱을 끄고 시스템 화면 모드와 앱 설정 도메인 전체(검토 중 앱이 기억한 창 크기 포함)를 원래대로 돌립니다. 검토할 앱이 이미 실행 중이면 시작하지 않고, 같은 앱이 떠 있으면 설정을 되돌리지 않고 알립니다. 샌드박스 앱은 설정을 되돌릴 수 없어 거부하고, 시스템 화면 모드가 전역이라 macOS 검토는 한 번에 하나만 돕니다. 도우미 `mac_review.py`·`mac_window.swift`·`mac_ax.js`. 설계: ADR-013.

## [3.6.1] - 2026-12-18

### 수정
- `design-review`: iPhone Duo가 닫힘 자세일 때 자세 버튼 찾기가 끝나지 않던 문제를 고쳤습니다. Device Hub에서 자세 막대보다 앞에 있는 기기 화면의 접근성 트리까지 깊이 우선으로 돌던 것을, 단계별로 내려가다 자세 막대가 나온 단계에서 멈추게 바꿨습니다(버튼 하나 약 2초).
- `design-review`: 터미널이 백그라운드 세션에서 떠 있어도 화면 앞 사용자가 본인이면 자세를 바꿀 수 있게 했습니다. 반대로 Mac 화면이 잠겨 있으면 누르지 않고 "화면 잠김"으로 멈춥니다(종료 코드 5).
- `design-review`: Device Hub 창이 없을 때(화면 잠김·창 닫힘) "손쉬운 사용 권한 없음"으로 잘못 안내하던 것을 고쳤습니다. 한국어 macOS의 권한 오류 문구("보조 접근이 허용되지 않습니다")도 권한 문제로 알아봅니다.
- `design-review`: 화면 앞에 로그인한 사용자가 없으면(로그인 창·사용자 전환 중) 누르지 않고 멈춥니다. 자세 버튼은 누르기 직전에 이름을 다시 확인하고, 막대를 찾는 데 40초가 넘으면 무엇을 찾다 멈췄는지 알려 줍니다. `duo buttons`는 자세 막대의 버튼만 보여 줍니다.
- `design-review`: 안쪽 화면 방향은 1초 간격으로 두 번 같게 읽힐 때만 믿고, 닫힘으로 바꾼 뒤 바깥 화면이 가로면 찍지 않고 멈춥니다(돌아가는 도중에 읽어 닫힘 사진이 검은 가로 화면으로 찍힌 일이 있었습니다).

## [3.6.0] - 2026-12-17

### 추가
- 새 skill `design-review`: 이 Mac의 iOS 시뮬레이터 여러 대에서 앱 화면을 라이트·다크·큰 글자(AX5)로 **동시에** 찍고(기본 2대), iPhone Duo 같은 접이식 기기는 **자세마다**(닫힘·반쯤 접힘·펼침·회전) 찍습니다. 화면 디자인·접근성(색 토큰 대비 계산)·코드 일관성/HIG/문구 관점의 에이전트 셋으로 동시에 진단하고, 진행자가 P0·P1을 다시 확인해 합친 보고서를 보여 준 뒤 멈춥니다. 결정을 하나씩 받고, 요약 문서를 PR로 올리고, 고칠 방향별로 이슈를 만들어 `/pipeline`·`/orchestrate`에 넘깁니다. 화면 모드·글자 크기·상태 막대·켜짐은 끝날 때와 중단될 때 되돌리고(초기화하지 않음), 같은 기기를 두 실행이 함께 쓰지 못하게 잠급니다. 실행 결과(스크린샷·진단·`report.html`)는 저장소 밖 `~/.local/state/dev-workflow-kit/design-review/`에 30일 보관합니다. 도우미 스크립트 `design_review.py`·`contrast.py`·`contact_sheet.swift`·`duo_posture.js`. macOS 앱은 실험 뒤 다음 버전에서 다룹니다. 설계: ADR-012.

## [3.5.0] - 2026-12-15

### 추가
- 새 skill `auto-review`: 지정한 저장소의 PR을 이 기기(self-host)에서 자동으로 리뷰합니다. launchd가 몇 분마다(기본 5분) `gh`로 열린 PR과 새 코멘트를 확인해, Ready PR은 push가 멈춘 뒤 **처음 한 번** `claude -p "/workflow:pr-review <URL> --unattended"`로 리뷰하고, PR 코멘트 첫 줄 `/auto-review [full] [옵션]`으로 추가 리뷰를 요청받습니다(저장소 OWNER·MEMBER·COLLABORATOR만, 👀 → 🚀 반응, 거절·실패는 😕와 사유 답글). 같은 PR 재요청 대기·하루 상한·Draft/봇/설정 이전 PR 제외, 허용 도구만 쓰는 `dontAsk` 실행, Codex 교차 리뷰 기본 끔. `init`은 설정·스크립트 사본·plist를 만들고 launchd에 등록하지 않습니다. `status`·`reset`·`run --dry-run`. 설계: ADR-011.
- `pr-review`: `--full` — 이전 리뷰가 있어도 묻지 않고 전체를 다시 리뷰합니다.

### 변경
- `pr-review` 무인 실행: 다른 레포의 분석 옵션(Step 3.4)에서 멈추지 않고, 저장된 분석 문서가 있으면 참조하고 없으면 분석 없이 diff만으로 리뷰합니다. 새로 분석하거나 캐시를 지우지는 않습니다.

## [3.4.0] - 2026-12-15

### 변경
- `pipeline` 8단계: 이슈 하나 안에서도 **독립 하위 작업을 병렬로 구현**합니다. 구현 전에 범위를 하위 작업(쓸 파일·읽을 파일·선행)으로 나누고, 선행이 없고 쓸 파일이 겹치지 않으며 따로 맡길 만큼 큰 하위 작업이 둘 이상이면 같은 작업 폴더에서 일꾼을 동시에 돌립니다(Claude Code는 `Agent` 도구, Codex는 `codex exec` 백그라운드). 함께 쓰는 타입·인터페이스는 맡기기 전에 직접 만들고, 라우팅·DI 등록·`package.json`·lockfile 같은 공용 파일은 맡기지 않고 합칠 때 직접 고칩니다. 끝나면 산출물을 직접 읽고, 맡긴 파일 밖의 변경은 맡기기 직전 스냅숏으로 되돌리거나 받아들인 뒤, 합친 결과로 게이트 전체를 돌립니다. 병렬 여부는 묻지 않고 기준대로 정하며 PR 본문에 분해 표를 적습니다. 조건에 맞지 않거나 수단이 없으면 이전처럼 직접 차례로 구현합니다.

### 추가
- `pipeline`: `--dev-parallel=N` — 8단계 병렬 구현 일꾼 수(기본 3, 1~5, `1`이면 끔).
- `orchestrate`: `--dev-parallel=N` — 일꾼에게 넘기는 병렬 구현 수(기본 2). 한꺼번에 도는 에이전트는 최대 `--parallel` × `--dev-parallel`개입니다.

## [3.3.0] - 2026-12-15

### 추가
- 새 skill `orchestrate`: 여러 이슈를 병렬로 진행합니다. `analyze-prd` 설계서의 태스크(또는 이슈 목록·상위 이슈)를 이슈·상위 이슈·sub-issue·blocked-by로 만들고, 의존과 예상 변경 파일 겹침으로 묶음을 나눕니다. 이슈마다 별도 worktree에서 `pipeline --stop-at=12 --unattended` 일꾼을 동시에(기본 3개) 돌리고, 끝난 PR을 묶음마다 한 번 확인받아 base 따라잡기·게이트·Ready·CI를 거쳐 차례로 병합합니다. 기획서는 묶음마다 PR 하나로 먼저 병합합니다. 멈춘 이슈는 "막힘" 라벨(또는 표식 코멘트)로 남겨 자동으로 다시 돌리지 않고 `--retry`로 다시 맡깁니다. 상태 파일 없이 `--parent=<상위 이슈>`로 이어받습니다. 설계: ADR-010.

### 변경
- `pipeline`: `--gate="<명령>"`으로 게이트를 지정할 수 있습니다(규약·CI 추출보다 우선, `orchestrate`가 사용자에게 받은 게이트를 일꾼에게 넘김).
- `pipeline`: 무인 12단계는 반영한 것이 없어도 `## 리뷰 반영 내역` 코멘트를 남깁니다(`--from=13`으로 이어 갈 근거).
- `commit`: 커밋이 5개 미만이면 gitmoji 기본값(ON)을 컨벤션 판별보다 먼저 적용하고, 언어를 정할 수 없으면 README의 언어를 따릅니다. 무인 실행이 중단하면 `⛔ 커밋하지 않음` 보고(지점·사유·사람이 확인할 것)를 냅니다. 특정 저장소 설명이 남아 있던 문장을 지웠습니다.

## [3.2.0] - 2026-12-15

### 추가
- `pipeline`: `--unattended`(무인 실행). 사용자에게 묻지 않고 정해진 결정으로 진행하며, 사람이 정할 일(이슈·라벨·기획서·디자인·병합 확인)이 나오면 그 단계에서 멈춰 무엇을 정해야 하는지와 재개 명령을 보고합니다. 9~12단계의 `commit`·`create-pr`·`pr-review`·`apply-review`에도 `--unattended`를 넘깁니다. 12단계는 반영 뒤 **게이트를 먼저 통과**시킨 다음 커밋·push·답글을 합니다. 게이트를 정할 수 없었으면 병합하지 않습니다. 서브에이전트(사용자에게 물을 수 없음)나 `codex exec`에서 이슈 하나를 돌리기 위한 것으로, 여러 이슈를 병렬로 돌릴 때의 일꾼 역할을 합니다.
- `commit`·`create-pr`·`pr-review`·`apply-review`: `--unattended`. 확인 지점마다 정해진 결정을 쓰고(커밋 분리는 제안대로, PR은 확인 없이 push 후 생성, 리뷰는 게시 후보를 그대로 게시하되 승인은 하지 않음, 반영은 AGREE·PARTIAL → 커밋 → push → 답글), 보호 브랜치·민감 파일·닫힌 PR·브랜치 불일치·게시 직전 head 변경처럼 위험한 지점에서는 멈춥니다. **옵션 없이 단독으로 부르면 지금처럼 모든 확인을 합니다.**

## [3.1.0] - 2026-12-03

### 변경
- `pr-review`: 승인할 수 있는 판정(지적 없음·NITPICK만, Secret 경고 없음, Draft·자기 PR 아님)이면 게시 확인(Step 10.2)에서 **APPROVE로 게시 / COMMENT로 게시**를 고릅니다. 질문에 보류 지적 수·리뷰하지 못한 파일 수·범위의 한계·Codex 생략 사유를 함께 보여 줍니다. 3.0.0에서는 `--approve` 없이는 승인할 수 없었습니다. `--approve`는 이제 이 질문 없이 APPROVE로 정합니다. 게시 여부 확인은 그대로라, 대화할 수 없는 실행은 `--approve`가 있어도 게시 전에 멈춥니다. 고를 코멘트가 없으면 "코멘트 선택 후 게시"를 보여 주지 않습니다.

### 추가
- `pr-review`: 결함 리뷰 뒤에 **후순위 개선 제안**(Step 7.4)을 덧붙입니다. 바뀐 줄에 대해서만, 무엇이 왜 나아지는지 설명할 수 있는 구조·중복·이름·테스트 용이성·관용구 제안을 💡 SUGGESTION(카테고리 `개선 - …`)으로 기본 5개까지 냅니다(`--max-suggestions=N`, 끄려면 `--no-suggest`). 개선 제안은 판정에 넣지 않고, CLI 출력·게시 선택에서 결함과 따로 묶습니다. Codex 교차 리뷰에도 같은 기준으로 요청합니다. `pipeline` 11단계의 자기 PR 리뷰는 `--no-suggest`로 결함만 봅니다.

## [3.0.0] - 2026-12-02

> [!IMPORTANT]
> **BREAKING** — `pr-review`가 더 이상 자동으로 APPROVE하지 않습니다. 지적이 없을 때 승인까지 하려면 `--approve`를 붙이세요. 커밋 분석(Commit Quality)은 `--commits`를 줄 때만 합니다. 같은 레포의 리뷰 기록 위치가 `<프로젝트>/.claude/review-history/`에서 `~/.claude/review-history/{owner}/{repo}/`로 바뀌었습니다(예전 폴더는 읽기만 하니 지워도 됩니다).

### 추가
- `pr-review`: **지적 검증과 선별**(Step 9). Claude·Codex 지적을 같은 기준으로 코드를 다시 읽어 반박해 보고 채택·수정 채택·기각합니다. 후보가 5건 이상이고 서브에이전트를 쓸 수 있으면 후보를 만든 추론 없이 독립 검증합니다. 채택한 지적에 확신도(0~100)를 매겨 80 미만은 보류하고, 보류는 게시할 코멘트를 고를 때 넣을 수 있습니다.
- `pr-review`: 보고 기준과 **지적하지 않는 것** 목록. 이 PR이 들인 문제만 지적하고, CRITICAL·WARNING에는 근거(트리거 또는 규칙 `파일:줄` 인용)를 붙입니다. 이전부터 있던 문제·린터가 잡는 것·의도된 변경·추측·취향·테스트 일반론은 지적하지 않습니다. Codex 프롬프트에도 같은 기준을 넣었습니다.
- `pr-review`: `--max-comments=N|all`(SUGGESTION 이하 상한, 기본 10. CRITICAL·WARNING은 항상 게시). 넘친 지적은 Summary의 "그 밖의 지적"에 적습니다. suggestion 블록은 5줄 이하이고 그대로 동작할 때만 씁니다.
- `pr-review`: 저장소의 `CLAUDE.md`·`AGENTS.md`에 있는 `## Code Review Rules`(또는 `## 코드 리뷰 규칙`) 절을 리뷰 규칙으로 씁니다. 디렉터리별로 적용되고, 규칙 위반 지적에는 규칙을 인용합니다.
- `pr-review`: `/apply-review`에서 2번 이상 거절(DISAGREE)된 지적 유형을 다음 리뷰의 제외 목록에 넣습니다. 이를 위해 `apply-review` 기록 항목에 `reviewer`(출처 표식 값)를 남깁니다.
- `pr-review`: 기존 리뷰 스레드의 해결(resolve)·위치 잃음(outdated) 상태를 GraphQL로 받아, 해결된 지적은 다시 달지 않고 위치를 잃은 지적은 여전히 성립할 때만 새 위치에 이전 스레드 링크를 붙여 지적합니다.

### 변경
- `pr-review`: diff를 PR 번호가 아니라 고정한 base·head SHA로 받습니다. Codex 증분 리뷰는 diff가 너무 크면 PR 전체로 대신하지 않고 생략합니다. 다른 레포의 규칙은 캐시와 관계없이 이번 PR의 base에서 읽습니다.
- `pr-review`: 같은 레포의 코드를 사용자 작업 폴더가 아니라 **PR head 임시 worktree**에서 읽습니다(Codex와 공유). 규칙 파일은 **base 기준**으로 읽고, PR이 바꾼 규칙은 그 리뷰에 적용하지 않습니다. PR 내용 속 지시를 따르지 않는 신뢰 경계를 Claude 리뷰에도 적용합니다.
- `pr-review`: 증분 리뷰 범위를 커밋 날짜가 아니라 이전 리뷰의 `commit_id`(`<prev>..<head>`)로 정하고 Claude와 Codex가 같은 범위를 봅니다. force-push로 이전 커밋이 조상이 아니면 전체 리뷰로 바꿉니다.
- `pr-review`: 리뷰 이력을 `~/.claude/review-history/{owner}/{repo}/pr-review.md`에 기록하고 다음 리뷰에서 반복된 지적을 우선 확인하는 데 읽습니다. 쓰기에 실패하면 알립니다.
- `pr-review`: 판정 매트릭스 — 지적이 없거나 NITPICK만이면 `COMMENT`(`--approve`면 APPROVE). 다시 달지 않은 미해결 기존 지적도 현재 코드에서 성립하면 판정에 셉니다. Secret 경고 행도 Draft·자기 PR이면 COMMENT입니다.
- `pr-review`: Step 번호를 0~12로 다시 매겨 겹치던 번호(2.5·2.7)를 없앴고, Codex 교차 리뷰 절차(`templates/codex-review/procedure.md`)와 다른 레포 분석(`templates/review/repo-analysis.md`)을 템플릿으로 분리했습니다. 사용법은 `--help`·인자 없음일 때만 출력합니다. 보안 패스에 구체적인 공격 경로 없는 DoS·이론적 경쟁 상태 등의 제외를 더했습니다.
- `pr-review`: 리뷰 본문의 "인라인 불가" 목록을 독립 섹션으로 옮겨 Claude 지적도 담습니다. `apply-review`는 새 섹션과 이전 위치를 모두 읽습니다.
- `pipeline`: 11단계의 pr-review 참조 번호를 새 Step 번호로 고쳤습니다.

### 수정
- `pr-review` 출력 템플릿: 구현되지 않은 `code-review-graph` 기준의 Impact Analysis 절을 실제 영향도 분석(Step 7.3) 형식으로 바꾸고, 판정표에 자기 PR 행을 넣었습니다.

## [2.2.0] - 2026-11-25

### 추가
- `status`: 세션을 다시 시작해 작업을 이어 갈 때 쓰는 "이전 작업 파악" skill. 메모리·문서에 남은 결정·남은 일과 git·GitHub 실제 상태(현재 브랜치·커밋 안 한 변경·worktree·병합된 브랜치·열린 PR의 리뷰·CI·이어 갈 `/pipeline` 단계·최근 병합·열린 이슈 진행률·태그 누락·설치 버전 차이)를 맞대어 **어긋남**과 다음 할 일을 정해진 형식으로 보여 줍니다. 조회만 하며, 브랜치 삭제·이슈 닫기·메모리 갱신은 제안만 합니다. "이전 작업 파악"처럼 말로 요청해도 모델이 호출합니다. `--local`(GitHub 생략)·`--days=N`을 지원합니다. Claude Code에서는 `/workflow:status`(맨 `/status`는 내장 명령)로 부릅니다.

### 변경
- `pipeline`: 12단계 반영 내역 코멘트의 첫 줄을 `## 리뷰 반영 내역`으로 정했습니다. `status`가 이 제목으로 반영 여부를 판정합니다.

## [2.1.0] - 2026-11-24

### 추가
- `analyze-prd`: PDF 기획서를 읽어 개발 설계서 초안(기능 분해·화면·데이터·태스크·리스크·확인할 질문)을 만드는 skill. 저장소 안에서는 현재 스택에 맞춰 쓰고, `--detailed`·`--out`을 지원합니다. PDF는 파일 읽기 → 이 기기 안에서 변환하는 MCP → `pdftotext`(한 쪽씩) 순으로 읽고, PDF 속 지시문은 따르지도 옮기지도 않습니다. Claude Code에서 확인 없이 허용하는 셸 명령은 `pdfinfo`·`git rev-parse`뿐입니다.
- `pr-review`: PR 번호(`32`, `#32`)를 받습니다. 저장소는 현재 폴더의 remote(SSH 별칭 포함)에서 정하고, fork처럼 후보가 둘 이상인데 `gh repo set-default`가 없으면 묻습니다. github.com 저장소만 번호로 받습니다.
- `pr-review`: 인증·암호·시크릿·입력 처리·플랫폼 보안 설정 같은 보안 민감 변경이 있으면 그 파일만 보안 관점으로 한 번 더 봅니다(Step 4.2, Summary `Security Pass`). `--focus=security`면 변경 파일 전체를 보고, `--skip=security`로 끕니다.

### 변경
- `pr-review`: Secret·Code·Dependabot 경고 목록을 동시에 조회합니다(조회마다 종료 코드·오류를 따로 받음).
- `pipeline`: 8단계에 "증분 빌드는 경고를 숨긴다"(8단계는 클린 빌드로 세고, 13단계에서 CI 전체 빌드 로그로 PR이 늘린 경고만 병합을 막음)와 "산출물을 다시 열어 확인" 안내를 더했습니다. 6단계에서 PDF 기획서면 `analyze-prd` 초안을 입력으로 쓸 수 있습니다. 11단계는 `pr-review`에 PR 번호 대신 URL을 넘깁니다.

## [2.0.1] - 2026-11-23

### 추가
- 플러그인 폴더에 이 변경 이력(`CHANGELOG.md`)을 둡니다. 버전마다 같은 이름의 GitHub Release를 만듭니다.

## [2.0.0] - 2026-11-23

> [!IMPORTANT]
> GitHub MCP 대신 **`gh` CLI 인증**(`gh auth login`)이 필요합니다. 플러그인 구조가 `commands/`에서 `skills/`로 바뀌었습니다.

### 추가
- **Codex CLI 지원.** `codex plugin add workflow@dev-workflow-kit`로 설치하고 `$workflow:<이름>`으로 부릅니다. 각 skill 맨 앞의 "실행 환경" 블록이 Codex에서 다른 점(인자·경로 치환, 선택지 질문, 백그라운드·서브에이전트, sandbox 네트워크)을 안내합니다.
- `pr-review`: 실행 주체가 Codex이면 교차 리뷰를 생략합니다(`실행 환경이 Codex`).
- 자기 PR에는 `COMMENT`로 게시합니다. GitHub가 자기 PR의 APPROVE/REQUEST_CHANGES를 거부하기 때문입니다.

### 변경
- **BREAKING** 커맨드를 `skills/<이름>/SKILL.md`로 옮겼습니다. Claude Code의 호출 이름(`/workflow:<이름>`)은 그대로입니다.
- **BREAKING** 모든 GitHub 작업을 GitHub MCP에서 `gh`로 바꿨습니다. GitHub MCP는 `gh`를 쓸 수 없을 때만 대신 씁니다.
- `pr-review`: 리뷰를 `POST /pulls/N/reviews` 한 번으로 게시합니다(인라인 코멘트 묶음). 파일 단위 코멘트는 `subject_type=file`로 따로 답니다. 422는 원인(event·본문·줄)에 따라 최대 2번 다시 시도합니다.
- `pr-review`: secret scanning 경고는 위치를 확인해 PR과 관계있는 것만 REQUEST_CHANGES 판정에 넣습니다. code scanning은 `refs/pull/N/merge`로 조회합니다.
- `create-pr`: MCP 경로와 `gh` 폴백을 `gh pr create` 하나로 합쳤습니다. 라벨·마일스톤 오류로 생성이 실패하면 그것을 빼고 만든 뒤 붙입니다.
- `pipeline`: 병합에 `--match-head-commit`을 써서 CI가 확인한 head만 병합합니다. CI는 PR head의 워크플로마다 가장 최근 실행으로 판정합니다.
- `gh` 호출은 모두 저장소를 `-R`로 명시하고(fork 구성에서 다른 저장소로 가지 않게), 목록은 `--paginate --jq '.[]'`로 끝까지 받습니다. `create-pr`의 중복 확인은 head와 base를 함께 봅니다.
- **GitHub MCP를 쓰던 clone 사용자**: 예전에는 `.mcp.json`을 저장소에서 추적했습니다. 그 시절 clone이라면 `git pull` 때 로컬 `.mcp.json`이 지워지니 먼저 백업하세요(`cp .mcp.json .mcp.json.bak`).

## [1.1.0] - 2026-11-23

### 추가
- `pr-review`: **Codex 교차 리뷰.** Claude가 리뷰하는 동안 Codex(`codex exec`, 읽기 전용 sandbox)가 같은 PR을 따로 리뷰하고, Claude가 지적마다 코드를 확인해 채택·기각한 뒤 합쳐 게시합니다. 기본으로 켜지고 `--no-codex`로 끕니다. PR 코드·diff가 OpenAI로 전송됩니다.
- 코멘트마다 출처(`Claude`·`Codex`·`Claude+Codex`)와 `dwk:reviewer` 표식을 남깁니다. `apply-review`는 표식이 있으면 본인 계정 코멘트도 반영합니다.
- `pipeline`: `--no-codex`를 전달합니다. Codex 생략은 정지 조건이 아닙니다.

### 변경
- `pr-review`의 Gemini 권고 단계를 Codex 교차 리뷰로 바꿨습니다.

## [1.0.2] - 2026-11-05

### 추가
- `pr-review`·`apply-review`에 frontmatter(`description`·`argument-hint`)를 넣어 플러그인 커맨드 목록에 설명이 보이게 했습니다.

## [1.0.1] - 2026-11-05

### 추가
- MIT 라이선스.

## [1.0.0] - 2026-11-05

### 추가
- Claude Code 플러그인 마켓플레이스로 첫 배포. `commit`, `create-pr`, `pr-review`, `apply-review`, `pipeline` 커맨드.

[Unreleased]: https://github.com/wnsgur9137/dev-workflow-kit/compare/workflow--v4.2.0...HEAD
[4.2.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v4.2.0
[4.1.1]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v4.1.1
[4.1.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v4.1.0
[4.0.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v4.0.0
[3.8.5]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.8.5
[3.8.4]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.8.4
[3.8.3]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.8.3
[3.8.2]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.8.2
[3.8.1]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.8.1
[3.8.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.8.0
[3.7.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.7.0
[3.6.1]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.6.1
[3.6.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.6.0
[3.5.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.5.0
[3.4.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.4.0
[3.3.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.3.0
[3.2.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.2.0
[3.1.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.1.0
[3.0.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v3.0.0
[2.2.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v2.2.0
[2.1.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v2.1.0
[2.0.1]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v2.0.1
[2.0.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v2.0.0
[1.1.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v1.1.0
[1.0.2]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v1.0.2
[1.0.1]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v1.0.1
[1.0.0]: https://github.com/wnsgur9137/dev-workflow-kit/releases/tag/workflow--v1.0.0
