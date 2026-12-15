# shellcheck shell=bash
# common.sh 테스트 — 검증 계획 V3 안전장치(경로 검증·Docker 사전 점검), run-id, 폴더 권한, lock 형식
# 각 test_* 함수는 별도 프로세스에서 실행되며 $SEC_TMP 는 테스트마다 새 임시 폴더다.

# 가짜 홈·데이터·설정 폴더로 common.sh 를 불러온다 (실제 ~ 를 건드리지 않는다)
load_common() {
  REAL_HOME=$HOME
  export HOME="$SEC_TMP/home"
  mkdir -p "$HOME/projects/app" "$HOME/.ssh" "$HOME/.aws"
  export DWK_SECURITY_DATA_DIR="$HOME/.local/share/dev-workflow-kit/security"
  export DWK_SECURITY_CONF_DIR="$HOME/.config/dev-workflow-kit/security"
  # shellcheck disable=SC1091
  . "$PLUGIN_DIR/scripts/lib/common.sh"
}

# 가짜 docker 를 PATH 맨 앞에 둔다
use_fake_docker() {
  mkdir -p "$SEC_TMP/bin"
  cp "$TESTS_DIR/lib/fake-docker" "$SEC_TMP/bin/docker"
  export PATH="$SEC_TMP/bin:$PATH"
}

# --- 경로 검증 ---------------------------------------------------------------

test_validate_accepts_project_dir_and_prints_realpath() {
  load_common
  ln -s "$HOME/projects/app" "$SEC_TMP/link-to-app"
  local got
  got=$(sec_validate_target "$SEC_TMP/link-to-app" dir) || fail "정상 경로 거부: $got"
  assert_eq "$got" "$(cd -P "$HOME/projects/app" && pwd -P)"
}

test_validate_rejects_home_root_and_parents() {
  load_common
  assert_status 1 sec_validate_target "$HOME" dir
  assert_contains "$OUT" "홈 디렉터리"
  assert_status 1 sec_validate_target "$HOME/" dir
  assert_status 1 sec_validate_target "$(dirname "$HOME")" dir
  assert_status 1 sec_validate_target / dir
}

test_validate_expands_quoted_tilde_path() {
  load_common
  # 따옴표로 감싸 넘긴 '~/…' 는 스크립트가 확장한다 (PR #23 리뷰: SKILL 이 경로 전체를 작은따옴표로 인용)
  mkdir -p "$HOME/My App"
  local got
  # shellcheck disable=SC2088
  got=$(sec_validate_target '~/My App' dir) || fail "'~/My App' 거부: $got"
  assert_eq "$got" "$(cd -P "$HOME/My App" && pwd -P)"
  # shellcheck disable=SC2088
  assert_status 1 sec_validate_target '~' dir
  assert_contains "$OUT" "홈 디렉터리"
  assert_status 1 sec_validate_target '~root/x' dir
  assert_contains "$OUT" "절대 경로로 지정하세요"
}

test_validate_rejects_tilde_style_home() {
  load_common
  # /security:scan-code ~ 는 셸이 확장해 홈 경로가 들어온다
  assert_status 1 sec_validate_target ~ dir
}

test_validate_rejects_symlink_to_home() {
  load_common
  ln -s "$HOME" "$HOME/projects/sneaky"
  assert_status 1 sec_validate_target "$HOME/projects/sneaky" dir
  assert_contains "$OUT" "홈 디렉터리"
}

test_validate_rejects_credential_dirs() {
  load_common
  assert_status 1 sec_validate_target "$HOME/.ssh" dir
  assert_contains "$OUT" "자격증명"
  mkdir -p "$HOME/.aws/sub"
  assert_status 1 sec_validate_target "$HOME/.aws/sub" dir
}

test_validate_rejects_system_and_top_level_dirs() {
  load_common
  assert_status 1 sec_validate_target /usr/bin dir
  assert_status 1 sec_validate_target /etc dir
  assert_status 1 sec_validate_target /tmp dir
  assert_status 1 sec_validate_target /System dir
  # 루트의 상대 심볼릭 링크(/etc -> private/etc)가 '//private/etc' 로 정규화돼 검사를 우회하면 안 된다
  [ -L /etc ] && { assert_eq "$(sec_realpath /etc)" "/private/etc"; }
  assert_status 1 sec_validate_target //etc dir
}

test_validate_rejects_toolkit_data_overlap() {
  load_common
  sec_init_dirs
  assert_status 1 sec_validate_target "$DWK_SECURITY_DATA_DIR/reports" dir
  assert_contains "$OUT" "툴킷 데이터"
  # 데이터 폴더를 포함하는 상위 경로도 금지
  assert_status 1 sec_validate_target "$HOME/.local" dir
}

test_validate_rejects_mount_breaking_chars_and_missing() {
  load_common
  mkdir -p "$HOME/projects/a:b" "$HOME/projects/a,b"
  assert_status 1 sec_validate_target "$HOME/projects/a:b" dir
  assert_contains "$OUT" "쓸 수 없습니다"
  assert_status 1 sec_validate_target "$HOME/projects/a,b" dir
  assert_status 1 sec_validate_target "$HOME/projects/nope" dir
  assert_contains "$OUT" "없습니다"
  assert_status 1 sec_validate_target "" dir
}

