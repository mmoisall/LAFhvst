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
    { id: "dark", label: "Dark (기본)", short: "Dark", metaColor: "#000000",
      swatch: { bg: "#000000", panel: "#111827", border: "#263349", accent: "#f97316" } },
    { id: "light", label: "Light (주간)", short: "Light", metaColor: "#eef1f6",
      swatch: { bg: "#eef1f6", panel: "#ffffff", border: "#d6deea", accent: "#ea580c" } },
    { id: "paper", label: "Paper (세피아 편집)", short: "Paper", metaColor: "#f3ecdd",
      swatch: { bg: "#f3ecdd", panel: "#faf5e9", border: "#e0d4bb", accent: "#b45309" } },
    { id: "oled", label: "OLED 블랙", short: "OLED", metaColor: "#000000",
      swatch: { bg: "#000000", panel: "#0a0a0a", border: "#1c1c1c", accent: "#f97316" } },
    { id: "neon", label: "Neon (퍼플 글로우)", short: "Neon", metaColor: "#08060f",
      swatch: { bg: "#08060f", panel: "#120e22", border: "#2c2148", accent: "#a855f7" } },
    { id: "terminal", label: "Terminal (모노 그린)", short: "Terminal", metaColor: "#060906",
      swatch: { bg: "#060906", panel: "#0a0f0a", border: "#1c2a1c", accent: "#4ade80" } },
    { id: "nord", label: "Nord (북유럽 블루)", short: "Nord", metaColor: "#2e3440",
      swatch: { bg: "#2e3440", panel: "#3b4252", border: "#4c566a", accent: "#88c0d0" } },
    { id: "dracula", label: "Dracula (바이올렛 나이트)", short: "Dracula", metaColor: "#282a36",
      swatch: { bg: "#282a36", panel: "#343746", border: "#44475a", accent: "#bd93f9" } },
    { id: "gruvbox", label: "Gruvbox (레트로 웜)", short: "Gruvbox", metaColor: "#282828",
      swatch: { bg: "#282828", panel: "#32302f", border: "#504945", accent: "#fabd2f" } },
    { id: "ocean", label: "Ocean (딥 씨 블루)", short: "Ocean", metaColor: "#051b2b",
      swatch: { bg: "#051b2b", panel: "#0a2a3f", border: "#16405c", accent: "#38bdf8" } },
    { id: "sakura", label: "Sakura (벚꽃 핑크)", short: "Sakura", metaColor: "#fdf2f8",
      swatch: { bg: "#fdf2f8", panel: "#ffffff", border: "#f6d3e2", accent: "#db2777" } },
    { id: "solarized", label: "Solarized (솔라라이즈드 라이트)", short: "Solar", metaColor: "#f2ebd9",
      swatch: { bg: "#f2ebd9", panel: "#fdf6e3", border: "#e0d9c3", accent: "#0f6fa8" } }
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
    syncSwatches();
  }

  function syncSwatches() {
    var current = currentTheme();
    Array.prototype.forEach.call(document.querySelectorAll(".theme-swatch"), function (chip) {
      var isActive = chip.dataset.theme === current;
      chip.classList.toggle("active", isActive);
      chip.setAttribute("aria-pressed", isActive ? "true" : "false");
      chip.tabIndex = isActive ? 0 : -1;
    });
  }

  /* 스와치 키보드 내비게이션: 화살표/Home/End 로 이동하며 즉시 적용 (라디오 그룹 UX) */
  function onSwatchKeydown(event) {
    var keys = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 };
    var delta = keys[event.key];
    var isHomeEnd = event.key === "Home" || event.key === "End";
    if (!delta && !isHomeEnd) {
      return;
    }
    var chips = Array.prototype.slice.call(document.querySelectorAll(".theme-swatch"));
    if (!chips.length) {
      return;
    }
    var index = chips.findIndex(function (chip) {
      return chip.dataset.theme === currentTheme();
    });
    if (index < 0) {
      index = 0;
    }
    var next;
    if (event.key === "Home") {
      next = 0;
    } else if (event.key === "End") {
      next = chips.length - 1;
    } else {
      next = (index + delta + chips.length) % chips.length;
    }
    event.preventDefault();
    chips[next].focus();
    applyTheme(chips[next].dataset.theme);
  }

  function buildSwatches() {
    var select = document.getElementById("themeSelect");
    if (!select || document.querySelector(".theme-swatches")) {
      return;
    }
    var row = select.closest("label") || select;
    var container = document.createElement("div");
    container.className = "theme-swatches";
    container.setAttribute("role", "group");
    container.setAttribute("aria-label", "테마 미리보기");
    container.addEventListener("keydown", onSwatchKeydown);
    THEMES.forEach(function (theme) {
      var chip = document.createElement("button");
      chip.type = "button";
      chip.className = "theme-swatch";
      chip.dataset.theme = theme.id;
      chip.title = theme.label;
      var preview = document.createElement("span");
      preview.className = "swatch-preview";
      preview.style.background = theme.swatch.bg;
      preview.style.borderColor = theme.swatch.border;
      var panelBar = document.createElement("span");
      panelBar.className = "swatch-panel";
      panelBar.style.background = theme.swatch.panel;
      var accentDot = document.createElement("span");
      accentDot.className = "swatch-dot";
      accentDot.style.background = theme.swatch.accent;
      preview.appendChild(panelBar);
      preview.appendChild(accentDot);
      var label = document.createElement("span");
      label.className = "swatch-label";
      label.textContent = theme.short;
      chip.appendChild(preview);
      chip.appendChild(label);
      chip.addEventListener("click", function () {
        applyTheme(theme.id);
      });
      container.appendChild(chip);
    });
    row.parentNode.insertBefore(container, row.nextSibling);
    syncSwatches();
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
    if (typeof window.CustomEvent === "function") {
      document.dispatchEvent(new window.CustomEvent("lafhvst:themechange", { detail: { theme: theme.id } }));
    }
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
    buildSwatches();
  }

  /* 크로스탭 동기화: 다른 탭에서 테마를 바꾸면 localStorage 가 갱신되고 storage 이벤트가 온다.
     이 탭은 저장값을 다시 쓰지 않고(왕복 방지) 조용히 적용만 한다. node 테스트 스텁에는
     window.addEventListener 가 없을 수 있어 typeof 가드가 필요하다. */
  if (typeof window.addEventListener === "function") {
    window.addEventListener("storage", function (event) {
      if (event.key !== STORAGE_KEY) {
        return;
      }
      applyTheme(event.newValue || DEFAULT_THEME, { silent: true });
      syncSelect();
    });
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
    },
    /* 테마 변경 시 document 에 "lafhvst:themechange"(detail.theme) 이벤트 발생 */
    CHANGE_EVENT: "lafhvst:themechange"
  };
})(window, document);
