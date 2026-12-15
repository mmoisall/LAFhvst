/* 태그 facet 필터(frontend/js/db.js) 동작 검증 — db.js 에서 두 함수만 떼어내 실행.
 *
 * 검증: ① include 는 AND(모두 있어야 통과) ② exclude 는 하나라도 있으면 제외
 *       ③ 칩 토글은 켜고 끄기 ④ 같은 태그를 include/exclude 사이에서 옮기면 중복되지 않는다
 *       ⑤ 대소문자 무시(칩은 표시 표기를, 상태는 소문자를 쓴다)
 *
 * 실행: node tests/ui_tag_filter.test.js
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "js", "db.js"),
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
    throw new Error("db.js 에서 함수를 찾지 못했습니다: " + name);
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

function harness() {
  const sandbox = {
    state: { tagFilter: { include: [], exclude: [] } },
    renders: 0
  };
  sandbox.render = function () {
    sandbox.renders += 1;
  };
  vm.createContext(sandbox);
  vm.runInContext(
    extract("matchesTagFilter") + "\n" + extract("toggleTagFilter"),
    sandbox
  );
  return sandbox;
}

function item(names) {
  return {
    effective_tags: names.map(function (name) {
      return { name: name, inherited: false, scope: "self" };
    })
  };
}

// ① include = AND -----------------------------------------------------------
(function () {
  const box = harness();
  box.state.tagFilter.include = ["region:kr", "rating:explicit"];

  ok(box.matchesTagFilter(item(["region:kr", "rating:explicit", "news"])), "include: 모두 있으면 통과");
  ok(!box.matchesTagFilter(item(["region:kr"])), "include: 하나만 있으면 제외");
  ok(!box.matchesTagFilter(item([])), "include: 태그가 없으면 제외");
})();

// ② exclude -----------------------------------------------------------------
(function () {
  const box = harness();
  box.state.tagFilter.exclude = ["rating:explicit"];

  ok(!box.matchesTagFilter(item(["rating:explicit"])), "exclude: 있으면 제외");
  ok(box.matchesTagFilter(item(["region:kr"])), "exclude: 없으면 통과");
})();

// ③ 토글 --------------------------------------------------------------------
(function () {
  const box = harness();

  box.toggleTagFilter("Region:KR", false);
  ok(box.state.tagFilter.include.length === 1, "토글: 처음 누르면 켜진다");
  ok(box.state.tagFilter.include[0] === "region:kr", "토글: 상태는 소문자로 보관한다");
  ok(box.renders === 1, "토글: 다시 그린다");

  box.toggleTagFilter("region:kr", false);
  ok(box.state.tagFilter.include.length === 0, "토글: 두 번 누르면 꺼진다");
})();

// ④ include ↔ exclude 이동 --------------------------------------------------
(function () {
  const box = harness();

  box.toggleTagFilter("region:kr", false);
  box.toggleTagFilter("region:kr", true);

  ok(box.state.tagFilter.include.length === 0, "이동: include 에서 빠진다");
  ok(box.state.tagFilter.exclude.length === 1, "이동: exclude 로 들어간다");

  box.toggleTagFilter("region:kr", false);
  ok(box.state.tagFilter.exclude.length === 0, "이동: 되돌리면 exclude 에서 빠진다");
  ok(box.state.tagFilter.include.length === 1, "이동: include 로 돌아간다");
})();

// ⑤ 대소문자 ---------------------------------------------------------------
(function () {
  const box = harness();
  box.state.tagFilter.include = ["region:kr"];

  ok(box.matchesTagFilter(item(["Region:KR"])), "대소문자: 표시 표기가 달라도 같은 태그");
})();

if (failures.length) {
  console.log("\n" + failures.length + " failed / " + passed + " passed");
  process.exit(1);
}
console.log("\n" + passed + " passed");
