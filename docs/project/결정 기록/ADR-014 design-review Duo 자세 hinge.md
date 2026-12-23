---
title: ADR-014 design-review Duo 자세 hinge
tags: [adr]
status: superseded
date: 2026-12-21
---

# ADR-014 design-review Duo 자세 hinge

> [!note] [[ADR-015 design-review AXe]]로 대체됐다(2026-12-23, workflow 4.0.0). hinge 대신 AXe로 자세를 바꾼다.

상위: [[Home]] · 관련: [[design-review]] · 앞선 결정: [[ADR-012 design-review 화면 검토]] · 계획: [[design-review 계획]]

## 맥락

ADR-012는 iPhone Duo 자세를 Xcode Device Hub의 버튼 넷을 JXA로 눌러 바꿨다. `simctl`에 자세 명령이 없어서다. 이 방식에는 제약이 많다.

- GUI 로그인 세션, 잠기지 않은 화면, 손쉬운 사용 권한, 열린 Device Hub 창이 필요하다.
- Device Hub 창이 하나라 자세 바꾸기에 전역 잠금을 건다. 다른 기기를 고른 상태에서 Duo로 바꾸는 데 18초가 걸렸다(PR #70 W4).
- Device Hub는 기기를 이름으로만 찾아, 이름이 같은 Duo가 둘이면 거부한다.

Xcode 27.1 뒤로 커뮤니티 도구들이 Device Hub가 보내는 HID 이벤트(usage page `0xFF61`, usage `0x5B`, `hinge-slider-control`·`orientation-picker-control`)를 시뮬레이터 안에서 직접 보내는 방법을 찾았다: [artemnovichkov/hinge](https://github.com/artemnovichkov/hinge)(이 형식을 처음 문서로 정리함), skarol/duoctl, ChrisThoma/devicehubctl, tosbaha/duo-fold-control 등. 모두 비공개 인터페이스를 쓴다.

## 비교 (2026-12-21 조회)

| 도구 | 별 | 기여자 | 마지막 커밋 | 릴리스 | 비고 |
|---|---|---|---|---|---|
| hinge | 46 | 3 | 11-04 | 4 (v0.3.1) | brew·skill·Claude Code 플러그인. CoreMotion으로 각도 확인, `posture --json`으로 UI가 뜬 화면 |
| duoctl | 35 | 2 | 10-28 | 3 (v0.2.1) | 바꾼 뒤 확인, 안쪽 화면 터치 |
| devicehubctl | 9 | 1 | 12-06 | 5 (v0.9.0) | `pose`는 Device Hub 버튼(같은 제약), `hinge`는 SpringBoard 테스트 서비스 |

사용자가 "가장 많이 쓰이고 자주 업데이트되는 것"을 기준으로 hinge를 골랐다.

## 실측 (이 Mac: Xcode 27.3 · iOS 27.2 iPhone Duo 런타임, hinge 0.3.1)

- Device Hub를 열지 않고 손쉬운 사용 권한 없이 다섯 자세가 모두 재현됐다. 명령 하나가 약 1초 걸렸다.
- 안쪽 화면 방향: `orient portrait` → 안쪽 가로(2853×2007), `orient landscape-left` → 안쪽 세로(2007×2853). 안쪽 화면은 바깥과 90° 어긋난다.
- 반쯤 접힘: 펼침에서 130°(Device Hub "Partially Open"과 같은 값)로 옮기면 안쪽 화면이 그대로 UI를 띄운다(132.6°로 읽힘). 닫힘에서 0→90°로 천천히 옮기면 바깥 화면에 머문다 — 지나온 경로에 따라 UI가 뜨는 화면이 달라진다.
- 안쪽 가로에서 닫으면 바깥 화면이 세로(1398×2034)로 뜬다(Device Hub 방식과 같음).
- `design_review.py duo set`으로 다섯 자세를 찍는 데 자세마다 5~14초가 걸렸다(방향 확인 두 번 읽기 포함). 찍은 사진은 모두 정상이었다(검은 화면 없음).

## 결정

1. **hinge가 있으면 hinge로 자세를 바꾼다.** `DR_DUO_BACKEND=auto`(기본)는 PATH(또는 `DR_HINGE`)에 0.3.0 이상의 hinge가 있으면 hinge를, 없으면 Device Hub 방식을 쓴다. `hinge`·`devicehub`로 고정할 수 있다. 고정한 hinge가 없으면 종료 코드 5. **skill은 hinge를 설치하지 않는다**(ADR-012의 "도구를 설치하지 않음" 그대로) — 없으면 Device Hub 방식으로 돌고 설치 방법만 알린다.
2. **자세 정의**(Device Hub 방식과 같은 순서): 먼저 펼친다(180°). 그다음 안쪽 화면 방향을 맞춘다(펼침·반쯤 접힘은 가로, 회전 자세는 세로, 닫힘은 닫기 전에 가로). `orient` 값을 `portrait → landscape-left → landscape-right → portrait-upside-down` 차례로 보내며 찍은 이미지로 확인한다. 반쯤 접힘은 130°, 닫힘은 0°.
3. **경첩은 한 번에 크게 옮기지 않는다.** 지금 각도에서 목표까지 0.5초에 걸쳐 옮긴 뒤(`sweep`) 목표를 다시 보내 CoreMotion으로 확인한다(`set`). iOS 27.1 런타임은 닫힘↔펼침을 한 번에 바꾸면 화면 전환이 멈춘다(duoctl README).
4. **결과를 확인한다.** `hinge posture --json`의 `activeDisplay`가 기대한 화면(`LCD`=`primary`, `LCD-1`=`primary-1`)이 될 때까지 최대 8초 기다리고, 아니면 멈춘다. 방향은 지금처럼 이미지를 1초 간격으로 두 번 같게 읽어 확인하고, 닫힘 뒤 바깥 화면이 가로면 멈춘다.
5. **hinge 방식은 Device Hub 전역 잠금·GUI 점검·이름 중복 검사를 하지 않는다.** 기기를 UDID로 정하므로 기기마다 따로(동시에) 자세를 바꿀 수 있다. 기기 잠금(`_own_device`)은 그대로다.
6. **점검 명령 `duo check <UDID>`**: 첫 줄에 `backend: hinge <버전>` 또는 `backend: devicehub`를 출력한다. Device Hub 방식이면 그 뒤에 버튼 목록을 내고 `duo buttons`와 같은 기준으로 판정한다. `duo buttons`는 그대로 둔다.
7. **실패하면 다른 방식으로 넘어가지 않는다.** hinge가 실패하면 사유와 함께 멈춘다(Device Hub로 하려면 `DR_DUO_BACKEND=devicehub`). 두 방식이 섞이면 처음 자세를 더 알 수 없게 된다.

## 결과

- 자세를 둘 이상 찍을 때 GUI 세션·손쉬운 사용 권한·Device Hub 창이 필요 없다(hinge가 있을 때). 이름이 같은 Duo도 찍을 수 있다.
- hinge는 비공개 인터페이스에 기댄다. Xcode가 올라가면 깨질 수 있다. 그때는 `DR_DUO_BACKEND=devicehub`로 돌린다. 검증한 조합은 Xcode 27.3 · iOS 27.2 · hinge 0.3.1이다.
- hinge로 바꾼 자세는 Device Hub 화면(슬라이더·회전 표시)에 반영되지 않는다. 검토 중에는 Device Hub로 직접 자세를 바꾸지 않는다.
- Mac 화면이 잠긴 상태에서도 되는지는 HID 경로가 GUI를 거치지 않아 될 것으로 보지만, 잠근 상태에서 실측하지는 않았다.
- 텐트 자세는 여전히 찍지 않는다. 홈 화면에서는 닫힌 상태로 돌려도 바깥 화면이 돌지 않았다. 가로를 지원하는 앱으로 다시 확인할 일이다.

## 후속

- 실제 앱(MoaMoa)으로 전체 실행할 때 hinge 방식으로 한다.
- hinge 새 버전이 나오면 이 Mac에서 다섯 자세를 다시 확인한다.
- 펼친 Duo에서 MobileBuildMCP UI 자동화의 터치가 안쪽 화면에 닿는지 확인한다(duoctl README는 AXe 기반 터치가 바깥 화면에만 간다고 한다).
