/* 페어링 페이지 붙여넣기 등록 흐름 테스트 — frontend/pair.html 의 인라인 스크립트를
 * DOM/fetch 스텁으로 실행해 "외부망에서 링크 붙여넣기 → 등록 → 제어 화면 이동"을 검증한다.
 *
 * ⑤ 등록 요청이 응답하지 않으면 15초 상한으로 이유를 보여주고 붙여넣기 UI 로 복귀한다.
 * ⑥ 릴레이 서브패스(`/h/<host_id>/pair.html`)에서 API/이동/서비스 워커 경로가 프리픽스를 따른다.
 * ⑦ 해시에 깨진 `%` 이스케이프가 섞여도 페이지가 멈추지 않고 붙여넣기 UI 로 복귀한다.
 * ⑧ (아래 6~) 서브패스에서 API/이동/서비스 워커 경로가 프리픽스를 따른다.
 * ⑨ 붙여넣기만으로 자동 등록된다(버튼 클릭 없이).
 * ⑩ 링크에 만료 시각이 있으면 남은 유효 시간을 미리 보여준다.
 * ⑪ v2 링크인데 HTTPS 가 아니면 평문(v1)으로 내려가되 이유를 알린다.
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
  pairPasteBtn: makeEl("pairPasteBtn"),
  pairRetryBtn: makeEl("pairRetryBtn")
};
el.pairPaste.classList.add("hidden");
el.pairGoBtn.classList.add("hidden");
el.pairRetryBtn.classList.add("hidden");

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
let timerId = 0;
const timers = new Map();
globalThis.setTimeout = (fn) => {
  timerId += 1;
  timers.set(timerId, fn);
  return timerId;
};
globalThis.clearTimeout = (id) => {
  timers.delete(id);
};

function flushTimers() {
  const due = Array.from(timers.entries());
  timers.clear();
  due.forEach((entry) => {
    try {
      entry[1]();
    } catch (error) {
      /* 타이머 콜백 오류는 무시 */
    }
  });
}

globalThis.confirm = () => true;
// 폰 환경을 흉내 낸다(기기 이름은 UA 에서 만든다).
Object.defineProperty(globalThis, "navigator", {
  value: {
    userAgent:
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 " +
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
  },
  writable: true,
  configurable: true
});

// E2E 는 비활성(평문 http 외부망과 동일한 조건) → v1 페어링 경로를 탄다.
globalThis.E2E = { supported: () => false };