test_validate_kind_dir_vs_file() {
  load_common
  echo x >"$HOME/projects/app/app.apk"
  assert_status 1 sec_validate_target "$HOME/projects/app/app.apk" dir
  assert_status 0 sec_validate_target "$HOME/projects/app/app.apk" file
  assert_status 1 sec_validate_target "$HOME/projects/app" file
}

# --- 폴더·run-id -------------------------------------------------------------

test_init_dirs_permissions() {
  load_common
  sec_init_dirs || fail "sec_init_dirs 실패"
  assert_eq "$(file_mode "$DWK_SECURITY_DATA_DIR")" 700
  assert_eq "$(file_mode "$DWK_SECURITY_DATA_DIR/reports")" 700
  assert_eq "$(file_mode "$DWK_SECURITY_CONF_DIR")" 700
}

test_new_run_creates_unique_run_dirs() {
  load_common
  sec_new_run code || fail "sec_new_run 실패"
  local first=$SEC_RUN_DIR
  case "$SEC_RUN_ID" in
    [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]-code) ;;
    *) fail "run-id 형식 오류: $SEC_RUN_ID" ;;
  esac
  [ -d "$first/raw" ] || fail "raw/ 없음"
  assert_eq "$(file_mode "$first")" 700
  assert_eq "$(file_mode "$first/run.log")" 600
  sec_log "기록 테스트"
  assert_contains "$(cat "$first/run.log")" "기록 테스트"
  sec_new_run code
  [ "$SEC_RUN_DIR" != "$first" ] || fail "같은 초에 run-id 가 겹침"
  assert_status 1 sec_new_run exploit
}

test_new_run_files_stay_inside_data_dir() {
  load_common
  sec_new_run web
  _sec_is_within "$SEC_RUN_DIR" "$DWK_SECURITY_DATA_DIR/reports" || fail "리포트가 데이터 폴더 밖: $SEC_RUN_DIR"
  # 점검 대상 폴더에는 아무것도 생기지 않는다
  assert_eq "$(ls -A "$HOME/projects/app")" ""
}

# --- lock 파일 ---------------------------------------------------------------

test_repo_lock_files_are_valid() {
  load_common
  sec_validate_images_lock || fail "images.lock 형식 오류"
  sec_validate_rules_lock || fail "rules.lock 형식 오류"
}

test_images_lock_parsing_and_validation() {
  load_common
  local d1 d2
  d1=$(printf 'a%.0s' $(seq 64))
  d2=$(printf 'b%.0s' $(seq 64))
  export SEC_IMAGES_LOCK="$SEC_TMP/images.lock"
  printf '# 주석\n\nsemgrep semgrep/semgrep 1.0.0 sha256:%s linux/amd64,linux/arm64\n' "$d1" >"$SEC_IMAGES_LOCK"
  sec_validate_images_lock || fail "정상 lock 거부"
  assert_eq "$(sec_image_ref semgrep)" "semgrep/semgrep@sha256:$d1"
  assert_eq "$(sec_image_field semgrep platforms)" "linux/amd64,linux/arm64"
  assert_status 1 sec_image_ref nope
  printf 'semgrep img 1 sha256:%s linux/amd64\nsemgrep img 1 sha256:%s linux/amd64\nx img 1 latest linux/amd64\ny img 1\n' "$d1" "$d2" >"$SEC_IMAGES_LOCK"
  assert_status 1 sec_validate_images_lock
  assert_contains "$OUT" "이름 중복"
  assert_contains "$OUT" "digest 형식 오류"
  assert_contains "$OUT" "열이 5개가 아닙니다"
}

test_rules_lock_validation() {
  load_common
  export SEC_RULES_LOCK="$SEC_TMP/rules.lock"
  printf 'semgrep-rules https://github.com/semgrep/semgrep-rules %s generic,python\n' "$(printf 'c%.0s' $(seq 40))" >"$SEC_RULES_LOCK"
  sec_validate_rules_lock || fail "정상 rules.lock 거부"
  printf 'r http://x main .\n' >"$SEC_RULES_LOCK"
  assert_status 1 sec_validate_rules_lock
  assert_contains "$OUT" "https URL"
  assert_contains "$OUT" "커밋 해시"
  # name 은 $DATA/data/<name> 으로 rm -rf·mv 에 쓰인다 (PR #19 SUGGESTION)
  local c n
  c=$(printf 'c%.0s' $(seq 40))
  for n in .. osv 'a/b' Rules; do
    printf '%s https://github.com/x/y %s .\n' "$n" "$c" >"$SEC_RULES_LOCK"
    assert_status 1 sec_validate_rules_lock
  done
  printf 'osv https://github.com/x/y %s .\n' "$c" >"$SEC_RULES_LOCK"
  assert_status 1 sec_validate_rules_lock
  assert_contains "$OUT" "osv 는 OSV DB 폴더 이름"
}

