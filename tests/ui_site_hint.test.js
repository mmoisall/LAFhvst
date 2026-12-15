/* 모달의 '추정 사이트' 힌트(frontend/js/sites.js) 배선 검증 — DOM 스텁으로 Node 에서 실행.
 *
 * 검증: ① 스크립트가 실리면 entityUrl/entitySite/entitySiteHint 를 스스로 배선한다
 *         (마크업은 그대로 두고 JS 만으로 연결)
 *       ② 힌트는 포커스 가능한 버튼(role=button, tabindex=0)이고 변경은 aria-live 로 알린다
 *       ③ URL 을 넣으면 추정 사이트가 보이고, Enter 로 Site 칸에 적용된다
 *       ④ 적용 뒤에는 다시 Enter 를 눌러도 값이 되돌아가지 않는다
 *       ⑤ 이미 같은 Site 가 적혀 있으면 힌트를 띄우지 않는다
 *       ⑥ autoBind 를 다시 불러도 리스너가 중복되지 않고, 없는 id 는 조용히 건너뛴다
 *
 * 실행: node tests/ui_site_hint.test.js
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "js", "sites.js"),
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

function makeElement(id, initialClasses) {
  const attrs = {};
  const listeners = {};
  const element = {
    id: id,
    dataset: {},
    value: "",
    textContent: "",
    innerHTML: "",
    focused: false,
    classList: makeClassList(),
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
    listenerCount(type) {
      return (listeners[type] || []).length;
    },
    dispatch(type, event) {
      (listeners[type] || []).forEach((handler) => handler(event || {}));
      return (listeners[type] || []).length;
    },
    focus() {
      element.focused = true;
    },
  };
  (initialClasses || []).forEach((name) => element.classList.add(name));
  return element;
}

const elements = {};
["entityUrl", "entitySite", "entitySiteHint", "siteOptions"].forEach((id) => {
  // 힌트는 index.html 에서 hidden 상태로 시작한다.
  elements[id] = makeElement(id, id === "entitySiteHint" ? ["site-hint", "muted", "hidden"] : []);
});

const documentListeners = {};
const document = {
  readyState: "complete",
  getElementById(id) {
    return elements[id] || null;
  },
  addEventListener(type, handler) {
    documentListeners[type] = documentListeners[type] || [];
    documentListeners[type].push(handler);
  },
  querySelectorAll() {
    return [];
  },
};

const window = {
  URL: URL,
  API: {
    // 사이트 목록 API 스텁. 사용 중인 사이트는 used, 지원 목록은 supported 로 온다.
    getSites() {
      return Promise.resolve({ used: ["twitter"], supported: ["pixiv", "danbooru"] });
    },
  },
};

const sandbox = { window: window, document: document, Promise: Promise, URL: URL, console: console };
vm.runInNewContext(SOURCE, sandbox, { filename: "sites.js" });

const suggestions = window.SiteSuggestions;
const urlInput = elements.entityUrl;
const siteInput = elements.entitySite;
const hint = elements.entitySiteHint;

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

function press(hintElement, key) {
  let prevented = false;
  hintElement.dispatch("keydown", {
    key: key,
    preventDefault() {
      prevented = true;
    },
  });
  return prevented;
}

(async function main() {
  // --- ① 자동 배선 ---------------------------------------------------------
  ok(Boolean(suggestions && suggestions.autoBind), "SiteSuggestions.autoBind 를 노출한다");
  ok(urlInput.dataset.siteHintBound === "1", "스크립트가 실리면 entityUrl 에 스스로 배선한다");
  ok(
    urlInput.listenerCount("input") === 1 && urlInput.listenerCount("blur") === 1,
    "URL 칸에 input·blur 리스너가 한 번씩 붙는다"
  );

  // --- ② 힌트 접근성 -------------------------------------------------------
  ok(hint.getAttribute("role") === "button", "힌트는 role=button");
  ok(hint.getAttribute("tabindex") === "0", "힌트는 tabindex=0 으로 키보드 순서에 들어간다");
  ok(hint.getAttribute("aria-live") === "polite", "힌트 변경은 aria-live 로 알린다");

  // --- ③ 추정 사이트 표시 --------------------------------------------------
  urlInput.value = "https://www.pixiv.net/users/123";
  urlInput.dispatch("input", {});
  await flush();
  ok(!hint.classList.contains("hidden"), "URL 을 넣으면 힌트가 보인다");
  ok(hint.textContent === "추정 사이트: pixiv (적용)", "힌트는 추정 사이트를 알려준다: " + hint.textContent);

  // --- ③ Enter 적용 --------------------------------------------------------
  const prevented = press(hint, "Enter");
  ok(prevented, "Enter 는 기본 동작을 막고 적용한다");
  ok(siteInput.value === "pixiv", "Enter 로 Site 칸이 채워진다: " + siteInput.value);
  ok(hint.classList.contains("hidden"), "적용 뒤 힌트는 숨는다");
  ok(siteInput.focused === true, "적용 뒤 포커스는 Site 칸으로 넘어간다");

  // --- ④ 재적용 금지 -------------------------------------------------------
  press(hint, "Enter");
  ok(siteInput.value === "pixiv", "적용 뒤 다시 눌러도 값이 바뀌지 않는다");

  // --- ⑤ 이미 같은 사이트면 숨김 -------------------------------------------
  siteInput.value = "Pixiv";
  urlInput.value = "https://pixiv.net/artworks/1";
  urlInput.dispatch("input", {});
  await flush();
  ok(hint.classList.contains("hidden"), "이미 같은 Site 가 적혀 있으면 힌트를 띄우지 않는다");

  // --- ⑥ 중복 배선·없는 id -------------------------------------------------
  suggestions.autoBind();
  ok(urlInput.listenerCount("input") === 1, "autoBind 를 다시 불러도 리스너가 늘지 않는다");

  let threw = false;
  try {
    suggestions.bindUrlHint("noSuchUrl", "noSuchSite", "noSuchHint");
  } catch (error) {
    threw = true;
  }
  ok(!threw, "없는 id 조합은 예외 없이 건너뛴다");

  // --- 사이트 목록(datalist)도 같은 로드에서 채워진다 ----------------------
  ok(elements.siteOptions.innerHTML.indexOf("pixiv") >= 0, "힌트를 배선하면 목록 API 도 한 번 읽는다");

  console.log("\n" + passed + " passed, " + failures.length + " failed");
  if (failures.length) {
    process.exitCode = 1;
  }
})();
