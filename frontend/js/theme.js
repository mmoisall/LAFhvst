/* LAFhvst 다중 테마 관리자.
 *
 * 동작 방식
 * - <html data-theme="..."> 속성을 심어 css/themes.css 의 CSS 변수 오버라이드를 적용한다.
 * - 기본 테마는 "dark"(기존 스타일 그대로). 알 수 없는 값은 dark 로 폴백된다.
 * - 선택 즉시 적용 + localStorage("lafhvst-theme") 저장(브라우저/기기 단위).
 * - 각 HTML <head> 의 인라인 스니펫이 첫 페인트 전에 속성을 심어 테마 깜빡임(FOUC)을 막는다.
 *
 * 새 테마 추가 방법
 * - 1) css/themes.css 에 [data-theme="<id>"] { ... } 블록 추가
 * - 2) 아래 THEMES 배열에 { id, label, metaColor } 항목 추가
 */
(function (window, document) {
  "use strict";

  var STORAGE_KEY = "lafhvst-theme";
  var DEFAULT_THEME = "dark";

  var THEMES = [
    { id: "dark", label: "Dark (기본)", metaColor: "#000000" },
    { id: "light", label: "Light (주간)", metaColor: "#eef1f6" },
    { id: "paper", label: "Paper (세피아 편집)", metaColor: "#f3ecdd" },
    { id: "oled", label: "OLED 블랙", metaColor: "#000000" },
    { id: "neon", label: "Neon (퍼플 글로우)", metaColor: "#08060f" },
    { id: "terminal", label: "Terminal (모노 그린)", metaColor: "#060906" }
  ];

  function findTheme(id) {
    for (var i = 0; i < THEMES.length; i += 1) {
      if (THEMES[i].id === id) {
        return THEMES[i];
      }
    }
    return null;
  }

  function normalize(id) {
    return findTheme(id) ? id : DEFAULT_THEME;
  }

  function currentTheme() {
    return normalize(document.documentElement.getAttribute("data-theme"));
  }

  function updateMetaColor(theme) {
    if (!theme.metaColor) {
      return;
    }
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute("content", theme.metaColor);
    }
  }

  function saveTheme(id) {
    try {
      window.localStorage.setItem(STORAGE_KEY, id);
    } catch (error) {
      /* 프라이버시 모드 등 저장 실패는 무시 — 세션 동안은 유지된다 */
    }
  }

  function syncSelect() {
    var select = document.getElementById("themeSelect");
    if (select) {
      select.value = currentTheme();
    }
  }

  function applyTheme(id, options) {
    var theme = findTheme(normalize(id));
    document.documentElement.setAttribute("data-theme", theme.id);
    updateMetaColor(theme);
    saveTheme(theme.id);
    if (!(options && options.silent)) {
      /* 전환 애니메이션: themes.css 의 .theme-switching 트랜지션이 색을 부드럽게 바꾼다 */
      document.documentElement.classList.add("theme-switching");
      window.setTimeout(function () {
        document.documentElement.classList.remove("theme-switching");
      }, 340);
    }
    syncSelect();
    return theme.id;
  }

  function initSelect() {
    var select = document.getElementById("themeSelect");
    if (!select) {
      return;
    }
    select.innerHTML = "";
    THEMES.forEach(function (theme) {
      var option = document.createElement("option");
      option.value = theme.id;
      option.textContent = theme.label;
      select.appendChild(option);
    });
    select.value = currentTheme();
    select.addEventListener("change", function () {
      applyTheme(select.value);
    });
  }

  function init() {
    var saved = "";
    try {
      saved = window.localStorage.getItem(STORAGE_KEY) || "";
    } catch (error) {
      saved = "";
    }
    applyTheme(saved || DEFAULT_THEME, { silent: true });
    initSelect();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }

  window.ThemeManager = {
    apply: applyTheme,
    current: currentTheme,
    list: function () {
      return THEMES.slice();
    }
  };
})(window, document);
