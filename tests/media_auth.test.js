/* 인증된 이미지 로딩 검증 — frontend/js/api.js 헬퍼 하네스.
 *
 * 증상: 원격(페어링) 접속에서 DB 썸네일·라이트박스·인기 카드 이미지가 뜨지 않는다.
 *       `<img src>` 는 Authorization 헤더를 붙일 수 없어 API 이미지가 401 이 되기 때문이다.
 *
 * 검증: ① 기기 토큰이 있으면 attachImage 가 Bearer 로 바이트를 받아 objectURL 을 물린다
 *       ② 같은 경로는 캐시를 재사용한다(왕복 1회)
 *       ③ 데스크톱(토큰 없음)은 예전처럼 src 를 그대로 쓴다(추가 왕복 없음)
 *       ④ 실패하면 원래 경로로 폴백해 화면이 깨지지 않는다
 *       ⑤ attachImages(root) 는 data-media-path 를 가진 <img> 만 채운다
 *
 * 실행: node tests/media_auth.test.js
 */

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

// --- 브라우저 스텁 ---------------------------------------------------------
const store = { lafDeviceToken: "device-token-123456" };
globalThis.window = globalThis;
globalThis.location = {
  origin: "http://laf.test",
  pathname: "/",
  replace: (url) => {
    globalThis.__redirected = url;
  }
};
globalThis.localStorage = {
  getItem: (key) => (Object.prototype.hasOwnProperty.call(store, key) ? store[key] : null),
  setItem: (key, value) => {
    store[key] = String(value);
  },
  removeItem: (key) => {
    delete store[key];
  }
};

let fetchCalls = [];
let responder = null;

globalThis.fetch = (url, options) => {
  fetchCalls.push({ url: String(url), headers: (options && options.headers) || {} });
  return responder(fetchCalls.length, options);
};

function imageResponse(bytes) {
  return Promise.resolve({
    ok: true,
    status: 200,
    statusText: "OK",
    headers: { get: (name) => (name.toLowerCase() === "content-type" ? "image/jpeg" : null) },
    blob: () => Promise.resolve(new Blob([bytes], { type: "image/jpeg" }))
  });
}

function unauthorizedResponse() {
  return Promise.resolve({
    ok: false,
    status: 401,
    statusText: "Unauthorized",
    headers: { get: () => "application/json" },
    blob: () => Promise.resolve(new Blob([], { type: "application/json" }))
  });
}

function makeImg(mediaPath) {
  return {
    src: "",
    getAttribute: (name) => (name === "data-media-path" ? mediaPath : null)
  };
}

require(path.join(REPO, "frontend", "js", "api.js"));
const API = globalThis.API;

function wait() {
  return new Promise((resolve) => setTimeout(resolve, 20));
}

async function remoteScenario() {
  store.lafDeviceToken = "device-token-123456";
  ok(API.mediaNeedsAuth() === true, "기기 토큰이 있으면 인증 로딩이 필요하다");

  fetchCalls = [];
  responder = () => imageResponse(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]));
  const thumb = makeImg("/api/sources/3/images/0?v=123");
  API.attachImage(thumb);
  await wait();
  ok(fetchCalls.length === 1, "썸네일 1회 요청: " + fetchCalls.length);
  ok(
    fetchCalls[0].headers.Authorization === "Bearer device-token-123456",
    "썸네일에 Bearer 토큰 첨부: " + fetchCalls[0].headers.Authorization
  );
  ok(/^blob:/.test(thumb.src), "objectURL 로 물린다: " + thumb.src);

  // ② 같은 경로는 캐시 재사용
  const again = makeImg("/api/sources/3/images/0?v=123");
  API.attachImage(again);
  await wait();
  ok(fetchCalls.length === 1, "같은 경로는 재요청하지 않는다: " + fetchCalls.length);
  ok(again.src === thumb.src, "캐시된 objectURL 재사용");

  // ⑤ attachImages — data-media-path 를 가진 이미지만 채운다
  const attached = [makeImg("/api/sources/5/thumbnail"), makeImg("")];
  API.attachImages({
    querySelectorAll: () => attached.filter((img) => img.getAttribute("data-media-path"))
  });
  await wait();
  ok(fetchCalls.length === 2, "인기 카드 썸네일 요청 1회 추가: " + fetchCalls.length);
  ok(/^blob:/.test(attached[0].src), "data-media-path 이미지가 채워진다: " + attached[0].src);
  ok(attached[1].src === "", "경로가 없는 <img> 는 건드리지 않는다");
}

async function localScenario() {
  // ③ 데스크톱(loopback) — 토큰이 없어 예전처럼 src 를 그대로 쓴다
  store.lafDeviceToken = "";
  fetchCalls = [];
  responder = () => imageResponse(new Uint8Array([1]));
  ok(API.mediaNeedsAuth() === false, "토큰이 없으면 인증 로딩이 필요 없다");
  const thumb = makeImg("/api/sources/3/images/0?v=123");
  API.attachImage(thumb);
  await wait();
  ok(fetchCalls.length === 0, "데스크톱은 추가 요청이 없다: " + fetchCalls.length);
  ok(thumb.src === "/api/sources/3/images/0?v=123", "src 를 그대로 쓴다: " + thumb.src);
}

async function failureScenario() {
  // ④ 실패는 조용히 원래 경로로 폴백한다(401 이면 페어링 화면 이동은 공용 클라이언트가 처리)
  store.lafDeviceToken = "device-token-123456";
  fetchCalls = [];
  responder = () => unauthorizedResponse();
  delete globalThis.__redirected;
  const thumb = makeImg("/api/sources/9/images/0");
  API.attachImage(thumb);
  await wait();
  ok(fetchCalls.length === 1, "실패 경로도 요청은 1회: " + fetchCalls.length);
  ok(thumb.src === "/api/sources/9/images/0", "실패하면 원래 경로로 폴백: " + thumb.src);
  ok(!store.lafDeviceToken, "401 이면 기기 토큰을 지운다");
  ok(
    /\/pair\.html\?reason=expired$/.test(globalThis.__redirected || ""),
    "401 이면 페어링 화면으로 이동: " + globalThis.__redirected
  );

  // 해제 후에는 캐시가 비어 다음 부착이 다시 요청한다
  store.lafDeviceToken = "device-token-123456";
  API.releaseImages();
  fetchCalls = [];
  responder = () => imageResponse(new Uint8Array([0xff]));
  const refreshed = makeImg("/api/sources/3/images/0?v=123");
  API.attachImage(refreshed);
  await wait();
  ok(fetchCalls.length === 1, "releaseImages 후에는 다시 받는다: " + fetchCalls.length);
}

async function scenario() {
  await remoteScenario();
  await localScenario();
  await failureScenario();
  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
