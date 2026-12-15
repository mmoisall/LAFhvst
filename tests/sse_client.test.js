/* SSE 클라이언트(frontend/js/api.js 의 openEventStream) 검증 — fetch/ReadableStream 스텁.
 *
 * 검증: ① 첫 연결에 기기 토큰(Bearer)을 붙인다
 *       ② `id:` 를 기억했다가 재연결 시 `Last-Event-ID` 로 보낸다(중복/유실 방지)
 *       ③ 401(기기 회수·만료)에서는 재시도를 멈추고 페어링 화면으로 보낸다
 *
 * 실행: node tests/sse_client.test.js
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
  origin: "http://relay.test",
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

const timers = [];
globalThis.setTimeout = (fn, ms) => {
  timers.push({ fn: fn, ms: ms });
  return timers.length;
};
globalThis.clearTimeout = () => {};

function flushTimers() {
  const due = timers.splice(0, timers.length);
  due.forEach((entry) => entry.fn());
}

async function tick(times) {
  for (let i = 0; i < (times || 4); i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

function streamOf(chunks) {
  return new ReadableStream({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(new TextEncoder().encode(chunk)));
      controller.close();
    }
  });
}

// --- fetch 스텁 -----------------------------------------------------------
let fetchCalls = [];
let responder = null;

globalThis.fetch = (url, options) => {
  fetchCalls.push({ url: String(url), headers: (options && options.headers) || {} });
  return responder(fetchCalls.length, options);
};

require(path.join(REPO, "frontend", "js", "api.js"));
const API = globalThis.API;

async function scenario() {
  // ① 첫 연결: 토큰 → ② id 기억 → 재연결 헤더
  const events = [];
  responder = (call) => {
    if (call === 1) {
      return Promise.resolve({
        ok: true,
        status: 200,
        body: streamOf(['id: 5\nevent: watcher\ndata: {"seq":5,"message":"첫 이벤트"}\n\n'])
      });
    }
    return new Promise(() => {}); // 이후 연결은 열린 채 유지
  };

  const stream = API.openEventStream({
    onEvent: (name, data) => events.push({ name: name, data: data })
  });

  await tick(8);
  ok(fetchCalls.length === 1, "첫 연결 1회: " + fetchCalls.length);
  ok(fetchCalls[0].url.indexOf("/api/events") >= 0, "이벤트 경로 사용: " + fetchCalls[0].url);
  ok(fetchCalls[0].headers.Authorization === "Bearer device-token-123456",
     "Bearer 토큰 첨부: " + fetchCalls[0].headers.Authorization);
  ok(events.length === 1 && events[0].name === "watcher", "watcher 이벤트 수신: " + events.length);
  ok(events[0].data && events[0].data.seq === 5, "이벤트 페이로드 파싱");
  ok(!fetchCalls[0].headers["Last-Event-ID"], "첫 연결에는 Last-Event-ID 없음");

  // 스트림이 끝나면 재연결 예약 → 실행하면 id:5 가 헤더로 전달된다.
  ok(timers.length >= 1, "끊기면 재연결을 예약한다");
  flushTimers();
  await tick(4);
  ok(fetchCalls.length === 2, "재연결 1회: " + fetchCalls.length);
  ok(fetchCalls[1].headers["Last-Event-ID"] === "5",
     "재연결에 Last-Event-ID 전달: " + fetchCalls[1].headers["Last-Event-ID"]);

  stream.close();

  // ③ 401 → 토큰 삭제 + 페어링 이동 + 재시도 없음
  store.lafDeviceToken = "revoked-token";
  globalThis.__redirected = "";
  timers.length = 0;
  fetchCalls = [];
  responder = () =>
    Promise.resolve({ ok: false, status: 401, body: null });

  let errorMessage = "";
  const revoked = API.openEventStream({
    onEvent: () => {},
    onError: (error) => {
      errorMessage = error && error.message ? error.message : "error";
    }
  });
  await tick(6);
  ok(!store.lafDeviceToken, "401 이면 기기 토큰을 지운다");
  ok(/\/pair\.html\?reason=expired$/.test(globalThis.__redirected || ""),
     "401 이면 페어링 화면으로 이동: " + globalThis.__redirected);
  ok(errorMessage.indexOf("인증") >= 0, "401 이유 표시: " + errorMessage);

  flushTimers();
  await tick(4);
  ok(fetchCalls.length === 1, "401 이후 재시도 없음: " + fetchCalls.length);
  revoked.close();

  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}
scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
