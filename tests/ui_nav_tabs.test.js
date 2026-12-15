/* 하단 내비 탭 시맨틱·키보드 이동(frontend/js/nav.js) 검증 — DOM 스텁으로 Node 에서 실행.
 *
 * 검증: ① #navTrack 은 tablist, 각 버튼은 tab + aria-controls, 각 패널은 tabpanel + aria-labelledby
 *       ② 활성 탭만 tabindex 0, 나머지는 -1 (roving tabindex)
 *       ③ ArrowRight/ArrowLeft 는 순환하고 Home/End 는 양 끝으로 간다 — 포커스만 옮기고 화면은 바뀌지 않는다
 *          (탭을 바꿀 때마다 각 화면이 데이터를 다시 읽어서 수동 활성화를 쓴다)
 *       ④ switchPage() 는 aria-selected·tabindex 를 함께 갱신한다
 *       ⑤ Enter/Space 로 버튼을 누르면 Router.go 로 화면이 바뀐다
 *
 * 실행: node tests/ui_nav_tabs.test.js
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "js", "nav.js"),
  "utf8"
);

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

const TABS = ["home", "db", "profiles", "rules", "log", "peer", "settings"];
const VIEW_IDS = {
  home: "view-home",
  db: "view-db",
  profiles: "view-profiles",
  rules: "view-rules",
  log: "view-log",
  settings: "view-settings",
  peer: "view-peer",
};

// --- DOM 스텁 --------------------------------------------------------------
function makeClassList(initial) {
  const set = new Set(initial ? [initial] : []);
  return {
    add(name) {
      set.add(name);
    },
    remove(name) {
      set.delete(name);
    },
    toggle(name, force) {
      const on = force === undefined ? !set.has(name) : Boolean(force);
      if (on) {
        set.add(name);
      } else {
        set.delete(name);
      }
      return on;
    },
    contains(name) {
      return set.has(name);
    },
  };
}

function makeElement(tagName, options) {
  const config = options || {};
  const attrs = {};
  const listeners = {};
  const element = {
    tagName: tagName,
    id: config.id || "",
    dataset: config.dataset || {},
    classList: makeClassList(config.active ? "active" : null),
    offsetWidth: 80,
    offsetLeft: 0,
    focused: false,
    setAttribute(name, value) {
      attrs[name] = String(value);
    },
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
    },
    addEventListener(type, handler) {
      listeners[type] = listeners[type] || [];
      listeners[type].push(handler);
    },
    dispatch(type, event) {
      (listeners[type] || []).forEach((handler) => handler(event));
    },
    focus() {
      element.focused = true;
    },
  };
  return element;
}

const buttons = TABS.map((tab) =>
  makeElement("button", { dataset: { tab: tab }, active: tab === "home" })
);
const panels = TABS.map((tab) =>
  makeElement("section", { id: VIEW_IDS[tab], active: tab === "home" })
);
const track = makeElement("div", { id: "navTrack" });
const body = { classList: makeClassList(null) };

const document = {
  activeElement: null,
  body: body,
  getElementById(id) {
    return id === "navTrack" ? track : null;
  },
  querySelectorAll(selector) {
    if (selector === ".nav-btn") {
      return buttons;
    }
    if (selector === ".tab-panel") {
      return panels;
    }
    return [];
  },
  querySelector(selector) {
    if (selector === ".nav-btn.active") {
      return buttons.filter((b) => b.classList.contains("active"))[0] || null;
    }
    if (selector === ".tab-panel.active") {
      return panels.filter((p) => p.classList.contains("active"))[0] || null;
    }
    return null;
  },
};

// --- 실행 ------------------------------------------------------------------
const routerCalls = [];
const window = {
  Router: {
    go(name) {
      routerCalls.push(name);
    },
  },
};

const sandbox = {
  window: window,
  document: document,
  console: console,
  Object: Object,
  Array: Array,
  Boolean: Boolean,
  String: String,
  Set: Set,
  Promise: Promise,
};
vm.createContext(sandbox);
vm.runInContext(SOURCE, sandbox);
window.Nav.init();

// --- ① 역할/연결 -----------------------------------------------------------
ok(track.getAttribute("role") === "tablist", "navTrack 에 role=tablist");
ok(
  Boolean(track.getAttribute("aria-label")),
  "tablist 에 aria-label (스크린리더가 영역을 읽는다)"
);
ok(
  buttons.every((b) => b.getAttribute("role") === "tab"),
  "버튼 7개 모두 role=tab"
);
ok(
  buttons.every((b, i) => b.getAttribute("aria-controls") === VIEW_IDS[TABS[i]]),
  "각 버튼의 aria-controls 가 대응 패널 id"
);
ok(
  buttons.every((b, i) => b.id === "navTab-" + TABS[i]),
  "각 버튼 id 는 navTab-<tab>"
);
ok(
  panels.every((p) => p.getAttribute("role") === "tabpanel"),
  "패널 7개 모두 role=tabpanel"
);
ok(
  panels.every((p, i) => p.getAttribute("aria-labelledby") === "navTab-" + TABS[i]),
  "각 패널의 aria-labelledby 가 대응 탭 id"
);

// --- ② 초기 선택 상태 ------------------------------------------------------
function tabStops() {
  return buttons.filter((b) => b.getAttribute("tabindex") === "0");
}

ok(
  buttons[0].getAttribute("aria-selected") === "true" &&
    buttons.slice(1).every((b) => b.getAttribute("aria-selected") === "false"),
  "초기에는 home 만 aria-selected=true"
);
ok(tabStops().length === 1 && tabStops()[0] === buttons[0], "탭 스톱은 활성 탭 하나뿐");
ok(
  buttons.slice(1).every((b) => b.getAttribute("tabindex") === "-1"),
  "비활성 탭은 tabindex=-1 (Tab 한 번으로 내비 진입)"
);

// --- ③ 화살표 이동(포커스만) -----------------------------------------------
function press(key, target) {
  let defaultPrevented = false;
  track.dispatch("keydown", {
    key: key,
    target: target,
    preventDefault() {
      defaultPrevented = true;
    },
  });
  return defaultPrevented;
}

const prevented = press("ArrowRight", buttons[0]);
ok(buttons[1].focused === true, "ArrowRight 로 다음 탭에 포커스");
ok(prevented, "화살표 키는 기본 스크롤을 막는다");
ok(
  buttons[1].getAttribute("tabindex") === "0" && buttons[0].getAttribute("tabindex") === "-1",
  "포커스가 옮겨가면 roving tabindex 도 따라간다"
);
ok(tabStops().length === 1, "이동 후에도 탭 스톱은 하나");
ok(
  panels[0].classList.contains("active") && !panels[1].classList.contains("active"),
  "화살표는 화면을 바꾸지 않는다(수동 활성화 — 데이터 재조회 폭주 방지)"
);
ok(routerCalls.length === 0, "화살표만으로는 라우터를 부르지 않는다");

press("ArrowLeft", buttons[0]);
ok(buttons[TABS.length - 1].focused === true, "home 에서 ArrowLeft 는 settings 로 순환");
press("Home", buttons[TABS.length - 1]);
ok(buttons[0].focused === true, "Home 은 첫 탭으로");
press("End", buttons[0]);
ok(buttons[TABS.length - 1].focused === true, "End 는 마지막 탭으로");

// --- ④ switchPage 동기화 ---------------------------------------------------
window.Nav.switchPage("log");
const logIndex = TABS.indexOf("log");
ok(
  buttons[logIndex].getAttribute("aria-selected") === "true" &&
    buttons.filter((b) => b.getAttribute("aria-selected") === "true").length === 1,
  "switchPage 후 aria-selected 는 새 탭 하나만"
);
ok(
  buttons[logIndex].getAttribute("tabindex") === "0" && tabStops().length === 1,
  "switchPage 후 탭 스톱도 새 탭으로 이동"
);
ok(
  panels[logIndex].classList.contains("active") && !panels[0].classList.contains("active"),
  "switchPage 는 패널도 바꾼다"
);

// --- ⑤ 클릭 → 라우터 -------------------------------------------------------
buttons[1].dispatch("click", {});
ok(routerCalls.indexOf("db") >= 0, "버튼 클릭은 Router.go 로 화면을 바꾼다");

// --- 결과 ------------------------------------------------------------------
console.log("\n" + passed + " passed, " + failures.length + " failed");
if (failures.length) {
  process.exitCode = 1;
}
