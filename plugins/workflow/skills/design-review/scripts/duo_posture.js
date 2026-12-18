// Xcode Device Hub에서 접이식 시뮬레이터(iPhone Duo 등)의 자세 버튼을 다룬다 (JXA).
//
// 사용: osascript -l JavaScript duo_posture.js <기기 이름> list
//       osascript -l JavaScript duo_posture.js <기기 이름> press <버튼 help 문구>
//
// 필요: 잠기지 않은 GUI 로그인 세션, Device Hub가 열려 있음, 이 스크립트를 실행하는 프로세스에 손쉬운 사용 권한.
// 안전: Device Hub 창의 제목이 고른 기기 이름으로 시작하는지 확인한 뒤에만 누른다. 다른 기기면 사이드바에서
//       그 기기 행을 고르고 다시 확인한다. 누를 수 있는 버튼은 아래 ALLOWED 넷뿐이다.
// 근거: MoaMoa scripts/duo-capture.sh (2026-12-15, Xcode 27.3·iOS 27.2 iPhone Duo에서 실측).
// 실측(2026-12-18, Xcode 27.3·iOS 27.2 iPhone Duo, 이 스크립트로):
//   - 창 제목은 "iPhone Duo – iOS 27.2"(en dash). titleIs가 받는다.
//   - 자세 막대는 창/0/0/0/0/3 아래 형제 10개: Home·Screenshot·Record Screen·Rotate Right·(구분)·Closed·Partially Open·Open.
//     같은 부모의 앞 형제가 기기 화면의 접근성 트리라, 깊이 우선으로 돌면 닫힘 자세에서 끝나지 않는다 → barLevel(너비 우선).
//   - 버튼 하나 누르는 데 약 2초. 닫힘이면 안쪽 화면(primary-1)은 검은 화면, 펼침이면 안쪽이 가로(2853×2007)로 켜진다.
//   - Mac 화면이 잠기면 Device Hub 창이 접근성에서 사라진다(windows 0개, -1719 "유효하지 않은 인덱스").
//   - 다른 기기(iPhone 18 Pro)가 선택된 창에서 사이드바 행을 찾아 Duo로 바꾸는 데 약 18초(너비 우선).
//   - 자세 10번 전환(시작 자세를 바꿔 가며) 모두 크기·밝기 정상, 전환 하나에 15~50초(라이트 촬영 포함).
//   - Xcode 27에는 Simulator 앱이 없고 Device Hub가 기기 창을 띄운다. 텐트 자세 버튼은 여전히 없다.

const ALLOWED = ['Closed', 'Partially Open', 'Open', 'Rotate Right'];
const DEADLINE_MS = 40000;  // design_review.py가 60초에 끊기 전에, 무엇을 찾다 멈췄는지 알 수 있게 먼저 멈춘다
const T0 = Date.now();

function checkTime(what) {
  if (Date.now() - T0 > DEADLINE_MS) throw new Error('시간 초과(' + DEADLINE_MS / 1000 + '초): ' + what);
}

function roleOf(k) { try { return k.role() || ''; } catch (x) { return ''; } }
function helpOf(k) { try { return k.help() || ''; } catch (x) { return ''; } }

// 단계별 너비 우선 탐색. 깊이 우선으로 돌면 막대보다 앞선 형제인 기기 화면의 접근성 트리
// (닫힘 자세에서 그룹 수십 개, 하나에 1초 넘게 걸림)를 끝까지 돌아 끝나지 않는다(2026-12-18 실측, Xcode 27.3).
// onLevel(그 단계의 노드들)이 값을 돌려주면 멈춘다. 노드는 창에서의 형제 인덱스 경로(path)를 가진다.
// 자식이 40개를 넘는 노드는 그 자식들을 그 단계에서는 보되 더 내려가지 않는다(큰 목록·화면 트리). 창 바로 아래는 예외.
function bfs(root, maxDepth, what, onLevel, skipRoles) {
  let level = [{ e: root, path: [] }];
  for (let d = 0; d < maxDepth && level.length; d++) {
    const next = [];
    const nodes = [];
    for (const n of level) {
      checkTime(what);
      let kids = [];
      try { kids = n.e.uiElements(); } catch (x) { continue; }
      if (d > 0 && kids.length > 200) continue;  // 아주 큰 목록은 그 단계에서도 보지 않는다(역할 읽기만 수백 번)
      kids.forEach((k, i) => {
        checkTime(what);
        const node = { e: k, path: n.path.concat([i]), role: roleOf(k), parentRole: n.role || '' };
        nodes.push(node);
        if ((d === 0 || kids.length <= 40) && !(skipRoles && skipRoles.test(node.role))) next.push(node);
      });
    }
    const r = onLevel(nodes);
    if (r) return r;
    level = next;
  }
  return null;
}

