/* 직접 페어링 링크(/browse#t=... 또는 /browse?t=...) 가 api.js 를 로드한 페이지에
 * 들어왔을 때 표준 pair.html 흐름으로 넘어가는지 검증한다.
 *
 * 배경: /browse 는 독립 문서라 pair.html 흐름을 타지 않는다. 예전에는 api.js 의 401 이
 * pair.html?reason=expired 로만 보내 t/pk 파라미터를 잃었다.
 *
 * 검증: ① 해시 형태 → 서브패스 base 유지 + t/pk/n/e/v 전달
 *       ② 쿼리 형태 → pair.html 이 해시의 t 만 읽으므로 해시 형태로 변환
 *       ③ 일반 해시 라우트(#/db/...)·일반 쿼리(site=)는 페어링 링크가 아님
 *       ④ 페어링 링크 없는 401 은 기존 ?reason=expired 유지
 *       ⑤ pair.html 에서는 리다이렉트하지 않음(루프 방지)
 *       ⑥ 로드 후 해시만 바뀐 경우(재로드 없이 #t=... 붙여 Enter) 401 에서 페어링 파라미터 우선
 *
 * 실행: node tests/pairing_redirect.test.js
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

const HOST = "HOST1234567890abcdef";
const TOKEN = "IEMVil1LdfsRwg-kanmr7he7WpkE5iy4WV0K-a14Zk4";
const APP_KEY = "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEpzGVLZp0itqeIo8Bzvv09EHkdzgOsWz7hK2v4jwc9_7f9xvZkmFhN4it1xaM8BQ4X7WAvJUgzc8orJGqvnwM5A";

function freshApi(scriptSrc, locationProps) {
  delete require.cache[require.resolve(API_JS)];
  globalThis.window = globalThis;
  globalThis.document = { currentScript: scriptSrc ? { src: scriptSrc } : null };
  globalThis.location = Object.assign({
    origin: "https://relay.example.com",
    pathname: "/",
    hash: "",
    search: "",
    replace: (url) => {
      globalThis.__redirected = url;
    }
  }, locationProps || {});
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
  globalThis.__redirected = undefined;
  require(API_JS);
  return globalThis.API;
}

async function tick() {
  for (let i = 0; i < 6; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

async function scenario() {
  // ① 릴레이 서브패스 + 해시 형태: base 와 모든 페어링 필드가 유지되어야 한다
  let api = freshApi("https://relay.example.com/h/" + HOST + "/js/api.js?v=104", {
    pathname: "/h/" + HOST + "/browse",
    hash: "#t=" + TOKEN + "&pk=" + APP_KEY + "&n=LAFhvst&e=1791715401&v=2"
  });
  ok(globalThis.__redirected ===
     "https://relay.example.com/h/" + HOST + "/pair.html#t=" + TOKEN +
     "&pk=" + APP_KEY + "&n=LAFhvst&e=1791715401&v=2",
     "해시 형태 → 서브패스 pair.html#... 로 이동: " + globalThis.__redirected);

  // ② 루트 배포 + 쿼리 형태: pair.html 은 해시의 t 만 읽으므로 해시 형태로 변환
  api = freshApi("http://127.0.0.1:17363/js/api.js?v=104", {
    pathname: "/browse",
    origin: "http://127.0.0.1:17363",
    search: "?t=" + TOKEN + "&pk=" + APP_KEY
  });
  ok(globalThis.__redirected === "http://127.0.0.1:17363/pair.html#t=" + TOKEN + "&pk=" + APP_KEY,
     "쿼리 형태 → 해시 형태로 변환: " + globalThis.__redirected);

  // ③ 일반 앱 해시 라우트·쿼리는 페어링 링크가 아니어야 한다(로드 시 리다이렉트 없음)
  api = freshApi("http://127.0.0.1:17363/js/api.js?v=104", {
    pathname: "/",
    origin: "http://127.0.0.1:17363",
    hash: "#/db/123",
    search: "?site=dcinside"
  });
  ok(globalThis.__redirected === undefined, "#/db/123·?site= 는 리다이렉트하지 않음");
  // 그 상태에서 401 이 나면 기존 ?reason=expired 동작이 그대로여야 한다
  await api.getVersion().catch(() => {});
  await tick();
  ok(globalThis.__redirected === "http://127.0.0.1:17363/pair.html?reason=expired",
     "페어링 링크 없는 401 → 기존 ?reason=expired 유지: " + globalThis.__redirected);

  // ④ 토큰 패턴에 맞지 않는 짧은 t 는 페어링 링크가 아니다
  api = freshApi("http://127.0.0.1:17363/js/api.js?v=104", {
    pathname: "/browse",
    origin: "http://127.0.0.1:17363",
    hash: "#t=short"
  });
  ok(globalThis.__redirected === undefined, "#t=short (토큰 패턴 불일치) 는 무시");

  // ⑤ 이미 pair.html 이면 리다이렉트하지 않는다(무한 루프 방지)
  api = freshApi("http://127.0.0.1:17363/js/api.js?v=104", {
    pathname: "/pair.html",
    origin: "http://127.0.0.1:17363",
    hash: "#t=" + TOKEN
  });
  ok(globalThis.__redirected === undefined, "pair.html 에서는 리다이렉트하지 않음(루프 방지)");

  // ⑥ 로드 후 해시만 바뀐 경우(페이지 재로드 없이 주소창 #t=... 붙여 Enter):
  //    401 시점에 페어링 파라미터를 reason=expired 보다 우선한다
  api = freshApi("http://127.0.0.1:17363/js/api.js?v=104", {
    pathname: "/browse",
    origin: "http://127.0.0.1:17363"
  });
  ok(globalThis.__redirected === undefined, "페어링 파라미터 없는 로드에서는 리다이렉트 없음");
  globalThis.location.hash = "#t=" + TOKEN + "&pk=" + APP_KEY;
  await api.getVersion().catch(() => {});
  await tick();
  ok(globalThis.__redirected === "http://127.0.0.1:17363/pair.html#t=" + TOKEN + "&pk=" + APP_KEY,
     "해시만 바뀐 상태의 401 → 페어링 파라미터 우선: " + globalThis.__redirected);

  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
