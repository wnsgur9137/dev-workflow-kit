---
title: ADR-013 design-review macOS 앱
tags: [adr]
status: accepted
date: 2026-12-18
---

# ADR-013 design-review macOS 앱

상위: [[Home]] · 관련: [[design-review]] · 앞선 결정: [[ADR-012 design-review 화면 검토]] · 계획: [[design-review 계획]]

## 맥락

ADR-012는 macOS 앱을 2차로 미뤘다. 선행 조건은 두 실험이었다: 앱만 다크로 띄우는 실행 인자(E1), 손쉬운 사용 API로 창 크기 바꾸기(E2). macOS 앱은 사용자의 실제 데스크톱에서 돌기 때문에, 시스템 화면 모드·앱 설정·창 위치·실행 중인 앱을 건드렸다면 되돌려야 한다.

## 실험 결과 (2026-12-18, 이 Mac: macOS 27.2 · Xcode 27.3, scratchpad의 버리는 AppKit·SwiftUI 앱)

| # | 결과 |
|---|---|
| E1 | **실행 인자로는 안 된다.** `-AppleInterfaceStyle Dark`(시스템 라이트)도 `-AppleInterfaceStyle Light`(시스템 다크)도 앱의 화면 모드를 바꾸지 않았다(AppKit `effectiveAppearance`·SwiftUI `colorScheme` 모두). **`NSRequiresAquaSystemAppearance = YES`는 된다** — 시스템이 다크여도 그 앱만 라이트로 뜬다. 다만 SwiftUI `WindowGroup` 앱은 `open --args`로 **값이 붙은 인자**(`-Key value`, 예: `-Foo 1`)를 받으면 첫 창을 열지 않았다(값을 문서로 여기는 것으로 보인다). 그래서 실행 인자 대신 앱 설정 도메인(`defaults write <bundle> NSRequiresAquaSystemAppearance -bool YES`)에 넣고 띄우면 AppKit·SwiftUI 모두 라이트 창이 뜬다 |
| E2 | **된다.** System Events `set size of window 1 to {w, h}`가 AppKit·SwiftUI 창 모두 바꾼다. 앱이 정한 최소 크기(실험 앱 400×332, 제목 막대 포함)와 화면 높이는 앱이 지킨다. `screencapture -x -o -l <CGWindowID>`로 그 창만 그림자 없이 찍힌다(창 ID는 `CGWindowListCopyWindowInfo`에서 PID로) |
| 앱 설정 | 앱은 창 위치·크기를 설정 도메인(`NSWindow Frame …`)에 스스로 기억한다. 검토 중 바꾼 크기가 남는다 → 도메인 전체를 저장했다가 되돌려야 한다. `defaults import`는 합치기라 먼저 지우고 가져와야 한다(실측) |

## 결정

