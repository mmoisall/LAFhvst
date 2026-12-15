/* 로그 일괄 해결(frontend/js/logs.js) 검증 — DOM 스텁으로 Node 에서 실행.
 *
 * 계약: ① 미해결 필터가 켜져 있고 미해결 건수가 있을 때만 통계 바에 '일괄 해결' 버튼이 붙는다
 *       ② 버튼을 누르면 먼저 dry_run 으로 건수를 세고, 그 건수를 확인창에 보여준 뒤에만 실행한다
 *       ③ 취소하면 실행 요청을 보내지 않는다 / 0건이면 확인창 없이 이유만 알려준다
 *       ④ 실행 요청에는 지금 목록을 좁히는 필터(레벨·범위·검색어)와 필터 범위를 적은 메모가 실린다
 *       ⑤ 실행 중 재클릭은 무시하고, 그동안 버튼은 disabled 로 그려진다
 *       ⑥ 기존 카운트 칩 클릭은 그대로 필터로 동작한다(새 버튼이 클릭 처리를 가로채지 않는다)
 *
 * 실행: node tests/ui_logs_bulk.test.js
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "js", "logs.js"),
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

function flush() {
  let promise = Promise.resolve();
  for (let i = 0; i < 8; i += 1) {
    promise = promise.then(() => new Promise((resolve) => setImmediate(resolve)));
  }
  return promise;
}

// --- DOM 스텁 --------------------------------------------------------------
function makeClassList() {
  const set = new Set();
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

const ELEMENT_IDS = [
  "logStatsBar",
  "logStatusFilter",
  "logLevelFilter",
  "logScopeFilter",
  "logSearchInput",
  "logRefreshBtn",
  "logUnresolvedBtn",
  "logClearResolvedBtn",
  "logList",
  "logEmpty",
  "logDetail",
];

const elements = {};
ELEMENT_IDS.forEach((id) => {
  const listeners = {};
  elements[id] = {
    id: id,
    value: "",
    innerHTML: "",
    dataset: {},
    classList: makeClassList(),
    addEventListener(type, handler) {
      listeners[type] = listeners[type] || [];
      listeners[type].push(handler);
    },
    dispatch(type, event) {
      (listeners[type] || []).forEach((handler) => handler(event));
    },
  };
});

const document = {
  getElementById(id) {
    return elements[id] || null;
  },
  querySelectorAll() {
    return [];
  },
  querySelector() {
    return null;
  },
};

// --- API·대화상자 스텁 -----------------------------------------------------
const requests = [];
const loads = [];
const toasts = [];
const confirms = [];
let confirmAnswer = true;
let getLogsPayload = { items: [], stats: { open: 0, errors: 0, warnings: 0, total: 0 } };
let handler = () => Promise.resolve({ matched: 0, resolved: 0 });

const window = {
  API: {
    request(path, options) {
      const opts = options || {};
      const record = {
        path: path,
        method: opts.method || "GET",
        body: opts.body || null,
      };
      requests.push(record);
      return handler(record);
    },
    getLogs(params) {
      loads.push(params || {});
      return Promise.resolve(getLogsPayload);
    },
  },
  Toast: {
    show(message, type) {
      toasts.push({ message: message, type: type });
    },
  },
  confirm(message) {
    confirms.push(message);
    return confirmAnswer;
  },
  alert() {},
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
};

const sandbox = {
  window: window,
  document: document,
  console: console,
  Object: Object,
  Array: Array,
  Boolean: Boolean,
  String: String,
  Promise: Promise,
  parseInt: parseInt,
  isNaN: isNaN,
  Date: Date,
};
vm.createContext(sandbox);
vm.runInContext(SOURCE, sandbox);

// --- ① 버튼 노출 규칙 ------------------------------------------------------
async function main() {
  window.Logs.init();
  await flush();

  const BULK_BUTTON =
    /<button class="log-stat bulk" type="button" data-bulk-resolve( disabled)? title="[^"]+">✔ 일괄 해결<\/button>/;

  function openFilter(state) {
    elements.logStatusFilter.value = state === "open" ? "open" : "";
  }

  openFilter("open");
  getLogsPayload = {
    items: [{ id: 1, status: "open", level: "ERROR", message: "boom" }],
    stats: { open: 1, errors: 1, warnings: 0, total: 1 },
  };
  await window.Logs.refresh();
  ok(
    BULK_BUTTON.test(elements.logStatsBar.innerHTML),
    "미해결 필터에서 미해결 건수가 있으면 '일괄 해결' 버튼이 노출된다"
  );

  openFilter("all");
  await window.Logs.refresh();
  ok(
    elements.logStatsBar.innerHTML.indexOf("data-bulk-resolve") < 0,
    "상태 필터가 '전체'면 버튼을 숨긴다(보이지 않는 미해결 로그를 닫지 않도록)"
  );

  openFilter("open");
  getLogsPayload = { items: [], stats: { open: 0, errors: 0, warnings: 0, total: 0 } };
  await window.Logs.refresh();
  ok(
    elements.logStatsBar.innerHTML.indexOf("data-bulk-resolve") < 0,
    "미해결 0건이면 버튼을 숨긴다"
  );

  // --- ② 확인 후 실행 ------------------------------------------------------
  elements.logStatusFilter.value = "open";
  elements.logLevelFilter.value = "ERROR";
  elements.logScopeFilter.value = "profile";
  elements.logSearchInput.value = "  timeout  ";
  getLogsPayload = { items: [], stats: { open: 4, errors: 4, warnings: 0, total: 4 } };
  await window.Logs.refresh();

  requests.length = 0;
  loads.length = 0;
  toasts.length = 0;
  confirms.length = 0;
  confirmAnswer = true;
  handler = (record) => {
    if (record.body && record.body.dry_run) {
      return Promise.resolve({ ok: true, matched: 4, resolved: 0, dry_run: true });
    }
    return Promise.resolve({ ok: true, matched: 4, resolved: 4, trash_id: 12 });
  };
  window.Logs.bulkResolve();
  await flush();

  ok(requests.length === 2, "dry_run 1회 + 실행 1회, 요청은 두 번만 나간다");
  ok(
    requests[0].method === "POST" && requests[0].path === "/api/logs/resolve-bulk",
    "첫 요청은 POST /api/logs/resolve-bulk"
  );
  ok(
    requests[0].body.dry_run === true && requests[0].body.resolution === undefined,
    "첫 요청은 건수만 세는 dry_run 이고 메모를 남기지 않는다"
  );
  ok(
    requests[0].body.level === "ERROR" &&
      requests[0].body.scope === "profile" &&
      requests[0].body.q === "timeout",
    "목록을 좁히는 필터(레벨·범위·검색어)를 그대로 조건으로 보낸다"
  );
  ok(confirms.length === 1, "실행 전에 확인을 한 번 받는다");
  ok(
    confirms[0].indexOf("4건") >= 0 &&
      confirms[0].indexOf("레벨 ERROR") >= 0 &&
      confirms[0].indexOf("범위 프로파일") >= 0 &&
      confirms[0].indexOf('"timeout" 검색') >= 0,
    "확인창에 건수와 필터 범위를 사람이 읽을 수 있게 보여준다"
  );
  ok(
    confirms[0].indexOf("휴지통") >= 0,
    "확인창이 휴지통 백업(되돌릴 수 있음)을 알린다"
  );
  ok(
    requests[1].body.dry_run === false &&
      requests[1].body.resolution === '일괄 해결 (레벨 ERROR · 범위 프로파일 · "timeout" 검색)',
    "실행 요청에는 필터 범위를 적은 메모가 실린다(감사 추적)"
  );
  ok(
    toasts.length === 1 && toasts[0].message === "4건을 해결 처리했습니다." && toasts[0].type === "success",
    "실행 결과 건수를 성공 토스트로 알린다"
  );
  ok(loads.length === 1, "실행 뒤 목록을 한 번 다시 읽는다");
  ok(
    elements.logStatsBar.innerHTML.indexOf("disabled") < 0,
    "끝나면 버튼이 다시 활성으로 그려진다"
  );

  // --- ③ 취소 --------------------------------------------------------------
  requests.length = 0;
  loads.length = 0;
  toasts.length = 0;
  confirms.length = 0;
  confirmAnswer = false;
  handler = () => Promise.resolve({ ok: true, matched: 3, resolved: 0, dry_run: true });
  window.Logs.bulkResolve();
  await flush();
  ok(requests.length === 1, "확인을 취소하면 실행 요청을 보내지 않는다");
  ok(toasts.length === 0 && loads.length === 0, "취소는 토스트도 재조회도 만들지 않는다");

  // --- ④ 0건 ---------------------------------------------------------------
  requests.length = 0;
  toasts.length = 0;
  confirms.length = 0;
  confirmAnswer = true;
  handler = () => Promise.resolve({ ok: true, matched: 0, resolved: 0, dry_run: true });
  window.Logs.bulkResolve();
  await flush();
  ok(confirms.length === 0, "0건이면 확인창을 띄우지 않는다");
  ok(
    requests.length === 1 && toasts.length === 1 && toasts[0].message.indexOf("미해결 로그가 없습니다") >= 0,
    "0건이면 이유만 알려주고 끝낸다"
  );

  // --- ⑤ 실행 중 재클릭 ----------------------------------------------------
  requests.length = 0;
  let releaseDryRun = null;
  handler = () =>
    new Promise((resolve) => {
      releaseDryRun = resolve;
    });
  window.Logs.bulkResolve();
  ok(requests.length === 1, "실행 중 첫 요청이 나간다");
  window.Logs.bulkResolve();
  ok(requests.length === 1, "실행 중 재클릭은 무시한다(중복 요청 방지)");
  ok(
    elements.logStatsBar.innerHTML.indexOf("disabled") >= 0,
    "실행 중에는 버튼을 disabled 로 그린다"
  );
  releaseDryRun({ ok: true, matched: 0, resolved: 0, dry_run: true });
  await flush();
  ok(
    elements.logStatsBar.innerHTML.indexOf("disabled") < 0,
    "실행이 끝나면 버튼이 다시 눌린다"
  );

  // --- ⑥ 클릭 배선 ---------------------------------------------------------
  requests.length = 0;
  confirms.length = 0;
  handler = () => Promise.resolve({ ok: true, matched: 0, resolved: 0, dry_run: true });
  elements.logStatsBar.dispatch("click", {
    target: {
      closest(selector) {
        return selector === "[data-bulk-resolve]" ? { dataset: {} } : null;
      },
    },
  });
  await flush();
  ok(
    requests.length === 1 && requests[0].path === "/api/logs/resolve-bulk",
    "통계 바에서 '일괄 해결'을 누르면 일괄 해결이 걸린다"
  );

  loads.length = 0;
  elements.logStatsBar.dispatch("click", {
    target: {
      closest(selector) {
        return selector === "[data-stat]" ? { dataset: { stat: "all" } } : null;
      },
    },
  });
  await flush();
  ok(
    loads.length === 1 && loads[0].status === undefined,
    "기존 카운트 칩 클릭은 그대로 필터로 동작한다(클릭 처리 가로채지 않음)"
  );

  console.log("\n" + passed + " passed, " + failures.length + " failed");
  if (failures.length) {
    process.exitCode = 1;
  }
}

main().catch((error) => {
  console.log("FAIL " + (error && error.stack ? error.stack : error));
  process.exitCode = 1;
});