# --- Docker 사전 점검 D1~D6 ---------------------------------------------------

test_preflight_d1_no_docker_cli() {
  load_common
  mkdir -p "$SEC_TMP/emptybin"
  # docker 가 없는 PATH — D1 은 command -v 만 쓰므로 빈 폴더 하나면 된다 (Linux 의 /usr/bin/docker 회피)
  PATH="$SEC_TMP/emptybin" assert_status 1 sec_preflight code
  assert_contains "$OUT" "[D1]"
  assert_contains "$OUT" "colima"
}

test_preflight_d2_engine_stopped() {
  load_common
  use_fake_docker
  FAKE_INFO_FAIL=1 assert_status 1 sec_preflight code
  assert_contains "$OUT" "[D2]"
  assert_contains "$OUT" "colima start"
}

test_preflight_d3_compose_v1_or_missing() {
  load_common
  use_fake_docker
  FAKE_COMPOSE=1.29.2 assert_status 1 sec_preflight code
  assert_contains "$OUT" "[D3]"
  FAKE_COMPOSE="" assert_status 1 sec_preflight code
  assert_contains "$OUT" "[D3]"
  FAKE_COMPOSE=v5.1.0 assert_status 0 sec_preflight code
}

# D3 안내는 이 기기의 Homebrew 경로를 보여 주고, brew 를 못 쓰면 두 경로를 함께 안내한다 (이슈 #43, PR #49 리뷰 S3c)
test_preflight_d3_uses_brew_prefix() {
  load_common
  use_fake_docker
  # shellcheck disable=SC2016  # 가짜 brew 스크립트 본문 — 여기서 펼치지 않는다
  printf '#!/bin/sh\n[ "$1" = --prefix ] && [ -z "${FAKE_BREW_FAIL:-}" ] && echo /usr/local && exit 0\nexit 1\n' >"$SEC_TMP/bin/brew"
  chmod +x "$SEC_TMP/bin/brew"
  FAKE_COMPOSE="" assert_status 1 sec_preflight code
  assert_contains "$OUT" '"/usr/local/lib/docker/cli-plugins"'
  assert_not_contains "$OUT" "Apple Silicon"
  FAKE_BREW_FAIL=1 FAKE_COMPOSE="" assert_status 1 sec_preflight code
  assert_contains "$OUT" '"/opt/homebrew/lib/docker/cli-plugins"'
  assert_contains "$OUT" "Intel Mac /usr/local"
}

test_preflight_d4_podman_rejected() {
  load_common
  use_fake_docker
  FAKE_COMPONENTS="Podman Engine Conmon" assert_status 1 sec_preflight code
  assert_contains "$OUT" "[D4]"
  assert_contains "$OUT" "Podman"
  FAKE_COMPONENTS="" assert_status 1 sec_preflight code
  assert_contains "$OUT" "[D4]"
}

test_preflight_d5_low_memory_warns_only() {
  load_common
  use_fake_docker
  FAKE_MEM=$((2 * 1024 * 1024 * 1024)) assert_status 0 sec_preflight app
  assert_contains "$OUT" "[D5]"
  assert_contains "$OUT" "8GB"
  # 4GB 로 설정한 VM 은 보고값이 조금 작아도 scan-code 경고 없음
  FAKE_MEM=4100000000 assert_status 0 sec_preflight code
  assert_not_contains "$OUT" "[D5]"
}

test_preflight_d6_missing_image_points_to_update_and_never_pulls() {
  load_common
  use_fake_docker
  local d
  d=$(printf 'a%.0s' $(seq 64))
  export SEC_IMAGES_LOCK="$SEC_TMP/images.lock"
  printf 'semgrep semgrep/semgrep 1.0.0 sha256:%s linux/arm64\n' "$d" >"$SEC_IMAGES_LOCK"
  export FAKE_LOG="$SEC_TMP/docker.log"
  assert_status 1 sec_preflight code semgrep
  assert_contains "$OUT" "[D6]"
  assert_contains "$OUT" "update.sh"
  assert_not_contains "$(cat "$FAKE_LOG")" "pull"
  assert_not_contains "$(cat "$FAKE_LOG")" "docker run"
  FAKE_IMAGES="semgrep/semgrep@sha256:$d" assert_status 0 sec_preflight code semgrep
  assert_status 1 sec_preflight code unknown-tool
  assert_contains "$OUT" "images.lock 에 'unknown-tool'"
}

