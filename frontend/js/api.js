(function (window) {
  "use strict";

  // 앱이 서브패스에 마운트될 수 있다(릴레이: `https://relay/h/<host_id>/`).
  // 이때 `/api/...` 를 origin 루트로 보내면 404 이므로, 자기 스크립트 위치에서 base 를 역산한다.
  function resolveBaseUrl() {
    var script = typeof document !== "undefined" ? document.currentScript : null;
    if (script && script.src) {
      var index = script.src.indexOf("/js/api.js");
      if (index > 0) {
        return script.src.slice(0, index);
      }
    }
    return window.location.origin;
  }

  var BASE_URL = resolveBaseUrl();
  var TOKEN_KEY = "lafDeviceToken";
  var PAIR_PAGE = "/pair.html";

  function deviceToken() {
    try {
      return window.localStorage.getItem(TOKEN_KEY) || "";
    } catch (error) {
      return "";
    }
  }

  function setDeviceToken(token) {
    try {
      if (token) {
        window.localStorage.setItem(TOKEN_KEY, token);
      } else {
        window.localStorage.removeItem(TOKEN_KEY);
      }
    } catch (error) {
      /* 저장 실패(사생활 보호 모드 등)는 무시한다 */
    }
  }

  // 페어링 토큰 형태(pairing.js 와 같은 패턴). 일반 해시 라우트(#/db/...) 는 일치하지 않는다.
  var PAIR_TOKEN_PATTERN = /^[A-Za-z0-9_-]{16,128}$/;
  // pair.html 흐름에 필요한 필드. n·v 는 pair.html 이 직접 쓰지 않아도 링크를 잃지 않게 전달한다.
  var PAIR_LINK_FIELDS = ["t", "pk", "n", "e", "v"];

  function onPairPage() {
    // 이미 페어링 화면이면 다시 보내지 않는다(무한 리다이렉트 방지). 서브패스 배포도 고려한다.
    return window.location.pathname.slice(-PAIR_PAGE.length) === PAIR_PAGE;
  }

  function safeDecodePart(value) {
    try {
      return decodeURIComponent(String(value || "").replace(/\+/g, "%20"));
    } catch (error) {
      // 잘못된 `%` 이스케이프가 섞인 링크로 페이지 전체가 죽는 일을 막는다.
      return String(value || "");
    }
  }

  function parsePairParams(text) {
    var out = {};
    String(text || "").split("&").forEach(function (part) {
      if (!part) {
        return;
      }
      var index = part.indexOf("=");
      var key = index >= 0 ? part.slice(0, index) : part;
      var value = index >= 0 ? part.slice(index + 1) : "";
      out[safeDecodePart(key)] = safeDecodePart(value);
    });
    return out;
  }

  // 주소의 해시(`#t=...`)나 쿼리(`?t=...`)에서 직접 페어링 링크를 찾는다.
  // pair.html 은 해시의 t 만 읽으므로, 쿼리 형태도 해시 형태로 옮겨 넘긴다.
  function pairingLinkFields() {
    var sources = [
      parsePairParams(String(window.location.hash || "").replace(/^#/, "")),
      parsePairParams(String(window.location.search || "").replace(/^\?/, ""))
    ];
    for (var i = 0; i < sources.length; i += 1) {
      var parts = sources[i];
      if (!PAIR_TOKEN_PATTERN.test(String(parts.t || ""))) {
        continue;
      }
      var fields = {};
      PAIR_LINK_FIELDS.forEach(function (key) {
        if (parts[key]) {
          fields[key] = parts[key];
        }
      });
      return fields;
    }
    return null;
  }

  function pairPageUrl(fields) {
    var parts = [];
    PAIR_LINK_FIELDS.forEach(function (key) {
      if (fields[key]) {
        parts.push(key + "=" + encodeURIComponent(fields[key]));
      }
    });
    return BASE_URL + PAIR_PAGE + (parts.length ? "#" + parts.join("&") : "");
  }

  function redirectToPairing(reason) {
    if (onPairPage()) {
      return;
    }
    // 주소에 직접 페어링 링크(#t=... 또는 ?t=...) 가 있으면 이유를 잃지 않고
    // 그 파라미터를 그대로 pair.html 로 넘긴다. 페이지 재로드 없이 해시만 바뀐 경우
    // (주소창에서 #t=... 를 붙여 Enter)도 401 시점에 여기서 잡힌다.
    var fields = pairingLinkFields();
    if (fields) {
      window.location.replace(pairPageUrl(fields));
      return;
    }
    // 왜 돌아왔는지 넘긴다. 이유가 없으면 페어링 화면이 "아직 등록되지 않은 기기" 로
    // 보여주므로, 회수·만료로 끊긴 사용자가 같은 링크를 다시 찾아 헤매게 된다.
    var query = reason ? "?reason=" + encodeURIComponent(reason) : "";
    window.location.replace(BASE_URL + PAIR_PAGE + query);
  }

  // api.js 를 로드한 페이지(/browse 등)에 직접 페어링 링크로 들어온 경우,
  // API 호출이 401 을 때리기도 전에 표준 pair.html 흐름으로 보낸다.
  // replace 를 써서 일회용 토큰이 히스토리에 남지 않게 한다.
  (function redirectPairingLink() {
    if (onPairPage()) {
      return;
    }
    var fields = pairingLinkFields();
    if (fields) {
      window.location.replace(pairPageUrl(fields));
    }
  })();

  var E2E_DEVICE_KEY = "lafE2EDeviceId";
  var E2E_APP_PUBLIC_KEY = "lafE2EAppPublic";

  function readStorage(key) {
    try {
      return window.localStorage.getItem(key) || "";
    } catch (error) {
      return "";
    }
  }

  function writeStorage(key, value) {
    try {
      if (value === null || value === undefined || value === "") {
        window.localStorage.removeItem(key);
      } else {
        window.localStorage.setItem(key, String(value));
      }
    } catch (error) {
      /* 저장 실패는 무시 */
    }
  }

  function e2eAvailable() {
    return Boolean(window.E2E && window.E2E.supported && window.E2E.supported());
  }

  var lastE2EConfig = { deviceId: 0, token: "", appPublic: "" };

  function configureE2E() {
    if (!e2eAvailable()) {
      return false;
    }
    var token = deviceToken();
    var deviceId = parseInt(readStorage(E2E_DEVICE_KEY) || "0", 10) || 0;
    var appPublic = readStorage(E2E_APP_PUBLIC_KEY);
    if (!token || !deviceId || !appPublic) {
      window.E2E.reset();
      lastE2EConfig = { deviceId: 0, token: "", appPublic: "" };
      return false;
    }
    if (
      window.E2E.configured() &&
      lastE2EConfig.deviceId === deviceId &&
      lastE2EConfig.token === token &&
      lastE2EConfig.appPublic === appPublic
    ) {
      return true; // 이미 설정됨 — configure 는 요청 카운터를 리셋하므로 다시 호출하지 않는다
    }
    window.E2E.configure({ deviceId: deviceId, deviceToken: token, appPublicB64: appPublic });
    lastE2EConfig = { deviceId: deviceId, token: token, appPublic: appPublic };
    return window.E2E.configured();
  }

  function setE2ESession(deviceId, appPublicB64) {
    writeStorage(E2E_DEVICE_KEY, deviceId);
    writeStorage(E2E_APP_PUBLIC_KEY, appPublicB64);
    configureE2E();
  }

  function clearE2ESession() {
    writeStorage(E2E_DEVICE_KEY, "");
    writeStorage(E2E_APP_PUBLIC_KEY, "");
    lastE2EConfig = { deviceId: 0, token: "", appPublic: "" };
    if (window.E2E) {
      window.E2E.reset();
    }
  }

  function headerValue(headers, name) {
    var wanted = String(name || "").toLowerCase();
    var keys = Object.keys(headers || {});
    for (var i = 0; i < keys.length; i += 1) {
      if (keys[i].toLowerCase() === wanted) {
        return headers[keys[i]];
      }
    }
    return "";
  }

  // E2E 봉투로 보내고 **원형 응답**(status/headers/body)을 돌려준다.
  // 텍스트 파싱은 e2eRequest, 바이너리 처리는 requestBlob 이 맡는다.
  function e2eRaw(path, options) {
    var opts = options || {};
    var index = path.indexOf("?");
    var pathname = index >= 0 ? path.slice(0, index) : path;
    var query = index >= 0 ? path.slice(index + 1) : "";
    var headers = {};
    var body;
    if (opts.body !== undefined && opts.body !== null) {
      headers["content-type"] = "application/json";
      body = new window.TextEncoder().encode(JSON.stringify(opts.body));
    }
    return window.E2E.request({
      method: opts.method || "GET",
      path: pathname,
      query: query,
      headers: headers,
      body: body
    }).then(function (result) {
      if (result.status === 401) {
        setDeviceToken("");
        clearE2ESession();
        redirectToPairing("expired");
        throw new Error("기기 인증이 필요합니다. 페어링을 다시 진행하세요.");
      }
      return result;
    });
  }

  function e2eRequest(path, options) {
    return e2eRaw(path, options).then(function (result) {
      var contentType = headerValue(result.headers, "content-type");
      var text = new window.TextDecoder().decode(result.body || new Uint8Array());
      var data = contentType.indexOf("application/json") >= 0 ? JSON.parse(text) : text;
      if (result.status < 200 || result.status >= 300) {
        var message = data && data.detail ? data.detail : (data && data.error) || ("request failed: " + result.status);
        throw new Error(message);
      }
      return data;
    });
  }

  function request(path, options) {
    var opts = options || {};
    if (configureE2E()) {
      return e2eRequest(path, opts);
    }
    var headers = {};
    var config = {
      method: opts.method || "GET",
      headers: headers
    };
    var token = deviceToken();
    if (token) {
      headers["Authorization"] = "Bearer " + token;
    }
    if (opts.body !== undefined && opts.body !== null) {
      headers["Content-Type"] = "application/json";
      config.body = JSON.stringify(opts.body);
    }
    return fetch(BASE_URL + path, config).then(function (response) {
      if (response.status === 401) {
        setDeviceToken("");
        clearE2ESession();
        redirectToPairing("expired");
        throw new Error("기기 인증이 필요합니다. 페어링을 다시 진행하세요.");
      }
      var contentType = response.headers.get("content-type") || "";
      var parsed = contentType.indexOf("application/json") >= 0
        ? response.json()
        : response.text();
      return parsed.then(function (data) {
        if (!response.ok) {
          var message = data && data.detail ? data.detail : (data && data.error) || response.statusText;
          throw new Error(message || ("request failed: " + response.status));
        }
        return data;
      });
    });
  }

  function requestBlob(path) {
    // 이미지·원본 미디어용. `<img src>` 는 헤더를 붙일 수 없어 원격에서 401 이 되므로,
    // 호출부가 Blob 을 받아 objectURL 로 물려준다.
    if (configureE2E()) {
      return e2eRaw(path).then(function (result) {
        if (result.status < 200 || result.status >= 300) {
          throw new Error("request failed: " + result.status);
        }
        var contentType = headerValue(result.headers, "content-type") || "application/octet-stream";
        return new window.Blob([result.body], { type: contentType });
      });
    }
    var headers = {};
    var token = deviceToken();
    if (token) {
      headers["Authorization"] = "Bearer " + token;
    }
    return fetch(BASE_URL + path, { headers: headers }).then(function (response) {
      if (response.status === 401) {
        setDeviceToken("");
        clearE2ESession();
        redirectToPairing("expired");
        throw new Error("기기 인증이 필요합니다. 페어링을 다시 진행하세요.");
      }
      if (!response.ok) {
        throw new Error("request failed: " + response.status);
      }
      return response.blob();
    });
  }

  // --- 인증된 이미지 -------------------------------------------------------
  // `<img src>` 는 Authorization 헤더를 붙일 수 없다. 원격(기기 토큰)이나 E2E 접속에서는
  // 썸네일·원본 요청이 그대로 401 이 되어 그림이 뜨지 않는다("로딩 안 되는 이미지").
  // 그래서 이미지 표면은 전부 이 헬퍼를 거친다: 필요하면 바이트를 받아 objectURL 로 물린다.
  // 데스크톱(loopback)은 토큰이 없어 예전처럼 src 를 그대로 쓴다(추가 왕복 없음).
  var MEDIA_CACHE_LIMIT = 240;
  var mediaUrls = {};
  var mediaOrder = [];
  var mediaPending = {};

  function mediaNeedsAuth() {
    return Boolean(deviceToken()) || configureE2E();
  }

  function mediaUrl(path) {
    if (!path) {
      return Promise.reject(new Error("empty media path"));
    }
    if (mediaUrls[path]) {
      return Promise.resolve(mediaUrls[path]);
    }
    if (mediaPending[path]) {
      return mediaPending[path];
    }
    var pending = requestBlob(path).then(
      function (blob) {
        delete mediaPending[path];
        var url = window.URL.createObjectURL(blob);
        mediaUrls[path] = url;
        mediaOrder.push(path);
        // objectURL 은 해제 전까지 메모리에 남는다 — 화면을 오래 오가도 늘지 않게 상한을 둔다.
        while (mediaOrder.length > MEDIA_CACHE_LIMIT) {
          var old = mediaOrder.shift();
          if (!old || old === path || !mediaUrls[old]) {
            continue;
          }
          try {
            window.URL.revokeObjectURL(mediaUrls[old]);
          } catch (error) {
            /* 해제 실패는 무시 */
          }
          delete mediaUrls[old];
        }
        return url;
      },
      function (error) {
        delete mediaPending[path];
        throw error;
      }
    );
    mediaPending[path] = pending;
    return pending;
  }

  function attachImage(img, path) {
    if (!img) {
      return;
    }
    var target = path || img.getAttribute("data-media-path") || "";
    if (!target) {
      return;
    }
    if (!mediaNeedsAuth()) {
      img.src = target;
      return;
    }
    mediaUrl(target).then(
      function (url) {
        img.src = url;
      },
      function () {
        // 실패는 각 화면의 onerror 처리(빈 타일)가 맡는다.
        img.src = target;
      }
    );
  }

  function attachImages(root) {
    var container = root || document;
    // 동영상도 같은 경로(`data-media-path`)로 온다. `attachImage` 는 `.src` 만 채우므로
    // <img>·<video> 어느 쪽이든 그대로 쓸 수 있다 — 두 번 그리지 않도록 선택자만 넓힌다.
    var imgs = container.querySelectorAll("img[data-media-path], video[data-media-path]");
    Array.prototype.forEach.call(imgs, function (img) {
      attachImage(img);
    });
  }

  function releaseImages() {
    Object.keys(mediaUrls).forEach(function (path) {
      try {
        window.URL.revokeObjectURL(mediaUrls[path]);
      } catch (error) {
        /* 해제 실패는 무시 */
      }
    });
    mediaUrls = {};
    mediaOrder = [];
    mediaPending = {};
  }

  function encodeId(value) {
    return value === null || value === undefined ? "" : encodeURIComponent(value);
  }

  function openEventStream(handlers) {
    var options = handlers || {};
    if (configureE2E()) {
      // E2E 활성 시에는 SSE 를 쓰지 않는다(봉투는 단일 왕복이라 스트리밍 불가).
      // 호출부는 폴링으로 폴백한다.
      return {
        close: function () {},
        encrypted: true
      };
    }
    var stopped = false;
    var controller = null;
    var timer = null;
    var retry = 0;
    var lastEventId = "";

    function schedule() {
      if (stopped) {
        return;
      }
      var delay = Math.min(15000, 1000 * Math.pow(2, retry));
      retry += 1;
      timer = window.setTimeout(connect, delay);
    }

    function dispatchFrame(frame) {
      var event = "message";
      var data = [];
      var eventId = "";
      frame.split("\n").forEach(function (line) {
        if (line.indexOf(":") === 0) {
          return; // 주석/하트비트
        }
        if (line.indexOf("id:") === 0) {
          eventId = line.slice(3).trim();
        } else if (line.indexOf("event:") === 0) {
          event = line.slice(6).trim();
        } else if (line.indexOf("data:") === 0) {
          data.push(line.slice(5).trim());
        }
      });
      if (eventId) {
        lastEventId = eventId; // 재연결 시 중복 수신을 막는 커서
      }
      if (!data.length || !options.onEvent) {
        return;
      }
      var parsed = null;
      try {
        parsed = JSON.parse(data.join("\n"));
      } catch (error) {
        parsed = null;
      }
      options.onEvent(event, parsed);
    }

    function readStream(body) {
      var reader = body.getReader();
      var decoder = new window.TextDecoder();
      var buffer = "";
      function pump() {
        return reader.read().then(function (result) {
          if (result.done) {
            return null;
          }
          buffer += decoder.decode(result.value, { stream: true });
          var index = buffer.indexOf("\n\n");
          while (index >= 0) {
            dispatchFrame(buffer.slice(0, index));
            buffer = buffer.slice(index + 2);
            index = buffer.indexOf("\n\n");
          }
          return pump();
        });
      }
      return pump();
    }

    function connect() {
      if (stopped) {
        return;
      }
      controller = typeof window.AbortController !== "undefined" ? new window.AbortController() : null;
      var headers = { Accept: "text/event-stream" };
      var token = deviceToken();
      if (token) {
        headers["Authorization"] = "Bearer " + token;
      }
      if (lastEventId) {
        headers["Last-Event-ID"] = lastEventId; // 끊긴 지점부터 이어받는다
      }
      fetch(BASE_URL + "/api/events", {
        headers: headers,
        signal: controller ? controller.signal : undefined
      }).then(function (response) {
        if (response.status === 401) {
          // 기기가 회수·만료됐다. 재시도로는 회복되지 않으므로 페어링 화면으로 보낸다.
          stopped = true;
          setDeviceToken("");
          clearE2ESession();
          redirectToPairing("expired");
          if (options.onError) {
            options.onError(new Error("기기 인증이 필요합니다. 페어링을 다시 진행하세요."));
          }
          return null;
        }
        if (!response.ok || !response.body) {
          throw new Error("event stream failed: " + response.status);
        }
        retry = 0;
        if (options.onOpen) {
          options.onOpen();
        }
        return readStream(response.body);
      }).catch(function (error) {
        if (options.onError) {
          options.onError(error);
        }
      }).then(function () {
        if (options.onClose) {
          options.onClose();
        }
        schedule();
      });
    }

    connect();
    return {
      close: function () {
        stopped = true;
        if (timer) {
          window.clearTimeout(timer);
        }
        if (controller) {
          controller.abort();
        }
      }
    };
  }

  window.API = {
    baseUrl: BASE_URL,
    request: request,
    requestBlob: requestBlob,
    mediaNeedsAuth: mediaNeedsAuth,
    attachImage: attachImage,
    attachImages: attachImages,
    releaseImages: releaseImages,
    openEventStream: openEventStream,
    getDeviceToken: deviceToken,
    setDeviceToken: setDeviceToken,

    remoteStatus: function () {
      return request("/api/remote/status");
    },
    remoteEnable: function () {
      return request("/api/remote/enable", { method: "POST", body: {} });
    },
    remoteDisable: function () {
      return request("/api/remote/disable", { method: "POST", body: {} });
    },
    remoteRotate: function () {
      return request("/api/remote/rotate", { method: "POST", body: {} });
    },
    remoteRevokeDevice: function (id) {
      return request("/api/remote/devices/" + encodeId(id), { method: "DELETE" });
    },
    remoteRenameDevice: function (id, name) {
      return request("/api/remote/devices/" + encodeId(id), { method: "PATCH", body: { name: name } });
    },
    remoteRevokeAllDevices: function () {
      return request("/api/remote/devices", { method: "DELETE" });
    },
    remoteQrUrl: function (expiresAt) {
      // 만료 시각을 키로 쓴다 — 링크가 갱신되면 브라우저가 새 QR 을 받아온다.
      return BASE_URL + "/api/remote/qr.png?e=" + encodeId(expiresAt || Date.now());
    },
    pairClaim: function (token, name) {
      return request("/api/pair/claim", {
        method: "POST",
        body: { t: token, name: name || "" }
      });
    },
    notifyStatus: function () {
      return request("/api/notify/status");
    },
    notifyTest: function () {
      return request("/api/notify/test", { method: "POST", body: {} });
    },
    notifyRecent: function (limit) {
      return request("/api/notify/recent?limit=" + encodeId(limit || 20));
    },
    notifyRecentClear: function () {
      return request("/api/notify/recent", { method: "DELETE" });
    },
    notifyReportStatus: function () {
      return request("/api/notify/report/status");
    },
    notifyReportPreview: function (sinceMinutes) {
      var qs = sinceMinutes ? ("?since_minutes=" + encodeId(sinceMinutes)) : "";
      return request("/api/notify/report/preview" + qs);
    },
    notifyReportSend: function (sinceMinutes) {
      var body = sinceMinutes ? { since_minutes: sinceMinutes } : {};
      return request("/api/notify/report/send", { method: "POST", body: body });
    },

    getSettings: function () {
      return request("/api/settings");
    },
    getSites: function () {
      return request("/api/sites");
    },
    getTags: function () {
      return request("/api/tags");
    },
    getSources: function () {
      return request("/api/sources");
    },
    resolveUrl: function (url) {
      return request("/api/url/resolve?url=" + encodeURIComponent(url || ""));
    },
    buildUrl: function (site, key) {
      return request("/api/url/build?site=" + encodeURIComponent(site || "") +
        "&key=" + encodeURIComponent(key || ""));
    },
    getSourceKde: function (id) {
      return request("/api/sources/" + encodeId(id) + "/kde");
    },
    getSourceImages: function (id, limit) {
      return request("/api/sources/" + encodeId(id) + "/images?limit=" + encodeId(limit || 4));
    },
    // 여러 장인 게시물의 미디어 목록(넘겨보기). items[].url 이 이미지 주소다.
    getPostMedia: function (id) {
      return request("/api/posts/" + encodeId(id) + "/media");
    },
    // 글 본문·댓글 뷰어. 기록(.metadata/posts)이 있는 소스만 목록에 잡힌다.
    getPostRecords: function (options) {
      var opts = options || {};
      var params = [];
      if (opts.sourceId) {
        params.push("source_id=" + encodeId(opts.sourceId));
      }
      if (opts.query) {
        params.push("q=" + encodeURIComponent(opts.query));
      }
      params.push("limit=" + encodeId(opts.limit || 50));
      params.push("offset=" + encodeId(opts.offset || 0));
      return request("/api/post-records?" + params.join("&"));
    },
    getPostRecord: function (sourceId, postId) {
      return request("/api/post-records/" + encodeId(sourceId) + "/" + encodeURIComponent(postId));
    },
    getBrowseSites: function () { return request("/api/browse/sites"); },
    getBrowsePosts: function (options) {
      var opts = options || {};
      var params = [];
      if (opts.site) {
        params.push("site=" + encodeId(opts.site));
      }
      if (opts.sourceId) {
        params.push("source_id=" + encodeId(opts.sourceId));
      }
      if (opts.q) {
        params.push("q=" + encodeURIComponent(opts.q));
      }
      if (opts.tag) {
        params.push("tag=" + encodeURIComponent(opts.tag));
      }
      if (opts.sort) {
        params.push("sort=" + encodeId(opts.sort));
      }
      // 세션 시드: 시드 기반 정렬(foryou·random)에서 다음 페이지를 같은 순서로 이어 받는다.
      if (opts.seed) {
        params.push("seed=" + encodeURIComponent(opts.seed));
      }
      // 피드백 필터(좋아요·북마크·숨김 관리). 빈 값은 «전체 보기» 라 보내지 않는다.
      if (opts.only) {
        params.push("only=" + encodeId(opts.only));
      }
      params.push("limit=" + encodeId(opts.limit || 50));
      params.push("offset=" + encodeId(opts.offset || 0));
      return request("/api/browse/posts?" + params.join("&"));
    },
    getBrowsePost: function (sourceId, postId) {
      return request("/api/browse/post/" + encodeId(sourceId) + "/" + encodeURIComponent(postId));
    },
    // 로컬 피드백 저장(좋아요·북마크·숨김). 세 플래그가 모두 false 면 서버가 행을 지운다.
    setBrowseFeedback: function (payload) {
      return request("/api/browse/feedback", { method: "POST", body: payload || {} });
    },
    getSourcePostTags: function (id, limit) {
      return request("/api/sources/" + encodeId(id) + "/post-tags?limit=" +
        encodeId(limit || 80));
    },
    getSchedulerStatus: function () {
      return request("/api/scheduler/status");
    },
    schedulerToggle: function (enabled) {
      return request("/api/scheduler/toggle", {
        method: "POST",
        body: enabled === undefined ? {} : { enabled: enabled }
      });
    },
    getDashboardLive: function () {
      return request("/api/dashboard/live");
    },
    getHomeActivity: function (limit) {
      return request("/api/home/activity?limit=" + (limit || 30));
    },
    getHomeRecent: function (limit, sort, offset) {
      return request(
        "/api/home/recent?limit=" + (limit || 12) +
        "&sort=" + encodeURIComponent(sort || "posted") +
        "&offset=" + (offset || 0)
      );
    },
    getConsoleSources: function () {
      return request("/api/console/sources");
    },
    getArtists: function () {
      return request("/api/artists");
    },
    setArtistRegion: function (id, values) {
      return request("/api/artists/" + encodeId(id) + "/region", {
        method: "PUT",
        body: { values: values || [] }
      });
    },
    setArtistRating: function (id, value) {
      return request("/api/artists/" + encodeId(id) + "/rating", {
        method: "PUT",
        body: { value: value || null }
      });
    },
    approveArtistTag: function (tagId) {
      return request("/api/artists/pending/" + encodeId(tagId) + "/approve", {
        method: "POST"
      });
    },
    rejectArtistTag: function (tagId) {
      return request("/api/artists/pending/" + encodeId(tagId) + "/reject", {
        method: "POST"
      });
    },
    getRecommendations: function (query) {
      return request("/api/recommendations" + (query ? "?" + query : ""));
    },
    getRecommendStatus: function () {
      return request("/api/recommendations/status");
    },
    refreshRecommendations: function (payload) {
      return request("/api/recommendations/refresh", { method: "POST", body: payload || {} });
    },
    quickDownload: function (payload) {
      return request("/api/quick-download", { method: "POST", body: payload || {} });
    },
    watcherToggle: function (enabled) {
      return request("/api/watcher/toggle", {
        method: "POST",
        body: { enabled: enabled }
      });
    },
    saveSettings: function (payload) {
      return request("/api/settings", { method: "POST", body: payload });
    },
    openGalleryConfig: function () {
      return request("/api/settings/reveal-gallery-config", { method: "POST", body: {} });
    },

    getItems: function (folderId) {
      return request("/api/explorer/items?folder_id=" + encodeId(folderId));
    },
    getTree: function () {
      return request("/api/explorer/tree");
    },
    getPath: function (folderId) {
      return request("/api/explorer/path?folder_id=" + encodeId(folderId));
    },

    getFolder: function (id) {
      return request("/api/folders/" + encodeId(id));
    },
    getFolders: function () {
      return request("/api/folders");
    },
    createFolder: function (payload) {
      return request("/api/folders", { method: "POST", body: payload });
    },
    updateFolder: function (id, payload) {
      return request("/api/folders/" + encodeId(id), { method: "PUT", body: payload });
    },
    deleteFolder: function (id) {
      return request("/api/folders/" + encodeId(id), { method: "DELETE" });
    },

    getSource: function (id) {
      return request("/api/sources/" + encodeId(id));
    },
    // 과거 재조회 감사(원격 소실). limit=1 은 배지용 건수만 받는다.
    getAudit: function (options) {
      var opts = options || {};
      var query = [];
      if (opts.sourceId) query.push("source_id=" + encodeId(opts.sourceId));
      if (opts.state) query.push("state=" + encodeURIComponent(opts.state));
      if (opts.limit) query.push("limit=" + encodeId(opts.limit));
      return request("/api/agent/audit" + (query.length ? "?" + query.join("&") : ""));
    },
    runAudit: function (sourceId) {
      return request("/api/sources/" + encodeId(sourceId) + "/audit", { method: "POST", body: {} });
    },
    ignoreMissing: function (missingId) {
      return request("/api/audit/missing/" + encodeId(missingId) + "/ignore", {
        method: "POST",
        body: {}
      });
    },
    createSource: function (payload) {
      return request("/api/sources", { method: "POST", body: payload });
    },
    previewBulkSources: function (payload) {
      return request("/api/sources/bulk/preview", { method: "POST", body: payload || {} });
    },
    commitBulkSources: function (payload) {
      return request("/api/sources/bulk", { method: "POST", body: payload || {} });
    },
    exportListBundle: function (folderId) {
      var query = folderId !== null && folderId !== undefined && folderId !== ""
        ? "?folder_id=" + encodeId(folderId)
        : "";
      return request("/api/lists/export" + query);
    },
    importListBundle: function (payload) {
      return request("/api/lists/import", { method: "POST", body: payload || {} });
    },
    updateSource: function (id, payload) {
      return request("/api/sources/" + encodeId(id), { method: "PUT", body: payload });
    },
    refreshTwitterSource: function (id) {
      return request("/api/sources/" + encodeId(id) + "/refresh-twitter", { method: "POST" });
    },
    deleteSource: function (id) {
      return request("/api/sources/" + encodeId(id), { method: "DELETE" });
    },
    getSourceReactiveRule: function (id) {
      return request("/api/sources/" + encodeId(id) + "/reactive-rule");
    },
    saveSourceReactiveRule: function (id, payload) {
      return request("/api/sources/" + encodeId(id) + "/reactive-rule", {
        method: "POST",
        body: payload || {},
      });
    },
    deleteSourceReactiveRule: function (id) {
      return request("/api/sources/" + encodeId(id) + "/reactive-rule", { method: "DELETE" });
    },
    downloadSource: function (payload) {
      return request("/api/sources/download", { method: "POST", body: payload || {} });
    },
    stopSource: function (id) {
      return request("/api/sources/" + encodeId(id) + "/stop", { method: "POST", body: {} });
    },

    batchMove: function (items, targetFolderId) {
      return request("/api/explorer/batch-move", {
        method: "POST",
        body: { items: items, target_folder_id: targetFolderId }
      });
    },
    batchEdit: function (items, fields, depth) {
      return request("/api/explorer/batch-edit", {
        method: "POST",
        body: { items: items, fields: fields, depth: depth === undefined ? null : depth }
      });
    },
    batchDelete: function (items) {
      return request("/api/explorer/batch-delete", { method: "POST", body: { items: items } });
    },
    batchRun: function (items) {
      return request("/api/explorer/batch-run", { method: "POST", body: { items: items } });
    },
    reorderExplorer: function (type, parentId, orderedIds) {
      return request("/api/explorer/reorder", {
        method: "POST",
        body: { type: type, parent_id: parentId, ordered_ids: orderedIds }
      });
    },
    reorderProfiles: function (orderedIds) {
      return request("/api/profiles/reorder", {
        method: "POST",
        body: { ordered_ids: orderedIds }
      });
    },
    reorderProfileGroups: function (orderedIds) {
      return request("/api/profile-groups/reorder", {
        method: "POST",
        body: { ordered_ids: orderedIds }
      });
    },

    getProfiles: function () {
      return request("/api/profiles");
    },
    getProfile: function (id) {
      return request("/api/profiles/" + encodeId(id));
    },
    createProfile: function (payload) {
      return request("/api/profiles", { method: "POST", body: payload });
    },
    updateProfile: function (id, payload) {
      return request("/api/profiles/" + encodeId(id), { method: "PUT", body: payload });
    },
    deleteProfile: function (id) {
      return request("/api/profiles/" + encodeId(id), { method: "DELETE" });
    },
    resetProfile: function (id) {
      return request("/api/profiles/" + encodeId(id) + "/reset", { method: "POST", body: {} });
    },
    setProfileDefault: function (id, value) {
      return request("/api/profiles/" + encodeId(id) + "/default", {
        method: "POST",
        body: { value: value !== false }
      });
    },
    getProfileLearning: function (id, limit) {
      return request("/api/profiles/" + encodeId(id) + "/learning?limit=" + encodeId(limit || 30));
    },
    getAllProfileLearning: function (limit) {
      // 프로파일 목록 화면은 프로파일마다 학습 이벤트를 따로 받았다(2+N 요청).
      // 한 번에 받아 프로파일 수와 무관하게 1요청으로 만든다.
      return request("/api/profile-learning?limit=" + encodeId(limit || 30));
    },
    getProfilePacing: function (id, history) {
      return request("/api/profiles/" + encodeId(id) + "/pacing?history=" + encodeId(history || 20));
    },
    setProfilePacing: function (id, payload) {
      return request("/api/profiles/" + encodeId(id) + "/pacing", {
        method: "POST",
        body: payload || {}
      });
    },
    clearProfilePacing: function (id, reason) {
      return request(
        "/api/profiles/" + encodeId(id) + "/pacing?reason=" + encodeURIComponent(reason || ""),
        { method: "DELETE" }
      );
    },
    getAgentPacing: function (options) {
      var opts = options || {};
      var query = [];
      if (opts.profileId) {
        query.push("profile_id=" + encodeId(opts.profileId));
      }
      query.push("since_event_id=" + encodeId(opts.sinceEventId || 0));
      query.push("since_journal_id=" + encodeId(opts.sinceJournalId || 0));
      query.push("limit=" + encodeId(opts.limit || 100));
      return request("/api/agent/pacing?" + query.join("&"));
    },
    getAgentJournal: function (options) {
      var opts = options || {};
      var query = ["since_id=" + encodeId(opts.sinceId || 0), "limit=" + encodeId(opts.limit || 100)];
      if (opts.profileId) {
        query.push("profile_id=" + encodeId(opts.profileId));
      }
      return request("/api/agent/journal?" + query.join("&"));
    },
    addAgentJournal: function (payload) {
      return request("/api/agent/journal", { method: "POST", body: payload || {} });
    },
    altStatus: function (kind, id) {
      var base = kind === "folder" ? "/api/folders/" : "/api/sources/";
      return request(base + encodeId(id) + "/alt-status");
    },
    altSync: function (kind, id, which) {
      var base = kind === "folder" ? "/api/folders/" : "/api/sources/";
      return request(base + encodeId(id) + "/alt-sync", {
        method: "POST",
        body: { kind: which || "both" }
      });
    },
    altPrune: function (id, which) {
      return request("/api/sources/" + encodeId(id) + "/alt-prune", {
        method: "POST",
        body: { kind: which || "both" }
      });
    },
    metadataStatus: function (kind, id) {
      var base = kind === "folder" ? "/api/folders/" : "/api/sources/";
      return request(base + encodeId(id) + "/metadata-status");
    },
    metadataMigrate: function (kind, id, payload) {
      var base = kind === "folder" ? "/api/folders/" : "/api/sources/";
      return request(base + encodeId(id) + "/metadata-migrate", {
        method: "POST",
        body: payload || {}
      });
    },
    metadataMigrateAll: function (payload) {
      return request("/api/metadata/migrate", {
        method: "POST",
        body: payload || {}
      });
    },
    getSourceLogs: function (id, status) {
      return request("/api/sources/" + encodeId(id) + "/logs" +
        (status ? "?status=" + encodeId(status) : ""));
    },
    relearnSource: function (id) {
      return request("/api/sources/" + encodeId(id) + "/relearn", { method: "POST", body: {} });
    },
    relearnFolder: function (id) {
      return request("/api/folders/" + encodeId(id) + "/relearn", { method: "POST", body: {} });
    },
    revealSource: function (id) {
      return request("/api/sources/" + encodeId(id) + "/reveal", { method: "POST", body: {} });
    },
    revealFolder: function (id) {
      return request("/api/folders/" + encodeId(id) + "/reveal", { method: "POST", body: {} });
    },
    revealRescuedStore: function () {
      return request("/api/library/reveal-rescued", { method: "POST", body: {} });
    },
    getRemoteNetworkLink: function (kind, id) {
      var q = "?kind=" + encodeURIComponent(kind);
      if (id !== null && id !== undefined && id !== "") {
        q += "&id=" + encodeURIComponent(id);
      }
      return request("/api/remote/network-link" + q);
    },
    launchProfile: function (id, url) {
      return request("/api/profiles/" + encodeId(id) + "/launch", {
        method: "POST",
        body: { url: url || null }
      });
    },
    issuePixivToken: function (id) {
      return request("/api/profiles/" + encodeId(id) + "/pixiv-token", {
        method: "POST",
        body: {}
      });
    },
    getSiteCredentials: function (site) {
      return request("/api/site-credentials/" + encodeId(site));
    },
    setSiteCredentials: function (site, values) {
      return request("/api/site-credentials/" + encodeId(site), {
        method: "POST",
        body: { values: values || {} }
      });
    },
    getLaunchingProfiles: function () {
      return request("/api/profiles/launching");
    },

    getProfileGroups: function () {
      return request("/api/profile-groups");
    },
    createProfileGroup: function (payload) {
      return request("/api/profile-groups", { method: "POST", body: payload });
    },
    updateProfileGroup: function (id, payload) {
      return request("/api/profile-groups/" + encodeId(id), { method: "PUT", body: payload });
    },
    deleteProfileGroup: function (id) {
      return request("/api/profile-groups/" + encodeId(id), { method: "DELETE" });
    },
    resetProfileGroup: function (id) {
      return request("/api/profile-groups/" + encodeId(id) + "/reset", {
        method: "POST",
        body: {}
      });
    },
    setProfileGroupDefault: function (id, value) {
      return request("/api/profile-groups/" + encodeId(id) + "/default", {
        method: "POST",
        body: { value: value !== false }
      });
    },

    getReactiveRules: function () {
      return request("/api/reactive-rules");
    },
    createReactiveRule: function (payload) {
      return request("/api/reactive-rules", { method: "POST", body: payload });
    },
    updateReactiveRule: function (id, payload) {
      return request("/api/reactive-rules/" + encodeId(id), { method: "PUT", body: payload });
    },
    deleteReactiveRule: function (id) {
      return request("/api/reactive-rules/" + encodeId(id), { method: "DELETE" });
    },

    getWatcherStatus: function () {
      return request("/api/watcher/status");
    },
    getWatcherEvents: function (since) {
      return request("/api/watcher/events?since=" + encodeId(since || 0));
    },

    getLogs: function (params) {
      var p = params || {};
      var qs = [];
      ["level", "category", "status", "scope", "source_id", "folder_id", "profile_id",
        "q", "limit", "offset"].forEach(function (key) {
        if (p[key] !== undefined && p[key] !== null && p[key] !== "") {
          qs.push(encodeURIComponent(key) + "=" + encodeURIComponent(p[key]));
        }
      });
      return request("/api/logs" + (qs.length ? "?" + qs.join("&") : ""));
    },
    getLogStats: function () {
      return request("/api/logs/stats");
    },
    resolveLog: function (id, resolution) {
      return request("/api/logs/" + encodeId(id) + "/resolve", {
        method: "POST",
        body: { resolution: resolution || null }
      });
    },
    ignoreLog: function (id, note) {
      return request("/api/logs/" + encodeId(id) + "/ignore", {
        method: "POST",
        body: { resolution: note || null }
      });
    },
    retryLog: function (id) {
      return request("/api/logs/" + encodeId(id) + "/retry", { method: "POST", body: {} });
    },
    deleteLog: function (id) {
      return request("/api/logs/" + encodeId(id), { method: "DELETE" });
    },
    clearLogs: function (payload) {
      return request("/api/logs/clear", { method: "POST", body: payload || {} });
    },
    getTrash: function () {
      return request("/api/trash");
    },
    restoreTrash: function (id) {
      return request("/api/trash/" + encodeId(id) + "/restore", { method: "POST", body: {} });
    },
    deleteTrash: function (id) {
      return request("/api/trash/" + encodeId(id), { method: "DELETE" });
    },
    pruneTrash: function (dryRun) {
      return request("/api/trash/prune" + (dryRun ? "?dry_run=true" : ""), {
        method: "POST",
        body: {}
      });
    },
    toggleWatcher: function (payload) {
      return request("/api/watcher/toggle", { method: "POST", body: payload || {} });
    },

    peerConfig: function () {
      return request("/api/peer/config");
    },
    peerConfigSave: function (payload) {
      return request("/api/peer/config", { method: "POST", body: payload || {} });
    },
    peerTokenRegenerate: function () {
      return request("/api/peer/token/regenerate", { method: "POST", body: {} });
    },
    peerTest: function (nodeId) {
      return request("/api/peer/test", { method: "POST", body: { node_id: nodeId } });
    },
    peerSync: function (payload) {
      return request("/api/peer/sync", { method: "POST", body: payload || {} });
    },
    peerStatus: function () {
      return request("/api/peer/status");
    },
    peerSyncStop: function () {
      return request("/api/peer/sync/stop", { method: "POST", body: {} });
    },

    friendOverview: function () {
      return request("/api/friends");
    },
    friendSettingsSave: function (payload) {
      return request("/api/friends/settings", { method: "POST", body: payload || {} });
    },
    friendInvite: function (payload) {
      return request("/api/friends/invite", { method: "POST", body: payload || {} });
    },
    friendInviteRevoke: function (code) {
      return request("/api/friends/invite/revoke", { method: "POST", body: { code: code } });
    },
    friendOpen: function (code) {
      return request("/api/friends/open", { method: "POST", body: { code: code } });
    },
    friendRequestAccept: function (id) {
      return request("/api/friends/requests/" + encodeId(id) + "/accept", { method: "POST", body: {} });
    },
    friendRequestReject: function (id) {
      return request("/api/friends/requests/" + encodeId(id) + "/reject", { method: "POST", body: {} });
    },
    friendRequestCancel: function (id) {
      return request("/api/friends/requests/" + encodeId(id) + "/cancel", { method: "POST", body: {} });
    },
    friendUpdate: function (id, payload) {
      return request("/api/friends/" + encodeId(id), { method: "PUT", body: payload || {} });
    },
    friendDelete: function (id, notify) {
      return request("/api/friends/" + encodeId(id) + (notify === false ? "?notify=false" : ""), { method: "DELETE" });
    },
    friendStatus: function () {
      return request("/api/friends/status");
    },
    friendRefresh: function (id) {
      return request("/api/friends/" + encodeId(id) + "/refresh", { method: "POST", body: {} });
    },
    friendSources: function (id) {
      return request("/api/friends/" + encodeId(id) + "/sources");
    },
    friendGaps: function (id, sites) {
      var query = (sites || [])
        .filter(function (key) {
          return Boolean(key);
        })
        .map(function (key) {
          return "sites=" + encodeURIComponent(key);
        })
        .join("&");
      return request("/api/friends/" + encodeId(id) + "/gaps" + (query ? "?" + query : ""));
    },
    friendSync: function (id, payload) {
      return request("/api/friends/" + encodeId(id) + "/sync", {
        method: "POST",
        body: payload || { dry_run: false }
      });
    },
    friendSyncStop: function () {
      return request("/api/friends/sync/stop", { method: "POST", body: {} });
    },
    friendRequestCollect: function (id, payload) {
      return request("/api/friends/" + encodeId(id) + "/request", { method: "POST", body: payload || {} });
    },

    getVersion: function () {
      return request("/api/version");
    },
    checkUpdate: function () {
      return request("/api/update/check", { method: "POST", body: {} });
    },
    getUpdateStatus: function () {
      return request("/api/update/status");
    },
    applyUpdate: function () {
      return request("/api/update/apply", { method: "POST", body: {} });
    }
  };
})(window);
