/* 태그 상속 범위 토글(frontend/js/modals.js) 검증 — 스코프 헬퍼만 떼어내 실행.
 *
 * 검증: ① 접미사 판정은 `.iih` 를 `.ih` 보다 먼저 본다(겹치지 않게)
 *       ② 범위를 바꿔도 접미사가 겹쳐 붙지 않는다
 *       ③ 빈 토큰은 건드리지 않는다
 *       ④ 캐럿이 속한 토큰 범위는 쉼표(반각/전각)·줄바꿈 기준이다
 *       ⑤ 서버 규칙(core/utils.py)과 접미사 문자열이 같다 — 여기서 어긋나면
 *          화면이 붙인 접미사를 서버가 이름의 일부로 읽는다
 *
 * 실행: node tests/ui_tag_scope.test.js
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "js", "modals.js"),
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

function extract(name) {
  const start = SOURCE.indexOf("function " + name + "(");
  if (start < 0) {
    throw new Error("modals.js 에서 함수를 찾지 못했습니다: " + name);
  }
  let depth = 0;
  let index = SOURCE.indexOf("{", start);
  for (; index < SOURCE.length; index += 1) {
    if (SOURCE[index] === "{") {
      depth += 1;
    } else if (SOURCE[index] === "}") {
      depth -= 1;
      if (depth === 0) {
        return SOURCE.slice(start, index + 1);
      }
    }
  }
  throw new Error("함수 본문이 닫히지 않았습니다: " + name);
}

// modals.js 상단 상수는 IIFE 안에 있어 함수만으로는 돌지 않는다 — 같은 값을 여기서 준다.
const PREAMBLE = [
  'var TAG_SCOPE_SUFFIX = { self: "", ih: ".ih", iih: ".iih" };',
  'var TAG_TOKEN_SPLIT = /[,\\uFF0C\\n\\r]/;'
].join("\n");

function harness() {
  const sandbox = {};
  vm.createContext(sandbox);
  vm.runInContext(
    [
      PREAMBLE,
      extract("tagScopeOf"),
      extract("tagScopeName"),
      extract("tagScopeToken"),
      extract("isTagSeparator"),
      extract("tagTokenAt")
    ].join("\n"),
    sandbox
  );
  return sandbox;
}

const box = harness();

// ① 접미사 판정 --------------------------------------------------------------
ok(box.tagScopeOf("news") === "self", "판정: 접미사가 없으면 자체");
ok(box.tagScopeOf("news.ih") === "ih", "판정: .ih 는 1단계");
ok(box.tagScopeOf(" news.iih ") === "iih", "판정: .iih 는 전체(앞뒤 공백 무시)");
ok(box.tagScopeOf("NEWS.IH") === "ih", "판정: 대소문자 무시");
ok(box.tagScopeOf("news.iih") !== "ih", "판정: .iih 를 .ih 로 읽지 않는다");
ok(box.tagScopeOf("") === "self", "판정: 빈 문자열은 자체");

// ② 범위 변경 ----------------------------------------------------------------
ok(box.tagScopeToken("news", "ih") === "news.ih", "적용: 자체 → 1단계");
ok(box.tagScopeToken("news", "iih") === "news.iih", "적용: 자체 → 전체");
ok(box.tagScopeToken("news.ih", "self") === "news", "적용: 1단계 → 자체(접미사를 뗀다)");
ok(box.tagScopeToken("news.ih", "iih") === "news.iih", "적용: 1단계 → 전체(겹쳐 붙지 않는다)");
ok(box.tagScopeToken("news.iih", "ih") === "news.ih", "적용: 전체 → 1단계(겹쳐 붙지 않는다)");
ok(box.tagScopeToken("region:jp.iih", "self") === "region:jp", "적용: 분류 태그도 접미사만 뗀다");

// ③ 빈 토큰 ------------------------------------------------------------------
ok(box.tagScopeToken("", "ih") === "", "빈 토큰: 범위를 붙이지 않는다");
ok(box.tagScopeToken("   ", "iih") === "", "빈 토큰: 공백만 있어도 그대로");

// ④ 캐럿 토큰 범위 ------------------------------------------------------------
(function () {
  const value = "news, region:jp, x";
  const caret = value.indexOf("region:jp") + 3;
  const token = box.tagTokenAt(value, caret);
  ok(token.text === "region:jp", "토큰: 캐럿이 속한 토큰을 찾는다");
  ok(
    value.slice(token.start, token.end) === "region:jp",
    "토큰: 범위가 토큰과 정확히 일치한다"
  );

  const last = box.tagTokenAt(value, value.length);
  ok(last.text === "x", "토큰: 끝에 커서를 두면 마지막 토큰");

  const empty = box.tagTokenAt("news, ", 6);
  ok(empty.text === "", "토큰: 구분자 뒤는 빈 토큰");

  const wide = box.tagTokenAt("news,Ａ, b", 6);
  ok(wide.text === "Ａ", "토큰: 전각 쉼표도 구분자다");

  const spaced = box.tagTokenAt("  news  , b", 4);
  ok(spaced.text === "news", "토큰: 앞뒤 공백은 범위에서 뺀다");
})();

// ⑤ 서버 규칙과 문자열 일치 --------------------------------------------------
(function () {
  const utils = fs.readFileSync(
    path.join(__dirname, "..", "core", "utils.py"),
    "utf8"
  );
  const ih = (utils.match(/^IH_SUFFIX = "([^"]+)"/m) || [])[1];
  const iih = (utils.match(/^IIH_SUFFIX = "([^"]+)"/m) || [])[1];
  ok(ih === ".ih", "서버: IH_SUFFIX 는 .ih");
  ok(iih === ".iih", "서버: IIH_SUFFIX 는 .iih");
  ok(
    box.tagScopeToken("news", "ih") === "news" + ih &&
      box.tagScopeToken("news", "iih") === "news" + iih,
    "서버: 화면이 붙이는 접미사가 core/utils.py 와 같다"
  );
})();

if (failures.length) {
  console.log("\n" + failures.length + " failed / " + passed + " passed");
  process.exit(1);
}
console.log("\n" + passed + " passed");