# 이슈 #35: 로컬 빌드 이미지(egress-proxy)는 빌드 기록이 지금 빌드 입력과 맞고, 그 ID 의 이미지가 그 입력으로 빌드된 것
# (라벨 dwk.security.build-input)일 때만 쓴다
test_built_image_ref_and_d6_follow_the_build_record() {
  load_common
  use_fake_docker
  local d id rec input
  d=$(printf 'a%.0s' $(seq 64))
  id="sha256:$(printf 'c%.0s' $(seq 64))"
  export SEC_IMAGES_LOCK="$SEC_TMP/images.lock" FAKE_LOG="$SEC_TMP/docker.log" FAKE_BUILD_STATE="$SEC_TMP/build.state"
  printf 'egress-proxy-base alpine 3.24.2 sha256:%s linux/arm64\n' "$d" >"$SEC_IMAGES_LOCK"
  rec="$SEC_DATA/data/images/egress-proxy.built"
  input=$(sec_build_input egress-proxy)
  assert_status 1 sec_image_ref egress-proxy
  assert_status 1 sec_preflight web egress-proxy
  assert_contains "$OUT" "egress-proxy — 로컬 빌드 기록이 없습니다"
  assert_contains "$OUT" "update.sh --images"
  mkdir -p "${rec%/*}"
  printf '%s %s\n' "$input" "$id" >"$rec"
  assert_eq "$(sec_image_ref egress-proxy)" "$id"
  assert_status 1 sec_preflight web egress-proxy
  assert_contains "$OUT" "빌드한 이미지($id)가 없습니다"
  # 리뷰 W1: 그 ID 의 이미지가 있어도 지금 입력으로 빌드된 것이 아니면(라벨 없음·다름) 쓰지 않는다 — 기록만 바꿔 다른 이미지를 쓰게 할 수 없다
  FAKE_IMAGES="$id" assert_status 1 sec_preflight web egress-proxy
  assert_contains "$OUT" "빌드 기록이 가리키는 이미지($id)가 지금 빌드 입력으로 만든 것이 아닙니다"
  echo "dwk-security/egress-proxy:x $id other v" >"$FAKE_BUILD_STATE"
  assert_status 1 sec_preflight web egress-proxy
  assert_contains "$OUT" "지금 빌드 입력으로 만든 것이 아닙니다"
  echo "dwk-security/egress-proxy:x $id $input v" >"$FAKE_BUILD_STATE"
  assert_status 0 sec_preflight web egress-proxy
  # 베이스 digest 가 바뀌면(관리자가 images.lock 을 올림) 입력이 달라져 다시 빌드해야 한다 — 옛 이미지를 쓰지 않는다
  printf 'egress-proxy-base alpine 3.24.3 sha256:%s linux/arm64\n' "$(printf 'f%.0s' $(seq 64))" >"$SEC_IMAGES_LOCK"
  assert_status 2 sec_built_id egress-proxy
  assert_status 1 sec_preflight web egress-proxy
  assert_contains "$OUT" "이 바뀌어 다시 빌드해야 합니다"
  # 베이스 항목이 없으면 입력을 계산할 수 없다 (기록 없음으로 오인하지 않는다, 리뷰 N4)
  printf 'zap zaproxy/zap-stable 1 sha256:%s linux/arm64\n' "$d" >"$SEC_IMAGES_LOCK"
  assert_status 3 sec_built_id egress-proxy
  assert_status 1 sec_preflight web egress-proxy
  assert_contains "$OUT" "빌드 입력을 계산할 수 없습니다"
  printf 'egress-proxy-base alpine 3.24.2 sha256:%s linux/arm64\n' "$d" >"$SEC_IMAGES_LOCK"
  # 기록의 ID 형식이 틀리면(접두·길이·hex) 손상으로 보고 쓰지 않는다 (리뷰 N3)
  local bad
  for bad in latest "sha256:$(printf 'c%.0s' $(seq 63))" "sha256:$(printf 'g%.0s' $(seq 64))" "xx256:$(printf 'c%.0s' $(seq 64))"; do
    printf '%s %s\n' "$input" "$bad" >"$rec"
    assert_status 4 sec_built_id egress-proxy
  done
  assert_status 1 sec_preflight web egress-proxy
  assert_contains "$OUT" "빌드 기록이 손상됐습니다"
  # 입력은 빌드 문맥 폴더의 모든 파일에 묶인다 — Dockerfile 이 COPY 할 파일이 바뀌어도 달라진다 (리뷰 S3)
  local other="$SEC_TMP/plugin" i1 i2 i3
  mkdir -p "$other/docker/egress-proxy"
  printf 'FROM x\n' >"$other/docker/egress-proxy/Dockerfile"
  i1=$(SEC_PLUGIN=$other sec_build_input egress-proxy)
  [ "$i1" != "$input" ] || fail "Dockerfile 이 바뀌어도 입력이 같음"
  printf 'a\n' >"$other/docker/egress-proxy/extra.conf"
  i2=$(SEC_PLUGIN=$other sec_build_input egress-proxy)
  [ "$i2" != "$i1" ] || fail "문맥의 파일이 추가돼도 입력이 같음"
  printf 'b\n' >"$other/docker/egress-proxy/extra.conf"
  i3=$(SEC_PLUGIN=$other sec_build_input egress-proxy)
  [ "$i3" != "$i2" ] || fail "문맥의 파일 내용이 바뀌어도 입력이 같음"
  # 숨김·편집기 임시 파일은 입력에 넣지 않고, 실행 비트는 넣고, 일반 파일이 아닌 항목은 실패한다 (이슈 #36)
  local i4
  printf 'b\n' >"$other/docker/egress-proxy/.DS_Store"
  printf 'b\n' >"$other/docker/egress-proxy/Dockerfile.swp"
  printf 'b\n' >"$other/docker/egress-proxy/notes~"
  assert_eq "$(SEC_PLUGIN=$other sec_build_input egress-proxy)" "$i3"
  chmod +x "$other/docker/egress-proxy/extra.conf"
  i4=$(SEC_PLUGIN=$other sec_build_input egress-proxy)
  [ "$i4" != "$i3" ] || fail "실행 비트가 바뀌어도 입력이 같음"
  # 하위 폴더의 숨김·임시 파일, 숨김 폴더도 넣지 않는다 (PR #45 리뷰 S5)
  mkdir -p "$other/docker/egress-proxy/sub/.git" "$other/docker/egress-proxy/.cache"
  printf 'x\n' >"$other/docker/egress-proxy/sub/.hidden"
  printf 'x\n' >"$other/docker/egress-proxy/sub/c~"
  printf 'x\n' >"$other/docker/egress-proxy/sub/.git/HEAD"
  printf 'x\n' >"$other/docker/egress-proxy/.cache/x"
  assert_eq "$(SEC_PLUGIN=$other sec_build_input egress-proxy)" "$(SEC_PLUGIN=$other sec_build_input egress-proxy)"
  [ "$(SEC_PLUGIN=$other sec_build_input egress-proxy)" = "$i4" ] || fail "숨김·임시 파일·숨김 폴더가 입력을 바꿈"
  # 폴더로 가는 링크는 실패한다 (PR #45 리뷰 S2)
  ln -s "$SEC_TMP" "$other/docker/egress-proxy/linkdir"
  # shellcheck disable=SC2317  # assert_status 가 부른다
  _input_link() { SEC_PLUGIN=$other sec_build_input egress-proxy; }
  assert_status 1 _input_link
  rm "$other/docker/egress-proxy/linkdir"
  # 이 규칙은 실제 빌드 문맥의 .dockerignore 와 같아야 한다 — 다르면 해시는 같은데 이미지 내용이 달라진다 (PR #45 리뷰 S1)
  assert_eq "$(grep -v '^#' "$PLUGIN_DIR/docker/egress-proxy/.dockerignore" | LC_ALL=C sort | tr '\n' ' ')" "**/*.swp **/*~ **/.* *.swp *~ .* "
  mkfifo "$other/docker/egress-proxy/pipe"
  # shellcheck disable=SC2317  # assert_status 가 부른다
  _input_fifo() { SEC_PLUGIN=$other sec_build_input egress-proxy; }
  assert_status 1 _input_fifo
  rm -f "$other/docker/egress-proxy/pipe"
  rm "$other/docker/egress-proxy/Dockerfile"
  # shellcheck disable=SC2317  # assert_status 가 부른다
  _input_in_other() { SEC_PLUGIN=$other sec_build_input egress-proxy; }
  assert_status 1 _input_in_other   # Dockerfile 이 없으면 입력을 내지 않는다
  if grep -q '^docker build\|^docker pull' "$FAKE_LOG"; then fail "사전 점검이 빌드·다운로드함"; fi
}

