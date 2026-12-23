---
title: /design-review
tags: [workflow, command]
---

# /workflow:design-review

상위: [Home](../Home.md) · [README](../../README.md) · 설계: [ADR-012](../project/결정%20기록/ADR-012%20design-review%20화면%20검토.md) · macOS: [ADR-013](../project/결정%20기록/ADR-013%20design-review%20macOS%20앱.md) · 화면 조작·Duo 자세: [ADR-015](../project/결정%20기록/ADR-015%20design-review%20AXe.md) · 계획: [design-review 계획](../project/design-review%20계획.md)

이 Mac의 **iOS 시뮬레이터 여러 대**에서 앱 화면을 라이트·다크·큰 글자(AX5)로 찍고, **화면 디자인·접근성·코드 일관성** 관점의 에이전트 셋으로 동시에 진단한 뒤, 검증·합친 보고서를 보여 주고 결정을 받아 이슈를 만듭니다. iPhone Duo 같은 접이식 기기는 **자세마다** 찍습니다. `--platform=macos`면 이 Mac에서 **macOS 앱 창**을 창 크기(최소·기본·넓게)마다 라이트·다크로 찍습니다. 목업과 구현은 [`/pipeline`](pipeline.md)·[`/orchestrate`](orchestrate.md)에 넘깁니다.

```
0 준비 → 1 촬영 계획(확인) → 2 촬영 → 3 진단(병렬) → 4 검증·합치기
→ 5 보고(멈춤) → 6 결정(하나씩) → 7 이슈 만들기 → /pipeline·/orchestrate
```

## 사용법

```
/workflow:design-review [--devices=<이름|이름@버전|UDID,...>|booted] [--parallel=N]
  [--postures=closed,half,open,rothalf,rotopen|all] [--screens=S-20,S-30|all]
  [--modes=light,dark,ax] [--scheme=<scheme>] [--capture-only] [--from=<실행 폴더>]
  [--no-issues] [--milestone=<이름>] [--platform=ios|macos] [--window-sizes=min,default,wide] [-h|--help]
```

| 옵션 | 뜻 |
|---|---|
| `--devices` | 기기 이름·`이름@iOS버전`·UDID. `booted`는 켜진 기기 전부. 없으면 저장소 설정 → 목록에서 고르기 |
| `--parallel` | 동시에 찍을 기기 수 (기본 2) |
| `--postures` | 접이식 기기 자세: 닫힘·반쯤 접힘·펼침·회전+반쯤 접힘·회전+펼침 (기본 전부) |
| `--screens` | 찍을 화면 ID (화면 구조 문서의 `S-xx`) |
| `--modes` | `light`·`dark`·`ax` (기본 셋 모두) |
| `--capture-only` | 촬영까지만 |
| `--from` | 다시 찍지 않고 그 실행 폴더로 진단부터 |
| `--no-issues` | 이슈를 만들지 않음 |
| `--platform` | `macos`면 이 Mac의 macOS 앱 창을 찍음 (기본 `ios`) |
| `--window-sizes` | macOS 창 크기: `min` 앱의 최소 · `default` 처음 여는 크기 · `wide` 화면의 90% (기본 셋 모두) |

**대화하는 세션에서만** 돕니다. 무인 실행은 없습니다 — 촬영 계획, 보고, 결정, 이슈 초안에서 멈춰 확인을 받습니다.

## 필요한 것

