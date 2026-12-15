/* 소스 카드의 수집 조건(키 스펙) 표시(frontend/js/source-card.js) — DOM 스텁으로 Node 에서 실행.
 *
 * 검증: ① 서버가 준 key_spec 을 카드 본문에 한 줄로 보여 준다
 *       ② key_spec 이 없으면(다른 사이트) 그 줄을 만들지 않는다
 *       ③ 메모가 비어 있으면 메모 문단도 만들지 않는다 — 조건은 메모가 아니라 스펙에서 읽는다
 *
 * 실행: node tests/ui_source_card_keys.test.js
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "js", "source-card.js"),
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

function stubElement(id) {
  return {
    id: id,
    innerHTML: "",
    textContent: "",
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener() {},
    getAttribute() {
      return null;
    }
  };
}

function run(source) {
  const elements = {
    sourceCardModal: stubElement("sourceCardModal"),
    sourceCardName: stubElement("sourceCardName"),
    sourceCardBody: stubElement("sourceCardBody"),
    sourceCardFoot: stubElement("sourceCardFoot")
  };
  const document = {
    readyState: "complete",
    title: "LAFhvst",
    getElementById(id) {
      return elements[id] || null;
    },
    addEventListener() {}
  };
  const window = {
    API: {
      getSource() {
        return Promise.resolve(source);
      },
      getSourceImages() {
        return Promise.resolve({ images: [] });
      },
      attachImages() {}
    }
  };
  const context = { window: window, document: document, console: console };
  window.document = document;
  vm.runInNewContext(SOURCE, context);
  return window.SourceCard.open(1).then(function () {
    return elements.sourceCardBody.innerHTML;
  });
}

const DCINSIDE = {
  id: 275,
  name: "어스름빛(fer1597) 창작",
  site: "dcinside",
  key: "furry",
  url: "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
  key_spec: "gallery(minor):furry, 말머리:창작, 작성자:어스름빛+fer1597",
  memo: null
};

const TWITTER = {
  id: 7,
  name: "someone",
  site: "twitter",
  key: "someone",
  url: "https://x.com/someone",
  key_spec: "",
  memo: "메모는 자유 문장"
};

// 예전 실행과 같은 조건을 검사하므로, 먼저 한 번 성공해야 나머지가 의미를 갖는다.
run(DCINSIDE)
  .then(function (html) {
    ok(html.indexOf('class="sc-keys"') >= 0, "수집 조건 줄을 만든다");
    ok(
      html.indexOf("gallery(minor):furry, 말머리:창작, 작성자:어스름빛+fer1597") >= 0,
      "서버가 준 스펙을 그대로 보여 준다"
    );
    ok(html.indexOf('class="sc-memo"') < 0, "메모가 비면 메모 문단을 만들지 않는다");
    return run(TWITTER);
  })
  .then(function (html) {
    ok(html.indexOf('class="sc-keys"') < 0, "다른 사이트(스펙 없음)에는 조건 줄이 없다");
    ok(html.indexOf('class="sc-memo"') >= 0, "메모는 그대로 보여 준다");
  })
  .catch(function (error) {
    failures.push("예외: " + (error && error.message ? error.message : error));
    console.log("FAIL 예외: " + error);
  })
  .then(function () {
    console.log("");
    console.log(
      "FAILURES: " +
        (failures.length ? failures.length + " (" + failures.join(" / ") + ")" : "none (실패 없음, " + passed + " passed)")
    );
    process.exitCode = failures.length ? 1 : 0;
  });
