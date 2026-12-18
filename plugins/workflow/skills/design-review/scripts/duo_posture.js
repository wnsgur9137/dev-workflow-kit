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
//   - Xcode 27에는 Simulator 앱이 없고 Device Hub가 기기 창을 띄운다. 텐트 자세 버튼은 여전히 없다.

const ALLOWED = ['Closed', 'Partially Open', 'Open', 'Rotate Right'];

function walk(e, d, test, skipLists, acc) {
  if (d > 9) return null;
  let kids = [];
  try { kids = e.uiElements(); } catch (x) { return null; }
  for (const k of kids) {
    if (test(k)) { if (acc) acc.push(k); else return k; }
  }
  for (const k of kids) {
    let r = '';
    try { r = k.role(); } catch (x) {}
    if (skipLists && /AXScrollArea|AXOutline|AXTable|AXWebArea|AXList/.test(r)) continue;
    let n = 0;
    try { n = k.uiElements().length; } catch (x) {}
    if (skipLists && n > 40) continue;
    const f = walk(k, d + 1, test, skipLists, acc);
    if (f && !acc) return f;
  }
  return null;
}

// 창 제목이 정확히 그 기기인지: 이름 그대로이거나, 이름 뒤가 구분 기호로 시작할 때(예: "iPhone Duo — iOS 27.2", "iPhone Duo (27.2)").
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
    const row = walk(w, 0, k => {
      try {
        return k.role() === 'AXRow' && k.entireContents().some(c => { try { return (c.value() || '') === device; } catch (x) { return false; } });
      } catch (x) { return false; }
    }, false, null);
    if (!row) throw new Error('Device Hub에서 기기를 찾지 못했습니다: ' + device);
    row.selected = true;
    delay(2);
    if (!titleIs(w, device)) throw new Error('Device Hub 창이 다른 기기입니다: ' + w.name());
  }
  return w;
}

// 자세 막대 찾기 — 단계별 너비 우선 탐색. 깊이 우선으로 돌면 막대보다 앞선 형제인 기기 화면의 접근성 트리
// (닫힘 자세에서 그룹 수십 개, 하나에 1초 넘게 걸림)를 끝까지 돌아 끝나지 않는다(2026-12-18 실측, Xcode 27.3).
// Closed 버튼이 처음 나온 단계까지만 보고 멈춘다. 각 노드는 창에서의 형제 인덱스 경로를 가진다.
// 실측 구조: 창/0/0/0/0/3 아래 형제 10개 — Home·Screenshot·Record Screen·Rotate Right·(구분)·Closed·Partially Open·Open.
function barLevel(w) {
  let level = [{ e: w, path: [] }];
  const seen = [];
  for (let d = 0; d < 10 && level.length; d++) {
    const next = [];
    const buttons = [];
    for (const n of level) {
      let kids = [];
      try { kids = n.e.uiElements(); } catch (x) { continue; }
      if (d > 0 && kids.length > 40) continue;
      kids.forEach((k, i) => {
        let r = '';
        try { r = k.role(); } catch (x) { return; }
        const node = { e: k, path: n.path.concat([i]) };
        if (r === 'AXButton') {
          let h = '';
          try { h = k.help() || ''; } catch (x) {}
          if (h) { node.help = h; buttons.push(node); if (seen.indexOf(h) < 0) seen.push(h); }
        }
        if (!/AXScrollArea|AXOutline|AXTable|AXWebArea|AXList/.test(r)) next.push(node);
      });
    }
    if (buttons.some(b => b.help === 'Closed')) return { buttons: buttons, seen: seen };
    level = next;
  }
  throw new Error('Device Hub에서 자세 막대(Closed 버튼)를 찾지 못했습니다');
}

function run(argv) {
  const [device, action, help] = argv;
  if (!device || !action) throw new Error('사용: duo_posture.js <기기 이름> list|press <버튼>');
  const w = hubWindow(device);
  if (action === 'list') {
    return barLevel(w).seen.join('\n');
  }
  if (action === 'press') {
    if (ALLOWED.indexOf(help) < 0) throw new Error('정하지 않은 버튼은 누르지 않습니다: ' + help);
    // 같은 help의 다른 버튼(예: 상세 영역의 "Open")을 누르지 않게, 조상 3단계 안에서 자세 막대를 가진 버튼만 고른다.
    // 자세 막대 = 그 조상 아래(같은 단계)에 Closed·Open 버튼이 있고, 누를 help의 버튼이 정확히 하나.
    // 가장 가까운 단계부터 넓히고, 막대가 정확히 하나일 때만 누른다. Rotate Right는 자세에 따라 숨을 수 있어 요구하지 않는다.
    const buttons = barLevel(w).buttons;
    for (let up = 1; up <= 3; up++) {
      const groups = {};
      for (const b of buttons) {
        if (b.path.length < up) continue;
        const key = b.path.slice(0, b.path.length - up).join('/');
        (groups[key] = groups[key] || []).push(b);
      }
      const bars = Object.keys(groups).filter(k => {
        const hs = groups[k].map(b => b.help);
        return hs.indexOf('Closed') >= 0 && hs.indexOf('Open') >= 0;
      });
      if (!bars.length) continue;
      if (bars.length !== 1) throw new Error('자세 막대를 하나로 정하지 못했습니다 (' + bars.length + '개)');
      const inBar = groups[bars[0]].filter(b => b.help === help);
      if (inBar.length !== 1) throw new Error('자세 버튼을 하나로 정하지 못했습니다: ' + help + ' (' + inBar.length + '개)');
      if (!titleIs(w, device)) throw new Error('누르기 직전 Device Hub 창이 바뀌었습니다: ' + w.name());
      inBar[0].e.actions.byName('AXPress').perform();
      return 'ok';
    }
    throw new Error('자세 막대를 찾지 못했습니다: ' + help);
  }
  throw new Error('모르는 동작: ' + action);
}
