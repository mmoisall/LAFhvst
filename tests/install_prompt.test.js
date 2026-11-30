/* 홈 화면 추가(A2HS) 안내 검증 — frontend/js/install.js 를 DOM/window 스텁으로 실행한다.
 *
 * 배경: 원격 접속은 폰 브라우저 탭으로 열리는 경우가 많다. 탭은 주소창이 화면을 먹고
 * 오프라인 셸·홈 아이콘도 없는데, 앱은 "홈 화면에 추가하면 앱처럼 사용할 수 있습니다" 라고만
 * 안내하고 설치를 유도하는 UI 가 없었다.
 *
 * 검증: ① 설치 불가(프롬프트 없음) 환경에서는 배너를 띄우지 않는다
 *       ② beforeinstallprompt 를 잡으면 버튼과 함께 배너를 띄우고 기본 배너를 막는다
 *       ③ 버튼 클릭은 보관한 prompt 를 한 번 호출하고 배너를 닫는다
 *       ④ '닫기'는 세션 동안 기억되어 다시 뜨지 않는다
 *       ⑤ iOS(Safari)는 프롬프트 API 가 없어 안내 문구만 보여준다
 *       ⑥ 이미 standalone(설치됨)이면 아무것도 띄우지 않는다
 *       ⑦ appinstalled 후에는 배너가 사라진다
 *
 * 실행: node tests/install_prompt.test.js
 */

const fs = require("fs");
const path = require("path");

const REPO = path.resolve(__dirname, "..");
const INSTALL_JS = path.join(REPO, "frontend", "js", "install.js");
const SOURCE = fs.readFileSync(INSTALL_JS, "utf8");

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

const CHROME_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/126 Mobile Safari/537.36";
const IOS_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1";

// --- 스텁 -------------------------------------------------------------------
function makeEl(id) {
  return {
    id,
    textContent: "",
    classList: {
      _set: new Set(),
      add(name) {
        this._set.add(name);
      },
      remove(name) {
        this._set.delete(name);
      },
      toggle(name, force) {
        if (force) {
          this._set.add(name);
        } else {
          this._set.delete(name);
        }
      },
      contains(name) {
        return this._set.has(name);
      }
    },
    addEventListener(name, handler) {
      this["on" + name] = handler;
    }
  };
}

function boot(options) {
  const settings = options || {};
  const els = {
    installBanner: makeEl("installBanner"),
    installText: makeEl("installText"),
    installAddBtn: makeEl("installAddBtn"),
    installDismissBtn: makeEl("installDismissBtn")
  };
  els.installBanner.classList.add("hidden");
  els.installAddBtn.classList.add("hidden");

  const windowHandlers = {};
  const session = {};

  globalThis.window = globalThis;
  globalThis.document = {
    readyState: "complete",
    getElementById: (id) => els[id] || null,
    addEventListener(name, handler) {
      this["on" + name] = handler;
    }
  };
  // Node 는 navigator 를 읽기 전용 전역으로 제공하므로 defineProperty 로 교체한다.
  Object.defineProperty(globalThis, "navigator", {
    value: {
      userAgent: settings.userAgent || CHROME_UA,
      maxTouchPoints: settings.maxTouchPoints || 1,
      standalone: settings.standalone || false
    },
    configurable: true,
    writable: true
  });
  globalThis.matchMedia = (query) => ({ matches: !!settings.standaloneMode && query.indexOf("standalone") >= 0 });
  globalThis.sessionStorage = {
    getItem: (key) => (Object.prototype.hasOwnProperty.call(session, key) ? session[key] : null),
    setItem: (key, value) => {
      session[key] = String(value);
    }
  };
  globalThis.addEventListener = (name, handler) => {
    windowHandlers[name] = handler;
  };

  // 설치 스크립트는 즉시 실행된다(fresh global 상태에서 매번 다시 평가).
  new Function("window", "document", SOURCE)(globalThis, globalThis.document);
  return { els, windowHandlers, session };
}

function firePrompt(state) {
  const event = {
    prevented: false,
    promptCalls: 0,
    preventDefault() {
      this.prevented = true;
    },
    prompt() {
      this.promptCalls += 1;
    }
  };
  state.windowHandlers["beforeinstallprompt"](event);
  return event;
}