// fetch 스텁: /api/pair/claim 응답을 시나리오에 따라 바꾼다.
let claimCalls = [];
let claimHang = false;
let claimResult = { status: 200, body: { ok: true, device_token: DEVICE_TOKEN, device: { name: "폰" } } };
globalThis.fetch = (url, options) => {
  const body = options && options.body ? JSON.parse(options.body) : {};
  if (String(url).indexOf("/api/pair/claim") >= 0) {
    claimCalls.push({ url: String(url), body });
    if (claimHang) {
      // 응답하지 않는 서버 + 상한 도달 시 AbortController 가 끊는다.
      return new Promise((resolve, reject) => {
        const signal = options && options.signal;
        if (signal) {
          signal.addEventListener("abort", () => {
            const error = new Error("aborted");
            error.name = "AbortError";
            reject(error);
          });
        }
      });
    }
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
  ok(claimCalls[0].body.name === "iPhone · Safari",
     "링크의 호스트 이름이 아니라 이 기기 이름을 보낸다: " + JSON.stringify(claimCalls[0].body.name));
  ok(store.lafDeviceToken === DEVICE_TOKEN, "기기 토큰 저장: " + store.lafDeviceToken);
  flushTimers(); // 완료 후 자동 이동(1.2초) 타이머 실행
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

  // 5) 등록 요청이 응답하지 않으면 15초 상한으로 이유를 보여주고 복귀한다.
  store.lafDeviceToken = "";
  delete store.lafDeviceToken;
  claimCalls = [];
  claimHang = true;
  el.pairLinkInput.value = "http://host/pair.html#t=" + TOKEN;
  el.pairPasteBtn.onclick();
  for (let i = 0; i < 4; i += 1) {
    await flush();
  }
  ok(el.pairStatus.textContent.indexOf("등록하는 중") >= 0,
     "정지 상태에서 진행 표시: " + el.pairStatus.textContent);
  flushTimers(); // 15초 상한 도달 → AbortController
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(el.pairStatus.textContent.indexOf("응답 없음") >= 0,
     "정지 시 이유 표시: " + el.pairStatus.textContent.split("\n")[0]);
  ok(el.pairStatus.className.indexOf("error") >= 0, "정지 시 오류 상태");
  ok(el.pairPaste.classList.contains("hidden") === false, "정지 후 붙여넣기 UI 복귀");
  ok(!store.lafDeviceToken, "정지 시 토큰 미저장");

  // 6) 릴레이 서브패스(`/h/<host_id>/pair.html`)에서도 API 경로가 프리픽스를 따라간다.
  claimHang = false;
  claimResult = { status: 200, body: { ok: true, device_token: DEVICE_TOKEN, device: { name: "폰" } } };
  claimCalls = [];
  globalThis.__redirected = "";
  globalThis.location.pathname = "/h/HOST1234567890abcdef/pair.html";
  el.pairPaste.classList.add("hidden");
  el.pairStatus.textContent = "";
  el.pairStatus.className = "";
  new Function(mainScript)(); // 서브패스 기준으로 스크립트 재실행
  el.pairLinkInput.value = "https://relay.example.com/h/HOST1234567890abcdef/pair.html#t=" + TOKEN;
  el.pairPasteBtn.onclick();
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(claimCalls.length === 1, "서브패스에서 등록 요청: " + claimCalls.length);
  ok(claimCalls[0].url === "/h/HOST1234567890abcdef/api/pair/claim",
     "서브패스 API 경로: " + claimCalls[0].url);
  flushTimers();
  ok(globalThis.__redirected === "/h/HOST1234567890abcdef/",
     "서브패스 제어 화면 이동: " + globalThis.__redirected);

  // 7) 서비스 워커 등록 블록도 서브패스 기준으로 등록한다.
  //    (BASE_PATH 는 IIFE 안에 있어 블록에서 직접 참조하면 ReferenceError 로
  //     등록이 조용히 실패했다 — 페어링 화면에서만 오프라인 셸이 안 잡혔다)
  const swScript = inline.find((code) => code.indexOf("serviceWorker") >= 0);
  ok(Boolean(swScript), "pair.html 서비스 워커 등록 스크립트 존재");
  const registered = [];
  const loadHandlers = [];
  // Node 의 navigator 는 게터 전용이라 대입으로 바꿀 수 없다.
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    writable: true,
    value: {
      serviceWorker: {
        register(url) {
          registered.push(String(url));
          return Promise.resolve();
        }
      }
    }
  });
  globalThis.addEventListener = (name, handler) => {
    if (name === "load") {
      loadHandlers.push(handler);
    }
  };
  function runServiceWorkerScript() {
    loadHandlers.length = 0;
    let error = null;
    try {
      new Function(swScript)();
      loadHandlers.forEach((handler) => handler());
    } catch (caught) {
      error = caught;
    }
    return error;
  }
  let swError = runServiceWorkerScript();
  ok(!swError, "서비스 워커 블록 예외 없음: " + (swError && swError.message));
  ok(registered[registered.length - 1] === "/h/HOST1234567890abcdef/sw.js",
     "서브패스 서비스 워커 등록 경로: " + registered.join(","));

  // 페어링 스크립트보다 먼저 실행돼도(LAF_BASE 없음) 경로에서 역산한다.
  delete globalThis.LAF_BASE;
  swError = runServiceWorkerScript();
  ok(!swError, "LAF_BASE 없이도 예외 없음: " + (swError && swError.message));
  ok(registered[registered.length - 1] === "/h/HOST1234567890abcdef/sw.js",
     "LAF_BASE 없을 때 경로 역산: " + registered[registered.length - 1]);

  // 8) 깨진 % 이스케이프가 섞인 해시로도 페이지가 멈추지 않는다.
  claimResult = { status: 401, body: { detail: "페어링 토큰이 유효하지 않거나 만료되었습니다." } };
  claimCalls = [];
  delete store.lafDeviceToken;
  globalThis.location.hash = "#t=%zz&n=%E0%A4%A";
  el.pairPaste.classList.add("hidden");
  el.pairStatus.textContent = "";
  el.pairStatus.className = "";
  let hashError = null;
  try {
    new Function(mainScript)();
  } catch (caught) {
    hashError = caught;
  }
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(!hashError, "깨진 해시에서 예외 없음: " + (hashError && hashError.message));
  ok(el.pairStatus.textContent.indexOf("확인하는 중") < 0,
     "깨진 해시에서 멈추지 않음: " + el.pairStatus.textContent.split("\n")[0]);
  ok(el.pairStatus.className.indexOf("error") >= 0, "깨진 해시 실패 표시");
  ok(el.pairPaste.classList.contains("hidden") === false, "깨진 해시 후 붙여넣기 UI 복귀");
  ok(!store.lafDeviceToken, "깨진 해시로 토큰 미저장");

  // 9) 붙여넣기만으로 자동 등록(버튼을 누르지 않는다).
  claimResult = { status: 200, body: { ok: true, device_token: DEVICE_TOKEN, device: { name: "폰" } } };
  claimCalls = [];
  delete store.lafDeviceToken;
  globalThis.location.pathname = "/pair.html";
  globalThis.location.hash = "";
  el.pairPaste.classList.add("hidden");
  el.pairStatus.textContent = "";
  el.pairStatus.className = "";
  new Function(mainScript)();
  await flush();
  ok(typeof el.pairLinkInput.onpaste === "function", "붙여넣기 핸들러 등록");
  el.pairLinkInput.value = "http://host/pair.html#t=" + TOKEN;
  el.pairLinkInput.onpaste();
  flushTimers(); // paste 이벤트 직후 타이머가 값을 파싱한다
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(claimCalls.length === 1, "붙여넣기만으로 등록 요청: " + claimCalls.length);
  ok(store.lafDeviceToken === DEVICE_TOKEN, "붙여넣기 자동 등록 후 토큰 저장");
  ok(el.pairStatus.textContent.indexOf("아직 등록되지") < 0, "자동 등록 시 안내 문구 대체");

  // 10) 링크에 만료 시각이 있으면 남은 시간을 미리 알린다.
  claimCalls = [];
  delete store.lafDeviceToken;
  const expiresSoon = Math.floor(Date.now() / 1000) + 120;
  globalThis.location.hash = "#t=" + TOKEN + "&n=LAFhvst&e=" + expiresSoon;
  el.pairHint.textContent = "";
  new Function(mainScript)();
  ok(el.pairHint.textContent.indexOf("분 남음") >= 0,
     "유효 시간 안내: " + el.pairHint.textContent);
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }

  // 11) v2 링크(pk 포함)인데 HTTPS 가 아니면 평문(v1)으로 내려가되 이유를 알린다.
  claimCalls = [];
  delete store.lafDeviceToken;
  claimResult = { status: 401, body: { detail: "페어링 토큰이 유효하지 않거나 만료되었습니다." } };
  globalThis.location.hash = "#t=" + TOKEN + "&v=2&pk=AAAA";
  el.pairHint.textContent = "";
  new Function(mainScript)();
  ok(el.pairHint.textContent.indexOf("암호화") >= 0,
     "암호화 불가 안내: " + el.pairHint.textContent);
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(claimCalls.length === 1, "암호화 불가 시에도 등록은 시도: " + claimCalls.length);
  ok(claimCalls[0] && claimCalls[0].body.v === undefined,
     "암호화 불가 시 평문(v1) 요청: " + JSON.stringify(claimCalls[0] && claimCalls[0].body));

  // 12) 해시로 받은 일회용 토큰은 읽은 즉시 주소창에서 지운다(기록·공유·스크린샷 노출 방지).
  claimCalls = [];
  delete store.lafDeviceToken;
  claimResult = { status: 401, body: { detail: "페어링 토큰이 유효하지 않거나 만료되었습니다." } };
  const replaced = [];
  globalThis.history = { replaceState: (_state, _title, url) => { replaced.push(String(url)); } };
  globalThis.location.pathname = "/pair.html";
  globalThis.location.hash = "#t=" + TOKEN + "&n=LAFhvst";
  new Function(mainScript)();
  ok(replaced.indexOf("/pair.html") >= 0,
     "토큰을 읽은 즉시 주소 정리: " + JSON.stringify(replaced));
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(claimCalls.length === 1 && claimCalls[0].body.t === TOKEN,
     "주소를 지워도 등록 요청은 유효: " + JSON.stringify(claimCalls[0] && claimCalls[0].body));

  // 13) 429(시도 과다)는 "링크 재발급"이 아니라 "잠시 후 재시도" 이다 — 같은 토큰이 살아 있다.
  claimCalls = [];
  delete store.lafDeviceToken;
  claimResult = { status: 429, body: { detail: "페어링 시도가 너무 많습니다. 42초 후 다시 시도하세요." } };
  globalThis.history = { replaceState: () => {} };
  globalThis.location.pathname = "/pair.html";
  globalThis.location.hash = "#t=" + TOKEN + "&n=LAFhvst";
  el.pairPaste.classList.add("hidden");
  el.pairRetryBtn.classList.add("hidden");
  el.pairStatus.textContent = "";
  new Function(mainScript)();
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(el.pairStatus.textContent.indexOf("너무 많") >= 0,
     "레이트리밋 사유 표시: " + el.pairStatus.textContent.split("\n")[0]);
  ok(el.pairStatus.textContent.indexOf("재발급") < 0, "재발급 대신 대기 안내");
  ok(el.pairRetryBtn.classList.contains("hidden") === false, "재시도 버튼 노출");
  ok(el.pairPaste.classList.contains("hidden") === true, "링크는 유효하므로 붙여넣기 UI 는 숨김");
  // 재시도 버튼은 보관한 같은 토큰으로 다시 등록한다.
  claimResult = { status: 200, body: { ok: true, device_token: DEVICE_TOKEN, device: { name: "폰" } } };
  ok(typeof el.pairRetryBtn.onclick === "function", "재시도 핸들러 바인딩");
  el.pairRetryBtn.onclick();
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(claimCalls.length === 2 && claimCalls[1].body.t === TOKEN,
     "재시도 시 같은 토큰으로 재등록: " + JSON.stringify(claimCalls.map((c) => c.body.t)));
  ok(store.lafDeviceToken === DEVICE_TOKEN, "재시도 성공 후 토큰 저장");
  ok(el.pairRetryBtn.classList.contains("hidden") === true, "성공하면 재시도 버튼 숨김");

  // 14) 폰이 자기 이름을 보낸다 — 링크의 `n`(호스트 이름)을 기기 이름으로 쓰지 않는다.
  Object.defineProperty(globalThis, "navigator", {
    value: {
      userAgent:
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 " +
        "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    },
    writable: true,
    configurable: true
  });
  claimCalls = [];
  delete store.lafDeviceToken;
  claimResult = { status: 200, body: { ok: true, device_token: DEVICE_TOKEN, device: { name: "iPhone · Safari" } } };
  globalThis.history = { replaceState: () => {} };
  globalThis.location.pathname = "/pair.html";
  globalThis.location.hash = "#t=" + TOKEN + "&n=LAFhvst";
  el.pairStatus.textContent = "";
  new Function(mainScript)();
  for (let i = 0; i < 6; i += 1) {
    await flush();
  }
  ok(claimCalls.length === 1, "기기 이름 포함 등록 요청: " + claimCalls.length);
  ok(claimCalls[0] && claimCalls[0].body.name === "iPhone · Safari",
     "UA 로 만든 기기 이름 전송: " + JSON.stringify(claimCalls[0] && claimCalls[0].body.name));
  ok(el.pairStatus.textContent.indexOf("iPhone · Safari") >= 0,
     "등록 결과에 기기 이름 표시: " + el.pairStatus.textContent);

  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

scenario().catch((error) => {
  console.error("오류:", error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
