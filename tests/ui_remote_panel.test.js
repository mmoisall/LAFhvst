/* 원격 접속 설정 패널(frontend/js/remote.js) 동작 검증 — DOM/API 스텁으로 Node 에서 실행.
 *
 * 검증: ① 정상 상태 렌더(카드 텍스트/QR/기기 목록) ② 요청이 영구 대기하면 타임아웃 메시지로 바뀐다
 *       (증상: "상태 확인 중…" 에서 멈춤) ③ 켜기 버튼이 진행 상황/실패를 표시한다.
 *       ④ 만료된 페어링 링크는 스스로 재조회해 새 링크로 갱신된다(막다른 길 제거)
 *       ⑤ "기기 모두 회수" 버튼이 전체 회수 API 를 호출한다.
 *
 * 실행: node tests/ui_remote_panel.test.js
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

// --- DOM 스텁 --------------------------------------------------------------
function makeElement(id) {
  return {
    id: id,
    textContent: "",
    value: "",
    src: "",
    innerHTML: "",
    checked: false,
    classList: {
      _set: new Set(),
      add(name) {
        this._set.add(name);
      },
      remove(name) {
        this._set.delete(name);
      },
      toggle(name, on) {
        if (on) {
          this._set.add(name);
        } else {
          this._set.delete(name);
        }
      },
      contains(name) {
        return this._set.has(name);
      }
    },
    addEventListener() {},
    focus() {
      this._focused = true;
    },
    select() {
      this._selected = true;
    },
    removeAttribute(name) {
      if (name === "src") {
        this.src = "";
      }
    },
    querySelectorAll() {
      return [];
    },
    getAttribute() {
      return "";
    }
  };
}

const elements = {};
function byId(id) {
  if (!elements[id]) {
    elements[id] = makeElement(id);
  }
  return elements[id];
}

const timers = [];
let execCalls = [];
let execResult = true;
let toasts = [];
const navigatorStub = {};
globalThis.document = {
  body: makeElement("body"),
  getElementById: (id) => (elements[id] === undefined ? null : elements[id]),
  querySelectorAll: () => [],
  activeElement: null,
  execCommand(command) {
    execCalls.push(command);
    return execResult;
  }
};
globalThis.window = globalThis;
globalThis.setTimeout = (fn, ms) => {
  timers.push({ fn: fn, ms: ms });
  return timers.length;
};
globalThis.clearTimeout = () => {};
globalThis.setInterval = () => 1;
globalThis.clearInterval = () => {};
globalThis.confirm = () => true;
// navigator 는 Node 에서 읽기 전용 전역이라 defineProperty 로 갈아 끼운다.
Object.defineProperty(globalThis, "navigator", {
  value: navigatorStub,
  writable: true,
  configurable: true
});
globalThis.Toast = { show: (message, kind) => { toasts.push({ message, kind }); } };

// 필요한 요소를 미리 만들어 둔다(remote.js 는 byId 로만 접근).
["remoteStateText", "remoteToggleBtn", "remoteRotateBtn", "remoteCopyLinkBtn",
 "remoteRevokeAllBtn", "remoteQrImg", "remoteLinkText", "remoteUrlText",
 "remoteRelayUrlInput", "remoteDeviceList", "remoteLocalActions", "remotePairMeta",
 "remoteQrFallback", "view-settings"].forEach(byId);

// --- API 스텁 --------------------------------------------------------------
let mode = "ok";
let enableCalled = 0;
let statusCalls = 0;
let revokeAllCalled = 0;
const pending = () => new Promise(() => {}); // 영구 대기(차단/프록시 시나리오)

function baseStatus(extra) {
  return Object.assign({
    enabled: false,
    running: false,
    transport: "none",
    url: "",
    error: "",
    relay_url: "",
    host_id: "HOSTID1234567890",
    allow_destructive: false,
    device: null,
    devices: [],
    pair: null
  }, extra || {});
}

let statusPayload = () => baseStatus();

globalThis.API = {
  remoteStatus: () => {
    statusCalls += 1;
    return mode === "hang" ? pending() : Promise.resolve(statusPayload());
  },
  remoteEnable: () => {
    enableCalled += 1;
    return mode === "hang" ? pending() : Promise.resolve({ ok: true, pair: null, state: {} });
  },
  remoteDisable: () => (mode === "hang" ? pending() : Promise.resolve({ ok: true })),
  remoteRotate: () => (mode === "hang" ? pending() : Promise.resolve({ ok: true, pair: null })),
  remoteRevokeDevice: () => Promise.resolve({ ok: true }),
  remoteRevokeAllDevices: () => {
    revokeAllCalled += 1;
    return Promise.resolve({ ok: true, revoked: 1 });
  },
  saveSettings: () => (mode === "hang" ? pending() : Promise.resolve({})),
  remoteQrUrl: (expiresAt) => "http://127.0.0.1/qr.png?e=" + (expiresAt || "now")
};

require(path.join(REPO, "frontend", "js", "remote.js"));

function flushTimers() {
  const due = timers.splice(0, timers.length);
  due.forEach((entry) => entry.fn());
}

async function main() {
  ok(typeof globalThis.RemotePanel === "function" || typeof globalThis.RemotePanel === "object",
     "RemotePanel 노출");

  // ① 정상 상태
  await globalThis.RemotePanel.refresh();
  ok(byId("remoteStateText").textContent.indexOf("꺼져") >= 0,
     "상태 텍스트 렌더(꺼짐): " + byId("remoteStateText").textContent);
  ok(byId("remoteToggleBtn").textContent.indexOf("켜기") >= 0,
     "토글 버튼 라벨: " + byId("remoteToggleBtn").textContent);

  // ② 요청이 영구 대기 → 타임아웃 메시지(무한 "상태 확인 중…" 방지)
  mode = "hang";
  const pendingRefresh = globalThis.RemotePanel.refresh();
  flushTimers(); // 8초 타임아웃 발동
  await pendingRefresh;
  ok(byId("remoteStateText").textContent.indexOf("응답 없음") >= 0,
     "타임아웃 시 이유 표시: " + byId("remoteStateText").textContent);

  // ③ 켜기 버튼: 진행 표시 후 실패 이유 표시
  byId("remoteStateText").textContent = "";
  elements.remoteToggleBtn.addEventListener = function (name, handler) {
    this._handler = handler;
  };
  globalThis.RemotePanel.init();
  ok(typeof elements.remoteToggleBtn._handler === "function", "토글 버튼 핸들러 바인딩");
  elements.remoteToggleBtn._handler();
  ok(byId("remoteStateText").textContent.indexOf("켜는 중") >= 0,
     "진행 상황 표시: " + byId("remoteStateText").textContent);
  flushTimers();
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
  ok(byId("remoteStateText").textContent.indexOf("응답 없음") >= 0,
     "실패 이유 표시: " + byId("remoteStateText").textContent);

  // ④ 정상 경로: 저장 → 켜기 → 상태 재조회가 순서대로 호출된다.
  mode = "ok";
  elements.remoteToggleBtn._handler();
  for (let i = 0; i < 6; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  ok(enableCalled >= 1, "정상 경로에서 enable 호출됨: " + enableCalled);
  ok(byId("remoteStateText").textContent.indexOf("꺼져") >= 0,
     "재조회로 상태 텍스트 갱신: " + byId("remoteStateText").textContent);

  // ⑤ 만료된 링크 → 스스로 상태를 다시 조회해 새 링크/QR 로 갱신한다.
  const freshExpiry = Math.floor(Date.now() / 1000) + 300;
  let pairCalls = 0;
  const device = { id: 7, name: "폰", role: "control", last_seen_at: null, last_ip: "" };
  statusPayload = () => {
    pairCalls += 1;
    const expired = pairCalls === 1;
    return baseStatus({
      enabled: true,
      running: true,
      transport: "relay",
      url: "http://relay.example.com/h/HOSTID1234567890",
      devices: [device],
      pair: expired
        ? { link: "http://relay.example.com/h/H/pair.html#t=old", expires_at: Math.floor(Date.now() / 1000) - 5, expires_in: 0 }
        : { link: "http://relay.example.com/h/H/pair.html#t=new", expires_at: freshExpiry, expires_in: 300 }
    });
  };
  statusCalls = 0;
  await globalThis.RemotePanel.refresh();
  ok(byId("remoteLinkText").value.indexOf("t=new") >= 0,
     "만료 후 새 링크로 갱신: " + byId("remoteLinkText").value);
  ok(byId("remotePairMeta").textContent.indexOf("링크 유효 시간") >= 0,
     "만료 후 카운트다운 복귀: " + byId("remotePairMeta").textContent);
  ok(byId("remoteQrImg").src.indexOf("e=" + freshExpiry) >= 0,
     "QR 주소가 새 만료 시각으로 갱신: " + byId("remoteQrImg").src);
  ok(statusCalls >= 2, "만료 시 상태 재조회 발생: " + statusCalls);

  // ⑥ QR 생성 실패(segno 미설치 503 / 링크 만료 404) → 깨진 이미지 대신 안내 + 링크 복사 유도
  const qrImg = byId("remoteQrImg");
  const qrFallback = byId("remoteQrFallback");
  ok(typeof qrImg.onerror === "function", "QR 로드 실패 핸들러 바인딩");
  qrImg.onerror();
  ok(qrImg.classList._set.has("hidden"), "QR 실패 시 이미지 숨김");
  ok(!qrFallback.classList._set.has("hidden"), "QR 실패 시 안내 노출");
  ok(typeof qrImg.onload === "function", "QR 로드 성공 핸들러 바인딩");
  qrImg.onload();
  ok(qrFallback.classList._set.has("hidden"), "QR 성공 시 안내 숨김");
  const indexHtml = fs.readFileSync(path.join(REPO, "frontend", "index.html"), "utf8");
  ok(/id="remoteQrFallback"/.test(indexHtml) && indexHtml.indexOf("링크를 복사") >= 0,
     "index.html 에 QR 실패 안내 요소·문구 존재");

  // ⑦ "기기 모두 회수" 버튼 → 전체 회수 API 1회 호출
  elements.remoteRevokeAllBtn.addEventListener = function (name, handler) {
    this._handler = handler;
  };
  globalThis.RemotePanel.init();
  ok(typeof elements.remoteRevokeAllBtn._handler === "function", "전체 회수 핸들러 바인딩");
  elements.remoteRevokeAllBtn._handler();
  for (let i = 0; i < 4; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  ok(revokeAllCalled === 1, "전체 회수 API 호출: " + revokeAllCalled);

  // ⑧ "링크 복사": 클립보드 API 가 없는 http LAN 접속에서도 실제로 복사한다.
  elements.remoteCopyLinkBtn.addEventListener = function (name, handler) {
    this._handler = handler;
  };
  globalThis.RemotePanel.init();
  ok(typeof elements.remoteCopyLinkBtn._handler === "function", "링크 복사 핸들러 바인딩");
  const linkBox = byId("remoteLinkText");

  // (a) 클립보드 API 가 있으면 그것을 쓴다.
  let clipboardText = "";
  navigatorStub.clipboard = {
    writeText: (text) => {
      clipboardText = text;
      return Promise.resolve();
    }
  };
  execCalls = [];
  toasts = [];
  elements.remoteCopyLinkBtn._handler();
  for (let i = 0; i < 4; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  ok(clipboardText.indexOf("t=new") >= 0, "클립보드 API 로 링크 복사: " + clipboardText);
  ok(execCalls.length === 0, "클립보드 API 가 있으면 execCommand 미사용");
  ok(toasts.length > 0 && toasts[toasts.length - 1].kind === "success", "복사 성공 안내");

  // (b) 클립보드 API 가 없으면(비보안 컨텍스트) execCommand 로 복사한다.
  delete navigatorStub.clipboard;
  execCalls = [];
  execResult = true;
  linkBox._selected = false;
  toasts = [];
  elements.remoteCopyLinkBtn._handler();
  for (let i = 0; i < 4; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  ok(execCalls.indexOf("copy") >= 0, "execCommand('copy') 폴백 호출: " + JSON.stringify(execCalls));
  ok(linkBox._selected === true, "복사 전 링크 입력란 선택");
  ok(toasts[toasts.length - 1].kind === "success", "폴백 복사 성공 안내");

  // (c) 둘 다 막히면 링크를 선택해 두고 직접 복사하도록 안내한다(prompt 창 대신).
  execCalls = [];
  execResult = false;
  linkBox._selected = false;
  toasts = [];
  elements.remoteCopyLinkBtn._handler();
  for (let i = 0; i < 4; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  ok(linkBox._selected === true, "수동 복사용 링크 선택");
  ok(toasts[toasts.length - 1].kind === "info" && toasts[toasts.length - 1].message.indexOf("Ctrl+C") >= 0,
     "수동 복사 안내: " + JSON.stringify(toasts[toasts.length - 1]));

  // ⑨ 기기 이름 변경: UA 로 추정한 이름("iPhone · Safari")은 같은 기종이 둘이면 구분되지 않는다.
  statusPayload = () => baseStatus({
    enabled: true,
    running: true,
    transport: "relay",
    url: "http://relay.example.com/h/HOSTID1234567890",
    devices: [{ id: 9, name: "iPhone · Safari", role: "control", last_seen_at: null, last_ip: "" }],
    pair: null
  });
  await globalThis.RemotePanel.refresh();
  const deviceList = byId("remoteDeviceList");
  ok(deviceList.innerHTML.indexOf('data-rename="9"') >= 0,
     "기기 행에 이름 변경 버튼: " + deviceList.innerHTML);
  ok(deviceList.innerHTML.indexOf("이름 변경") >= 0, "이름 변경 라벨");

  const renameCalls = [];
  globalThis.API.remoteRenameDevice = (id, name) => {
    renameCalls.push([id, name]);
    return Promise.resolve({ ok: true, device: { id: Number(id), name: name } });
  };
  globalThis.prompt = () => "거실 아이폰";
  const renameButton = {
    _handler: null,
    addEventListener(name, handler) {
      this._handler = handler;
    },
    getAttribute(name) {
      return name === "data-rename" ? "9" : "";
    }
  };
  deviceList.querySelectorAll = (selector) => (selector === "[data-rename]" ? [renameButton] : []);
  statusCalls = 0;
  await globalThis.RemotePanel.refresh();
  ok(typeof renameButton._handler === "function", "이름 변경 핸들러 바인딩");
  renameButton._handler();
  for (let i = 0; i < 6; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  ok(renameCalls.length === 1 && renameCalls[0][0] === "9" && renameCalls[0][1] === "거실 아이폰",
     "이름 변경 API 호출: " + JSON.stringify(renameCalls));
  ok(statusCalls >= 1, "이름 변경 후 기기 목록 재조회: " + statusCalls);

  // ⑩ 원격 기기(폰) 화면에서는 자기 자신을 지울 수 없다 — 두 버튼 모두 숨긴다.
  statusPayload = () => baseStatus({
    enabled: true,
    running: true,
    transport: "relay",
    url: "http://relay.example.com/h/HOSTID1234567890",
    device: { id: 9, name: "폰", role: "control" },
    devices: [{ id: 9, name: "폰", role: "control", last_seen_at: null, last_ip: "" }],
    pair: null
  });
  await globalThis.RemotePanel.refresh();
  ok(deviceList.innerHTML.indexOf("data-rename") < 0,
     "원격 기기 모드에는 이름 변경 버튼 없음: " + deviceList.innerHTML);
  ok(deviceList.innerHTML.indexOf("data-revoke") < 0, "원격 기기 모드에는 회수 버튼 없음");

  console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
  process.exitCode = failures.length ? 1 : 0;
}

main().catch((error) => {
  console.error("오류:", error && error.message ? error.message : error);
  process.exitCode = 1;
});
