/* 서비스 워커 오프라인 셸 검증 — frontend/sw.js 를 CacheStorage/fetch 스텁 위에서 실행한다.
 *
 * 배경: 탐색(navigation)이 실패하면 무조건 `index.html` 로 폴백하던 구현은, 설치된 앱을
 * **페어링 화면**(`pair.html`)으로 열었을 때 대시보드를 보여줬다(안내가 사라짐).
 *
 * 검증: ① 온라인 탐색은 네트워크 응답을 그대로 쓴다
 *       ② 오프라인 탐색은 요청한 페이지(pair.html)를 캐시에서 돌려준다
 *       ③ 스코프 루트(`/h/<host_id>/`) 탐색은 루트 셸로 폴백한다
 *       ④ 캐시에 없는 페이지는 index.html 로 폴백한다(완전한 빈 화면 방지)
 *       ⑤ 셸 자산은 스코프 상대 URL 로 프리캐시된다(서브패스 배포)
 *
 * 실행: node tests/sw_offline.test.js
 */

const fs = require("fs");
const path = require("path");

const REPO = path.resolve(__dirname, "..");
const SW = path.join(REPO, "frontend", "sw.js");
const SCOPE = "https://relay.example.com/h/HOST1234567890abcdef/";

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

// --- CacheStorage 스텁 ------------------------------------------------------
function makeCache(name) {
  const entries = new Map();
  return {
    name,
    entries,
    add(request) {
      const url = typeof request === "string" ? request : request.url;
      entries.set(url, new Response("shell:" + new URL(url).pathname));
      return Promise.resolve();
    },
    put(request, response) {
      const url = typeof request === "string" ? request : request.url;
      entries.set(url, response);
      return Promise.resolve();
    },
    match(request) {
      const url = typeof request === "string" ? request : request.url;
      const hit = entries.get(url);
      // 실제 CacheStorage 처럼 매번 새 응답을 준다(같은 본문을 두 번 읽을 수 있도록).
      return Promise.resolve(hit ? hit.clone() : undefined);
    },
    keys() {
      return Promise.resolve(Array.from(entries.keys()));
    },
    delete(request) {
      const url = typeof request === "string" ? request : request.url;
      return Promise.resolve(entries.delete(url));
    }
  };
}

const cacheStorage = new Map();

globalThis.caches = {
  open(name) {
    if (!cacheStorage.has(name)) {
      cacheStorage.set(name, makeCache(name));
    }
    return Promise.resolve(cacheStorage.get(name));
  },
  match(request) {
    const url = typeof request === "string" ? request : request.url;
    const names = Array.from(cacheStorage.keys());
    const next = (index) => {
      if (index >= names.length) {
        return Promise.resolve(undefined);
      }
      return cacheStorage.get(names[index]).match(request).then((hit) => {
        return hit || next(index + 1);
      });
    };
    return next(0);
  },
  keys() {
    return Promise.resolve(Array.from(cacheStorage.keys()));
  },
  delete(name) {
    return Promise.resolve(cacheStorage.delete(name));
  }
};

// --- self / 이벤트 스텁 -----------------------------------------------------
const listeners = {};
const registered = { install: [], activate: [], fetch: [] };

function addListener(name, handler) {
  listeners[name] = handler;
  if (registered[name]) {
    registered[name].push(handler);
  }
}

globalThis.self = globalThis;
globalThis.self.registration = { scope: SCOPE };
globalThis.self.location = { origin: "https://relay.example.com" };
globalThis.self.addEventListener = addListener;
globalThis.self.skipWaiting = () => Promise.resolve();
globalThis.self.clients = { claim: () => Promise.resolve() };

let offline = true;
const networkRequests = [];

globalThis.fetch = (request) => {
  const url = typeof request === "string" ? request : request.url;
  networkRequests.push(url);
  if (offline) {
    return Promise.reject(new TypeError("network down"));
  }
  return Promise.resolve(new Response("network:" + new URL(url).pathname));
};

// --- sw.js 실행 -------------------------------------------------------------
new Function(fs.readFileSync(SW, "utf8"))();

// undici 의 Request 는 mode:"navigate" 를 거부하므로 탐색 요청은 평범한 객체로 흉내낸다.
function navigate(url) {
  const request = {
    url,
    method: "GET",
    mode: "navigate",
    destination: "document",
    headers: { get: () => null }
  };
  let promised = null;
  listeners.fetch({
    request,
    respondWith(promise) {
      promised = promise;
    }
  });
  return promised;
}

async function bodyOf(promise) {
  const response = await promise;
  return response ? response.text() : null;
}

async function scenario() {
  // 설치 단계: 셸 캐시가 채워진다.
  await listeners.install({ waitUntil: (p) => p });
  const shellName = Array.from(cacheStorage.keys()).find((name) => name.indexOf("lafhvst-shell-") === 0);
  ok(!!shellName, "셸 캐시 생성: " + shellName);
  const shell = cacheStorage.get(shellName);
  ok(shell.entries.has(SCOPE + "pair.html"), "pair.html 프리캐시(스코프 상대)");
  ok(shell.entries.has(SCOPE + "js/api.js"), "js/api.js 프리캐시(스코프 상대)");
  ok(!Array.from(shell.entries.keys()).some((url) => url.indexOf("relay.example.com/js/") >= 0),
     "루트 절대 경로를 캐시하지 않음");

  // ① 온라인 탐색은 네트워크를 쓴다
  offline = false;
  ok(await bodyOf(navigate(SCOPE + "pair.html")) === "network:/h/HOST1234567890abcdef/pair.html",
     "온라인 탐색은 네트워크 응답");

  // ② 오프라인 탐색은 요청한 페이지로 폴백한다
  offline = true;
  const pairOffline = await bodyOf(navigate(SCOPE + "pair.html"));
  ok(pairOffline === "shell:/h/HOST1234567890abcdef/pair.html",
     "오프라인 pair.html 은 pair.html 셸: " + pairOffline);

  // ③ 스코프 루트는 루트 셸
  const rootOffline = await bodyOf(navigate(SCOPE));
  ok(rootOffline === "shell:/h/HOST1234567890abcdef/", "오프라인 루트는 루트 셸: " + rootOffline);

  // ④ 캐시에 없는 페이지는 앱 루트(index.html) 폴백 — 빈 화면 대신 대시보드
  const unknownOffline = await bodyOf(navigate(SCOPE + "settings.html"));
  ok(unknownOffline === "shell:/h/HOST1234567890abcdef/",
     "미캐시 페이지는 앱 루트 폴백: " + unknownOffline);

  // API 요청은 서비스 워커가 가로채지 않는다(권한 결과를 캐시하지 않음)
  const apiRequest = {
    url: SCOPE + "api/remote/status",
    method: "GET",
    mode: "cors",
    headers: { get: () => null }
  };
  let apiHandled = false;
  listeners.fetch({ request: apiRequest, respondWith() { apiHandled = true; } });
  ok(!apiHandled, "API 요청은 캐시 경로를 타지 않음");

  const summary = failures.length ? "실패 " + failures.length + "건" : "실패 없음";
  console.log("FAILURES: " + (failures.length ? failures.join(" | ") : "none") +
    " (" + summary + ", " + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
