# Review Output Templates

`/pr-review` 커맨드에서 사용하는 출력 템플릿 모음입니다.

---

## usage_guide

`--help`·인자 없음·대상 없음일 때만 출력합니다.

```
=== /pr-review 도움말 ===

Usage: /pr-review <PR_URL | PR_NUMBER> [options]
Example: /pr-review https://github.com/owner/repo/pull/123
         /pr-review 123                (현재 폴더의 GitHub 저장소 기준)
         /pr-review https://github.com/owner/repo/pull/123 --mode=strict
         /pr-review https://github.com/owner/repo/pull/123 --focus=security --skip=nitpick

-- Options --
  --mode=strict      모든 severity 게시 후보, WARNING 2개 이상이면 REQUEST_CHANGES
  --mode=normal      표준 판정 매트릭스 (기본값)
  --mode=relaxed     CRITICAL만 인라인, 나머지는 Summary에만 기록
  --focus=항목,...    지정 카테고리만 집중 리뷰 (예: security,performance,memory)
  --skip=항목,...     지정 severity/카테고리 건너뛰기 (예: nitpick,style)
  --max-comments=N   SUGGESTION 이하 코멘트 상한 (기본 10, 제한 없음은 all. CRITICAL·WARNING은 항상 게시)
  --no-suggest       개선 제안 없이 결함만 리뷰
  --max-suggestions=N 개선 제안 상한 (기본 5, 판정에 넣지 않음)
  --approve          승인할 수 있는 판정이면 APPROVE로 미리 정함 (없으면 게시 확인 때 APPROVE·COMMENT 중 선택. 게시 여부는 항상 확인)
  --commits          커밋 분석(스쿼시·WIP 커밋 등)을 Summary에 추가
  --full             이전 리뷰가 있어도 묻지 않고 전체를 다시 리뷰 (없으면 증분·전체를 묻고, 무인 실행은 증분)
  --no-codex         Codex 교차 리뷰를 끄고 Claude 리뷰만 합니다
  --work-dir=PATH    임시 폴더를 만들지 않고 이 폴더를 씀 (/auto-review가 넘기는 옵션)
  --unattended       무인 실행: 확인 없이 게시 후보를 게시 (승인은 하지 않음, 위험한 지점은 중단)
                     /pipeline --unattended가 넘기는 옵션. 없으면 게시 전에 항상 확인합니다
  --help             이 도움말을 표시합니다

-- Review Process --
1. PR URL·번호 파싱 + 상태 확인 (draft/merged/CI)
2. `gh` CLI로 PR 정보·기존 리뷰 스레드(해결 상태 포함) 수집, 재리뷰면 증분 범위 결정
3. 저장소 문맥: PR head 임시 worktree, base 기준 규칙(CLAUDE.md·AGENTS.md의 `## Code Review Rules`), 이전 리뷰·거절 이력
4. 보안 스캔 (Secret/Code/Dependabot alerts, 동시 조회)
5. 변경 파일 확장자로 PR 타입 감지 (iOS/Android/FrontEnd/BackEnd)
6. Codex 교차 리뷰를 백그라운드로 시작 (PR 코드·diff가 OpenAI로 전송됩니다)
7. 타입별 기준으로 Claude 리뷰 + 보안 민감 변경이면 보안 패스 + 영향도 → 그다음 개선 제안(후순위)
8. Codex 결과 받기 (사용량 제한·미설치 등이면 생략)
9. 모든 지적을 코드로 다시 확인해 검증 → 확신도 80 미만 보류 → 중복 정리 → 상한 적용
10. 리뷰 결과 CLI 출력 → 사용자 확인 후 PR에 인라인 코멘트 게시
11. 리뷰 이력 기록

-- Severity Levels --
  🚨 CRITICAL  : 가정 없이 성립하는 버그·보안·데이터 손실 (머지 전 반드시 수정)
  ⚠️ WARNING   : 특정 조건에서 실제로 문제가 되는 결함·성능 문제
  💡 SUGGESTION: 구체적인 이득이 있는 개선 (`개선 -` 카테고리는 후순위 개선 제안, 판정 제외)
  ❓ QUESTION  : 작성자에게 확인 필요
  🔹 NITPICK   : 사소한 것 (저장소 규칙이 요구할 때만)