| 필요 | 언제 | 없으면 |
|---|---|---|
| Xcode(`simctl`) | 항상 | 중단 |
| [AXe](https://github.com/cameroncooke/AXe) **2.3.0 이상** (권장) | 화면 이동(누르기·스크롤)·화면 안정 대기·접근성 요소 목록·접이식 기기 자세 | 데모 훅·딥 링크·사람 이동으로 대신, 요소 목록 없이 진단, 자세는 아래 Device Hub 방식으로 |
| 데모 데이터 실행 방법 | 실제 데이터가 찍히지 않게 | 계속할지 묻는다 |
| (AXe가 없을 때) GUI 로그인 세션(화면 잠기지 않음) + 손쉬운 사용 권한 + Device Hub 열기 | 접이식 기기의 자세를 둘 이상 찍을 때 | 권한 켜기 / 접이식 빼기 / 지금 자세로만 중에서 고름 |

> **AXe 설치:** `brew install cameroncooke/axe/axe`. Command Line Tools가 오래됐다고 거부하면 [릴리스](https://github.com/cameroncooke/AXe/releases)의 `AXe-macOS-v<버전>-universal.tar.gz`를 받아 풀고, 그 안의 `axe`를 PATH에 연결하세요(`Frameworks`·`AXe_AXe.bundle`과 같은 폴더에 둔 채로). PATH에 두지 않으면 `DR_AXE=<경로>`로 알려 줍니다. GUI 세션·손쉬운 사용 권한이 필요 없고, 여러 기기를 동시에 다룰 수 있습니다. **1.x는 쓰지 않습니다** — 펼친 iPhone Duo에서 누르기가 성공했다고 알리지만 화면에 닿지 않습니다. 비공개 인터페이스를 쓰므로 Xcode가 바뀌어 자세 바꾸기가 깨지면 `DR_DUO_BACKEND=devicehub`로 돌리세요. 검증한 조합: Xcode 27.3 · iOS 27.2 · AXe 2.3.0.

> **workflow 3.x에서 올렸다면:** MobileBuildMCP와 hinge는 더 쓰지 않습니다. 빌드는 저장소의 방법이나 `xcodebuild`로, 나머지는 AXe로 합니다. `DR_HINGE`·`DR_MOBILEBUILDMCP`와 `DR_DUO_BACKEND=hinge`는 없어졌습니다.

> **Device Hub 방식에서** Mac 화면이 잠기면 Device Hub 창을 다룰 수 없어 자세 바꾸기가 종료 코드 5로 멈춥니다. 자세를 여러 개 찍는 동안에는 자동 잠금이 걸리지 않게 하세요 — 잠자기는 `caffeinate -di`로 막고, 화면 보호기와 "잠금 화면 → 암호 요구"는 잠시 끄세요. 터미널 앱이 로그인 전에 떠서 백그라운드 세션이어도, 화면 앞 사용자가 본인이고 잠기지 않았으면 동작합니다.

## macOS 앱

| 필요 | 없으면 |
|---|---|
| GUI 로그인 세션(화면 잠기지 않음) + 손쉬운 사용 권한 | 종료 코드 5로 멈춤 |
| 화면 기록 권한(창 캡처) | 종료 코드 5로 멈춤 |
| 검토할 앱이 꺼져 있음 | 종료 코드 6 — 직접 끄라고 알림(열린 창·데이터를 건드리지 않음) |
| 샌드박스가 아닌 앱 | 종료 코드 2 — 샌드박스 앱(entitlements에 App Sandbox, 또는 컨테이너가 남은 bundle)은 설정이 컨테이너에 있어 되돌릴 수 없으니 샌드박스를 끄고 bundle ID를 새로 정한 검토용 빌드로 |
| 다른 macOS 검토가 돌고 있지 않음 | 종료 코드 6 — 시스템 화면 모드가 전역이라 한 번에 하나 |

- **화면 모드:** 검토하는 동안 시스템을 다크로 두고, 라이트는 그 앱 설정에 `NSRequiresAquaSystemAppearance`를 넣어 다시 띄워 찍습니다. 실행 인자로는 앱만 바꿀 수 없고 SwiftUI 앱은 값이 붙은 실행 인자에 첫 창을 열지 않습니다(ADR-013 실험 E1).
- **되돌리기:** 시작할 때 시스템 화면 모드와 앱 설정 도메인 전체를 실행 폴더에 저장하고, skill이 끝날 때·중단될 때 `mac_review.py restore`를 불러 앱을 끄고 둘 다 원래대로 돌립니다(검토 중 앱이 기억한 창 크기 포함). 세션이 갑자기 끊기면 자동으로 되돌리지 않으니 `mac_review.py restore <실행 폴더>`를 직접 부르세요. 같은 앱이 떠 있으면 설정은 되돌리지 않고 알립니다. 앱이 쓰는 파일·데이터베이스·키체인은 되돌리지 않으니 데모 모드나 bundle ID를 바꾼 검토용 빌드를 권합니다.
- 큰 글자(`ax`)는 macOS에서 찍지 않습니다(앱 전체 Dynamic Type 없음).

skill은 도구를 설치하거나, 기기·런타임을 만들거나, 권한을 켜지 않습니다. 없으면 멈추고 방법만 알려 줍니다.

## 기기

- **고르기:** `--devices` → 저장소 `.claude/design-review.json`의 `devices` → 목록에서 고르기(추천: 지금 켜진 기기 + 화면 크기가 가장 다른 기기). 같은 이름이 둘 이상이면(예: iOS 버전만 다름) 멋대로 고르지 않고 `이름@버전`으로 다시 묻습니다.

  ```json
  { "devices": ["iPhone 18 Pro", "iPhone Duo"], "parallel": 2 }
  ```

- **동시 촬영:** 같은 화면을 모든 기기에서 같은 차례로 찍습니다. 빌드는 한 번 하고 기기마다 설치합니다.
- **접이식 기기:** 화면이 둘 이상인 기기 종류를 접이식으로 봅니다(이름이 아니라 기기 정보로 판정). 자세 하나로 바꾸고 모든 화면을 찍은 뒤 다음 자세로 갑니다. 방향은 찍은 이미지의 가로·세로로 확인합니다(왼쪽·오른쪽 어느 쪽으로 돌았는지는 알 수 없습니다). 텐트 자세는 Device Hub에 버튼이 없고 AXe로도 만들지 않아 찍지 못하고 보고서에 "실기기 확인 필요"로 남깁니다. 끝나면 "펼침 + 안쪽 가로"로 돌려놓습니다.
- **상태 되돌리기:** 화면 모드·글자 크기·상태 막대·켜짐을 시작 때 저장하고, 끝날 때와 중단될 때 되돌립니다. 원래 꺼져 있던 기기만 끕니다. 초기화(`erase`)는 하지 않습니다. 촬영 중에는 상태 막대를 9:41·배터리 100%로 고정합니다.
- **잠금:** 같은 기기를 두 실행이 함께 쓰지 못합니다. 잠금은 그 실행이 기기를 되돌릴 때까지 유지되고, 되돌리지 못한 기기는 잠금이 남습니다. 앞 실행이 비정상으로 끝나 잠금이 남았으면, 오류 메시지가 알려 주는 `state restore` 명령으로 그 실행의 기기를 되돌리면 풀립니다. 되돌리지 않은 기기가 있는 실행 폴더는 30일이 지나도 지우지 않습니다(원래 값이 거기에만 있음).
- **이름이 같은 기기:** iOS 버전만 다른 같은 이름의 기기는 함께 찍을 수 있고 스크린샷 폴더 이름에 버전이 붙습니다(`iPhone-18-Pro-26.0`). 단 Device Hub 방식은 이름으로만 기기를 찾으므로, 같은 이름의 접이식 기기가 둘 이상이면 자세를 바꾸지 않고 멈춥니다(이름을 바꾸면 됩니다). AXe 방식은 UDID로 정해 상관없습니다.

## 결과

| 무엇 | 어디 |
|---|---|
| 실행 폴더 (스크린샷·요소 목록·비교 이미지·관점별 진단·합친 지적·`report.html`) | `~/.local/state/dev-workflow-kit/design-review/<저장소>/<YYYYMMDD-HHMM>/` — **30일** 보관 (`DR_RETENTION_DAYS`로 바꿈, `0`이면 지우지 않음) |
| 요약 문서 | 규약이 정한 곳, 없으면 `docs/06-디자인/DESIGN-REVIEW-YYYY-MM.md` — PR로 올림 |
| 이슈 | 고칠 방향이 같은 지적끼리 묶어, 초안을 확인받은 뒤 생성 |

```
<실행 폴더>/
  plan.md  notes.md  brief.md  device-state.json  contrast-pairs.json
  shots/<기기>[/<자세>]/<화면ID>-<상태>.<모드>.png   shots/index.jsonl
                     (<기기>: 이름이 같은 기기가 있으면 <이름>-<버전>, device-state.json의 dir)
  ax/<기기>[/<자세>]/<화면ID>-<상태>.json   (종류·이름·식별자·값·pt 위치)
  sheets/<화면ID>-<상태>.png
  lens-visual.md  lens-a11y.md  lens-code.md  findings.md  report.html
```

스크린샷은 저장소에 커밋하지 않습니다. `report.html`은 artifact 발행 도구가 있으면 **비공개로 발행할지 묻고**, 묻지 않고 발행하지 않습니다.

## 진단

| 관점 | 있으면 쓰는 skill | 없을 때 기준 | 결과 |
|---|---|---|---|
| 화면 디자인 | `design-critique` | `templates/design-review/criteria/visual.md` | `lens-visual.md` |
| 접근성 | `accessibility-review` | `criteria/a11y.md` + **색 토큰 대비 계산** | `lens-a11y.md` |
| 코드 일관성·HIG·문구 | `consistent-ui`(진단만)·`ux-copy` | `criteria/code.md` + grep | `lens-code.md` |

- 세 에이전트는 같은 공통 지시서(`templates/design-review/brief.md`)를 받습니다: 읽기만, 근거(스크린샷 파일·`파일:줄`) 필수, 의도된 동작은 "결정 재검토"로, P0~P3 기준, 한국어.
- 진단하지 않은 진행자가 중복을 합치고 **P0·P1을 모두 다시 확인**합니다. 확인되지 않으면 등급을 내립니다.
- 한 기기·자세에서만 나온 문제는 "기기·자세별 차이"로 묶습니다.

## 도우미 스크립트

skill이 부르는 스크립트입니다. 직접 써도 됩니다.

| 스크립트 | 하는 일 |
|---|---|
| `scripts/design_review.py devices` | iOS 시뮬레이터 목록(버전·켜짐·화면 크기·접이식) |
| `design_review.py resolve <목록>` | 이름·이름@버전·UDID·booted → 기기 (여럿과 맞으면 종료 코드 3) |
| `design_review.py rundir <저장소>` | 실행 폴더 만들기 + 30일 지난 폴더 지우기 |
| `design_review.py state save\|prepare\|restore <실행 폴더>` | 기기 상태 저장·촬영 준비·되돌리기, 기기 잠금 |
| `design_review.py shot <실행 폴더> --screen=<ID> ...` | 모드별로 여러 기기 동시 촬영 + 접근성 요소 목록 |
| `design_review.py ui check\|list\|tap\|scroll` | AXe 점검·요소 보기·누르고 화면이 바뀌었는지 확인·요소가 보일 때까지 스크롤 |
| `design_review.py duo check\|buttons\|set\|restore` | 접이식 기기 자세 (AXe가 있으면 AXe, 없으면 Device Hub — GUI 세션 필요) |
| `design_review.py report <실행 폴더>` | `report.html` |
| `scripts/mac_review.py save\|launch\|size\|shot\|ax\|press\|quit\|restore` | macOS 앱: 상태 저장·모드별 실행·창 크기·창만 촬영·요소 목록·이름으로 누르기·되돌리기 (GUI 세션, 손쉬운 사용·화면 기록 권한) |
| `scripts/contrast.py <글자색> <배경색>` · `--pairs=<파일>` | WCAG 대비 (AA·AAA) |
| `scripts/contact_sheet.swift <출력> <높이> <라벨=파일>...` | 비교 이미지 |

테스트: `python3 -m unittest discover -s plugins/workflow/skills/design-review/scripts -v` (가짜 `simctl`·`osascript`·`axe`, 시뮬레이터 없이 돎)

## 아직 안 되는 것

- **구현 뒤 다시 찍어 비교**(`--compare`) — 2차.
- Android·웹 — 범위 밖.