test_preflight_real_docker_runtime() {
  [ "${SEC_TEST_DOCKER:-1}" = 0 ] && { echo "(SEC_TEST_DOCKER=0)"; exit 77; }
  if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    echo "(Docker 엔진 없음)"
    exit 77
  fi
  load_common
  # docker CLI 는 ~/.docker 의 컨텍스트 설정을 읽으므로 실제 홈으로 실행한다
  HOME=$REAL_HOME sec_preflight code || fail "실제 런타임에서 사전 점검 실패"
  [ -n "$SEC_DOCKER_CONTEXT" ] || fail "컨텍스트 기록 없음"
}

# --- detect.sh ---------------------------------------------------------------

test_detect_sh_labels() {
  load_common
  # shellcheck disable=SC1091
  . "$PLUGIN_DIR/scripts/lib/detect.sh"
  local tsv
  tsv=$(sec_detect_profiles "$TESTS_DIR/fixtures/detect/flutter-app") || fail "감지 실패"
  assert_eq "$(printf '%s\n' "$tsv" | sec_profile_labels)" "android:android/, flutter, ios:ios/"
  assert_eq "$(sec_detect_profiles "$TESTS_DIR/fixtures/detect/none" | sec_profile_labels)" "(감지 없음 — 공통 기반만 적용)"
  assert_eq "$(sec_detect_profiles "$TESTS_DIR/fixtures/detect/none" web | sec_profile_labels)" "web"
}

# --- 리뷰 반영 회귀 테스트 (PR #18) -----------------------------------------------

