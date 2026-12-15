/* 앱 base 경로 해석 검증 — 릴레이 서브패스(`/h/<host_id>/`) 배포에서 API 경로가 맞는지.
 *
 * 배경: `frontend/js/api.js` 가 `window.location.origin` 만 쓰면, 릴레이로 접속한 폰은
 * `/api/...` 를 릴레이 루트로 보내 404 를 받는다(릴레이 라우트는 `/h/<host_id>/...` 뿐).
 * 그래서 base 를 **자기 스크립트 위치**에서 역산한다.
 *
 * 검증: ① 서브패스에서 base 역산 ② API 요청 URL 프리픽스 ③ 401 → 서브패스 페어링 화면
 *       ④ 루트(loopback/LAN) 배포는 기존과 동일 ⑤ 스크립트 정보가 없으면 origin 폴백
 *
 * 실행: node tests/base_path.test.js
 */

const path = require("path");

const REPO = path.resolve(__dirname, "..");
const API_JS = path.join(REPO, "frontend", "js", "api.js");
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

function freshApi(scriptSrc, pathname) {
  delete require.cache[require.resolve(API_JS)];
  globalThis.window = globalThis;
  globalThis.document = { currentScript: scriptSrc ? { src: scriptSrc } : null };
  globalThis.location = {
    origin: "https://relay.example.com",
    pathname: pathname || "/",
    replace: (url) => {
      globalThis.__redirected = url;
    }
  };
  const store = {};
  globalThis.localStorage = {
    getItem: (key) => (Object.prototype.hasOwnProperty.call(store, key) ? store[key] : null),
    setItem: (key, value) => {
      store[key] = String(value);
    },
    removeItem: (key) => {
      delete store[key];
    }
  };
  globalThis.__store = store;
  globalThis.fetchCalls = [];
  globalThis.fetch = (url) => {
    globalThis.fetchCalls.push(String(url));
    return Promise.resolve({
      ok: false,
      status: 401,
      headers: { get: () => "application/json" },
      json: () => Promise.resolve({ detail: "기기 인증이 필요합니다." }),
      text: () => Promise.resolve("")
    });
  };
  require(API_JS);
  return globalThis.API;
}

async function tick() {
  for (let i = 0; i < 6; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

async function scenario() {
  // ① 서브패스 배포(릴레이): 스크립트 URL 이 https://relay/h/HOST/js/api.js
  const host = "HOST1234567890abcdef";
  let api = freshApi("https://relay.example.com/h/" + host + "/js/api.js?v=64", "/h/" + host + "/");
  ok(api.baseUrl === "https://relay.example.com/h/" + host,
     "서브패스 base 역산: " + api.baseUrl);

  // ② 요청 URL 에 프리픽스가 붙는다
  await api.getVersion().catch(() => {});
  ok(globalThis.fetchCalls.length === 1, "요청 1회: " + globalThis.fetchCalls.length);
  ok(globalThis.fetchCalls[0] === "https://relay.example.com/h/" + host + "/api/version",
     "API 경로 프리픽스: " + globalThis.fetchCalls[0]);

  // ③ 401 → 서브패스의 페어링 화면으로 이동(릴레이 루트가 아니라)
  ok(globalThis.__redirected === "https://relay.example.com/h/" + host + "/pair.html?reason=expired",
     "401 리다이렉트: " + globalThis.__redirected);

  // QR/이미지 URL 도 같은 base 를 쓴다
  ok(api.remoteQrUrl(1700000000) ===
     "https://relay.example.com/h/" + host + "/api/remote/qr.png?e=1700000000",
     "QR URL 프리픽스: " + api.remoteQrUrl(1700000000));

  // ④ 루트 배포(데스크톱 loopback / LAN 직결)는 기존과 동일
  api = freshApi("http://127.0.0.1:17363/js/api.js?v=64", "/");
  ok(api.baseUrl === "http://127.0.0.1:17363", "루트 base: " + api.baseUrl);
  await api.getVersion().catch(() => {});
  ok(globalThis.fetchCalls[0] === "http://127.0.0.1:17363/api/version",
     "루트 API 경로: " + globalThis.fetchCalls[0]);
  ok(globalThis.__redirected === "http://127.0.0.1:17363/pair.html?reason=expired",
     "루트 401 리다이렉트: " + globalThis.__redirected);

  // ⑤ 스크립트 정보가 없으면 origin 으로 폴백한다(구형 브라우저·비표준 로더)
  api = freshApi(null, "/");
  ok(api.baseUrl === "https://relay.example.com", "origin 폴백: " + api.baseUrl);

  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