-- Verdict Matrix --
  🔒 PR 변경 파일·본문의 Secret alert → REQUEST_CHANGES
  🚨 CRITICAL >= 1                  → REQUEST_CHANGES
  ⚠️ WARNING >= 3 (strict는 >= 2)   → REQUEST_CHANGES
  그 밖에 결함 지적이 있음            → COMMENT
  결함 없음 / 🔹 NITPICK만           → 게시 확인 때 APPROVE·COMMENT 선택 (--approve면 APPROVE)
  (개선 제안은 판정에 넣지 않음)
  Draft PR · 자기 PR                 → COMMENT (위 모든 행보다 우선)

========================
```

---

## pr_summary

```
=== PR 요약 ===

📋 #{pr_number} {title}
👤 {author} → {base_branch}
📊 {state} | {draft ? "Draft" : ""} {mergeable ? "✅ Mergeable" : "⚠️ Conflict"} | CI: {ci_status}
📁 {changed_files}개 파일 변경 (+{additions}/-{deletions})
🔀 {commits}개 커밋

📝 설명:
{body를 3줄 이내로 요약. body가 없으면 "설명 없음"}

🔗 관련 이슈: {linked_issues 또는 "없음"}
👀 기존 리뷰: {existing_reviews 요약 또는 "없음"} (스레드 열림 {open} · 해결됨 {resolved} · 위치 잃음 {outdated})
🔎 리뷰 범위: {전체 | 증분 <prev 7자리>..<head 7자리>}

===============
```

---

## review_result

```
=== 리뷰 결과 ===

📁 {file_path}:{line}
  [{emoji} {severity}] {category} · {Claude | Codex | Claude+Codex} · 확신도 {score}
  {description}
  근거: {트리거 | 규칙 파일:줄 — 문장}
  {suggestion code if applicable}

...

--- 개선 제안 (판정 제외) ---
📁 {file_path}:{line}
  [💡 SUGGESTION] 개선 - {세부} · {출처} · 확신도 {score}
  {무엇이 왜 나아지는지}

--- 게시하지 않는 지적 ---
⏸ 보류(확신 부족): {file:line} [{severity}] {요약} · 확신도 {score}
➕ 상한 초과: {file:line} [{severity}] {요약}
❌ 기각: {file:line} {요약} — {이유}

--- 판정 ---
{verdict}: {판정 근거}
🚨 {critical} / ⚠️ {warning} / 💡 {suggestion} (개선 제안 {improve}) / ❓ {question} / 🔹 {nitpick}
🧪 검증: 후보 {N} → 채택 {a} · 기각 {r} · 보류 {h} · 기존 중복 {d}
🔐 Security Pass: 실행됨 (대상 파일 {count}) | 생략({해당 변경 없음 | --skip | --focus})
🤖 Codex: 지적 {N} → 채택 {a} (Claude와 겹침 {m}) · 기각 {r} · 기존 중복 {d} · 옵션 제외 {f} | 생략({사유})
```

---

## comment_format

```
**[{emoji} {severity}]** {category}

{description — 한 문단}

근거: {트리거: 어떤 입력·상태에서 무엇이 잘못되는지 | 규칙: `파일:줄` "문장"}   ← CRITICAL·WARNING만
나아지는 점: {무엇이 왜 나아지는지}   ← 개선 제안만 (카테고리 `개선 - <세부>`)

{suggestion if applicable - see below}

{이전 스레드: <url> — 관계있을 때만}

<sub>리뷰: {Claude | Codex | Claude+Codex}</sub>
<!-- dwk:reviewer={claude | codex | claude+codex} -->
```

---

## suggestion_block

바꿀 코드가 5줄 이하이고 그대로 붙이면 동작할 때만 씁니다.

````
```suggestion
수정된 코드
```
````

---

## comment_example

```
**[🚨 CRITICAL]** Crash Prevention

`items`가 비어 있을 때 `items[0]`에 접근해 크래시가 납니다. 첫 항목이 없을 때의 처리를 추가하세요.

근거: 트리거 — 검색 결과가 0건이면 `loadFirst()`가 빈 배열로 호출되어 42줄에서 index out of range

```suggestion
guard let first = items.first else { return }
```

<sub>리뷰: Claude</sub>
<!-- dwk:reviewer=claude -->
```

---

## review_summary

첫 줄 `## Review Summary`와 `**Comments**:` 줄의 형식은 바꾸지 않습니다(`/workflow:status`가 읽음).

