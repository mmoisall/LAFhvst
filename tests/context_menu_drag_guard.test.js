/* 더블탭 컨텍스트 메뉴 이후 행 드래그 재발 방지 — db.js 의 취소 경로와 벤더 Sortable 의 계약을 검사한다.
 *
 * 배경: 소스행을 더블탭하면 메뉴가 열리는데, 그 pointerup 핸들러가 stopPropagation 으로
 *       문서 전파를 끊는다. Sortable 1.15.6 은 document 의 pointerup 에서만 지연 드래그
 *       타이머(`delay` 400ms)를 무르므로 취소 기회를 잃고, 400ms 뒤 손가락이 없는데도
 *       드래그가 시작돼 다음 터치가 그 행을 끌고 갔다.
 *       → 메뉴가 열릴 때 대기 중인 지연 드래그를 직접 취소한다.
 *
 * 검증: ① 벤더 Sortable 이 지연 드래그를 타이머로 걸고, 취소를 document 리스너로 받는다
 *       ② 더블탭 경로가 여전히 stopPropagation 을 한다(= ①의 취소를 스스로 막는다)
 *       ③ openContextMenu 가 메뉴를 만들기 전에 대기 드래그를 취소한다
 *       ④ 취소 함수는 진행 중인 드래그를 건드리지 않고, 내부 메서드가 없으면 타이머만 끈다
 *
 * 실행: node tests/context_menu_drag_guard.test.js
 */

const fs = require("fs");
const path = require("path");

const REPO = path.resolve(__dirname, "..");
const DB = path.join(REPO, "frontend", "js", "db.js");
const SORTABLE = path.join(REPO, "frontend", "js", "vendor", "Sortable.min.js");

const failures = [];
let passed = 0;

function ok(condition, message) {
  if (condition) {
    passed += 1;
    console.log("PASS " + message);
  } else {
    failures.push(message);
    console.log("FAIL " + message);
  }
}

const db = fs.readFileSync(DB, "utf8");
const vendor = fs.readFileSync(SORTABLE, "utf8");

// 함수 본문을 중괄호 균형으로 잘라낸다(주석·문자열에 중괄호가 없는 함수에만 쓴다).
function functionBody(source, name) {
  const start = source.indexOf("function " + name + "(");
  if (start < 0) {
    return null;
  }
  const open = source.indexOf("{", source.indexOf(")", start));
  if (open < 0) {
    return null;
  }
  let depth = 0;
  for (let index = open; index < source.length; index += 1) {
    const ch = source[index];
    if (ch === "{") {
      depth += 1;
    } else if (ch === "}") {
      depth -= 1;
      if (depth === 0) {
        return source.slice(open + 1, index);
      }
    }
  }
  return null;
}

// --- ① 벤더 Sortable 계약 ---------------------------------------------------
// 아래 토큰은 1.15.6 의 압축된 코드다. Sortable 을 올리면 이 검사가 먼저 깨져야 한다.
ok(vendor.indexOf("_disableDelayedDrag:function(){") >= 0 &&
  vendor.indexOf("clearTimeout(this._dragStartTimer)") >= 0,
  "Sortable._disableDelayedDrag 가 지연 드래그 타이머를 무른다(업그레이드 시 재확인)");

ok(vendor.indexOf("_dragStartTimer=setTimeout(") >= 0,
  "Sortable 은 delay 를 setTimeout 타이머로 건다");

ok(vendor.indexOf('h(l,"pointerup",i._disableDelayedDrag)') >= 0 &&
  vendor.indexOf("l=r.ownerDocument") >= 0,
  "Sortable 은 document 의 pointerup 에서 지연 드래그를 취소한다(전파가 끊기면 취소 불가)");

// --- ② 더블탭 경로가 문서 전파를 끊는다 -------------------------------------
const menuCall = db.indexOf("openContextMenu({ clientX: event.clientX");
const beforeCall = menuCall < 0 ? "" : db.slice(Math.max(0, menuCall - 400), menuCall);
ok(menuCall > 0 && beforeCall.indexOf("stopPropagation") >= 0,
  "더블탭에서 메뉴를 열 때 pointerup 전파를 끊는다(그래서 ③의 직접 취소가 필요하다)");

// --- 지연 드래그가 켜져 있어야 이 가드가 의미를 갖는다 ----------------------
const delayMatch = /delay:\s*touchMode\s*\?\s*(\d+)\s*:\s*0/.exec(db);
ok(!!delayMatch && Number(delayMatch[1]) > 0,
  "터치 모드에서 행 지연 드래그가 켜져 있다(delay > 0). 꺼졌다면 이 가드는 불필요하니 계약을 갱신할 것");

// --- ③ openContextMenu 는 메뉴 생성 전에 취소한다 ---------------------------
const openMenu = functionBody(db, "openContextMenu");
ok(!!openMenu, "openContextMenu 본문을 찾는다");
if (openMenu) {
  const cancelAt = openMenu.indexOf("cancelPendingRowDrag()");
  const menuAt = openMenu.indexOf('document.createElement("div")');
  ok(cancelAt >= 0, "openContextMenu 가 대기 드래그를 취소한다");
  ok(cancelAt >= 0 && menuAt > cancelAt, "취소는 메뉴 DOM 을 만들기 전에 일어난다");
}

// --- ④ 취소 함수의 안전장치 -------------------------------------------------
const cancelFn = functionBody(db, "cancelPendingRowDrag");
ok(!!cancelFn, "cancelPendingRowDrag 본문을 찾는다");
if (cancelFn) {
  ok(cancelFn.indexOf("sortableMain._disableDelayedDrag()") >= 0,
    "정상 경로: Sortable 의 지연 드래그를 취소한다");
  ok(cancelFn.indexOf("clearTimeout(sortableMain._dragStartTimer)") >= 0,
    "폴백: 내부 메서드가 없어도 예약된 타이머를 직접 끈다");
  ok(/if\s*\(\s*dragActive\s*\|\|/.test(cancelFn),
    "이미 드래그 중이면 중단하지 않는다(정상 롱프레스 드래그 보호)");
}

const summary = failures.length ? "실패 " + failures.length + "건" : "실패 없음";
console.log("FAILURES: " + (failures.length ? failures.join(" | ") : "none") +
  " (" + summary + ", " + passed + " passed)");
process.exitCode = failures.length ? 1 : 0;