1. **화면 모드:** 검토하는 동안 시스템을 다크로 둔다(원래 값을 저장했다가 되돌림). 다크는 그대로, 라이트는 앱 설정 도메인에 `NSRequiresAquaSystemAppearance = YES`를 넣고 앱을 다시 띄워 찍는다. 실행 인자는 쓰지 않는다(E1, SwiftUI 첫 창 문제).
2. **창 크기 세 가지**(ADR-012 Q9): `min`(1×1을 요청해 앱의 최소로), `default`(설정 도메인의 기억된 창 위치를 지우고 처음 띄운 크기), `wide`(주 화면 쓸 수 있는 영역의 90%). 실제 크기를 기록에 남긴다.
3. **촬영:** `screencapture -x -o -l <창 ID>` — 그 창만. 화면 기록 권한이 없으면 실패하고 종료 코드 5로 멈춘다.
4. **화면 이동:** 데모 훅·URL scheme을 먼저 쓰고, 안 되면 접근성 이름으로 요소 **하나**만 누른다(`mac_ax.js` — 맞는 요소가 둘 이상이거나 없으면 누르지 않음, 그 앱의 맨 앞 창 안만 본다). MobileBuildMCP UI 자동화는 macOS를 지원하지 않는다.
5. **되돌리기:** 시작할 때 앱 설정 도메인 전체(`defaults export`, 없는 도메인은 빈 plist)와 시스템 화면 모드를 실행 폴더에 저장한다. 설정을 읽지 못하면 "없음"으로 보지 않고 시작하지 않는다(되돌릴 때 백업 없이 지우게 되므로). skill이 끝날 때·중단될 때 `restore`를 불러 앱을 끄고, 도메인을 지운 뒤 백업을 가져오고(원래 없었으면 지운 채로), 시스템 화면 모드를 되돌린다. "바꿈"·"띄우는 중" 표시를 값을 바꾸기 **전에** 남겨 중간에 멈춰도 되돌린다. 같은 bundle의 앱이 떠 있으면(끄지 못함·늦게 뜸·사용자가 다시 띄움) 설정은 되돌리지 않고 실패로 알린다. 백업 파일이 없으면 지우지 않는다. 끝난 단계는 다시 하지 않는다. 세션이 갑자기 끊기면 자동으로 되돌리지 않는다(iOS와 같음).
6. **사용자 앱 보호:** 검토할 앱이 이미 실행 중이면 시작하지 않는다(종료 코드 6). 넘긴 `.app`의 bundle ID가 저장한 것과 다르면 띄우지 않는다. 시스템 화면 모드가 전역이라 **macOS 검토는 이 Mac에서 한 번에 하나**만 돌게 잠근다(iOS 기기 잠금과 같은 방식, 잠금 이름 `mac-review`). save는 잠금을 잡기 **전에** "저장 중" 상태(저장하는 프로세스 번호)를 써서, 저장이 끝나기 전에 다른 실행이 잠금을 빼앗지 못하게 한다. 한 실행 폴더에는 한 번만 save하고, 일부만 되돌린 실행으로는 다시 찍지 않는다.
7. **데이터 격리**(ADR-012 Q10): 앱 설정 말고 앱이 쓰는 파일·데이터베이스·키체인·iCloud는 되돌리지 않는다. 데모 모드가 없으면 bundle ID를 바꾼 검토용 빌드를 권하고, 원래 앱으로 찍을지는 사용자가 정한다. 샌드박스 앱은 설정이 컨테이너에 있어 라이트 모드 값을 넣지도, 되돌리지도 못하므로 거부한다 — launch에서 서명 entitlements(`codesign -d --entitlements`)의 `com.apple.security.app-sandbox`로, save에서 컨테이너(`~/Library/Containers/<bundle>`)가 이미 있는지로 본다(컨테이너는 첫 실행 때 생기므로 폴더만으로는 처음 띄우는 샌드박스 빌드를 놓친다). 샌드박스를 끄고 bundle ID를 새로 정한 검토용 빌드로 찍는다.
8. 큰 글자 모드(`ax`)는 macOS에서 찍지 않는다(앱 전체 Dynamic Type 없음). XCUITest 경로(ADR-012 Q11)는 계속 미룬다.
9. **권한은 시작할 때 확인한다:** 화면 기록 권한은 `CGPreflightScreenCaptureAccess`로 save에서(묻는 창 없이), System Events 자동화 거부(-1743)는 손쉬운 사용과 같이 종료 코드 5로 알린다.

## 근거

- 시스템 다크 + 앱별 라이트는 실험으로 확인된 유일한 "앱만 바꾸기" 조합이다. 반대(시스템 라이트 + 앱별 다크)는 실행 인자·설정 모두 안 됐다.
- 앱을 모드마다 다시 띄우는 비용(몇 초)은 시스템 모드를 오가며 다른 앱 화면을 바꾸는 것보다 작다. 시스템 모드는 실행 중 한 번만 바뀌고 끝에 되돌린다(macOS 검토를 한 번에 하나로 잠그므로).
- 도메인 통째 저장·복원은 키 하나씩 되돌리는 것보다 단순하고, 앱이 스스로 쓰는 키(창 위치 등)까지 되돌린다.

## 결과 / 트레이드오프

- 검토하는 동안 다른 앱도 다크로 보인다(시스템이 라이트였다면). 끝나면 되돌린다. 검토 중에는 Mac을 쓰지 말라고 안내한다.
- 검토 중 앱 설정을 바꾸는 다른 프로세스(예: 동기화)가 쓴 값은 되돌릴 때 사라진다 — 앱이 꺼져 있는 동안만 다루므로 드물다.
- 앱이 `NSRequiresAquaSystemAppearance`를 무시하고 화면 모드를 스스로 정하면(앱 안 "모양" 설정 등) 라이트가 찍히지 않는다. 찍은 사진으로 확인하고 진단 지시서에 적는다.
- 창이 여럿인 앱은 맨 앞 창 하나만 찍는다. 시트·패널이 떠 있으면 크기를 바꾸는 창(System Events `window 1`)과 찍는 창(화면 맨 앞 일반 창)이 다를 수 있다 — 찍은 크기를 기록에 남겨 진행자가 확인한다.

## 재검토 조건

- macOS가 앱별 화면 모드 실행 인자를 다시 받게 되거나 `NSRequiresAquaSystemAppearance`가 동작하지 않게 되면 1을 다시 정한다.
- XCUITest(Automation Mode)를 쓸 수 있게 되면 접근성 감사(`performAccessibilityAudit`)를 함께 넣는 것을 검토한다.