// 창 제목이 정확히 그 기기인지: 이름 그대로이거나, 이름 뒤가 구분 기호로 시작할 때(예: "iPhone Duo – iOS 27.2", "iPhone Duo (27.2)").
// "iPhone Duo Max" 같은 다른 기기는 통과시키지 않는다.
function titleIs(w, device) {
  const t = w.name() || '';
  if (t.indexOf(device) !== 0) return false;
  const rest = t.slice(device.length);
  return rest === '' || /^\s*[—–\-·|(:]/.test(rest);
}

function hubWindow(device) {
  const p = Application('System Events').processes.byName('DeviceHub');
  if (!p.exists()) throw new Error('Device Hub가 열려 있지 않습니다 (Xcode → Window → Devices and Simulators)');
  if (p.windows.length === 0) throw new Error('Device Hub 창이 없습니다 (화면이 잠겼거나 창이 닫힘 — File → New Window)');
  const w = p.windows[0];
  if (!titleIs(w, device)) {
    // 사이드바 행(실측 깊이 8)을 너비 우선으로 찾는다 — 깊이 우선이면 기기 화면 트리를 먼저 돌 수 있다.
    const row = bfs(w, 10, '사이드바에서 기기 행 찾기', nodes => {
      for (const n of nodes) {
        // 사이드바 목록의 행만 본다 — 기기 화면(앱) 안 표의 행을 선택하면 검토 대상 앱의 상태가 바뀐다
        if (n.role !== 'AXRow' || !/AXOutline|AXTable/.test(n.parentRole)) continue;
        try {
          if (n.e.entireContents().some(c => { try { return (c.value() || '') === device; } catch (x) { return false; } })) return n.e;
        } catch (x) {}
      }
      return null;
    }, null);
    if (!row) throw new Error('Device Hub에서 기기를 찾지 못했습니다: ' + device);
    row.selected = true;
    delay(2);
    if (!titleIs(w, device)) throw new Error('Device Hub 창이 다른 기기입니다: ' + w.name());
  }
  return w;
}

// 자세 막대가 있는 단계의 버튼들. Closed 버튼이 처음 나온 단계에서 멈춘다(실측 깊이 6이라 8단계까지만 본다).
// 실측 구조: 창/0/0/0/0/3 아래 형제 10개 — Home·Screenshot·Record Screen·Rotate Right·(구분)·Closed·Partially Open·Open.
function barLevel(w) {
  const r = bfs(w, 8, '자세 막대(Closed 버튼) 찾기', nodes => {
    const buttons = [];
    for (const n of nodes) {
      if (n.role !== 'AXButton') continue;
      const h = helpOf(n.e);
      if (h) { n.help = h; buttons.push(n); }
    }
    return buttons.some(b => b.help === 'Closed') ? buttons : null;
  }, /AXScrollArea|AXOutline|AXTable|AXWebArea|AXList/);
  if (!r) throw new Error('Device Hub에서 자세 막대(Closed 버튼)를 찾지 못했습니다');
  return r;
}

// ---- 판정(순수 함수, 테스트는 `pick`·`bar` 동작으로 부른다) ----
// buttons: [{path:[...], help}] — 한 단계의 버튼들. 조상 경로를 1~3단계 올려 묶고, Closed·Open이 함께 있는 묶음을 막대로 본다.

function groupsAt(buttons, up) {
  const groups = {};
  for (const b of buttons) {
    if (b.path.length < up) continue;
    const key = b.path.slice(0, b.path.length - up).join('/');
    (groups[key] = groups[key] || []).push(b);
  }
  return Object.keys(groups).filter(k => {
    const hs = groups[k].map(b => b.help);
    return hs.indexOf('Closed') >= 0 && hs.indexOf('Open') >= 0;
  }).map(k => groups[k]);
}

// 누를 버튼의 buttons 안 위치. 가장 가까운 묶음(up=1)부터 넓히고, 막대가 정확히 하나이고 그 안에 목표가 정확히 하나일 때만.
// 목표가 막대 묶음에 없으면 한 단계만 넓힌다(Rotate Right가 이웃 그룹에 있는 레이아웃·버튼마다 그룹으로 감싼 레이아웃).
// 3단계까지 넓히면 막대 밖 먼 곳의 같은 이름 버튼을 고를 수 있어 넓히지 않는다.
const MAX_UP = 2;
// 넓혀서 찾은 버튼은 그 버튼의 가장 가까운 묶음(같은 부모의 버튼들)이 모두 Device Hub 막대 버튼일 때만 받는다 —
// 막대와 같은 부모 아래에는 기기 화면(검토 대상 앱)의 접근성 트리도 있어, 앱 안의 같은 이름 버튼을 누르지 않게 한다.
const BAR_NAMES = ALLOWED.concat(['Home', 'Screenshot', 'Record Screen']);

// 막대를 정한 단계보다 넓혀 찾은 버튼에만 쓴다: 같은 부모의 버튼이 모두 막대 이름이고, 자기 말고 막대 이름 버튼이 하나 이상 있어야 한다
// (앱 화면 버튼은 대개 help가 없어 목록에 혼자 들어온다). 버튼마다 그룹으로 감싼 레이아웃은 막대를 넓힌 단계에서 정하므로 이 검사를 받지 않는다
// — 그 레이아웃에서는 앱 버튼과 구별할 수 없다는 한계가 있다.
function inBarLikeGroup(buttons, b) {
  const key = b.path.slice(0, b.path.length - 1).join('/');
  const sib = buttons.filter(x => x.path.slice(0, x.path.length - 1).join('/') === key);
  return sib.length >= 2 && sib.every(x => BAR_NAMES.indexOf(x.help) >= 0);
}

function pickIndex(buttons, help) {
  let barUp = 0;
  for (let up = 1; up <= MAX_UP; up++) {
    const bars = groupsAt(buttons, up);
    if (!bars.length) continue;
    if (!barUp) barUp = up;
    if (bars.length !== 1) throw new Error('자세 막대를 하나로 정하지 못했습니다 (' + bars.length + '개, 묶음 ' + up + '단계)');
    const inBar = bars[0].filter(b => b.help === help && (up === barUp || inBarLikeGroup(buttons, b)));
    if (inBar.length > 1) throw new Error('자세 버튼을 하나로 정하지 못했습니다: ' + help + ' (' + inBar.length + '개, 묶음 ' + up + '단계)');
    if (inBar.length === 1) return buttons.indexOf(inBar[0]);
  }
  throw new Error('자세 막대에서 버튼을 찾지 못했습니다: ' + help);
}

// 막대 묶음의 버튼 이름들. 가장 좁은 막대 묶음을 쓰고, 정한 네 버튼 중 빠진 것만 한 단계 넓힌 묶음에서 더한다
// (같은 깊이의 다른 영역 버튼은 섞지 않는다). 막대를 정하지 못하면 진단용으로 그 단계 이름을 "(막대 미확정)"과 함께 보여 준다.
function barHelps(buttons) {
  const names = [];
  const add = h => { if (names.indexOf(h) < 0) names.push(h); };
  let bar = null;
  let up = 1;
  for (; up <= MAX_UP; up++) {
    const bars = groupsAt(buttons, up);
    if (bars.length === 1) { bar = bars[0]; break; }
    if (bars.length > 1) break;
  }
  if (!bar) {
    buttons.forEach(b => add(b.help));
    return ['(막대 미확정)'].concat(names);
  }
  bar.forEach(b => add(b.help));
  if (up < MAX_UP) {
    const wider = groupsAt(buttons, up + 1);
    if (wider.length === 1) wider[0].forEach(b => { if (ALLOWED.indexOf(b.help) >= 0 && inBarLikeGroup(buttons, b)) add(b.help); });
  }
  return names;
}

function run(argv) {
  const [device, action, help, data] = argv;
  // 판정만 시험한다(System Events를 쓰지 않음): pick <help> <JSON>, bar - <JSON>
  if (action === 'pick') return String(pickIndex(JSON.parse(data), help));
  if (action === 'bar') return barHelps(JSON.parse(data)).join('\n');
  if (!device || !action) throw new Error('사용: duo_posture.js <기기 이름> list|press <버튼>');
  if (action === 'press' && ALLOWED.indexOf(help) < 0) throw new Error('정하지 않은 버튼은 누르지 않습니다: ' + help);
  const w = hubWindow(device);
  const buttons = barLevel(w);
  if (action === 'list') return barHelps(buttons).join('\n');
  if (action === 'press') {
    const b = buttons[pickIndex(buttons, help)];
    // 참조는 "부모의 몇 번째 버튼"이라, 찾은 뒤 형제가 바뀌면(Rotate Right가 나타나고 사라짐) 옆 버튼을 가리킬 수 있다 → 다시 확인
    if (roleOf(b.e) !== 'AXButton' || helpOf(b.e) !== help) throw new Error('누르기 직전 자세 막대가 바뀌었습니다: ' + help);
    if (!titleIs(w, device)) throw new Error('누르기 직전 Device Hub 창이 바뀌었습니다: ' + w.name());
    b.e.actions.byName('AXPress').perform();
    return 'ok';
  }
  throw new Error('모르는 동작: ' + action);
}
