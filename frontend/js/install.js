/* LAFhvst 홈 화면 추가(A2HS) 안내.
 *
 * 폰에서 원격 접속을 하면 보통 브라우저 탭으로 열린다. 탭으로 쓰면 주소창이 화면을 먹고,
 * 오프라인 셸·홈 아이콘·전체 화면이 없다. 그래서 설치를 한 번 안내한다.
 *
 * - Chrome/Edge/Android: `beforeinstallprompt` 를 잡아 두었다가 버튼 클릭 시 prompt() 를 부른다
 *   (브라우저 기본 미니 배너 대신 앱 안에서 한 번만 묻는다).
 * - iOS/Safari: 설치 프롬프트 API 가 없어 "공유 → 홈 화면에 추가" 안내 문구만 보여준다.
 * - 이미 설치되어 standalone 으로 실행 중이면 아무것도 보여주지 않는다.
 * - '닫기'는 세션 동안만 기억한다(다음 방문에 다시 한 번 안내).
 */
(function (window, document) {
  "use strict";

  var BANNER_ID = "installBanner";
  var TEXT_ID = "installText";
  var ADD_ID = "installAddBtn";
  var DISMISS_ID = "installDismissBtn";
  var DISMISS_KEY = "lafInstallDismissed";

  var deferred = null;

  function byId(id) {
    return document.getElementById(id);
  }

  function isStandalone() {
    try {
      if (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) {
        return true;
      }
    } catch (error) {
      /* matchMedia 없는 환경은 아래 navigator.standalone 으로 판단 */
    }
    return !!(window.navigator && window.navigator.standalone);
  }

  function isIos() {
    var navigator = window.navigator || {};
    var ua = navigator.userAgent || "";
    if (/iPad|iPhone|iPod/.test(ua)) {
      return true;
    }
    // iPadOS 13+ 는 데스크톱 UA(Macintosh)로 보고한다 — 터치 지원 여부로 구분한다.
    return /Macintosh/.test(ua) && navigator.maxTouchPoints > 1;
  }

  function dismissed() {
    try {
      return window.sessionStorage.getItem(DISMISS_KEY) === "1";
    } catch (error) {
      return false;
    }
  }

  function markDismissed() {
    try {
      window.sessionStorage.setItem(DISMISS_KEY, "1");
    } catch (error) {
      /* 저장소 차단 환경은 무시 */
    }
  }

  function hide() {
    var banner = byId(BANNER_ID);
    if (banner) {
      banner.classList.add("hidden");
    }
  }

  function show(text, withButton) {
    var banner = byId(BANNER_ID);
    if (!banner) {
      return;
    }
    var label = byId(TEXT_ID);
    if (label && text) {
      label.textContent = text;
    }
    var addBtn = byId(ADD_ID);
    if (addBtn) {
      addBtn.classList.toggle("hidden", !withButton);
    }
    banner.classList.remove("hidden");
  }

  function wire() {
    var addBtn = byId(ADD_ID);
    if (addBtn) {
      addBtn.addEventListener("click", function () {
        var prompt = deferred;
        deferred = null;
        hide();
        if (prompt && prompt.prompt) {
          // prompt() 는 사용자 제스처 안에서만 동작한다.
          prompt.prompt();
        }
      });
    }
    var dismissBtn = byId(DISMISS_ID);
    if (dismissBtn) {
      dismissBtn.addEventListener("click", function () {
        markDismissed();
        hide();
      });
    }
    if (isStandalone() || dismissed()) {
      hide();
      return;
    }
    if (isIos()) {
      show("Safari 공유 버튼 → '홈 화면에 추가'를 누르면 전체 화면 앱처럼 열립니다.", false);
    }
    // 그 외 브라우저는 beforeinstallprompt 가 올 때까지 배너를 숨긴다
    // (설치가 불가능한 환경에서 설치를 권하지 않는다).
  }

  window.addEventListener("beforeinstallprompt", function (event) {
    if (isStandalone() || dismissed()) {
      return;
    }
    if (event.preventDefault) {
      event.preventDefault();
    }
    deferred = event;
    show("홈 화면에 추가하면 전체 화면으로 열리고, 오프라인에서도 화면이 뜹니다.", true);
  });

  window.addEventListener("appinstalled", function () {
    deferred = null;
    hide();
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", wire);
  } else {
    wire();
  }
})(window, document);
