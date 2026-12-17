// Xcode Device Hub에서 접이식 시뮬레이터(iPhone Duo 등)의 자세 버튼을 다룬다 (JXA).
//
// 사용: osascript -l JavaScript duo_posture.js <기기 이름> list
//       osascript -l JavaScript duo_posture.js <기기 이름> press <버튼 help 문구>
//
// 필요: 잠기지 않은 GUI 로그인 세션, Device Hub가 열려 있음, 이 스크립트를 실행하는 프로세스에 손쉬운 사용 권한.
// 안전: Device Hub 창의 제목이 고른 기기 이름으로 시작하는지 확인한 뒤에만 누른다. 다른 기기면 사이드바에서
//       그 기기 행을 고르고 다시 확인한다. 누를 수 있는 버튼은 아래 ALLOWED 넷뿐이다.
// 근거: MoaMoa scripts/duo-capture.sh (2026-12-15, Xcode 27.3·iOS 27.2 iPhone Duo에서 실측).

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

function run(argv) {
  const [device, action, help] = argv;
  if (!device || !action) throw new Error('사용: duo_posture.js <기기 이름> list|press <버튼>');
  const w = hubWindow(device);
  if (action === 'list') {
    const acc = [];
    walk(w, 0, k => { try { return k.role() === 'AXButton' && (k.help() || '') !== ''; } catch (x) { return false; } }, true, acc);
    const names = [];
    for (const b of acc) { const h = b.help(); if (names.indexOf(h) < 0) names.push(h); }
    return names.join('\n');
  }
  if (action === 'press') {
    if (ALLOWED.indexOf(help) < 0) throw new Error('정하지 않은 버튼은 누르지 않습니다: ' + help);
    // 같은 help의 다른 버튼(예: 상세 영역의 "Open")을 누르지 않게, 조상 3단계 안에서 자세 막대를 가진 버튼만 고른다.
    // 버튼마다 그룹으로 감싸져 있어도 찾을 수 있게 한 단계씩 넓히고, 가장 가까운 단계의 후보가 하나일 때만 누른다.
    const acc = [];
    walk(w, 0, k => { try { return k.role() === 'AXButton' && k.help() === help; } catch (x) { return false; } }, true, acc);
    // 조상 아래의 AXButton help만 센다. 자세 막대 = 그 조상 아래에 Closed·Open 버튼이 있고, 누를 help의 버튼이 정확히 하나
    // (창 전체 같은 큰 조상은 같은 help 버튼이 여럿이라 걸러진다). Rotate Right는 자세에 따라 숨을 수 있어 요구하지 않는다.
    function buttonHelps(e) {
      const hs = [];
      walk(e, 0, k => { try { if (k.role() === 'AXButton') { const h = k.help() || ''; if (h) hs.push(h); } } catch (x) {} return false; }, true, null);
      return hs;
    }
    const levels = acc.map(b => {
      let e = b;
      for (let i = 1; i <= 3; i++) {
        try { e = e.attributes.byName('AXParent').value(); } catch (x) { return 0; }
        const hs = buttonHelps(e);
        if (hs.indexOf('Closed') >= 0 && hs.indexOf('Open') >= 0) {
          return hs.filter(h => h === help).length === 1 ? i : 0;
        }
      }
      return 0;
    });
    const best = Math.min.apply(null, levels.filter(l => l > 0).concat([99]));
    const inBar = acc.filter((b, i) => levels[i] === best);
    if (inBar.length !== 1) throw new Error('자세 버튼을 하나로 정하지 못했습니다: ' + help + ' (' + inBar.length + '개)');
    if (!titleIs(w, device)) throw new Error('누르기 직전 Device Hub 창이 바뀌었습니다: ' + w.name());
    inBar[0].actions.byName('AXPress').perform();
    return 'ok';
  }
  throw new Error('모르는 동작: ' + action);
}
