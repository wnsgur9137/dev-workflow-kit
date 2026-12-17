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

function hubWindow(device) {
  const p = Application('System Events').processes.byName('DeviceHub');
  if (!p.exists()) throw new Error('Device Hub가 열려 있지 않습니다 (Xcode → Window → Devices and Simulators)');
  const w = p.windows[0];
  if (w.name().indexOf(device) !== 0) {
    const row = walk(w, 0, k => {
      try {
        return k.role() === 'AXRow' && k.entireContents().some(c => { try { return (c.value() || '') === device; } catch (x) { return false; } });
      } catch (x) { return false; }
    }, false, null);
    if (!row) throw new Error('Device Hub에서 기기를 찾지 못했습니다: ' + device);
    row.selected = true;
    delay(2);
    if (w.name().indexOf(device) !== 0) throw new Error('Device Hub 창이 다른 기기입니다: ' + w.name());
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
    const b = walk(w, 0, k => { try { return k.help() === help; } catch (x) { return false; } }, true, null);
    if (!b) throw new Error('자세 버튼을 찾지 못했습니다: ' + help);
    b.actions.byName('AXPress').perform();
    return 'ok';
  }
  throw new Error('모르는 동작: ' + action);
}