```
## Review Summary

**PR Type**: {detected types}
**Files Reviewed**: {count} (범위: {전체 | 증분 <prev 7자리>..<head 7자리>})
**Binary Files Skipped**: {count} (if any)
**Comments**: 🚨 {critical} critical, ⚠️ {warning} warnings, 💡 {suggestion} suggestions, ❓ {question} questions, 🔹 {nitpick} nitpicks
**Verdict**: {APPROVE / COMMENT / REQUEST_CHANGES} - {판정 근거 한줄}
**Improvements**: {개선 제안 수} (💡 suggestions에 포함, 판정 제외)

### Verdict Matrix
| 조건 | 판정 |
|------|------|
| 🔒 PR 변경 파일·본문의 Secret alert | REQUEST_CHANGES |
| 🚨 CRITICAL >= 1 | REQUEST_CHANGES |
| ⚠️ WARNING >= 3 (normal) / >= 2 (strict) | REQUEST_CHANGES |
| 그 밖에 결함 지적이 있음 | COMMENT |
| 결함 없음 / 🔹 NITPICK만 (개선 제안은 판정 제외) | 게시 확인에서 고른 APPROVE 또는 COMMENT (`--approve`면 APPROVE) |
| Draft PR · 자기 PR | COMMENT (위 모든 행보다 우선) |

> 이 PR의 판정: **{verdict}** — {판정에 해당하는 조건 설명} {자기 PR·Draft로 바뀌었으면 "(원래 판정: {원래})"}

### 검증
- 후보 {N} → 채택 {a} · 기각 {r} · 보류(확신 부족) {h} · 기존 중복 {d} · 상한 초과 {o}
- 기각: {file:line} — {이유} (있으면)
- 규칙: {적용한 `## Code Review Rules` 출처 파일 | 없음} · PR이 바꾼 규칙 파일은 적용하지 않음: {경로} (있으면)
- 거절된 유형으로 제외: {count} (있으면)
- 한계: {worktree 없음 — GitHub에서 읽음 | 다른 레포라 diff만 봄 | 범위 변경: 증분 시작점이 조상이 아니어서 전체를 봄} (있으면)

### 이전 지적 (증분 리뷰일 때)
- ✅ {file:line} {요약} — 수정 확인

### 그 밖의 지적 (상한 초과·relaxed, 있으면)
- {file:line} [{emoji} {severity}] {요약}

### Security Scan (if alerts found)
- Secret Scanning: {count} alerts
- Code Scanning: {count} alerts ({critical} critical, {high} high)
- Dependabot: {count} alerts (CVSS {max_score})

### Security Pass
- 결과: 실행됨 (대상 파일 {count}, 근거: {경로 | diff 내용 | 플랫폼 설정 | 보안 민감 영역 | 보안 경고 | --focus=security}) | 생략({해당 변경 없음 | --skip | --focus})
- 지적: 🚨 {critical} · ⚠️ {warning} · ❓ {question} (기존 지적에 합침 {merged}건)
- 한계: {다른 레포라 호출자를 읽지 못함 — 있으면}

### Key Findings
- {bullet points of most important findings}

### Linked Issues Coverage (if issues linked)
- #{issue_number}: {title} - {covered/partially covered/not addressed}

### Commit Quality (--commits일 때만)
- Total commits: {count}
- {observations: squash recommendation, WIP commits, formatting-only commits}

### Codex 교차 리뷰
- 결과: 실행됨 (범위: {range} | diff만 — 저장소 원본 없음) | 생략({--no-codex | 실행 환경이 Codex | 미설치 | 미로그인 | 변경 없음 | 사용량 제한, {재시도 가능 시각} | 시간 초과 | 오류: {요약}})
- 지적 {N} → 채택 {a} (Claude와 겹침 {m}) · 기각 {r} · 기존 중복 {d} · 옵션 제외 {f}
- 기각: {file:line} — {이유} (있으면)

### 인라인 불가 (PR의 변경 파일이 아닌 곳의 지적, 있으면)
- {file:line} [{emoji} {severity}] — {요약} <!-- dwk:reviewer={claude | codex | claude+codex} item={게시하는 항목에 1부터 매기는 번호} --> (게시하기로 한 항목만, 항목마다 표식)

### Already Flagged (if duplicates skipped)
- {file:line} - Already flagged by {reviewer}

### Excluded Comments (사용자가 제외한 것, 있으면)
- {file:line} [{severity}] {요약}

### Impact Analysis (Step 7.3을 실행했을 때)
- 시그니처 변경: {count} · PR 밖 호출부: {count} ({file:line, ...})
- Breaking change: {삭제·변경된 public 심볼 | 없음}
- 참조 파일이 많은 변경: {file} ({N}개 파일에서 참조)
- 건너뜀: {대규모 PR (변경 파일 20개 초과)} (해당하면)
```