test_validate_rejects_case_variants_of_forbidden_paths() {
  load_common
  local upper_home lower_home
  upper_home=$(printf '%s' "$HOME" | tr '[:lower:]' '[:upper:]')
  lower_home=$(printf '%s' "$HOME" | tr '[:upper:]' '[:lower:]')
  mkdir -p "$HOME/projects/app"
  # 대소문자를 구분하지 않는 APFS 에서는 이 경로들이 실제로 존재한다
  if [ -d "$upper_home" ]; then
    assert_status 1 sec_validate_target "$upper_home" dir
    assert_status 1 sec_validate_target "$lower_home" dir
    assert_status 1 sec_validate_target "$HOME/.SSH" dir
    assert_status 1 sec_validate_target /USR/bin dir
    assert_status 1 sec_validate_target /private/ETC dir
  fi
  # 파일시스템과 무관하게 비교 자체가 대소문자를 무시하는지 (이중 장치)
  _sec_is_within "/USERS/ME/.SSH/keys" "/Users/me/.ssh" || fail "대소문자 무시 비교 실패"
  _sec_is_within "/Users/me/projects" "/Users/me/.ssh" && fail "다른 경로를 포함으로 판정"
  return 0
}

test_validate_rejects_symlinked_credential_dir_targets() {
  load_common
  # ~/.aws -> ~/dotfiles/aws (stow·chezmoi)
  mkdir -p "$HOME/dotfiles/aws"
  rmdir "$HOME/.aws"
  ln -s "$HOME/dotfiles/aws" "$HOME/.aws"
  assert_status 1 sec_validate_target "$HOME/.aws" dir
  assert_status 1 sec_validate_target "$HOME/dotfiles/aws" dir
  assert_status 1 sec_validate_target "$HOME/dotfiles" dir
  assert_status 0 sec_validate_target "$HOME/projects/app" dir
}

test_validate_rejects_more_credential_dirs() {
  load_common
  local d
  for d in .gradle .android .m2 .cargo .password-store; do
    mkdir -p "$HOME/$d/sub"
    assert_status 1 sec_validate_target "$HOME/$d/sub" dir
  done
}

test_validate_file_kind_only_accepts_app_artifacts() {
  load_common
  echo x >"$HOME/.zsh_history"
  echo x >"$HOME/projects/app/App.IPA"
  assert_status 1 sec_validate_target "$HOME/.zsh_history" file
  assert_contains "$OUT" "앱 산출물"
  assert_status 0 sec_validate_target "$HOME/projects/app/App.IPA" file
  assert_status 1 sec_validate_target "$HOME/projects/app" weird
  assert_contains "$OUT" "알 수 없는 대상 종류"
}

test_validate_works_with_cdpath_and_dash_names() {
  load_common
  export CDPATH="$HOME"
  mkdir -p "$HOME/projects/-"
  cd "$HOME/projects" || fail "cd 실패"
  local got
  got=$(sec_validate_target app dir) || fail "CDPATH 환경에서 상대 경로 거부: $got"
  assert_eq "$got" "$(cd -P "$HOME/projects/app" && pwd -P)"
  got=$(sec_validate_target - dir) || fail "'-' 이름 폴더 거부: $got"
  assert_eq "$got" "$(cd -P "$HOME/projects/-" && pwd -P)"
}

test_new_run_is_atomic_under_concurrency() {
  load_common
  sec_init_dirs
  local i
  for i in 1 2 3 4 5 6; do
    (sec_new_run code >/dev/null 2>&1 && echo "$SEC_RUN_ID" >>"$SEC_TMP/ids") &
  done
  wait
  assert_eq "$(wc -l <"$SEC_TMP/ids" | tr -d ' ')" 6
  assert_eq "$(sort -u "$SEC_TMP/ids" | wc -l | tr -d ' ')" 6 "(run-id 중복)"
}

# --- 리포트 보관 (Q10: 30일, P4) -------------------------------------------------
_run_id_days_ago() {
  python3 -c 'import datetime as d,sys; print((d.datetime.now()-d.timedelta(days=int(sys.argv[1]))).strftime("%Y%m%d-%H%M%S")+"-"+sys.argv[2])' "$1" "$2"
}

test_new_run_removes_reports_past_retention() {
  load_common
  sec_init_dirs
  local old keep
  old=$(_run_id_days_ago 31 code)
  keep=$(_run_id_days_ago 29 web)
  mkdir -p "$SEC_DATA/reports/$old/raw" "$SEC_DATA/reports/$keep/raw" "$SEC_DATA/reports/my-notes"
  sec_new_run app 2>"$SEC_TMP/err" || fail "sec_new_run 실패"
  [ ! -e "$SEC_DATA/reports/$old" ] || fail "30일 지난 리포트가 남음"
  [ -d "$SEC_DATA/reports/$keep" ] || fail "30일 안의 리포트를 지움"
  [ -d "$SEC_DATA/reports/my-notes" ] || fail "형식이 다른 폴더를 지움"
  [ -d "$SEC_RUN_DIR" ] || fail "새 실행 폴더가 없음"
  assert_contains "$(cat "$SEC_TMP/err")" "보관 기간(30일)이 지난 리포트 1개를 지웠습니다"
}

