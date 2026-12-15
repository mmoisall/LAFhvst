/* 라이트박스의 게시물 묶음 이동(frontend/js/db.js) 검증 — 관련 함수만 떼어내 실행.
 *
 * 검증: ① 같은 group 키가 이어진 구간이 한 묶음이 된다
 *       ② 위치 표시는 묶음이 여럿일 때 "이미지 n / m · 게시물 a / b", 하나면 전체 위치만
 *       ③ 좌우 넘김은 묶음 경계를 지나면 다음 게시물의 첫 장으로 이어진다(막히지 않는다)
 *       ④ 게시물 이동은 여러 장짜리 묶음을 통째로 건너뛴다
 *       ⑤ 아직 펼치지 않은 묶음(more)은 그 자리에서 펼쳐지고, 실패하면 다시 시도하지 않는다
 *
 * 실행: node tests/ui_lightbox_groups.test.js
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

const NAMES = [
  "lbItem",
  "lbGroups",
  "lbGroupAt",
  "lbPosLabel",
  "stepLightbox",
  "stepLightboxGroup",
  "lbExpandCurrent"
];

function harness() {
  const sandbox = { renders: 0 };
  sandbox.renderLightbox = function () {
    sandbox.renders += 1;
  };
  vm.createContext(sandbox);
  const code =
    "var lbState = { items: [], index: 0, expand: null };\n" +
    NAMES.map(extract).join("\n");
  vm.runInContext(code, sandbox);
  return sandbox;
}

// 두 장(p1) · 한 장(p2, 아직 안 펼침) · 한 장(p3)
function album(box) {
  box.lbState.items = [
    box.lbItem({ src: "/a1.jpg", group: "p1" }),
    box.lbItem({ src: "/a2.jpg", group: "p1" }),
    box.lbItem({ src: "/b1.jpg", group: "p2", more: true, postId: 2 }),
    box.lbItem({ src: "/c1.jpg", group: "p3" })
  ];
  box.lbState.index = 0;
  box.lbState.expand = null;
  return box;
}

(async function () {
  // ① 묶음 구간 -------------------------------------------------------------
  (function () {
    const box = album(harness());
    const groups = box.lbGroups();
    ok(groups.length === 3, "묶음: 게시물 3개로 나뉜다");
    ok(groups[0].start === 0 && groups[0].end === 1, "묶음: 두 장짜리 구간 0~1");
    ok(groups[1].start === 2 && groups[1].end === 2, "묶음: 한 장짜리 구간 2~2");

    const here = box.lbGroupAt(1);
    ok(here && here.at === 0 && here.count === 3, "묶음: 현재 위치 조회");

    const flat = harness();
    flat.lbState.items = ["x", "y", "z"].map(function (src) {
      return flat.lbItem({ src: src });
    });
    ok(flat.lbGroups().length === 1, "묶음: 키가 없으면 전체가 한 묶음(예전 동작 유지)");
  })();

  // ② 위치 표시 -------------------------------------------------------------
  (function () {
    const box = album(harness());
    box.lbState.index = 1;
    ok(
      box.lbPosLabel(box.lbGroupAt(1), 4) === "이미지 2 / 2 · 게시물 1 / 3",
      "표시: 묶음이 여럿이면 이미지·게시물 위치를 함께"
    );
    box.lbState.index = 2;
    ok(
      box.lbPosLabel(box.lbGroupAt(2), 4) === "게시물 2 / 3",
      "표시: 한 장짜리 묶음은 게시물 위치만"
    );

    const flat = harness();
    flat.lbState.items = [0, 1, 2, 3, 4].map(function (n) {
      return flat.lbItem({ src: "/" + n + ".jpg" });
    });
    flat.lbState.index = 2;
    ok(
      flat.lbPosLabel(flat.lbGroupAt(2), 5) === "3 / 5",
      "표시: 묶음이 하나면 전체 위치만(DB 썸네일 24장 등)"
    );
  })();

  // ③ 좌우 넘김은 게시물 경계를 넘어간다 -------------------------------------
  (function () {
    const box = album(harness());
    box.stepLightbox(1);
    ok(box.lbState.index === 1, "장 넘김: 같은 게시물 안에서 다음 장");
    box.stepLightbox(1);
    ok(box.lbState.index === 2, "장 넘김: 마지막 장에서 다음 게시물 첫 장으로 이어진다");
    box.lbState.index = 3;
    box.stepLightbox(1);
    ok(box.lbState.index === 0, "장 넘김: 끝에서 처음으로 감는다");
    box.stepLightbox(-1);
    ok(box.lbState.index === 3, "장 넘김: 뒤로도 경계를 넘는다");
  })();

  // ④ 게시물 이동 -----------------------------------------------------------
  (function () {
    const box = album(harness());
    box.stepLightboxGroup(1);
    ok(box.lbState.index === 2, "게시물 이동: 두 장짜리를 통째로 건너뛴다");
    box.stepLightboxGroup(1);
    ok(box.lbState.index === 3, "게시물 이동: 다음 게시물 첫 장");
    box.stepLightboxGroup(1);
    ok(box.lbState.index === 0, "게시물 이동: 끝에서 처음 게시물로 감는다");
    box.stepLightboxGroup(-1);
    ok(box.lbState.index === 3, "게시물 이동: 뒤로도 한 게시물씩");

    const single = harness();
    single.lbState.items = ["a", "b"].map(function (src) {
      return single.lbItem({ src: src });
    });
    single.lbState.index = 0;
    single.stepLightboxGroup(1);
    ok(single.lbState.index === 0, "게시물 이동: 묶음이 하나면 아무 일도 하지 않는다");
  })();

  // ⑤ 지연 펼침 -------------------------------------------------------------
  {
    const box = album(harness());
    box.lbState.index = 2;
    box.lbState.expand = function (item) {
      ok(item.ref && String(item.ref.postId) === "2", "펼침: 원본 항목을 그대로 넘겨준다");
      return Promise.resolve([
        { src: "/b1.jpg" },
        { src: "/b2.jpg" },
        { src: "/b3.jpg" }
      ]);
    };
    const changed = await box.lbExpandCurrent(false);
    ok(changed === true, "펼침: 교체가 일어난다");
    ok(box.lbState.items.length === 6, "펼침: 제자리에 세 장이 끼워진다");
    ok(box.lbState.index === 2, "펼침: 첫 장에서 시작한다");
    ok(box.lbState.items[2].src === "/b1.jpg", "펼침: 첫 장이 그 자리에 온다");
    ok(box.lbState.items[2].more === false, "펼침: 펼친 항목은 more 가 꺼진다");
    ok(box.lbGroups().length === 3, "펼침: 묶음 수는 그대로");
    ok(
      box.lbGroupAt(2).group.end === 4,
      "펼침: 펼친 세 장이 한 묶음으로 이어진다"
    );

    const back = album(harness());
    back.lbState.index = 2;
    back.lbState.expand = function () {
      return Promise.resolve([{ src: "/b1.jpg" }, { src: "/b2.jpg" }, { src: "/b3.jpg" }]);
    };
    await back.lbExpandCurrent(true);
    ok(back.lbState.index === 4, "펼침: 뒤로 넘어왔으면 마지막 장에서 시작한다");

    const broken = album(harness());
    broken.lbState.index = 2;
    broken.lbState.expand = function () {
      return Promise.resolve([]);
    };
    const again = await broken.lbExpandCurrent(false);
    ok(again === false, "펼침: 목록을 못 받으면 실패로 끝난다");
    ok(broken.lbState.items[2].more === false, "펼침: 실패한 묶음은 다시 시도하지 않는다");
    ok(broken.lbState.items.length === 4, "펼침: 실패해도 목록은 그대로");

    const noExpand = album(harness());
    noExpand.lbState.index = 2;
    ok((await noExpand.lbExpandCurrent(false)) === false, "펼침: expand 가 없으면 아무 일도 없다");

    const plain = album(harness());
    plain.lbState.index = 0;
    plain.lbState.expand = function () {
      return Promise.resolve([{ src: "/nope.jpg" }]);
    };
    ok((await plain.lbExpandCurrent(false)) === false, "펼침: 이미 펼친 묶음은 건드리지 않는다");
  }

  if (failures.length) {
    console.log("\n" + failures.length + " failed / " + passed + " passed");
    process.exit(1);
  }
  console.log("\n" + passed + " passed");
})();
