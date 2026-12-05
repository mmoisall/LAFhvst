/* LAFhvst 원격 제어 PWA 서비스 워커.
 *
 * 원칙
 * - 앱 셸(정적 자산)만 캐시한다. API JSON 응답은 절대 캐시하지 않는다(인증/권한 문제).
 * - 썸네일 이미지(GET, image/*)만 캐시해 릴레이 대역폭을 줄인다(개수 상한 + 오래된 것부터 제거).
 * - 탐색(navigation)은 네트워크 우선, 실패 시 캐시된 셸로 폴백한다.
 *
 * 참고: 서비스 워커는 보안 컨텍스트(https 또는 localhost)에서만 등록된다.
 * 릴레이(https)로 접속하면 동작하고, 같은 네트워크의 http 접속에서는 등록되지 않는다.
 *
 * 셸(HTML/JS/CSS)을 바꾼 릴리스에서는 SHELL_CACHE 버전을 올려야 한다.
 * (캐시 이름이 같으면 activate 가 이전 셸을 지우지 않아 예전 JS 가 계속 서빙된다)
 */

// 셸이 바뀐 병합 릴리스: v24(UI 병합) 를 넘어 v25 로 올린다(기기 감사·이름 변경, api.js ?v=85, remote.js ?v=84, style.css ?v=85).
// v28: api.js 에 인증 미디어 경로(requestBlob) 추가 — 썸네일을 기기 토큰으로 받아온다.
// v29: db.js ?v=89 — 터치 UI 를 기기 단위로 고정(마우스 PC 는 데스크톱 컨트롤 유지).
// v30: db.js ?v=90 — 폴더 이름 한 번 누르기로 바로 진입(더블탭 → 메뉴 2단계 제거).
// v31: db.js ?v=91 — 사이트 칩 아이콘을 번들 아이콘(icons/sites/*.png)으로 폴백.
// v32: db.js ?v=94 — 칩 정사각 폭을 인라인으로도 지정(옛 style.css 를 물고 있는 기기 대응).
// v33: db.js ?v=95 — 아이콘이 있으면 글자 배지 노드를 만들지 않는다(아이콘 뒤 글자 레이어 제거).
// v34: db.js ?v=96 — 원격 칩 아이콘도 `/api/favicon`(서버가 호스트 캐시를 내려준다)을 쓴다.
// v35: db.js ?v=97 — 파비콘 URL 에 `&v=2`, 기기에 남은 저해상도 응답(max-age)을 갈아낸다.
var SHELL_CACHE = "lafhvst-shell-v37";
// v2: 예전 번들 폴백이 `/api/favicon` URL 로 캐시해 둔 저해상도 아이콘을 버린다.
var IMAGE_CACHE = "lafhvst-img-v2";
var IMAGE_LIMIT = 150;
var CACHE_PREFIX = "lafhvst-";

// 서비스 워커의 스코프가 곧 앱의 base 다. 앱은 서브패스(릴레이 `/h/<host_id>/`)에 마운트될 수
// 있으므로 셸 자산은 **스코프 상대**로 계산한다(루트 절대 경로는 그 배포에서 404 가 된다).
var SCOPE_URL = self.registration.scope;

function scopeUrl(relative) {
  return new URL(relative, SCOPE_URL).href;
}

/** 스코프를 뺀 앱 내부 경로: "/h/<host_id>/api/x" → "/api/x" (루트 스코프면 그대로). */
function relativePath(pathname) {
  var base = new URL(SCOPE_URL).pathname.replace(/\/$/, "");
  if (base && pathname.indexOf(base) === 0) {
    return pathname.slice(base.length) || "/";
  }
  return pathname;
}

var SHELL_ASSETS = [
  "",
  "index.html",
  "pair.html",
  "css/style.css",
  "css/themes.css",
  "js/api.js",
  "js/e2e.js",
  "js/pairing.js",
  "js/app.js",
  "js/remote.js",
  "js/install.js",
  "js/nav.js",
  "js/peer.js",
  "js/theme.js",
  "manifest.webmanifest",
  "icons/icon-192.png"
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(SHELL_CACHE).then(function (cache) {
      return Promise.all(
        SHELL_ASSETS.map(function (url) {
          var target = scopeUrl(url);
          return cache.add(new Request(target, { cache: "reload" })).catch(function () {
            return null; // 개별 실패는 무시한다(오프라인 셸은 최선 노력)
          });
        })
      );
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys.map(function (key) {
          if (key.indexOf(CACHE_PREFIX) === 0 && key !== SHELL_CACHE && key !== IMAGE_CACHE) {
            return caches.delete(key);
          }
          return null;
        })
      );
    }).then(function () {
      return self.clients.claim();
    })
  );
});

function isImageRequest(request, url) {
  if (request.method !== "GET" || url.origin !== self.location.origin) {
    return false;
  }
  var path = relativePath(url.pathname);
  if (path.indexOf("/api/") !== 0) {
    return false;
  }
  if (path.indexOf("/api/pair/") === 0 || path.indexOf("/api/remote/") === 0) {
    return false;
  }
  if (request.destination === "image") {
    return true;
  }
  return /(thumbnail|images\/\d+|favicon)/.test(path);
}

function trimCache(cache, limit) {
  return cache.keys().then(function (keys) {
    if (keys.length <= limit) {
      return null;
    }
    return Promise.all(
      keys.slice(0, keys.length - limit).map(function (key) {
        return cache.delete(key);
      })
    );
  });
}

function cacheFirstImage(request) {
  return caches.open(IMAGE_CACHE).then(function (cache) {
    return cache.match(request).then(function (cached) {
      if (cached) {
        return cached;
      }
      return fetch(request).then(function (response) {
        var type = response.headers.get("content-type") || "";
        if (response.ok && type.indexOf("image/") === 0) {
          cache.put(request, response.clone()).then(function () {
            return trimCache(cache, IMAGE_LIMIT);
          });
        }
        return response;
      });
    });
  });
}

function networkFirstShell(request) {
  return fetch(request).catch(function () {
    // 오프라인에서도 **요청한 페이지**를 보여준다. 셸 캐시에 pair.html 이 있으므로
    // 설치된 앱을 페어링 화면으로 열어도 대시보드로 튕기지 않는다(등록 안내가 사라지던 문제).
    return caches.match(request).then(function (exact) {
      return exact || caches.match(SCOPE_URL) || caches.match(scopeUrl("index.html"));
    });
  });
}

self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET") {
    return;
  }
  var url;
  try {
    url = new URL(request.url);
  } catch (error) {
    return;
  }
  if (url.origin !== self.location.origin) {
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(networkFirstShell(request));
    return;
  }
  if (isImageRequest(request, url)) {
    event.respondWith(cacheFirstImage(request));
    return;
  }
  var path = relativePath(url.pathname);
  if (path.indexOf("/api/") === 0) {
    return; // API JSON 은 캐시하지 않는다(기본 네트워크 경로)
  }
  if (/^\/(css|js|icons|assets)\//.test(path)) {
    event.respondWith(
      caches.match(request).then(function (cached) {
        if (cached) {
          return cached;
        }
        return fetch(request).then(function (response) {
          if (response.ok) {
            caches.open(SHELL_CACHE).then(function (cache) {
              cache.put(request, response.clone());
            });
          }
          return response;
        });
      })
    );
  }
});