# 이슈 #39 R2-W1: 설정 폴더의 retention-days 파일로 보관 기간을 정한다 (환경변수가 우선, cleanup.sh 도 같은 값)
test_new_run_and_cleanup_script_read_retention_days_file() {
  load_common
  unset DWK_SECURITY_RETENTION_DAYS
  sec_init_dirs
  local d10 d40
  d10=$(_run_id_days_ago 10 code)
  d40=$(_run_id_days_ago 40 app)
  mkdir -p "$SEC_DATA/reports/$d10/raw" "$SEC_DATA/reports/$d40/raw"
  printf '# 보관 기간(일)\n60\n' >"$SEC_CONF/retention-days"
  sec_new_run web 2>"$SEC_TMP/err" || fail "sec_new_run 실패"
  [ -d "$SEC_DATA/reports/$d40" ] || fail "파일의 60일을 따르지 않고 40일 리포트를 지움"
  assert_not_contains "$(cat "$SEC_TMP/err")" "경고"
  DWK_SECURITY_RETENTION_DAYS=20 assert_status 0 "$PLUGIN_DIR/scripts/cleanup.sh" --dry-run
  assert_contains "$OUT" "지울 대상: 1개 — 20일보다 오래됨"     # 환경변수 우선
  echo 5 >"$SEC_CONF/retention-days"
  assert_status 0 "$PLUGIN_DIR/scripts/cleanup.sh" --dry-run
  assert_contains "$OUT" "지울 대상: 2개 — 5일보다 오래됨"
  # 잘못된 값이면 아무것도 지우지 않고 경고한다 — 스캔은 계속 (fail-closed, PR #65 리뷰)
  echo 90일 >"$SEC_CONF/retention-days"
  sec_new_run code 2>"$SEC_TMP/err" || fail "sec_new_run 실패"
  assert_contains "$(cat "$SEC_TMP/err")" "보관 기간 설정 파일의 값이 잘못됐습니다"
  assert_contains "$(cat "$SEC_TMP/err")" "오래된 리포트를 다 정리하지 못했습니다"
  assert_contains "$(cat "$SEC_LOG_FILE")" "리포트 정리 경고: 실패: 보관 기간 설정 파일의 값이 잘못됐습니다"
  [ -d "$SEC_DATA/reports/$d40" ] || fail "잘못된 값인데 리포트를 지움"
  [ -d "$SEC_DATA/reports/$d10" ] || fail "잘못된 값인데 리포트를 지움"
  assert_status 1 "$PLUGIN_DIR/scripts/cleanup.sh"
  assert_contains "$OUT" "정리하지 못한 항목이 있습니다"
  assert_not_contains "$OUT" "오래된 리포트가 없습니다"
  [ -d "$SEC_DATA/reports/$d40" ] || fail "cleanup.sh 가 잘못된 값으로 지움"
  # cleanup.sh --days-file --dry-run 은 인자 오류로 멈추고 지우지 않는다
  rm -f "$SEC_CONF/retention-days"
  assert_status 2 "$PLUGIN_DIR/scripts/cleanup.sh" --days-file --dry-run
  [ -d "$SEC_DATA/reports/$d40" ] || fail "--days-file --dry-run 이 실제로 지움"
}

test_new_run_continues_when_cleanup_fails() {
  load_common
  sec_init_dirs
  # 정리 자체가 실패해도(여기서는 python3 가 실패) sec_new_run 은 실행 폴더를 만들고 성공한다 — 경고만 (PR #38 리뷰 W3)
  mkdir -p "$SEC_TMP/fakepy"
  printf '#!/bin/sh\necho boom >&2\nexit 1\n' >"$SEC_TMP/fakepy/python3"
  chmod +x "$SEC_TMP/fakepy/python3"
  PATH="$SEC_TMP/fakepy:$PATH" sec_new_run code 2>"$SEC_TMP/err" || fail "정리 실패로 스캔이 멈춤"
  [ -d "$SEC_RUN_DIR/raw" ] || fail "실행 폴더가 없음"
  assert_contains "$(cat "$SEC_TMP/err")" "리포트 정리: boom"
  # 예상 못 한 출력(예외)도 run.log 에 남는다 (PR #47 리뷰 S4)
  assert_contains "$(cat "$SEC_LOG_FILE")" "리포트 정리 경고: boom"
  assert_contains "$(cat "$SEC_TMP/err")" "오래된 리포트를 다 정리하지 못했습니다"
}

