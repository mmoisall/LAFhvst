/* 페어링 페이지 붙여넣기 등록 흐름 테스트 — frontend/pair.html 의 인라인 스크립트를
 * DOM/fetch 스텁으로 실행해 "외부망에서 링크 붙여넣기 → 등록 → 제어 화면 이동"을 검증한다.
 *
 * 실행: node tests/pair_paste.test.js
 */

const fs = require("fs");
const path = require("path");

const REPO = path.resolve(__dirname, "..");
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

const TOKEN = "IEMVil1LdfsRwg-kanmr7he7WpkE5iy4WV0K-a14Zk4";
const DEVICE_TOKEN = "device-token-abcdefghijklmnop";

// --- DOM 스텁 --------------------------------------------------------------
function makeEl(id) {
  return {
    id,
    textContent: "",
    value: "",
    className: "",
    innerHTML: "",
    classList: {
      _set: new Set(),
      add(n) { this._set.add(n); },
      remove(n) { this._set.delete(n); },
      contains(n) { return this._set.has(n); }
    },
    addEventListener(name, handler) { this["on" + name] = handler; },
    focus() {}
  };
}

const el = {
  pairStatus: makeEl("pairStatus"),
  pairGoBtn: makeEl("pairGoBtn"),
  pairHint: makeEl("pairHint"),
  pairPaste: makeEl("pairPaste"),
  pairLinkInput: makeEl("pairLinkInput"),
  pairPasteBtn: makeEl("pairPasteBtn")
};
el.pairPaste.classList.add("hidden");
el.pairGoBtn.classList.add("hidden");

globalThis.document = { getElementById: (id) => el[id] || null };
globalThis.window = globalThis;
globalThis.location = { hash: "", pathname: "/pair.html", replace: (url) => { globalThis.__redirected = url; } };
globalThis.history = { replaceState: () => {} };

const store = {};
globalThis.localStorage = {
  getItem: (k) => (Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: (k) => { delete store[k]; }
};
globalThis.setTimeout = (fn) => { try { fn(); } catch (e) {} return 1; };
globalThis.confirm = () => true;

// E2E 는 비활성(평문 http 외부망과 동일한 조건) → v1 페어링 경로를 탄다.
globalThis.E2E = { supported: () => false };

// fetch 스텁: /api/pair/claim 응답을 시나리오에 따라 바꾼다.
let claimCalls = [];
let claimResult = { status: 200, body: { ok: true, device_token: DEVICE_TOKEN, device: { name: "폰" } } };
globalThis.fetch = (url, options) => {
  const body = options && options.body ? JSON.parse(options.body) : {};
  if (String(url).indexOf("/api/pair/claim") >= 0) {
    claimCalls.push({ url: String(url), body });
    return Promise.resolve({
      ok: claimResult.status >= 200 && claimResult.status < 300,
      status: claimResult.status,
      json: () => Promise.resolve(claimResult.body)
    });
  }
  return Promise.reject(new Error("unexpected fetch " + url));
};

// --- pair.html 인라인 스크립트 실행 ----------------------------------------
const html = fs.readFileSync(path.join(REPO, "frontend", "pair.html"), "utf8");
const inline = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
const mainScript = inline.find((code) => code.indexOf("pairStatus") >= 0 && code.indexOf("claimV1") >= 0);
if (!mainScript) {
  console.error("pair.html 에서 페어링 스크립트를 찾지 못했습니다");
  process.exit(1);
}
globalThis.PairingLink = require(path.join(REPO, "frontend", "js", "pairing.js"));

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

async function scenario() {
  // 1) 토큰 없는 외부망 첫 접속 → 붙여넣기 UI 노출
  new Function(mainScript)();
  await flush();
  ok(el.pairPaste.classList.contains("hidden") === false, "붙여넣기 UI 노출");
  ok(el.pairStatus.textContent.indexOf("등록되지 않았습니다") >= 0, "안내 문구: " + el.pairStatus.textContent.split("\n")[0]);

  // 2) 잘못된 값 → 등록 시도하지 않고 이유 표시
  el.pairLinkInput.value = "아무 문자열";
  el.pairPasteBtn.onclick();
  await flush();
  ok(claimCalls.length === 0, "잘못된 입력은 등록 요청 없음");
  ok(el.pairStatus.textContent.indexOf("인식하지 못했") >= 0, "잘못된 입력 안내");

  // 3) 실제 링크 붙여넣기 → 등록 → 토큰 저장 → 이동
  el.pairLinkInput.value = "http://hun17361.ddns.net:17363/pair.html#t=" + TOKEN + "&n=LAFhvst&e=1791715401";
  el.pairPasteBtn.onclick();
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(claimCalls.length === 1, "등록 요청 1회: " + claimCalls.length);
  ok(claimCalls[0].body.t === TOKEN, "요청에 토큰 포함");
  ok(claimCalls[0].body.name === "LAFhvst", "요청에 서버 이름 포함");
  ok(store.lafDeviceToken === DEVICE_TOKEN, "기기 토큰 저장: " + store.lafDeviceToken);
  ok(globalThis.__redirected === "/", "제어 화면으로 이동: " + globalThis.__redirected);
  ok(el.pairStatus.className.indexOf("ok") >= 0, "완료 상태 표시");

  // 4) 실패(만료) → 다시 붙여넣을 수 있게 복구
  store.lafDeviceToken = "";
  delete store.lafDeviceToken;
  claimCalls = [];
  claimResult = { status: 401, body: { detail: "페어링 토큰이 유효하지 않거나 만료되었습니다." } };
  el.pairLinkInput.value = "http://host/pair.html#t=" + TOKEN;
  el.pairPasteBtn.onclick();
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(el.pairStatus.className.indexOf("error") >= 0, "실패 상태 표시");
  ok(el.pairStatus.textContent.indexOf("만료") >= 0, "실패 이유 노출: " + el.pairStatus.textContent.split("\n")[0]);
  ok(el.pairPaste.classList.contains("hidden") === false, "실패 후 붙여넣기 UI 복귀");

  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
