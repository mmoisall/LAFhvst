/* 추천 페이지의 원격(페어링) 인증 검증 — frontend/js/api.js 스텁 하네스.
 *
 * 증상: 폰(원격)에서 `/recommend` 를 열면 "색인 데이터를 불러오는 중…" 에서 멈추고
 *       아무 데이터도 나오지 않는다. 추천 페이지가 독립 문서라 기기 토큰을 붙이는
 *       공용 클라이언트를 로드하지 않았고, 자체 fetch 로 401 을 받고 있었다.
 *
 * 검증: ① 추천 API 요청에 `Authorization: Bearer <기기 토큰>` 이 붙는다
 *       ② 썸네일 같은 바이너리도 같은 인증 경로로 받아온다(`<img src>` 는 헤더를 못 붙인다)
 *       ③ 401 이면 토큰을 지우고 페어링 화면으로 보낸다(페어링 인식)
 *       ④ E2E 페어링(v2)에서도 봉투 경로로 같은 동작을 한다
 *
 * 실행: node tests/recommend_auth.test.js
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
  pathname: "/recommend",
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

function jsonResponse(status, payload) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status: status,
    statusText: "status " + status,
    headers: { get: (name) => (name.toLowerCase() === "content-type" ? "application/json" : null) },
    json: () => Promise.resolve(payload),
    text: () => Promise.resolve(JSON.stringify(payload))
  });
}

function imageResponse(bytes) {
  return Promise.resolve({
    ok: true,
    status: 200,
    statusText: "OK",
    headers: { get: (name) => (name.toLowerCase() === "content-type" ? "image/jpeg" : null) },
    blob: () => Promise.resolve(new Blob([bytes], { type: "image/jpeg" }))
  });
}

require(path.join(REPO, "frontend", "js", "api.js"));
const API = globalThis.API;

async function bearerScenario() {
  // ① 추천 API — 기기 토큰 첨부
  responder = () => jsonResponse(200, { recent: [{ id: 1 }], stats: {} });
  const data = await API.request("/api/recommendations?days=30&limit=48");
  ok(fetchCalls.length === 1, "추천 API 1회 호출");
  ok(fetchCalls[0].url.indexOf("/api/recommendations") >= 0, "추천 경로 사용: " + fetchCalls[0].url);
  ok(
    fetchCalls[0].headers.Authorization === "Bearer device-token-123456",
    "추천 API 에 Bearer 토큰 첨부: " + fetchCalls[0].headers.Authorization
  );
  ok(data && data.recent && data.recent.length === 1, "응답 JSON 파싱");

  // ② 썸네일 — 바이너리도 인증 경로
  responder = () => imageResponse(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]));
  const blob = await API.requestBlob("/api/posts/7/thumbnail");
  ok(fetchCalls.length === 2, "썸네일 요청 1회");
  ok(
    fetchCalls[1].headers.Authorization === "Bearer device-token-123456",
    "썸네일에도 Bearer 토큰 첨부: " + fetchCalls[1].headers.Authorization
  );
  ok(blob && blob.type === "image/jpeg", "이미지 Blob 반환: " + (blob && blob.type));
  ok(blob && blob.size === 4, "바이트 보존: " + (blob && blob.size));

  // ③ 401 — 회수/만료된 기기는 페어링 화면으로
  responder = () => jsonResponse(401, { detail: "기기 인증이 필요합니다." });
  let message = "";
  try {
    await API.request("/api/recommendations");
  } catch (error) {
    message = String(error && error.message);
  }
  ok(message.indexOf("인증") >= 0, "401 이유 표시: " + message);
  ok(!store.lafDeviceToken, "401 이면 기기 토큰을 지운다");
  ok(
    /\/pair\.html\?reason=expired$/.test(globalThis.__redirected || ""),
    "401 이면 페어링 화면으로 이동: " + globalThis.__redirected
  );
}

async function e2eScenario() {
  // E2E 페어링(v2): 봉투(`/api/e2e`)로 나가고 응답은 복호화된 상태로 온다.
  store.lafDeviceToken = "device-token-123456";
  store.lafE2EDeviceId = "3";
  store.lafE2EAppPublic = "app-public-key";
  delete globalThis.__redirected;

  const envelopes = [];
  window.E2E = {
    supported: () => true,
    configured: () => true,
    configure: () => {},
    reset: () => {},
    request: (options) => {
      envelopes.push(options);
      return Promise.resolve({
        status: 200,
        headers: { "content-type": "image/jpeg" },
        body: new Uint8Array([9, 9, 9])
      });
    }
  };

  const before = fetchCalls.length;
  const blob = await API.requestBlob("/api/posts/9/thumbnail?full=0");
  ok(envelopes.length === 1, "E2E 봉투 1회: " + envelopes.length);
  ok(envelopes[0].path === "/api/posts/9/thumbnail", "E2E 경로에서 쿼리를 분리: " + envelopes[0].path);
  ok(envelopes[0].query === "full=0", "E2E 쿼리 전달: " + envelopes[0].query);
  ok(fetchCalls.length === before, "E2E 활성 시 평문 fetch 를 쓰지 않는다");
  ok(blob && blob.size === 3, "E2E 바이너리 복원: " + (blob && blob.size));

  window.E2E.request = () =>
    Promise.resolve({ status: 401, headers: {}, body: new Uint8Array() });
  let message = "";
  try {
    await API.requestBlob("/api/posts/9/thumbnail");
  } catch (error) {
    message = String(error && error.message);
  }
  ok(message.indexOf("인증") >= 0, "E2E 401 이유 표시: " + message);
  ok(
    /\/pair\.html\?reason=expired$/.test(globalThis.__redirected || ""),
    "E2E 401 이면 페어링 화면으로 이동: " + globalThis.__redirected
  );
}

async function scenario() {
  await bearerScenario();
  await e2eScenario();
  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