// --- 시나리오 ---------------------------------------------------------------
// ① 설치 프롬프트가 없는 환경(예: Firefox, 비 HTTPS) → 배너 없음
let state = boot();
ok(state.els.installBanner.classList.contains("hidden"), "프롬프트 전에는 배너 숨김");
const INDEX_HTML = fs.readFileSync(path.join(REPO, "frontend", "index.html"), "utf8");
ok(INDEX_HTML.indexOf('id="installBanner"') >= 0 && INDEX_HTML.indexOf('id="installText"') >= 0,
   "index.html 에 배너 마크업 존재");
ok(INDEX_HTML.indexOf("홈 화면에 추가하면 앱처럼 전체 화면으로 열 수 있습니다.") >= 0,
   "index.html 기본 안내 문구");
ok(INDEX_HTML.indexOf('js/install.js?v=') >= 0, "index.html 이 install.js 를 로드");
ok(fs.readFileSync(path.join(REPO, "frontend", "sw.js"), "utf8").indexOf('"js/install.js"') >= 0,
   "서비스 워커 셸 캐시에 install.js 포함");

// ② 프롬프트 도착 → 배너 + 버튼
const promptEvent = firePrompt(state);
ok(promptEvent.prevented, "브라우저 기본 배너는 막는다");
ok(!state.els.installBanner.classList.contains("hidden"), "프롬프트 도착 시 배너 노출");
ok(!state.els.installAddBtn.classList.contains("hidden"), "설치 버튼 노출");
ok(state.els.installText.textContent.indexOf("오프라인") >= 0,
   "설치 이점 안내: " + state.els.installText.textContent);

// ③ 버튼 클릭 → prompt 한 번 + 배너 닫힘
state.els.installAddBtn.onclick();
ok(promptEvent.promptCalls === 1, "설치 버튼이 prompt() 호출: " + promptEvent.promptCalls);
ok(state.els.installBanner.classList.contains("hidden"), "설치 요청 후 배너 닫힘");

// ③-b 다시 클릭해도 prompt 를 두 번 부르지 않는다(이미 소비됨)
state.els.installAddBtn.onclick();
ok(promptEvent.promptCalls === 1, "소비된 프롬프트는 재호출하지 않음: " + promptEvent.promptCalls);

// ④ '닫기'는 세션 동안 기억된다
state = boot();
state.els.installDismissBtn.onclick();
ok(state.session.lafInstallDismissed === "1", "닫기 상태 저장");
const afterDismiss = firePrompt(state);
ok(afterDismiss.prevented === false, "닫은 뒤에는 프롬프트를 가로채지 않음");
ok(state.els.installBanner.classList.contains("hidden"), "닫은 뒤에는 배너 미노출");

// ⑤ iOS Safari → 안내 문구만(버튼 없음)
state = boot({ userAgent: IOS_UA });
ok(!state.els.installBanner.classList.contains("hidden"), "iOS 는 안내 배너 노출");
ok(state.els.installAddBtn.classList.contains("hidden"), "iOS 는 설치 버튼 숨김");
ok(state.els.installText.textContent.indexOf("홈 화면에 추가") >= 0,
   "iOS 안내 문구: " + state.els.installText.textContent);

// ⑤-b iPadOS 13+ (Macintosh UA + 터치)
state = boot({ userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/17.5 Safari/605.1.15", maxTouchPoints: 5 });
ok(state.els.installText.textContent.indexOf("홈 화면에 추가") >= 0, "iPadOS 데스크톱 UA 도 iOS 안내");

// ⑥ 이미 설치된 앱(standalone) → 아무것도 없음
state = boot({ userAgent: IOS_UA, standaloneMode: true });
ok(state.els.installBanner.classList.contains("hidden"), "standalone 에서는 배너 숨김");
const standalonePrompt = firePrompt(state);
ok(standalonePrompt.prevented === false, "standalone 에서는 프롬프트 가로채지 않음");
ok(state.els.installBanner.classList.contains("hidden"), "standalone 은 프롬프트가 와도 숨김");

// ⑦ 설치 완료(appinstalled) → 배너 정리
state = boot();
firePrompt(state);
ok(!state.els.installBanner.classList.contains("hidden"), "설치 전 배너 노출");
state.windowHandlers["appinstalled"]();
ok(state.els.installBanner.classList.contains("hidden"), "appinstalled 후 배너 숨김");

const summary = failures.length ? "실패 " + failures.length + "건" : "실패 없음";
console.log("FAILURES: " + (failures.length ? failures.join(" | ") : "none") +
  " (" + summary + ", " + passed + " passed)");
process.exitCode = failures.length ? 1 : 0;
