// /workflow:design-review macOS 도우미 — 검토 대상 앱 창의 접근성 요소 목록과 화면 이동 (JXA).
//
// 사용: osascript -l JavaScript mac_ax.js <pid> dump            → JSON 줄 목록 (role·이름·설명·도움말·크기·위치·깊이)
//       osascript -l JavaScript mac_ax.js <pid> press <이름>    → 이름이 정확히 같은 누를 수 있는 요소 하나를 누름
// 필요: 잠기지 않은 GUI 로그인 세션, 이 스크립트를 실행하는 프로세스에 손쉬운 사용 권한.
// 안전: 그 pid의 맨 앞 창 안만 본다(메뉴 막대·다른 앱은 보지 않음). 누를 요소가 둘 이상이거나 없으면 누르지 않는다.
//       "삭제"처럼 되돌리기 어려운 동작인지는 이 스크립트가 판단하지 않는다 — 이동 계획(plan.md)에 적은 이름만 넘긴다.

const DEADLINE_MS = 40000;
const T0 = Date.now();
const PRESSABLE = /^(AXButton|AXRadioButton|AXCheckBox|AXPopUpButton|AXMenuButton|AXTab|AXRow|AXCell|AXLink|AXDisclosureTriangle)$/;

function checkTime(what) {
  if (Date.now() - T0 > DEADLINE_MS) throw new Error('시간 초과(' + DEADLINE_MS / 1000 + '초): ' + what);
}
function attr(k, name) { try { const v = k[name](); return v === null || v === undefined ? '' : v; } catch (x) { return ''; } }

function frontWindow(pid) {
  const se = Application('System Events');
  const ps = se.processes.whose({ unixId: Number(pid) });
  if (ps.length === 0) throw new Error('앱 프로세스가 없습니다: ' + pid);
  const p = ps[0];
  if (p.windows.length === 0) throw new Error('앱 창이 없습니다 (화면이 잠겼거나 창이 닫힘)');
  return p.windows[0];
}

// 너비 우선으로 요소를 모은다. 자식이 200개 넘는 목록은 그 아래로 내려가지 않는다(큰 표·컬렉션).
function collect(w, maxDepth) {
  const out = [];
  let level = [{ e: w, depth: 0 }];
  for (let d = 0; d < maxDepth && level.length; d++) {
    const next = [];
    for (const n of level) {
      checkTime('요소 목록 모으기');
      let kids = [];
      try { kids = n.e.uiElements(); } catch (x) { continue; }
      const big = kids.length > 200;
      for (const k of kids) {
        const node = { e: k, depth: d + 1 };
        out.push(node);
        if (!big) next.push(node);
      }
    }
    level = next;
  }
  return out;
}

function nameOf(k) {
  return attr(k, 'name') || attr(k, 'description') || attr(k, 'title') || '';
}

function run(argv) {
  const [pid, action, target] = argv;
  if (!pid || !action) throw new Error('사용: mac_ax.js <pid> dump | press <이름>');
  const w = frontWindow(pid);
  if (action === 'dump') {
    const lines = [];
    for (const n of collect(w, 12)) {
      const k = n.e;
      let pos = attr(k, 'position'), size = attr(k, 'size');
      lines.push(JSON.stringify({
        depth: n.depth, role: attr(k, 'role'), subrole: attr(k, 'subrole'), name: attr(k, 'name'),
        description: attr(k, 'description'), help: attr(k, 'help'), value: String(attr(k, 'value')).slice(0, 200),
        position: pos || null, size: size || null, enabled: attr(k, 'enabled'),
      }));
    }
    return lines.join('\n');
  }
  if (action === 'press') {
    if (!target) throw new Error('누를 이름이 없습니다');
    const hits = collect(w, 12).filter(n => PRESSABLE.test(attr(n.e, 'role')) && nameOf(n.e) === target);
    if (hits.length !== 1) throw new Error('누를 요소를 하나로 정하지 못했습니다: ' + target + ' (' + hits.length + '개)');
    const k = hits[0].e;
    if (attr(k, 'role') === 'AXRow') { k.selected = true; return 'selected'; }
    k.actions.byName('AXPress').perform();
    return 'pressed';
  }
  throw new Error('모르는 동작: ' + action);
}