# 리뷰 W1: 일부만 실패하면 실패한 run 과 원인을 보이고, 나머지는 지우고 그 개수와 이름(run.log)을 남긴다
test_new_run_reports_partial_cleanup_failure_precisely() {
  [ "$(id -u)" -eq 0 ] && { echo "(root 는 권한 거부를 재현할 수 없음)"; exit 77; }   # 2차 리뷰 S1
  load_common
  sec_init_dirs
  local bad good
  bad=$(_run_id_days_ago 50 code)
  good=$(_run_id_days_ago 60 web)
  mkdir -p "$SEC_DATA/reports/$bad/raw/sub" "$SEC_DATA/reports/$good/raw"
  touch "$SEC_DATA/reports/$bad/raw/sub/f"
  chmod 500 "$SEC_DATA/reports/$bad/raw/sub"
  sec_new_run code 2>"$SEC_TMP/err" || fail "sec_new_run 실패"
  chmod 700 "$SEC_DATA/reports/$bad/raw/sub"
  assert_contains "$(cat "$SEC_TMP/err")" "리포트 정리: 실패: 지우지 못했습니다: $bad"
  assert_contains "$(cat "$SEC_TMP/err")" "1개를 지웠습니다"
  [ ! -e "$SEC_DATA/reports/$good" ] || fail "다른 만료 리포트를 지우지 않음"
  assert_contains "$(cat "$SEC_LOG_FILE")" "보관 기간이 지나 지운 리포트: $good"
  # 지우지 못한 리포트도 run.log 에 남는다 — 나중에 추적할 수 있게 (이슈 #39)
  assert_contains "$(cat "$SEC_LOG_FILE")" "리포트 정리 경고: 실패: 지우지 못했습니다: $bad"
  assert_not_contains "$(cat "$SEC_LOG_FILE")" "보관 기간이 지나 지운 리포트: $bad"
}

# 리뷰 W4: reports 가 링크면(외장 디스크 등) 스캔이 쓰는 그 실제 폴더를 정리한다
test_new_run_cleans_linked_reports_folder() {
  load_common
  sec_init_dirs
  local real="$SEC_TMP/ext-reports" old
  old=$(_run_id_days_ago 45 app)
  mkdir -p "$real/$old/raw"
  rmdir "$SEC_DATA/reports"
  ln -s "$real" "$SEC_DATA/reports"
  sec_new_run code 2>"$SEC_TMP/err" || fail "sec_new_run 실패"
  [ ! -e "$real/$old" ] || fail "링크된 리포트 폴더를 정리하지 않음"
  [ -d "$real/$SEC_RUN_ID" ] || fail "새 실행 폴더가 링크 대상에 없음"
  assert_not_contains "$(cat "$SEC_TMP/err")" "경고"
}

test_cleanup_script_dry_run_days_and_bad_args() {
  load_common
  sec_init_dirs
  local a b
  a=$(_run_id_days_ago 10 code)
  b=$(_run_id_days_ago 40 app)
  mkdir -p "$SEC_DATA/reports/$a" "$SEC_DATA/reports/$b"
  assert_status 0 "$PLUGIN_DIR/scripts/cleanup.sh" --dry-run
  assert_contains "$OUT" "지울 대상: 1개 — 30일보다 오래됨"
  assert_contains "$OUT" "$b"
  [ -d "$SEC_DATA/reports/$b" ] || fail "--dry-run 이 지움"
  # 자동 정리와 같은 보관 기간 설정(환경변수)을 따른다 (리뷰 W5·S5)
  DWK_SECURITY_RETENTION_DAYS=60 assert_status 0 "$PLUGIN_DIR/scripts/cleanup.sh" --dry-run
  assert_contains "$OUT" "60일보다 오래된 리포트가 없습니다"
  assert_status 0 "$PLUGIN_DIR/scripts/cleanup.sh" --days 7
  assert_contains "$OUT" "지움: 2개 — 7일보다 오래됨"
  if [ -e "$SEC_DATA/reports/$a" ] || [ -e "$SEC_DATA/reports/$b" ]; then fail "--days 7 로 지우지 않음"; fi
  assert_status 0 "$PLUGIN_DIR/scripts/cleanup.sh"
  assert_contains "$OUT" "30일보다 오래된 리포트가 없습니다"
  # 인자 오류는 '없습니다'를 덧붙이지 않는다 (리뷰 S4)
  assert_status 2 "$PLUGIN_DIR/scripts/cleanup.sh" --days 0
  assert_not_contains "$OUT" "없습니다"
  assert_contains "$OUT" "1~3650"            # 인자 오류 메시지가 사용자에게 보인다 (PR #47 리뷰 S3)
  assert_status 2 "$PLUGIN_DIR/scripts/cleanup.sh" --all
  assert_contains "$OUT" "알 수 없는 인자"
  assert_status 2 "$PLUGIN_DIR/scripts/cleanup.sh" extra
  assert_not_contains "$OUT" "없습니다"
}

test_cleanup_script_partial_failure_is_an_error() {
  [ "$(id -u)" -eq 0 ] && { echo "(root 는 권한 거부를 재현할 수 없음)"; exit 77; }   # 2차 리뷰 S1
  load_common
  sec_init_dirs
  local bad
  bad=$(_run_id_days_ago 50 code)
  mkdir -p "$SEC_DATA/reports/$bad/raw/sub"
  touch "$SEC_DATA/reports/$bad/raw/sub/f"
  chmod 500 "$SEC_DATA/reports/$bad/raw/sub"
  assert_status 1 "$PLUGIN_DIR/scripts/cleanup.sh"
  chmod 700 "$SEC_DATA/reports/$bad/raw/sub"
  assert_contains "$OUT" "지우지 못했습니다: $bad"
  assert_contains "$OUT" "정리하지 못한 항목이 있습니다"
  assert_not_contains "$OUT" "없습니다"
}
