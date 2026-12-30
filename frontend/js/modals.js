(function (window, document) {
  "use strict";

  var current = { mode: null, target: null, targets: null };
  var profileCache = { groups: [], profiles: [] };
  var sortable = null;
  var currentProfileMode = "group";

  function byId(id) {
    return document.getElementById(id);
  }

  function showToast(message, type) {
    if (window.Toast) {
      window.Toast.show(message, type);
    }
  }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtTime(value) {
    if (!value) {
      return "-";
    }
    var date = new Date(value);
    if (isNaN(date.getTime())) {
      return "-";
    }
    return date.toLocaleString();
  }

  function splitTags(value) {
    return (value || "")
      .split(",")
      .map(function (token) { return token.trim(); })
      .filter(function (token) { return token.length > 0; });
  }

  function joinTags(list) {
    return (list || []).join(", ");
  }

  // 태그 칸을 실제로 고쳤는지. 편집 창의 저장만 분류 태그 역방향(작가 값 갱신)을 걸기
  // 위한 판정이라, 순서·대소문자만 다른 값은 "그대로"로 본다.
  function tagsChanged(before, after) {
    function normalize(list) {
      return (list || []).map(function (token) {
        return String(token).trim().toLowerCase();
      }).filter(function (token) {
        return token.length > 0;
      }).sort().join("\u0000");
    }
    return normalize(before) !== normalize(after);
  }

  // 생애주기 상태(서버 enum). 실행 상태(run_status)와 별개 — 수집 여부를 결정한다.
  var SOURCE_STATUSES = ["ACTIVE", "ENDED", "DELETED"];

  function sourceStatusValue(item) {
    var value = String((item && item.status) || "ACTIVE").toUpperCase();
    return SOURCE_STATUSES.indexOf(value) >= 0 ? value : "ACTIVE";
  }

  function renderSourceStatus(source) {
    var select = byId("entityStatus");
    if (select) {
      select.value = sourceStatusValue(source);
    }
    var info = byId("entityStatusInfo");
    if (!info) {
      return;
    }
    if (!source || !source.id) {
      info.textContent = "저장하면 정상(수집)으로 시작합니다.";
      return;
    }
    var parts = [];
    if (source.status_reason) {
      parts.push(source.status_reason);
    }
    if (source.status_changed_at) {
      parts.push(fmtTime(source.status_changed_at) + " 변경");
    }
    info.textContent = parts.length ? parts.join(" · ") : "변경 이력 없음";
  }

  var focusStack = [];
  var FOCUSABLE_SELECTOR = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

  function focusableIn(modal) {
    return Array.prototype.slice.call(modal.querySelectorAll(FOCUSABLE_SELECTOR))
      .filter(function (el) {
        return el.offsetParent !== null || el === document.activeElement;
      });
  }

  function trapFocus(modal, event) {
    if (event.key !== "Tab") {
      return;
    }
    var items = focusableIn(modal);
    if (!items.length) {
      event.preventDefault();
      return;
    }
    var first = items[0];
    var last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function showModal(id) {
    var modal = byId(id);
    if (modal) {
      var previousFocus = document.activeElement;
      focusStack.push(previousFocus);
      modal.classList.remove("hidden");
      var items = focusableIn(modal);
      if (items.length) {
        items[0].focus();
      }
      // 같은 모달을 다시 열 때 keydown 핸들러가 겹쳐 쌓이지 않도록 이전 것을 먼저 뗀다.
      if (modal._lafTrapHandler) {
        modal.removeEventListener("keydown", modal._lafTrapHandler);
      }
      modal._lafTrapHandler = function (event) {
        trapFocus(modal, event);
      };
      modal.addEventListener("keydown", modal._lafTrapHandler);
    }
  }

  function hideModal(id) {
    var modal = byId(id);
    if (modal) {
      modal.classList.add("hidden");
      if (modal._lafTrapHandler) {
        modal.removeEventListener("keydown", modal._lafTrapHandler);
        modal._lafTrapHandler = null;
      }
      var previousFocus = focusStack.pop();
      if (previousFocus && previousFocus.isConnected && previousFocus.focus) {
        previousFocus.focus();
      }
    }
  }

  function currentFolderId() {
    return window.DBExplorer && window.DBExplorer.getCurrentFolderId
      ? window.DBExplorer.getCurrentFolderId()
      : null;
  }

  function notifySaved() {
    if (window.DBExplorer && window.DBExplorer.refresh) {
      window.DBExplorer.refresh();
    }
    if (window.SourceConsole && window.SourceConsole.isOpen && window.SourceConsole.isOpen()) {
      window.SourceConsole.refresh();
    }
  }

  function populateParents(selectedId, excludeId) {
    return window.API.getFolders().then(function (folders) {
      var select = byId("entityParent");
      select.innerHTML = "";
      var rootOption = document.createElement("option");
      rootOption.value = "";
      rootOption.textContent = "루트 (Root)";
      select.appendChild(rootOption);
      folders.forEach(function (folder) {
        if (excludeId !== null && folder.id === excludeId) {
          return;
        }
        var option = document.createElement("option");
        option.value = String(folder.id);
        option.textContent = folder.name;
        select.appendChild(option);
      });
      select.value = selectedId === null || selectedId === undefined ? "" : String(selectedId);
    });
  }

  function populateProfileGroups(selectedId) {
    var select = byId("entityProfileGroup");
    if (!select) {
      return Promise.resolve();
    }
    return window.API.getProfileGroups().then(function (groups) {
      profileCache.groups = groups || [];
      select.innerHTML = "";
      var noneOption = document.createElement("option");
      noneOption.value = "";
      noneOption.textContent = "상속 사용 (자동)";
      select.appendChild(noneOption);
      (groups || []).forEach(function (group) {
        var option = document.createElement("option");
        option.value = String(group.id);
        option.textContent = (group.is_site_default ? "⭐ " : "") + group.name +
          (group.site ? " (" + group.site + ")" : "");
        select.appendChild(option);
      });
      select.value = selectedId === null || selectedId === undefined ? "" : String(selectedId);
    }).catch(function () {});
  }

  function populateProfiles(selectedId) {
    var select = byId("entityProfile");
    if (!select) {
      return Promise.resolve();
    }
    return window.API.getProfiles().then(function (profiles) {
      profileCache.profiles = profiles || [];
      select.innerHTML = "";
      var noneOption = document.createElement("option");
      noneOption.value = "";
      noneOption.textContent = "상속 사용 (자동)";
      select.appendChild(noneOption);
      (profiles || []).forEach(function (profile) {
        var option = document.createElement("option");
        option.value = String(profile.id);
        var label = profile.name || "(이름 없음)";
        if (profile.site) {
          label += " (" + profile.site + ")";
        }
        if (profile.is_site_default) {
          label = "⭐ " + label;
        }
        option.textContent = label;
        select.appendChild(option);
      });
      select.value = selectedId === null || selectedId === undefined ? "" : String(selectedId);
    }).catch(function () {});
  }

  function clearInheritedMarks() {
    Array.prototype.forEach.call(
      document.querySelectorAll(
        "#entityModal .is-inherited, #entityModal .is-overridden, #entityModal .inherited-badge, #entityModal .overridden-badge"
      ),
      function (el) {
        el.classList.remove("is-inherited", "is-overridden");
        if (el.classList.contains("inherited-badge") || el.classList.contains("overridden-badge")) {
          el.remove();
        }
      }
    );
  }

  function markFieldState(el, state, title) {
    if (!el) {
      return;
    }
    el.classList.remove("is-inherited", "is-overridden");
    var existing = el.parentElement
      ? el.parentElement.querySelector(".inherited-badge, .overridden-badge")
      : null;
    if (existing) {
      existing.remove();
    }
    if (!state) {
      return;
    }
    if (state === "inherited") {
      el.classList.add("is-inherited");
      el.title = title || "부모에게서 상속된 값";
      var badge = document.createElement("span");
      badge.className = "inherited-badge";
      badge.textContent = "상속";
      badge.title = el.title;
      if (el.parentElement) {
        el.parentElement.appendChild(badge);
      }
    } else if (state === "overridden") {
      el.classList.add("is-overridden");
      el.title = title || "직접 설정한 값";
      var obadge = document.createElement("span");
      obadge.className = "overridden-badge";
      obadge.textContent = "자체";
      obadge.title = el.title;
      if (el.parentElement) {
        el.parentElement.appendChild(obadge);
      }
    }
  }

  function fieldState(data, field, title) {
    if (!data || !data.id) {
      return null;
    }
    if (data.inherited && data.inherited[field]) {
      return "inherited";
    }
    if (data.overridden && data.overridden[field]) {
      return "overridden";
    }
    return null;
  }

  // ------------------------------------------------- 상속 / 전역 설정 선택
  var INHERIT_VALUE = "__inherit__";
  var GLOBAL_VALUE = "__global__";
  var UNCHANGED_VALUE = "__unchanged__";
  var CYC_LABELS = { "0": "수동", "1": "시간마다", "2": "AI" };

  function optionLabel(value, labels) {
    if (value === undefined || value === null || value === "") {
      return "(없음)";
    }
    var text = String(value);
    return labels && labels[text] != null ? labels[text] : text;
  }

  function setDynamicOption(select, value, label) {
    if (!select) {
      return null;
    }
    var option = null;
    Array.prototype.forEach.call(select.options, function (item) {
      if (item.value === value) {
        option = item;
      }
    });
    if (!option) {
      option = document.createElement("option");
      option.value = value;
      select.insertBefore(option, select.firstChild);
    }
    option.textContent = label;
    return option;
  }

  function removeDynamicOption(select, value) {
    if (!select) {
      return;
    }
    var found = [];
    Array.prototype.forEach.call(select.options, function (item) {
      if (item.value === value) {
        found.push(item);
      }
    });
    found.forEach(function (item) {
      select.removeChild(item);
    });
  }

  function explicitList(data) {
    return (data && data.explicit_fields) || [];
  }

  // 컬럼 필드(cyc_option/log_level): 상속 / 전역 설정 / 실제값
  function setupColumnSelect(select, data, field, labels, effectiveValue, globalValue) {
    if (!select) {
      return;
    }
    removeDynamicOption(select, UNCHANGED_VALUE);
    setDynamicOption(select, INHERIT_VALUE,
      "상속 (현재: " + optionLabel(effectiveValue, labels) + ")");
    setDynamicOption(select, GLOBAL_VALUE,
      "전역 설정 (" + optionLabel(globalValue, labels) + ")");
    if (!data || !data.id) {
      select.value = INHERIT_VALUE;
      return;
    }
    var marked = explicitList(data).indexOf(field) >= 0;
    if (!marked && String(data[field] != null ? data[field] : "") !== String(globalValue)) {
      marked = true; // 레거시: 마커 없이 값이 다르면 직접 설정으로 간주
    }
    select.value = marked
      ? String(data[field] != null ? data[field] : globalValue)
      : INHERIT_VALUE;
  }

  // config 키: 키가 있으면 직접 설정, 없으면 상속
  function setupConfigSelect(select, data, field, labels, effectiveValue, globalValue) {
    if (!select) {
      return;
    }
    removeDynamicOption(select, UNCHANGED_VALUE);
    setDynamicOption(select, INHERIT_VALUE,
      "상속 (현재: " + optionLabel(effectiveValue, labels) + ")");
    setDynamicOption(select, GLOBAL_VALUE,
      "전역 설정 (" + optionLabel(globalValue, labels) + ")");
    if (!data || !data.id) {
      select.value = INHERIT_VALUE;
      return;
    }
    var own = (data.config || {})[field];
    select.value = own === undefined || own === null ? INHERIT_VALUE : String(own);
  }

  // 일괄 수정: 기본값을 "변경 안 함"으로
  function setupBatchSelect(select, labels) {
    if (!select) {
      return;
    }
    setDynamicOption(select, UNCHANGED_VALUE, "변경 안 함");
    setDynamicOption(select, INHERIT_VALUE, "상속 (상위/전역 따름)");
    setDynamicOption(select, GLOBAL_VALUE, "전역 설정");
    select.value = UNCHANGED_VALUE;
  }

  function readColumnSelect(id, globalValue) {
    var el = byId(id);
    var raw = el ? el.value : INHERIT_VALUE;
    if (raw === UNCHANGED_VALUE) {
      return null;
    }
    if (raw === INHERIT_VALUE) {
      return { value: globalValue, explicit: false };
    }
    if (raw === GLOBAL_VALUE) {
      return { value: globalValue, explicit: true };
    }
    return { value: raw, explicit: true };
  }

  function setupBoolConfigSelect(select, data, field, effectiveValue, globalValue) {
    if (!select) {
      return;
    }
    removeDynamicOption(select, UNCHANGED_VALUE);
    var label = function (value) { return value === true ? "사용" : "사용 안 함"; };
    setDynamicOption(select, INHERIT_VALUE, "상속 (현재: " + label(effectiveValue === true) + ")");
    setDynamicOption(select, GLOBAL_VALUE, "전역 설정 (" + label(globalValue === true) + ")");
    if (!data || !data.id) {
      select.value = INHERIT_VALUE;
      return;
    }
    var own = (data.config || {})[field];
    select.value = own === undefined || own === null
      ? INHERIT_VALUE
      : (own === true ? "1" : "0");
  }

  function readBoolConfigSelect(id, globalValue) {
    var el = byId(id);
    var raw = el ? el.value : INHERIT_VALUE;
    if (raw === UNCHANGED_VALUE) {
      return null;
    }
    if (raw === INHERIT_VALUE) {
      return { set: false, value: globalValue === true };
    }
    if (raw === GLOBAL_VALUE) {
      return { set: true, value: globalValue === true };
    }
    return { set: true, value: raw === "1" };
  }

  function setInheritPlaceholder(id, effectiveValue, suffix) {
    var el = byId(id);
    if (!el) {
      return;
    }
    var text = effectiveValue === undefined || effectiveValue === null || effectiveValue === ""
      ? "전역값"
      : String(effectiveValue) + (suffix || "");
    el.placeholder = "상속: " + text;
  }

  function applyExplicitFlags(config, marks) {
    if (marks && marks.length) {
      config.__explicit = marks;
    } else {
      delete config.__explicit;
    }
    return config;
  }

  function toggleMark(marks, field, enabled) {
    var index = marks.indexOf(field);
    if (enabled && index < 0) {
      marks.push(field);
    } else if (!enabled && index >= 0) {
      marks.splice(index, 1);
    }
    return marks;
  }

  function profileName(kind, id) {
    var pool = kind === "group" ? profileCache.groups : profileCache.profiles;
    var found = null;
    (pool || []).forEach(function (entry) {
      if (String(entry.id) === String(id)) {
        found = entry;
      }
    });
    if (!found) {
      return null;
    }
    var label = found.name || ("#" + found.id);
    if (found.site) {
      label += " (" + found.site + ")";
    }
    if (found.is_site_default) {
      label = "⭐ " + label;
    }
    return label;
  }

  function renderProfileHint(data) {
    var hint = byId("entityProfileHint");
    if (!hint) {
      return;
    }
    var groupSelect = byId("entityProfileGroup");
    var profileSelect = byId("entityProfile");
    var groupValue = groupSelect ? groupSelect.value : "";
    var profileValue = profileSelect ? profileSelect.value : "";
    if (profileValue) {
      hint.textContent = "사용: " + (profileName("profile", profileValue) || ("#" + profileValue));
      return;
    }
    if (groupValue) {
      hint.textContent = "사용: " + (profileName("group", groupValue) || ("#" + groupValue));
      return;
    }
    // 상속(자동): 실제로 적용될 프로파일을 보여준다
    var info = data || {};
    var label = null;
    if (info.effective_profile_group_id) {
      label = profileName("group", info.effective_profile_group_id) ||
        ("#" + info.effective_profile_group_id);
    } else if (info.effective_profile_id) {
      label = profileName("profile", info.effective_profile_id) ||
        ("#" + info.effective_profile_id);
    }
    if (!label) {
      hint.textContent = "자동 적용: 없음 (상위·사이트 디폴트 프로파일 없음)";
      return;
    }
    var why = info.profile_source === "site_default"
      ? "사이트 디폴트"
      : (info.profile_source === "explicit" ? "상위에서 상속" : "자동");
    hint.textContent = "자동 적용: " + label + " · " + why;
  }

  function setProfileMode(mode) {
    currentProfileMode = mode === "profile" ? "profile" : "group";
    var label = byId("entityProfileModeLabel");
    if (label) {
      label.textContent = currentProfileMode === "profile"
        ? "단일 프로파일 (Profile)"
        : "합동 프로파일 (Profile Group)";
    }
    var groupSelect = byId("entityProfileGroup");
    var profileSelect = byId("entityProfile");
    if (groupSelect) {
      groupSelect.classList.toggle("hidden", currentProfileMode !== "group");
    }
    if (profileSelect) {
      profileSelect.classList.toggle("hidden", currentProfileMode !== "profile");
    }
  }

  function toggleProfileMode() {
    setProfileMode(currentProfileMode === "group" ? "profile" : "group");
  }

  function applyProfileRef(payload) {
    var groupValue = byId("entityProfileGroup").value;
    var profileValue = byId("entityProfile").value;
    if (currentProfileMode === "profile") {
      payload.profile_id = profileValue === "" ? null : parseInt(profileValue, 10);
      payload.profile_group_id = null;
    } else {
      payload.profile_group_id = groupValue === "" ? null : parseInt(groupValue, 10);
      payload.profile_id = null;
    }
  }

  function updateSavePathInherited(item) {
    var el = byId("entitySavePath");
    if (!el) {
      return;
    }
    var inherited = Boolean(item && item.id && item.inherited && item.inherited.save_path);
    var overridden = Boolean(item && item.id && item.overridden && item.overridden.save_path && !inherited);
    el.classList.toggle("is-inherited", inherited);
    el.classList.toggle("is-overridden", overridden);
    if (inherited) {
      el.title = "부모(루트) 폴더에게서 상속된 저장 경로";
    } else if (overridden) {
      el.title = "직접 지정한 저장 경로";
    } else {
      el.removeAttribute("title");
    }
  }

  function itemDefaults() {
    var s = window.AppSettings || {};
    return {
      cyc_option: s.itemCycOption != null ? s.itemCycOption : 0,
      cyc: s.itemCyc != null ? s.itemCyc : 1,
      log_level: s.itemLogLevel || "INFO"
    };
  }

  function setCommonFields(data) {
    var defaults = itemDefaults();
    var isNew = !(data && data.id);
    var effectiveColumns = (data && data.effective_columns) || {};
    byId("entityName").value = data && data.name ? data.name : "";
    setupColumnSelect(
      byId("entityCycOption"), data, "cyc_option", CYC_LABELS,
      effectiveColumns.cyc_option != null ? effectiveColumns.cyc_option : defaults.cyc_option,
      defaults.cyc_option
    );
    setupColumnSelect(
      byId("entityLogLevel"), data, "log_level", null,
      effectiveColumns.log_level || defaults.log_level,
      defaults.log_level
    );
    byId("entityCyc").value = (data && data.cyc != null) ? data.cyc : defaults.cyc;
    byId("entityTags").value = data ? joinTags(data.tag_list) : "";
    byId("entityMemo").value = data && data.memo ? data.memo : "";
    if (isNew) {
      var cfg = (window.AppSettings && window.AppSettings.itemConfig) || {};
      var mode = String(cfg.date_mode || "incremental").toLowerCase();
      setDateMode(["incremental", "full", "fixed"].indexOf(mode) >= 0 ? mode : "incremental");
    }
    applyInheritedMarks(data);
  }

  function toLocalDateTimeInput(value) {
    if (!value) {
      return "";
    }
    var text = String(value).replace(" ", "T");
    var parsed = new Date(text);
    if (isNaN(parsed.getTime())) {
      return "";
    }
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    return parsed.getFullYear() + "-" + pad(parsed.getMonth() + 1) + "-" + pad(parsed.getDate()) +
      "T" + pad(parsed.getHours()) + ":" + pad(parsed.getMinutes()) + ":" + pad(parsed.getSeconds());
  }

  var DATE_MODE_LABELS = { incremental: "증분", full: "전체", fixed: "지정 시점" };

  function globalDateMode() {
    var cfg = (window.AppSettings && window.AppSettings.itemConfig) || {};
    var mode = String(cfg.date_mode || "incremental").toLowerCase();
    return ["incremental", "full", "fixed"].indexOf(mode) >= 0 ? mode : "incremental";
  }

  function resolvedDateMode() {
    var select = byId("entityDateMode");
    var raw = select ? select.value : INHERIT_VALUE;
    if (raw === GLOBAL_VALUE) {
      return globalDateMode();
    }
    if (raw === INHERIT_VALUE) {
      var effective = (current && current.target && current.target.effective_config) || {};
      var mode = String(effective.date_mode || "incremental").toLowerCase();
      return ["incremental", "full", "fixed"].indexOf(mode) >= 0 ? mode : "incremental";
    }
    return raw;
  }

  function updateDateFixedVisibility() {
    var fixed = byId("entityDateFixed");
    if (fixed) {
      fixed.classList.toggle("hidden", resolvedDateMode() !== "fixed");
    }
  }

  function setDateMode(mode) {
    var select = byId("entityDateMode");
    if (select) {
      select.value = mode || "incremental";
    }
    updateDateFixedVisibility();
  }

  function loadDateScope(data) {
    var config = (data && data.config) || {};
    var effective = (data && data.effective_config) || {};
    var globalMode = globalDateMode();
    setupConfigSelect(
      byId("entityDateMode"), data, "date_mode", DATE_MODE_LABELS,
      effective.date_mode || globalMode, globalMode
    );
    byId("entityDateFixed").value = toLocalDateTimeInput(config.date_fixed);
    updateDateFixedVisibility();
  }

  function applyDateScopeConfig(config) {
    var select = byId("entityDateMode");
    var raw = select ? select.value : INHERIT_VALUE;
    var mode = raw;
    delete config.date_mode;
    delete config.date_fixed;
    if (raw === GLOBAL_VALUE) {
      mode = globalDateMode();
    } else if (raw === INHERIT_VALUE) {
      mode = "";
    }
    if (mode === "full") {
      config.date_mode = "full";
    } else if (mode === "fixed") {
      var rawFixed = byId("entityDateFixed").value;
      if (rawFixed) {
        config.date_mode = "fixed";
        config.date_fixed = rawFixed.replace("T", " ") + (rawFixed.length <= 16 ? ":00" : "");
      }
    }
    var retry = byId("entityRetryDelay");
    if (retry && String(retry.value).trim() !== "") {
      config.retry_delay = Math.max(0, parseFloat(retry.value) || 0);
    }
    applyGdlConfig(config);
    return config;
  }

  function parseNumField(id) {
    var el = byId(id);
    if (!el || String(el.value).trim() === "") {
      return null;
    }
    var value = parseFloat(el.value);
    return isNaN(value) ? null : value;
  }

  function pickEffective(primary, fallback) {
    return primary === undefined || primary === null || primary === "" ? fallback : primary;
  }

  function loadGdlFields(data) {
    var config = (data && data.config) || {};
    var effective = (data && data.effective_config) || {};
    var settings = window.AppSettings || {};
    var globalBasis = settings.itemDateBasis || "filter";
    setupConfigSelect(
      byId("entityDateBasis"), data, "date_basis", null,
      effective.date_basis || globalBasis, globalBasis
    );
    var sleepReq = config.sleep_request;
    var retriesEl = byId("entityRetries");
    var timeoutEl = byId("entityTimeout");
    var minEl = byId("entitySleepReqMin");
    var maxEl = byId("entitySleepReqMax");
    var argsEl = byId("entityArgs");
    if (retriesEl) { retriesEl.value = config.retries != null ? config.retries : ""; }
    if (timeoutEl) { timeoutEl.value = config.timeout != null ? config.timeout : ""; }
    if (minEl) { minEl.value = Array.isArray(sleepReq) && sleepReq.length ? sleepReq[0] : ""; }
    if (maxEl) { maxEl.value = Array.isArray(sleepReq) && sleepReq.length > 1 ? sleepReq[1] : ""; }
    if (argsEl) { argsEl.value = Array.isArray(config.args) ? config.args.join("\n") : ""; }

    // 비우면 상속 — 실제 적용될 값을 placeholder 로 보여준다.
    var effSleepReq = Array.isArray(effective.sleep_request) ? effective.sleep_request : [];
    setInheritPlaceholder("entityRetries", pickEffective(effective.retries, settings.itemRetries));
    setInheritPlaceholder("entityTimeout", pickEffective(effective.timeout, settings.itemTimeout), "초");
    setInheritPlaceholder("entitySleepReqMin", pickEffective(effSleepReq[0], settings.itemSleepRequestMin), "초");
    setInheritPlaceholder("entitySleepReqMax", pickEffective(effSleepReq[1], settings.itemSleepRequestMax), "초");
    setInheritPlaceholder("entityRetryDelay", pickEffective(effective.retry_delay, settings.itemRetryDelay), "초");

    var yamlEl = byId("entityMetadataYaml");
    if (yamlEl) {
      var ownHas = Object.prototype.hasOwnProperty.call(config, "metadata_yaml");
      var effectiveYaml = effective.metadata_yaml;
      if (effectiveYaml === undefined || effectiveYaml === null) {
        effectiveYaml = settings.itemMetadataYaml;
      }
      var globalYaml = settings.itemMetadataYaml === true;
      var flag = function (value) { return value === true ? "사용" : "사용 안 함"; };
      setDynamicOption(yamlEl, INHERIT_VALUE, "상속 (현재: " + flag(effectiveYaml) + ")");
      setDynamicOption(yamlEl, GLOBAL_VALUE, "전역 설정 (" + flag(globalYaml) + ")");
      yamlEl.value = ownHas ? (config.metadata_yaml === true ? "1" : "0") : INHERIT_VALUE;
    }

    // URL title 을 이름으로 / 수집 시 이름 갱신 (기본 ON)
    var globalTitle = settings.itemTitleAsName !== false;
    var effectiveTitle = effective.title_as_name;
    if (effectiveTitle === undefined || effectiveTitle === null) {
      effectiveTitle = globalTitle;
    }
    setupBoolConfigSelect(
      byId("entityTitleAsName"), data, "title_as_name", effectiveTitle, globalTitle
    );
    var globalUpdate = settings.itemNameUpdateOnCollect !== false;
    var effectiveUpdate = effective.name_update_on_collect;
    if (effectiveUpdate === undefined || effectiveUpdate === null) {
      effectiveUpdate = globalUpdate;
    }
    setupBoolConfigSelect(
      byId("entityNameUpdateOnCollect"), data, "name_update_on_collect",
      effectiveUpdate, globalUpdate
    );

    var historyEl = byId("entityNameHistory");
    if (historyEl) {
      var history = (config.__name_history || []).slice(-3);
      historyEl.textContent = history.length
        ? "이름 변경 이력: " + history.map(function (entry) {
            return (entry.from || "(없음)") + " → " + entry.to;
          }).join(" · ")
        : "";
    }
  }

  function applyGdlConfig(config) {
    var basis = byId("entityDateBasis");
    if (basis) {
      if (basis.value === INHERIT_VALUE) {
        delete config.date_basis;
      } else if (basis.value === GLOBAL_VALUE) {
        config.date_basis = (window.AppSettings && window.AppSettings.itemDateBasis) || "filter";
      } else {
        config.date_basis = basis.value;
      }
    }
    var retries = parseNumField("entityRetries");
    if (retries != null) { config.retries = Math.max(0, Math.round(retries)); } else { delete config.retries; }
    var timeout = parseNumField("entityTimeout");
    if (timeout != null) { config.timeout = Math.max(0, timeout); } else { delete config.timeout; }
    var min = parseNumField("entitySleepReqMin");
    var max = parseNumField("entitySleepReqMax");
    if (min != null || max != null) {
      var lo = min != null ? min : max;
      var hi = max != null ? max : min;
      config.sleep_request = [lo, hi];
    } else {
      delete config.sleep_request;
    }
    var argsEl = byId("entityArgs");
    if (argsEl) {
      var args = argsEl.value.split(/[\n,]/).map(function (t) { return t.trim(); })
        .filter(function (t) { return t.length > 0; });
      if (args.length) { config.args = args; } else { delete config.args; }
    }
    var yamlEl = byId("entityMetadataYaml");
    if (yamlEl) {
      delete config.metadata_yaml;
      if (yamlEl.value === "1") {
        config.metadata_yaml = true;
      } else if (yamlEl.value === "0") {
        config.metadata_yaml = false;
      } else if (yamlEl.value === GLOBAL_VALUE) {
        config.metadata_yaml = (window.AppSettings && window.AppSettings.itemMetadataYaml) === true;
      }
      // INHERIT_VALUE → 키 삭제(상속)
    }
    var settings = window.AppSettings || {};
    var titleChoice = readBoolConfigSelect("entityTitleAsName", settings.itemTitleAsName !== false);
    if (titleChoice) {
      if (titleChoice.set) {
        config.title_as_name = titleChoice.value === true;
      } else {
        delete config.title_as_name;
      }
    }
    var updateChoice = readBoolConfigSelect(
      "entityNameUpdateOnCollect", settings.itemNameUpdateOnCollect !== false
    );
    if (updateChoice) {
      if (updateChoice.set) {
        config.name_update_on_collect = updateChoice.value === true;
      } else {
        delete config.name_update_on_collect;
      }
    }
    return config;
  }

  function altRowHtml(kind, value) {
    return '<div class="alt-item" data-kind="' + kind + '">' +
      '<input type="text" class="alt-input" value="' + escapeHtml(value || "") +
      '" placeholder="비우면 원본경로_' + kind + ' · default=루트/아이템 이름 · 상대=루트/이름">' +
      '<button class="btn btn-sm danger" type="button" data-alt-remove>✕</button></div>';
  }

  function addAltRow(kind, value) {
    var list = byId(kind === "alt" ? "entityAltList" : "entityCmbList");
    if (!list) {
      return;
    }
    var wrap = document.createElement("div");
    wrap.innerHTML = altRowHtml(kind, value || "");
    list.appendChild(wrap.firstChild);
  }

  function renderAltList(kind, values) {
    var list = byId(kind === "alt" ? "entityAltList" : "entityCmbList");
    if (!list) {
      return;
    }
    list.innerHTML = "";
    (values || []).forEach(function (v) {
      addAltRow(kind, v);
    });
  }

  function loadAltPaths(data) {
    var config = (data && data.config) || {};
    var isNew = !(data && data.id);
    renderAltList("alt", Array.isArray(config.alt_paths) ? config.alt_paths : []);
    renderAltList("cmb", Array.isArray(config.cmb_paths) ? config.cmb_paths : []);
    byId("entityAltMode").value = config.alt_mode || "hardlink";
    byId("entityAltSchedule").value = config.alt_schedule || "manual";
    byId("entityAltInterval").value = config.alt_interval_hours != null ? config.alt_interval_hours : "";
    updateAltStatusText(data);
    updateAltIntervalVisibility();
  }

  function updateAltIntervalVisibility() {
    var schedule = byId("entityAltSchedule").value;
    byId("entityAltInterval").parentElement.classList.toggle("hidden", schedule !== "n_hours");
  }

  function updateAltStatusText(data) {
    var el = byId("entityAltStatus");
    if (!el) {
      return;
    }
    if (!data || !data.id) {
      el.textContent = "저장 후 동기화할 수 있습니다. 비우면 원본경로_alt/_cmb, default 면 설정 루트 아래 아이템 이름 폴더로 복제됩니다.";
      return;
    }
    var config = data.config || {};
    el.textContent = "마지막 동기화: " + (config.alt_last_sync_at ? fmtTime(config.alt_last_sync_at) : "없음");
  }

  function collectAltPaths(kind) {
    var list = byId(kind === "alt" ? "entityAltList" : "entityCmbList");
    if (!list) {
      return [];
    }
    var out = [];
    Array.prototype.forEach.call(list.querySelectorAll(".alt-input"), function (input) {
      var value = (input.value || "").trim();
      if (value) {
        out.push(value);
      }
    });
    return out;
  }

  function applyAltConfig(config) {
    config.alt_paths = collectAltPaths("alt");
    config.cmb_paths = collectAltPaths("cmb");
    config.alt_mode = byId("entityAltMode").value;
    config.alt_schedule = byId("entityAltSchedule").value;
    var interval = byId("entityAltInterval").value;
    if (byId("entityAltSchedule").value === "n_hours" && String(interval).trim() !== "") {
      config.alt_interval_hours = parseFloat(interval) || 0;
    } else {
      delete config.alt_interval_hours;
    }
    return config;
  }

  // 디시 수집 조건(말머리·말머리별 추천 하한·작성자)은 config 세 키에만 있다. 말머리나
  // 하한을 잘못 적으면 수집이 조용히 전체로 돌아가므로, 읽지 못한 토큰은 그대로 알린다.
  var DC_FLOOR_RE = /^(.+?)\s*:\s*(\d+)$/;

  function isDcinsideSite(value) {
    return String(value || "").trim().toLowerCase().indexOf("dcinside") >= 0;
  }

  function dcCurrentSite() {
    var live = byId("entitySite").value.trim();
    if (live) {
      return live;
    }
    return (current && current.target && current.target.site) || "";
  }

  function splitDcList(value) {
    var items = Object.prototype.toString.call(value) === "[object Array]" ? value : String(value == null ? "" : value).split(/[,\n]/);
    return items.map(function (item) {
      return String(item == null ? "" : item).trim();
    }).filter(function (item) {
      return item !== "";
    });
  }

  function dcFloors(value) {
    var raw = value;
    if (typeof raw === "string") {
      try {
        raw = JSON.parse(raw || "{}");
      } catch (error) {
        raw = null;
      }
    }
    return raw && typeof raw === "object" ? raw : {};
  }

  function parseDcFloors(value) {
    var floors = {};
    var invalid = [];
    splitDcList(value).forEach(function (token) {
      var match = DC_FLOOR_RE.exec(token);
      if (!match || !match[1].trim()) {
        invalid.push(token);
        return;
      }
      floors[match[1].trim()] = Math.max(0, parseInt(match[2], 10) || 0);
    });
    return { floors: floors, invalid: invalid };
  }

  function formatDcFloors(value) {
    var floors = dcFloors(value);
    return Object.keys(floors).map(function (name) {
      return name + ":" + (parseInt(floors[name], 10) || 0);
    }).join(", ");
  }

  /** 수집 항목 config 는 켜짐이 기본이다. 값이 없으면 켜짐, 끄는 값만 꺼짐. */
  function dcFlag(value) {
    if (value == null) {
      return true;
    }
    var text = String(value).trim().toLowerCase();
    return text !== "" && ["0", "false", "no", "off"].indexOf(text) < 0;
  }

  /** 끈 수집 항목을 한 조각으로 — 힌트에서 "저장 안 함: 본문·댓글" 로 보여 준다. */
  function dcOmittedLabel() {
    var omitted = [];
    if (!byId("entityDcBody").checked) {
      omitted.push("본문");
    }
    if (!byId("entityDcComments").checked) {
      omitted.push("댓글");
    }
    if (!byId("entityDcMetrics").checked) {
      omitted.push("지표");
    }
    return omitted.length ? " · 저장 안 함: " + omitted.join("·") : "";
  }

  /** 지금 입력값이 어떤 글을 받는지 한 줄로 — 말머리 OR 추천 하한 조합을 눈으로 확인시킨다. */
  function renderDcFilterHint() {
    var hint = byId("entityDcFilterHint");
    if (!hint) {
      return;
    }
    var subjects = splitDcList(byId("entityDcSubjects").value);
    var excludes = splitDcList(byId("entityDcCommentExclude").value);
    var dropped = excludes.length ? " · 댓글 제외 " + excludes.join(", ") : "";
    var stored = dcOmittedLabel();
    if (!subjects.length) {
      hint.textContent = "말머리 필터 없음 — 갤러리 전체 글을 받습니다." + dropped + stored;
      return;
    }
    var parsed = parseDcFloors(byId("entityDcRecommend").value);
    var parts = subjects.map(function (name) {
      var floor = null;
      Object.keys(parsed.floors).forEach(function (key) {
        if (key.toLowerCase() === name.toLowerCase()) {
          floor = parsed.floors[key];
        }
      });
      return floor === null ? name + " — 전부" : name + " — 추천 " + floor + " 이상";
    });
    hint.textContent = parts.join(" · ")
      + (byId("entityDcConcept").checked ? " · 개념글만" : "")
      + dropped
      + stored
      + (parsed.invalid.length ? " (형식을 읽지 못함: " + parsed.invalid.join(", ") + ")" : "");
  }

  function dcFilterVisible() {
    var wrap = byId("entityDcFilterWrap");
    return Boolean(wrap) && !wrap.classList.contains("hidden");
  }

  function dcUrlParam(url, name) {
    try {
      return new URL(String(url || "")).searchParams.get(name) || "";
    } catch (error) {
      return "";
    }
  }

  /** 개념글은 config 가 아니라 목록 주소의 `exception_mode=recommend` 다. */
  function dcWithConcept(url, enabled) {
    var text = String(url || "").trim();
    if (!text) {
      return text;
    }
    try {
      var parsed = new URL(text);
      if (enabled) {
        parsed.searchParams.set("exception_mode", "recommend");
      } else {
        parsed.searchParams.delete("exception_mode");
      }
      return parsed.toString();
    } catch (error) {
      return text;
    }
  }

  function updateDcFilterVisibility() {
    var wrap = byId("entityDcFilterWrap");
    if (!wrap) {
      return;
    }
    var show = Boolean(current) && current.mode === "source" && isDcinsideSite(dcCurrentSite());
    wrap.classList.toggle("hidden", !show);
    if (show) {
      renderDcFilterHint();
    }
  }

  function loadDcFilters(data) {
    var config = (data && data.config) || {};
    var url = (data && data.url) || byId("entityUrl").value;
    byId("entityDcSubjects").value = splitDcList(config.filter_subject).join(", ");
    byId("entityDcAuthors").value = splitDcList(config.filter_author).join(", ");
    byId("entityDcCommentExclude").value = splitDcList(config.filter_comment_exclude).join(", ");
    byId("entityDcBody").checked = dcFlag(config.collect_body);
    byId("entityDcComments").checked = dcFlag(config.collect_comments);
    byId("entityDcMetrics").checked = dcFlag(config.collect_metrics);
    byId("entityDcRecommend").value = formatDcFloors(config.filter_subject_recommend);
    byId("entityDcExtraPages").value = config.incremental_extra_pages == null
      ? ""
      : String(config.incremental_extra_pages);
    byId("entityDcConcept").checked = dcUrlParam(url, "exception_mode") === "recommend";
    updateDcFilterVisibility();
  }

  function applyDcFilters(config) {
    if (!dcFilterVisible()) {
      return config;
    }
    var subjects = splitDcList(byId("entityDcSubjects").value);
    var authors = splitDcList(byId("entityDcAuthors").value);
    var excludes = splitDcList(byId("entityDcCommentExclude").value);
    var parsed = parseDcFloors(byId("entityDcRecommend").value);
    if (parsed.invalid.length) {
      throw new Error(
        "말머리별 추천 하한은 `말머리:숫자` 형식으로 적으세요 (" + parsed.invalid.join(", ") + ")"
      );
    }
    var floors = {};
    var unmatched = [];
    Object.keys(parsed.floors).forEach(function (name) {
      var matched = subjects.filter(function (item) {
        return item.toLowerCase() === name.toLowerCase();
      })[0];
      if (matched) {
        floors[matched] = parsed.floors[name];
      } else {
        unmatched.push(name);
      }
    });
    if (unmatched.length) {
      // 말머리 목록에 없는 하한은 어느 글에도 붙지 않는다. 조용히 버리면 사용자는
      // 문턱이 걸린 줄 알고, 남겨 두면 소스 카드의 스펙 줄과 config 가 어긋난다.
      throw new Error(
        "말머리 목록에 없는 추천 하한입니다: " + unmatched.join(", ") + " — 말머리에도 같은 이름을 적으세요."
      );
    }
    // 비운 칸은 키를 지운다. 빈 문자열로 남기면 필터가 있는 것처럼 보인다.
    if (subjects.length) {
      config.filter_subject = subjects.join(", ");
    } else {
      delete config.filter_subject;
    }
    if (authors.length) {
      config.filter_author = authors.join(", ");
    } else {
      delete config.filter_author;
    }
    if (excludes.length) {
      config.filter_comment_exclude = excludes.join(", ");
    } else {
      delete config.filter_comment_exclude;
    }
    // 수집 항목: 켠 항목은 키를 지운다(설정 없음이 기본값). 끈 항목만 false 로 남기므로
    // config 에 기본값과 같은 값이 쌓이지 않는다.
    [["entityDcBody", "collect_body"],
      ["entityDcComments", "collect_comments"],
      ["entityDcMetrics", "collect_metrics"]].forEach(function (pair) {
      if (byId(pair[0]).checked) {
        delete config[pair[1]];
      } else {
        config[pair[1]] = false;
      }
    });
    if (Object.keys(floors).length) {
      config.filter_subject_recommend = floors;
    } else {
      delete config.filter_subject_recommend;
    }
    var rawPages = byId("entityDcExtraPages").value.trim();
    if (rawPages === "") {
      delete config.incremental_extra_pages;
    } else {
      var pages = parseInt(rawPages, 10);
      if (isNaN(pages) || pages < 0) {
        throw new Error("회차당 추가 확인 페이지는 0 이상의 정수로 적으세요.");
      }
      // 서버도 같은 상한으로 자른다(core/dcinside.py EXTRA_PAGES_MAX).
      config.incremental_extra_pages = Math.min(50, pages);
    }
    return config;
  }

  var syncAltBusy = false;

  function syncAltNow(kind) {
    if (syncAltBusy) {
      return;
    }
    var target = current.target;
    if (!target || !target.id) {
      if (window.Toast) {
        window.Toast.show("먼저 저장하세요.", "info");
      }
      return;
    }
    var syncBtn = byId("entityAltSync");
    syncAltBusy = true;
    if (syncBtn) {
      syncBtn.disabled = true;
    }
    var itemKind = current.mode === "folder" ? "folder" : "source";
    var config = applyAltConfig(Object.assign({}, target.config || {}));
    var save = current.mode === "folder"
      ? window.API.updateFolder(target.id, { config: config })
      : window.API.updateSource(target.id, { config: config });
    save.then(function () {
      return window.API.altSync(itemKind, target.id, "both");
    }).then(function () {
      if (window.Toast) {
        window.Toast.show("대체경로 동기화 완료", "success");
      }
      return window.API[itemKind === "folder" ? "getFolder" : "getSource"](target.id);
    }).then(function (fresh) {
      updateAltStatusText(fresh);
    }).catch(function (error) {
      if (window.Toast) {
        window.Toast.show(error.message || "대체경로 동기화 실패", "error");
      }
    }).finally(function () {
      syncAltBusy = false;
      if (syncBtn) {
        syncBtn.disabled = false;
      }
    });
  }

  var migrateMetaBusy = false;

  function migrateMetadataNow(dryRun) {
    if (migrateMetaBusy) {
      return;
    }
    var target = current.target;
    if (!target || !target.id) {
      if (window.Toast) {
        window.Toast.show("먼저 저장하세요.", "info");
      }
      return;
    }
    var scanBtn = byId("entityMetaScanBtn");
    var migrateBtn = byId("entityMetaMigrateBtn");
    migrateMetaBusy = true;
    if (scanBtn) { scanBtn.disabled = true; }
    if (migrateBtn) { migrateBtn.disabled = true; }
    var itemKind = current.mode === "folder" ? "folder" : "source";
    var yamlEl = byId("entityMetadataYaml");
    var status = byId("entityMetaStatus");
    if (status) {
      status.textContent = dryRun ? "미리보기 중..." : "정리 중...";
    }
    // `entityMetadataYaml` 는 체크박스가 아니라 <select>(상속/전역/사용/사용 안 함)다.
    var yamlValue = yamlEl ? yamlEl.value : "";
    var yamlOpt = yamlValue === "1" ? true : (yamlValue === "0" ? false : undefined);
    var payload = {
      dry_run: dryRun === true,
      yaml: yamlOpt,
      include_alt: true
    };
    window.API.metadataMigrate(itemKind, target.id, payload).then(function (result) {
      var total = (result && result.total) || {};
      var text = dryRun
        ? "미리보기: 미격리 JSON " + (total.stray_before || 0) +
          "개 · 대상 " + ((result.targets || []).length) + "곳"
        : "정리 완료: 이동 " + (total.moved || 0) + " · YAML " + (total.converted || 0);
      if (status) {
        status.textContent = text;
      }
      if (window.Toast) {
        window.Toast.show(text, "success");
      }
    }).catch(function (error) {
      if (status) {
        status.textContent = "";
      }
      if (window.Toast) {
        window.Toast.show(error.message || "메타데이터 정리 실패", "error");
      }
    }).finally(function () {
      migrateMetaBusy = false;
      if (scanBtn) { scanBtn.disabled = false; }
      if (migrateBtn) { migrateBtn.disabled = false; }
    });
  }

  function loadRetryDelay(data) {
    var config = (data && data.config) || {};
    var value = config.retry_delay;
    if (value === undefined || value === null) {
      value = (window.AppSettings && window.AppSettings.itemRetryDelay != null)
        ? window.AppSettings.itemRetryDelay : 10;
    }
    byId("entityRetryDelay").value = value;
  }

  function renderEntityLogs(result) {
    var box = byId("entityLogList");
    if (!box) {
      return;
    }
    var items = (result && result.items) || [];
    if (!items.length) {
      box.innerHTML = '<p class="muted">오류 로그가 없습니다.</p>';
      return;
    }
    box.innerHTML = items.map(function (log) {
      var statusLabel = log.status === "open" ? "미해결" : (log.status === "resolved" ? "해결" : "무시");
      var actions = "";
      if (log.status === "open") {
        actions = '<button class="btn btn-sm primary" type="button" data-log-action="resolve" data-log-id="' + log.id + '">해결</button>' +
          '<button class="btn btn-sm" type="button" data-log-action="ignore" data-log-id="' + log.id + '">무시</button>';
      }
      actions += '<button class="btn btn-sm" type="button" data-log-action="guide" data-log-id="' + log.id + '">💡</button>';
      return '<div class="entity-log-row log-' + (log.level || "ERROR").toLowerCase() + '">' +
        '<div class="entity-log-head"><span class="log-level">' + escapeHtml(log.level) + "</span>" +
        '<span class="log-status status-' + escapeHtml(log.status) + '">' + statusLabel + "</span>" +
        '<span class="log-time">' + escapeHtml(fmtTime(log.last_at || log.created_at)) + "</span></div>" +
        '<div class="entity-log-msg">' + escapeHtml(log.message) + "</div>" +
        '<div class="entity-log-actions">' + actions + "</div></div>";
    }).join("");
  }

  function loadEntityLogs(sourceId, status) {
    if (!sourceId) {
      renderEntityLogs({ items: [] });
      return;
    }
    var box = byId("entityLogList");
    if (box) {
      box.innerHTML = '<p class="muted">불러오는 중...</p>';
    }
    window.API.getSourceLogs(sourceId, status).then(function (result) {
      renderEntityLogs(result);
    }).catch(function () {
      if (box) {
        box.innerHTML = '<p class="muted">로그를 불러오지 못했습니다.</p>';
      }
    });
  }

  function handleEntityLogAction(event) {
    var button = event.target.closest("button[data-log-action]");
    if (!button) {
      return;
    }
    var id = parseInt(button.dataset.logId, 10);
    var action = button.dataset.logAction;
    var target = current.target;
    if (action === "resolve") {
      var note = window.prompt("해결 메모 (선택)", "");
      if (note === null) {
        return;
      }
      window.API.resolveLog(id, note).then(function () {
        if (target) { loadEntityLogs(target.id, "open"); }
      }).catch(function (error) {
        if (window.Toast) {
          window.Toast.show(error.message || "해결 처리에 실패했습니다.", "error");
        }
      });
    } else if (action === "ignore") {
      window.API.ignoreLog(id).then(function () {
        if (target) { loadEntityLogs(target.id, "open"); }
      }).catch(function (error) {
        if (window.Toast) {
          window.Toast.show(error.message || "무시 처리에 실패했습니다.", "error");
        }
      });
    } else if (action === "guide") {
      window.API.request("/api/logs/" + id).then(function (full) {
        window.alert("해결 가이드\n\n" + ((full && full.guide) || "추천 조치가 없습니다."));
      }).catch(function (error) {
        if (window.Toast) {
          window.Toast.show(error.message || "가이드를 불러오지 못했습니다.", "error");
        }
      });
    }
  }

  function applyInheritedMarks(data) {
    clearInheritedMarks();
    if (!data || !data.id) {
      return;
    }
    markFieldState(byId("entityCycOption"), fieldState(data, "cyc"), "주기 설정");
    markFieldState(byId("entityCyc"), fieldState(data, "cyc"), "주기 설정");
    markFieldState(byId("entityLogLevel"), fieldState(data, "log_level"), "로그 레벨 설정");
    markFieldState(byId("entityProfileModeLabel"), fieldState(data, "profile"), "프로파일 설정");
    markFieldState(byId("entityTags"), null);
  }

  function setModalTab(name) {
    var tabs = byId("entityTabs");
    if (!tabs) {
      return;
    }
    Array.prototype.forEach.call(tabs.querySelectorAll(".modal-tab"), function (button) {
      button.classList.toggle("active", button.dataset.modalTab === name);
    });
    Array.prototype.forEach.call(document.querySelectorAll("#entityModal .modal-pane"), function (pane) {
      pane.classList.toggle("active", pane.dataset.pane === name);
    });
  }

  function setAvailableTabs(list) {
    var tabs = byId("entityTabs");
    if (!tabs) {
      return;
    }
    var allowed = list || ["basic", "collect", "profile", "alt", "log"];
    tabs.classList.remove("hidden");
    var activeVisible = false;
    Array.prototype.forEach.call(tabs.querySelectorAll(".modal-tab"), function (button) {
      var show = allowed.indexOf(button.dataset.modalTab) >= 0;
      button.classList.toggle("hidden", !show);
      if (show && button.classList.contains("active")) {
        activeVisible = true;
      }
    });
    if (!activeVisible) {
      setModalTab(allowed[0] || "basic");
    }
  }

  function openFolder(folder) {
    var isEdit = Boolean(folder && folder.id);
    current = { mode: "folder", target: folder || null, targets: null };
    postTagSourceId = null;
    postTags = [];
    byId("entityModalTitle").textContent = isEdit ? "폴더 편집" : "새 폴더";
    byId("entityUrlGroup").classList.add("hidden");
    byId("entitySiteKeyGroup").classList.add("hidden");
    updateDcFilterVisibility();
    byId("entityParent").parentElement.classList.remove("hidden");
    byId("entityProfileWrap").classList.remove("hidden");
    byId("entityDateScopeWrap").classList.remove("hidden");
    byId("entityRetryWrap").classList.add("hidden");
    byId("entityLogWrap").classList.add("hidden");
    byId("entityAltWrap").classList.remove("hidden");
    byId("entityBatchScopeWrap").classList.add("hidden");
    byId("entityStatusWrap").classList.add("hidden");
    hideReactiveRule();
    setAvailableTabs(["basic", "collect", "profile", "alt"]);
    setModalTab("basic");
    setCommonFields(folder);
    loadDateScope(folder);
    loadGdlFields(folder);
    loadAltPaths(folder);
    updateCollectAllButton(folder);
    byId("entitySavePath").textContent = folder && folder.save_path
      ? "저장 경로: " + folder.save_path
      : "";
    updateSavePathInherited(folder);
    populateParents(
      isEdit ? folder.parent_id : currentFolderId(),
      isEdit ? folder.id : null
    );
    setProfileMode(isEdit && folder.profile_id ? "profile" : "group");
    populateProfileGroups(isEdit ? folder.profile_group_id : null);
    populateProfiles(isEdit ? folder.profile_id : null).then(function () {
      renderProfileHint(folder);
    });
    if (window.UrlSync) {
      window.UrlSync.reset();
    }
    showModal("entityModal");
  }

  function openSource(source) {
    var isEdit = Boolean(source && source.id);
    current = { mode: "source", target: source || null, targets: null };
    byId("entityModalTitle").textContent = isEdit ? "소스 편집" : "새 소스";
    byId("entityUrlGroup").classList.remove("hidden");
    byId("entitySiteKeyGroup").classList.remove("hidden");
    byId("entityParent").parentElement.classList.remove("hidden");
    byId("entityProfileWrap").classList.remove("hidden");
    byId("entityDateScopeWrap").classList.remove("hidden");
    byId("entityRetryWrap").classList.remove("hidden");
    byId("entityAltWrap").classList.remove("hidden");
    byId("entityLogWrap").classList.remove("hidden");
    byId("entityBatchScopeWrap").classList.add("hidden");
    loadReactiveRule(source);
    setAvailableTabs(["basic", "collect", "profile", "alt", "log"]);
    setModalTab("basic");
    setCommonFields(source);
    if (isEdit) {
      loadPostTags(source.id);
    } else {
      postTagSourceId = null;
      postTags = [];
    }
    loadDateScope(source);
    loadRetryDelay(source);
    loadGdlFields(source);
    loadAltPaths(source);
    updateCollectAllButton(source);
    loadEntityLogs(isEdit ? source.id : null, "open");
    byId("entitySavePath").classList.remove("is-inherited");
    updateSavePathInherited(source);
    byId("entityUrl").value = source && source.url ? source.url : "";
    updateUrlOpenBtn();
    byId("entitySite").value = source && source.site ? source.site : "";
    byId("entityKey").value = source && source.key ? source.key : "";
    loadDcFilters(source);
    var twitterRefresh = byId("entityTwitterHandleRefresh");
    if (twitterRefresh) {
      twitterRefresh.value = (source && source.config && source.config.twitter_handle_refresh) || "24h";
    }
    byId("entityStatusWrap").classList.remove("hidden");
    renderSourceStatus(source);
    byId("entitySavePath").textContent = source && source.save_path
      ? "저장 경로: " + source.save_path
      : "";
    populateParents(
      isEdit ? source.folder_id : currentFolderId(),
      null
    );
    setProfileMode(isEdit && source.profile_id ? "profile" : "group");
    populateProfileGroups(isEdit ? source.profile_group_id : null);
    populateProfiles(isEdit ? source.profile_id : null).then(function () {
      renderProfileHint(source);
    });
    if (window.SiteSuggestions) {
      window.SiteSuggestions.ensure();
    }
    if (window.UrlSync) {
      window.UrlSync.refresh();
    }
    showModal("entityModal");
  }

  function openBatchEdit(targets) {
    current = { mode: "batch", target: null, targets: targets };
    postTagSourceId = null;
    postTags = [];
    byId("entityModalTitle").textContent = "일괄 수정 (변경한 값만 적용)";
    byId("entityUrlGroup").classList.add("hidden");
    byId("entitySiteKeyGroup").classList.add("hidden");
    updateDcFilterVisibility();
    byId("entityParent").parentElement.classList.add("hidden");
    byId("entityProfileWrap").classList.add("hidden");
    byId("entityDateScopeWrap").classList.add("hidden");
    byId("entityRetryWrap").classList.add("hidden");
    byId("entityAltWrap").classList.add("hidden");
    byId("entityLogWrap").classList.add("hidden");
    byId("entityBatchScopeWrap").classList.remove("hidden");
    byId("entityStatusWrap").classList.add("hidden");
    hideReactiveRule();
    byId("entityCollectAllBtn").hidden = true;
    byId("entityName").parentElement.classList.add("hidden");
    byId("entityTabs").classList.add("hidden");
    setModalTab("basic");
    setCommonFields(null);
    setupBatchSelect(byId("entityCycOption"), CYC_LABELS);
    setupBatchSelect(byId("entityLogLevel"), null);
    byId("entityCyc").value = "";
    byId("entityTags").value = "";
    byId("entityMemo").value = "";
    var scope = byId("entityBatchScope");
    if (scope) {
      scope.value = "only";
    }
    byId("entitySavePath").textContent = "선택 " + targets.length + "개 항목에 적용됩니다.";
    showModal("entityModal");
  }

  var reactiveState = { sourceId: null, rule: null, watcher: false, seq: 0 };

  function reactiveEl(id) {
    return byId(id);
  }

  function hideReactiveRule() {
    reactiveState.sourceId = null;
    reactiveState.rule = null;
    reactiveState.seq += 1;
    var wrap = reactiveEl("entityReactiveWrap");
    if (wrap) {
      wrap.classList.add("hidden");
    }
  }

  function parseReactiveKeywords(text) {
    var seen = {};
    return String(text || "").split(/[,\n]/).map(function (token) {
      return token.trim();
    }).filter(function (token) {
      var key = token.toLowerCase();
      if (!token || seen[key]) {
        return false;
      }
      seen[key] = true;
      return true;
    });
  }

  function renderReactiveRule(data) {
    var rule = data && data.rule ? data.rule : null;
    reactiveState.rule = rule;
    reactiveState.watcher = Boolean(data && data.watcher_running);
    var input = reactiveEl("entityReactiveKeywords");
    var badge = reactiveEl("entityReactiveBadge");
    var addBtn = reactiveEl("entityReactiveAddBtn");
    var saveBtn = reactiveEl("entityReactiveSaveBtn");
    var toggleBtn = reactiveEl("entityReactiveToggleBtn");
    var delBtn = reactiveEl("entityReactiveDeleteBtn");
    var hint = reactiveEl("entityReactiveHint");
    if (rule) {
      var kw = rule.keyword_pattern;
      input.value = Array.isArray(kw) ? kw.join(", ") : String(kw || "");
      badge.textContent = rule.is_active ? "활성" : "비활성";
      badge.className = "status-badge " +
        (rule.is_active ? "profile-status-normal" : "profile-status-blocked");
      toggleBtn.textContent = rule.is_active ? "비활성화" : "활성화";
    } else {
      input.value = ((data && data.suggested_keywords) || []).join(", ");
      badge.classList.add("hidden");
    }
    addBtn.classList.toggle("hidden", Boolean(rule));
    saveBtn.classList.toggle("hidden", !rule);
    toggleBtn.classList.toggle("hidden", !rule);
    delBtn.classList.toggle("hidden", !rule);
    hint.textContent = reactiveState.watcher
      ? "감시 브라우저가 실행 중입니다."
      : "감시 브라우저가 중지되어 있습니다. 켜면 실시간 수집됩니다.";
  }

  function loadReactiveRule(source) {
    var wrap = reactiveEl("entityReactiveWrap");
    if (!wrap) {
      return;
    }
    if (!(current.mode === "source" && source && source.id)) {
      hideReactiveRule();
      return;
    }
    reactiveState.sourceId = source.id;
    reactiveState.rule = null;
    reactiveState.seq += 1;
    var seq = reactiveState.seq;
    wrap.classList.add("hidden");
    window.API.getSourceReactiveRule(source.id).then(function (data) {
      if (seq !== reactiveState.seq) {
        return;
      }
      renderReactiveRule(data || {});
      wrap.classList.remove("hidden");
    }).catch(function () {
      // 로드 실패 시 섹션을 숨긴 채 둔다.
    });
  }

  function reactiveDone(result, message) {
    var running = result && Object.prototype.hasOwnProperty.call(result, "watcher_running")
      ? Boolean(result.watcher_running)
      : reactiveState.watcher;
    var note = running
      ? " 감시 브라우저가 실행 중이라 바로 반영됩니다."
      : " 감시 브라우저를 켜면 실시간 수집됩니다.";
    showToast(message + note, "success");
    if (window.Rules && window.Rules.refresh) {
      window.Rules.refresh();
    }
  }

  function reactiveSave(extra, message) {
    var id = reactiveState.sourceId;
    if (!id) {
      return;
    }
    var payload = extra || {};
    var keywords = parseReactiveKeywords(reactiveEl("entityReactiveKeywords").value);
    if (!keywords.length) {
      showToast("감지 키워드를 입력하세요.", "error");
      return;
    }
    payload.keyword_pattern = keywords;
    window.API.saveSourceReactiveRule(id, payload).then(function (result) {
      if (id !== reactiveState.sourceId) {
        return;
      }
      return window.API.getSourceReactiveRule(id).then(function (data) {
        renderReactiveRule(data || {});
        reactiveDone(result, message);
      });
    }).catch(function (error) {
      showToast((error && error.message) || "반응형 규칙 저장 실패", "error");
    });
  }

  function reactiveAdd() {
    reactiveSave({ is_active: true }, "반응형 규칙이 추가되었습니다.");
  }

  function reactiveSaveOnly() {
    reactiveSave({}, "반응형 규칙이 저장되었습니다.");
  }

  function reactiveToggle() {
    var rule = reactiveState.rule;
    if (!rule) {
      return;
    }
    var next = !rule.is_active;
    reactiveSave({ is_active: next }, next ? "반응형 규칙을 활성화했습니다." : "반응형 규칙을 비활성화했습니다.");
  }

  function reactiveDelete() {
    var id = reactiveState.sourceId;
    if (!id || !window.confirm("이 소스의 반응형 규칙을 삭제할까요?")) {
      return;
    }
    window.API.deleteSourceReactiveRule(id).then(function () {
      if (id !== reactiveState.sourceId) {
        return;
      }
      return window.API.getSourceReactiveRule(id).then(function (data) {
        renderReactiveRule(data || {});
        reactiveDone(data, "반응형 규칙이 삭제되었습니다.");
      });
    }).catch(function (error) {
      showToast((error && error.message) || "반응형 규칙 삭제 실패", "error");
    });
  }

  function closeEntity() {
    hideModal("entityModal");
    hideReactiveRule();
    closeTagSuggest();
    // 상속 범위는 모달을 넘겨 기억하지 않는다 — 다음에 열면 자체부터.
    tagScopeValue = "self";
    renderTagScope();
    // 게시물 태그 어휘는 소스 단위다 — 다음에 다른 항목을 열면 다시 받는다.
    postTagSourceId = null;
    postTags = [];
    byId("entityName").parentElement.classList.remove("hidden");
  }

  function updateCollectAllButton(data) {
    var button = byId("entityCollectAllBtn");
    if (!button) {
      return;
    }
    var isSource = current.mode === "source" && data && data.id;
    button.hidden = !isSource;
  }

  function collectAllNow() {
    var target = current.target;
    if (!target || !target.id) {
      return;
    }
    window.API.downloadSource({ source_id: target.id, full: true }).then(function (result) {
      if (window.Toast) {
        window.Toast.show("[" + (target.name || target.url) + "] 전체 수집 시작", "info");
      }
      hideModal("entityModal");
      if (window.DBExplorer && window.DBExplorer.refresh) {
        window.DBExplorer.refresh();
      }
    }).catch(function (error) {
      if (window.Toast) {
        window.Toast.show(error.message || "전체 수집 실패", "error");
      }
    });
  }

  function resetEntityField(field) {
    if (!field) {
      return;
    }
    var tag = (field.tagName || "").toLowerCase();
    if (tag === "select") {
      var hasEmpty = Array.prototype.some.call(field.options || [], function (option) {
        return option.value === "";
      });
      if (hasEmpty) {
        field.value = "";
      } else if (field.options && field.options.length) {
        field.selectedIndex = 0;
      }
    } else if (tag === "textarea") {
      field.value = "";
    } else if (tag === "input") {
      var type = (field.getAttribute("type") || "text").toLowerCase();
      if (type === "checkbox" || type === "radio") {
        field.checked = false;
      } else {
        field.value = "";
      }
    }
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
  }

  var ENTITY_FIELD_SELECTOR = "input, select, textarea";
  var FIELD_RESET_LONG_PRESS_MS = 2000;
  var FIELD_RESET_MOVE_TOLERANCE_PX = 10;

  function bindEntityFieldReset(modal) {
    var timer = null;
    var pointerId = null;
    var startX = 0;
    var startY = 0;
    var pressedField = null;

    function cancelLongPress() {
      if (timer !== null) {
        window.clearTimeout(timer);
        timer = null;
      }
      pointerId = null;
      pressedField = null;
    }

    // 일반 우클릭은 브라우저 기본 메뉴(복사·붙여넣기)를 그대로 쓰게 두고,
    // 초기화는 Alt+우클릭에서만 한다. 터치는 아래 2초 롱프레스가 맡는다.
    modal.addEventListener("contextmenu", function (event) {
      if (!event.altKey) {
        return;
      }
      var field = event.target.closest(ENTITY_FIELD_SELECTOR);
      if (!field || !modal.contains(field)) {
        return;
      }
      event.preventDefault();
      resetEntityField(field);
    });

    // 터치: 2초 동안 움직이지 않고 꾹 누르면 필드를 빈칸으로 초기화.
    modal.addEventListener("pointerdown", function (event) {
      if (event.pointerType !== "touch") {
        return;
      }
      var field = event.target.closest(ENTITY_FIELD_SELECTOR);
      if (!field || !modal.contains(field)) {
        return;
      }
      cancelLongPress();
      pointerId = event.pointerId;
      pressedField = field;
      startX = event.clientX;
      startY = event.clientY;
      timer = window.setTimeout(function () {
        var target = pressedField;
        cancelLongPress();
        if (target) {
          resetEntityField(target);
        }
      }, FIELD_RESET_LONG_PRESS_MS);
    }, { passive: true });

    modal.addEventListener("pointermove", function (event) {
      if (timer === null || event.pointerId !== pointerId) {
        return;
      }
      if (Math.abs(event.clientX - startX) > FIELD_RESET_MOVE_TOLERANCE_PX ||
          Math.abs(event.clientY - startY) > FIELD_RESET_MOVE_TOLERANCE_PX) {
        cancelLongPress();
      }
    }, { passive: true });

    modal.addEventListener("pointerup", cancelLongPress, { passive: true });
    modal.addEventListener("pointercancel", cancelLongPress, { passive: true });
    modal.addEventListener("scroll", cancelLongPress, { passive: true, capture: true });
  }

  function confirmMove(oldParentValue, newParentValue, label) {
    if (!current.target || !current.target.id) {
      return true;
    }
    if (String(oldParentValue) === String(newParentValue)) {
      return true;
    }
    return window.confirm("부모가 변경되었습니다.\n실제 저장 폴더도 함께 이동할까요?\n\n" + label);
  }

  function saveFolder() {
    var config = Object.assign({}, current.target ? current.target.config : {});
    applyDateScopeConfig(config);
    applyAltConfig(config);
    var defaults = itemDefaults();
    var marks = (current.target && current.target.explicit_fields
      ? current.target.explicit_fields.slice() : []);
    var cycOption = readColumnSelect("entityCycOption", defaults.cyc_option);
    var logLevel = readColumnSelect("entityLogLevel", defaults.log_level);
    toggleMark(marks, "cyc_option", cycOption.explicit);
    toggleMark(marks, "log_level", logLevel.explicit);
    applyExplicitFlags(config, marks);
    var payload = {
      name: byId("entityName").value.trim(),
      config: config,
      cyc_option: parseInt(cycOption.value, 10) || 0,
      cyc: parseInt(byId("entityCyc").value, 10) || 1,
      log_level: logLevel.value,
      tag_list: splitTags(byId("entityTags").value),
      memo: byId("entityMemo").value
    };
    if (!payload.name) {
      payload.name = "New Folder";
    }
    var parentValue = byId("entityParent").value;
    payload.parent_id = parentValue === "" ? null : parseInt(parentValue, 10);
    if (current.target && current.target.id) {
      payload.move_files = confirmMove(
        current.target.parent_id === null ? "" : current.target.parent_id,
        parentValue,
        "[" + (current.target.name || "") + "]"
      );
    }
    applyProfileRef(payload);
    if (current.target && current.target.id) {
      return window.API.updateFolder(current.target.id, payload);
    }
    return window.API.createFolder(payload);
  }

  function saveSource() {
    var config = Object.assign({}, current.target ? current.target.config : {});
    var twitterRefresh = byId("entityTwitterHandleRefresh");
    if (twitterRefresh) {
      config.twitter_handle_refresh = twitterRefresh.value;
    }
    applyDateScopeConfig(config);
    applyAltConfig(config);
    try {
      applyDcFilters(config);
    } catch (error) {
      // 형식이 틀린 조건은 저장하지 않는다. 말없이 넘기면 수집 조건만 사라진 채 저장된다.
      return Promise.reject(error);
    }
    var defaults = itemDefaults();
    var marks = (current.target && current.target.explicit_fields
      ? current.target.explicit_fields.slice() : []);
    var cycOption = readColumnSelect("entityCycOption", defaults.cyc_option);
    var logLevel = readColumnSelect("entityLogLevel", defaults.log_level);
    toggleMark(marks, "cyc_option", cycOption.explicit);
    toggleMark(marks, "log_level", logLevel.explicit);
    applyExplicitFlags(config, marks);
    var payload = {
      name: byId("entityName").value.trim(),
      url: byId("entityUrl").value.trim(),
      site: byId("entitySite").value.trim(),
      key: byId("entityKey").value.trim(),
      config: config,
      cyc_option: parseInt(cycOption.value, 10) || 0,
      cyc: parseInt(byId("entityCyc").value, 10) || 1,
      log_level: logLevel.value,
      tag_list: splitTags(byId("entityTags").value),
      memo: byId("entityMemo").value
    };
    if (dcFilterVisible()) {
      // 개념글은 주소 파라미터다. UrlSync 가 만든 주소든 붙여넣은 주소든 여기서 맞춘다.
      payload.url = dcWithConcept(payload.url, byId("entityDcConcept").checked);
    }
    if (!payload.name) {
      payload.name = payload.url;
    }
    // 태그를 고친 저장만 등급·지역을 작가 값으로 되돌린다(역방향 미러). 서버는 이
    // 플래그가 없으면 예전처럼 작가 값으로 소스 태그를 덮어쓴다.
    if (current.target && current.target.id) {
      payload.adopt_tags = tagsChanged(current.target.tag_list, payload.tag_list);
    }
    // 상태는 바뀐 경우에만 보낸다 — 값이 같아도 보내면 자동 판정 사유("auto: ...")가 지워진다.
    var statusSelect = byId("entityStatus");
    if (current.target && current.target.id && statusSelect) {
      var chosenStatus = sourceStatusValue({ status: statusSelect.value });
      if (chosenStatus !== sourceStatusValue(current.target)) {
        payload.status = chosenStatus;
      }
    }
    var parentValue = byId("entityParent").value;
    payload.folder_id = parentValue === "" ? null : parseInt(parentValue, 10);
    if (current.target && current.target.id) {
      payload.move_files = confirmMove(
        current.target.folder_id === null ? "" : current.target.folder_id,
        parentValue,
        "[" + (current.target.name || current.target.url || "") + "]"
      );
    }
    applyProfileRef(payload);
    if (current.target && current.target.id) {
      return window.API.updateSource(current.target.id, payload);
    }
    return window.API.createSource(payload);
  }

  function saveBatch() {
    var fields = {};
    var defaults = itemDefaults();
    var tags = splitTags(byId("entityTags").value);
    if (tags.length) {
      fields.tag_list = tags;
    }
    var memo = byId("entityMemo").value;
    if (memo.trim()) {
      fields.memo = memo;
    }
    var cyc = byId("entityCyc").value;
    if (String(cyc).trim() !== "") {
      fields.cyc = parseInt(cyc, 10) || 1;
    }
    // 컬럼 필드: 변경 안 함 / 상속 / 전역 설정 / 실제값
    var marks = {};
    var cycOption = readColumnSelect("entityCycOption", defaults.cyc_option);
    if (cycOption) {
      fields.cyc_option = parseInt(cycOption.value, 10) || 0;
      marks.cyc_option = cycOption.explicit;
    }
    var logLevel = readColumnSelect("entityLogLevel", defaults.log_level);
    if (logLevel) {
      fields.log_level = logLevel.value;
      marks.log_level = logLevel.explicit;
    }
    if (Object.keys(marks).length) {
      fields.explicit_fields = marks;
    }
    if (!Object.keys(fields).length) {
      return Promise.resolve(null);
    }
    return window.API.batchEdit(current.targets, fields, readBatchDepth());
  }

  function readBatchDepth() {
    var el = byId("entityBatchScope");
    if (!el) {
      return null;
    }
    if (el.value === "all") {
      return 0;
    }
    if (el.value === "only" || el.value === "") {
      return null;
    }
    var depth = parseInt(el.value, 10);
    return isNaN(depth) ? null : depth;
  }

  var saveEntityBusy = false;

  function saveEntity() {
    if (saveEntityBusy) {
      return;
    }
    var saveBtn = byId("entitySave");
    saveEntityBusy = true;
    if (saveBtn) {
      saveBtn.disabled = true;
    }
    var action;
    try {
      if (current.mode === "batch") {
        action = saveBatch();
      } else if (current.mode === "folder") {
        action = saveFolder();
      } else {
        action = saveSource();
      }
    } catch (error) {
      saveEntityBusy = false;
      if (saveBtn) {
        saveBtn.disabled = false;
      }
      if (window.Toast) {
        window.Toast.show(error.message || "저장에 실패했습니다.", "error");
      } else {
        window.alert(error.message || "저장에 실패했습니다.");
      }
      return;
    }
    return action.then(function () {
      closeEntity();
      notifySaved();
      if (window.SiteSuggestions) {
        window.SiteSuggestions.invalidate();
      }
    }).catch(function (error) {
      if (window.Toast) {
        window.Toast.show(error.message || "저장에 실패했습니다.", "error");
      } else {
        window.alert(error.message || "저장에 실패했습니다.");
      }
    }).finally(function () {
      saveEntityBusy = false;
      if (saveBtn) {
        saveBtn.disabled = false;
      }
    });
  }

  function resetColumnModal() {
    var modal = byId("colSelectModal");
    if (!modal) {
      return;
    }
    modal.classList.remove("anchored");
    var content = modal.querySelector(".modal-content");
    if (content) {
      content.style.left = "";
      content.style.top = "";
    }
  }

  function positionColumnModal(anchor) {
    var modal = byId("colSelectModal");
    if (!modal) {
      return;
    }
    var content = modal.querySelector(".modal-content");
    if (!content || !anchor || typeof anchor.x !== "number" || typeof anchor.y !== "number") {
      modal.classList.remove("anchored");
      content.style.left = "";
      content.style.top = "";
      return;
    }
    modal.classList.add("anchored");
    content.style.left = "0px";
    content.style.top = "0px";
    var width = content.offsetWidth;
    var height = content.offsetHeight;
    var maxX = Math.max(8, window.innerWidth - width - 8);
    var maxY = Math.max(8, window.innerHeight - height - 8);
    var x = Math.min(Math.max(8, anchor.x), maxX);
    var y = Math.min(Math.max(8, anchor.y), maxY);
    content.style.left = x + "px";
    content.style.top = y + "px";
  }

  function openColumns(anchor) {
    var config = window.DBExplorer.getColumnConfig();
    var container = byId("colListContainer");
    container.innerHTML = "";
    config.order.forEach(function (key) {
      var def = window.DBExplorer.getColumnDef(key);
      if (!def) {
        return;
      }
      var item = document.createElement("div");
      item.className = "col-item";
      item.dataset.key = key;
      var handle = document.createElement("span");
      handle.className = "col-drag-handle";
      handle.textContent = "⠿";
      var label = document.createElement("label");
      var checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.className = "col-vis-check";
      checkbox.dataset.key = key;
      checkbox.checked = Boolean(config.visibility[key]);
      label.appendChild(checkbox);
      label.appendChild(document.createTextNode(" " + def.label));
      item.appendChild(handle);
      item.appendChild(label);
      container.appendChild(item);
    });
    if (window.Sortable) {
      if (sortable) {
        sortable.destroy();
      }
      sortable = window.Sortable.create(container, {
        animation: 150,
        handle: ".col-drag-handle",
        ghostClass: "col-sortable-ghost"
      });
    }
    showModal("colSelectModal");
    positionColumnModal(anchor);
  }

  function closeColumns() {
    hideModal("colSelectModal");
    resetColumnModal();
  }

  function saveColumns() {
    var container = byId("colListContainer");
    var order = [];
    var visibility = {};
    Array.prototype.forEach.call(container.querySelectorAll(".col-item"), function (item) {
      order.push(item.dataset.key);
    });
    Array.prototype.forEach.call(container.querySelectorAll(".col-vis-check"), function (box) {
      visibility[box.dataset.key] = box.checked;
    });
    window.DBExplorer.setColumnConfig({ order: order, visibility: visibility });
    closeColumns();
  }

  var SITE_CREDENTIAL_LINKS = {
    tumblr: { url: "https://www.tumblr.com/oauth/apps", label: "tumblr OAuth 앱 등록" },
    deviantart: { url: "https://www.deviantart.com/developers/apps", label: "deviantart 앱 등록" },
    e621: { url: "https://e621.net/users/home", label: "e621 My profile → Manage API Access" },
    gelbooru: { url: "https://gelbooru.com/index.php?page=account&s=options", label: "gelbooru My Account → Options → API Access Credentials" }
  };

  var siteKeysState = { site: null, keys: [], dirty: {} };

  function siteKeySourceLabel(info) {
    if (info.placeholder) {
      return "더미 값입니다 — 실제 값으로 바꿔야 합니다.";
    }
    if (info.custom) {
      return "내가 입력한 값 사용 중" + (info.length ? " (" + info.length + "자)" : "");
    }
    if (info.builtin) {
      return "gallery-dl 내장 키 사용 중 — 여러 사용자가 일일 한도를 공유합니다";
    }
    if (info.source === "global") {
      return "전역 config 값 사용 중" + (info.length ? " (" + info.length + "자)" : "");
    }
    if (info.source === "missing") {
      return "값 없음";
    }
    return String(info.source || "");
  }

  function renderSiteKeyFields(data) {
    var host = byId("siteKeysFields");
    if (!host) {
      return;
    }
    var state = (data && data.state) || {};
    var keys = (data && data.keys) || [];
    siteKeysState.keys = keys;
    siteKeysState.dirty = {};
    host.innerHTML = keys.map(function (key) {
      var info = state[key] || {};
      var label = info.label || key;
      return '<div class="form-group">' +
        '<label for="siteKey_' + key + '">' + escapeHtml(label) + "</label>" +
        '<input type="text" id="siteKey_' + key + '" data-key="' + key +
          '" autocomplete="off" placeholder="새 값을 입력하면 교체됩니다">' +
        '<p class="hint muted">현재: ' + escapeHtml(siteKeySourceLabel(info)) + "</p>" +
        "</div>";
    }).join("");
    keys.forEach(function (key) {
      var input = byId("siteKey_" + key);
      if (input) {
        input.addEventListener("input", function () {
          siteKeysState.dirty[key] = true;
        });
      }
    });
    var hint = byId("siteKeysHint");
    var link = SITE_CREDENTIAL_LINKS[siteKeysState.site];
    if (hint) {
      var text = "값은 앱 config(data/gallery-dl.conf)에만 저장되고 화면에는 표시되지 않습니다. " +
        "저장 후 다음 수집부터 적용됩니다.";
      if (link) {
        text += ' 발급: <a href="' + link.url + '" target="_blank" rel="noopener">' + escapeHtml(link.label) + "</a>";
      }
      hint.innerHTML = text;
    }
  }

  function openSiteKeys(site) {
    site = String(site || "").toLowerCase();
    if (!site) {
      return;
    }
    siteKeysState.site = site;
    var title = byId("siteKeysTitle");
    if (title) {
      title.textContent = site + " 자격증명";
    }
    var hint = byId("siteKeysHint");
    if (hint) {
      hint.textContent = "불러오는 중…";
    }
    var host = byId("siteKeysFields");
    if (host) {
      host.innerHTML = "";
    }
    showModal("siteKeysModal");
    window.API.getSiteCredentials(site).then(renderSiteKeyFields).catch(function (error) {
      if (hint) {
        hint.textContent = error.message || "상태를 불러오지 못했습니다.";
      }
    });
  }

  // Bulk add modal state
  var bulkState = {
    items: [],
    selected: {},
    lastPayload: null,
    debounceTimer: null,
    previewSeq: 0,
    submitting: false,
    bound: false
  };

  function populateBulkFolders(selectedId) {
    var select = byId("bulkAddFolder");
    if (!select) {
      return Promise.resolve();
    }
    if (!window.API || !window.API.getFolders) {
      return Promise.resolve();
    }
    return window.API.getFolders().then(function (folders) {
      select.innerHTML = "";
      var rootOption = document.createElement("option");
      rootOption.value = "";
      rootOption.textContent = "루트 (Root)";
      select.appendChild(rootOption);
      (folders || []).forEach(function (folder) {
        var option = document.createElement("option");
        option.value = String(folder.id);
        option.textContent = folder.name;
        select.appendChild(option);
      });
      var target = selectedId === undefined ? currentFolderId() : selectedId;
      select.value = target === null || target === undefined ? "" : String(target);
    }).catch(function () {});
  }

  function bulkSelectedNewItems() {
    return (bulkState.items || []).filter(function (item) {
      return item && item.status === "new" && Boolean(bulkState.selected[item.index]);
    });
  }

  function syncBulkSubmitState() {
    var submitBtn = byId("bulkAddSubmit");
    if (!submitBtn) {
      return;
    }
    var count = bulkSelectedNewItems().length;
    submitBtn.disabled = bulkState.submitting || count === 0;
    submitBtn.textContent = count > 0 ? ("선택 항목 추가 (" + count + ")") : "선택 항목 추가";
  }

  function bulkStatusLabel(status) {
    if (status === "new") {
      return "신규";
    }
    if (status === "duplicate") {
      return "중복";
    }
    return "오류";
  }

  function bulkReasonText(item) {
    if (!item) {
      return "";
    }
    if (item.status === "duplicate") {
      if (item.duplicate_of) {
        var dupSite = item.duplicate_of.site || "";
        var dupName = item.duplicate_of.name || "";
        if (dupSite && dupName) {
          return dupSite + " - " + dupName;
        }
        return dupSite || dupName || (item.reason || "이미 등록된 소스");
      }
      return item.reason || "이미 등록된 소스";
    }
    if (item.status === "invalid") {
      return item.reason || "유효하지 않은 URL";
    }
    return item.folder_path || "";
  }

  function renderBulkSummary(counts) {
    var summary = byId("bulkAddSummary");
    if (!summary) {
      return;
    }
    if (!counts) {
      summary.textContent = "URL을 입력하거나 파일을 선택하세요.";
      return;
    }
    var text = "신규 " + (counts.new || 0) +
      " · 중복 스킵 " + (counts.duplicate || 0) +
      " · 오류 " + (counts.invalid || 0);
    if ((counts.deduped_in_input || 0) > 0) {
      text += " · 입력 중복 제거 " + counts.deduped_in_input;
    }
    summary.textContent = text;
  }

  function renderBulkPreviewTable() {
    var tbody = byId("bulkAddTableBody");
    if (!tbody) {
      return;
    }
    tbody.innerHTML = "";
    var items = bulkState.items || [];
    if (!items.length) {
      var emptyRow = document.createElement("tr");
      var emptyCell = document.createElement("td");
      emptyCell.colSpan = 5;
      emptyCell.className = "muted bulk-empty-cell";
      emptyCell.textContent = "미리보기 항목이 없습니다.";
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
      syncBulkSubmitState();
      return;
    }
    items.forEach(function (item) {
      var status = item.status || "invalid";
      var isNew = status === "new";
      var tr = document.createElement("tr");
      tr.className = "bulk-row is-" + status;

      var tdCheck = document.createElement("td");
      tdCheck.className = "bulk-col-check";
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.disabled = !isNew;
      cb.checked = isNew && Boolean(bulkState.selected[item.index]);
      cb.setAttribute("aria-label", (item.name || item.url || "항목") + " 선택");
      cb.addEventListener("change", function () {
        bulkState.selected[item.index] = cb.checked;
        syncBulkSubmitState();
      });
      tdCheck.appendChild(cb);

      var tdStatus = document.createElement("td");
      tdStatus.className = "bulk-col-status";
      var badge = document.createElement("span");
      badge.className = "bulk-status-badge is-" + status;
      badge.textContent = bulkStatusLabel(status);
      tdStatus.appendChild(badge);

      var tdSite = document.createElement("td");
      tdSite.className = "bulk-col-site";
      tdSite.textContent = item.site || "-";

      var tdName = document.createElement("td");
      tdName.className = "bulk-col-name";
      var nameLine = document.createElement("div");
      nameLine.className = "bulk-item-name";
      nameLine.textContent = item.name || "-";
      var urlLine = document.createElement("div");
      urlLine.className = "bulk-item-url muted";
      urlLine.textContent = item.url || "";
      urlLine.title = item.url || "";
      tdName.appendChild(nameLine);
      tdName.appendChild(urlLine);

      var tdReason = document.createElement("td");
      tdReason.className = "bulk-col-reason muted";
      tdReason.textContent = bulkReasonText(item);

      tr.appendChild(tdCheck);
      tr.appendChild(tdStatus);
      tr.appendChild(tdSite);
      tr.appendChild(tdName);
      tr.appendChild(tdReason);
      tbody.appendChild(tr);
    });
    syncBulkSubmitState();
  }

  function resetBulkPreview(message) {
    bulkState.items = [];
    bulkState.selected = {};
    var summary = byId("bulkAddSummary");
    if (summary) {
      summary.textContent = message || "URL을 입력하거나 파일을 선택하세요.";
    }
    renderBulkPreviewTable();
  }

  function runBulkPreview(payload) {
    var effectivePayload = payload;
    if (!effectivePayload) {
      var textEl = byId("bulkAddText");
      var text = textEl ? textEl.value.trim() : "";
      if (text) {
        effectivePayload = { text: text };
      } else if (bulkState.lastPayload) {
        effectivePayload = bulkState.lastPayload;
      } else {
        resetBulkPreview();
        return Promise.resolve();
      }
    }
    bulkState.lastPayload = effectivePayload;
    var seq = ++bulkState.previewSeq;
    var summary = byId("bulkAddSummary");
    if (summary) {
      summary.textContent = "분석 중…";
    }
    return window.API.previewBulkSources(effectivePayload).then(function (data) {
      if (seq !== bulkState.previewSeq) {
        return;
      }
      var items = (data && Array.isArray(data.items)) ? data.items : [];
      bulkState.items = items;
      bulkState.selected = {};
      items.forEach(function (item) {
        if (item && item.status === "new") {
          bulkState.selected[item.index] = true;
        }
      });
      renderBulkSummary((data && data.counts) || {
        new: items.filter(function (x) { return x.status === "new"; }).length,
        duplicate: items.filter(function (x) { return x.status === "duplicate"; }).length,
        invalid: items.filter(function (x) { return x.status === "invalid"; }).length,
        deduped_in_input: 0
      });
      renderBulkPreviewTable();
    }).catch(function (error) {
      if (seq !== bulkState.previewSeq) {
        return;
      }
      resetBulkPreview((error && error.message) || "미리보기 분석에 실패했습니다.");
      showToast((error && error.message) || "미리보기 분석에 실패했습니다.", "error");
    });
  }

  function scheduleBulkTextPreview() {
    if (bulkState.debounceTimer !== null) {
      window.clearTimeout(bulkState.debounceTimer);
    }
    bulkState.debounceTimer = window.setTimeout(function () {
      bulkState.debounceTimer = null;
      var textEl = byId("bulkAddText");
      var text = textEl ? textEl.value.trim() : "";
      if (!text) {
        bulkState.lastPayload = null;
        resetBulkPreview();
        return;
      }
      runBulkPreview({ text: text });
    }, 300);
  }

  function handleBulkFile(file) {
    if (!file) {
      return;
    }
    var name = String(file.name || "").toLowerCase();
    var reader = new FileReader();
    reader.onload = function () {
      var content = String(reader.result || "");
      if (name.endsWith(".json")) {
        var parsed;
        try {
          parsed = JSON.parse(content);
        } catch (error) {
          showToast("유효한 JSON 파일이 아닙니다.", "error");
          return;
        }
        runBulkPreview({ bundle: parsed });
      } else if (name.endsWith(".html") || name.endsWith(".htm")) {
        runBulkPreview({ bookmarks_html: content });
      } else if (name.endsWith(".txt")) {
        var textEl = byId("bulkAddText");
        if (textEl) {
          textEl.value = content;
        }
        runBulkPreview({ text: content });
      } else {
        showToast("지원하지 않는 파일 형식입니다. (.txt, .html, .json)", "error");
      }
    };
    reader.onerror = function () {
      showToast("파일을 읽지 못했습니다.", "error");
    };
    reader.readAsText(file, "utf-8");
  }

  function closeBulkAdd() {
    if (bulkState.debounceTimer !== null) {
      window.clearTimeout(bulkState.debounceTimer);
      bulkState.debounceTimer = null;
    }
    hideModal("bulkAddModal");
  }

  function submitBulkAdd() {
    if (bulkState.submitting) {
      return;
    }
    var selected = bulkSelectedNewItems();
    if (!selected.length) {
      syncBulkSubmitState();
      return;
    }
    var folderEl = byId("bulkAddFolder");
    var rawFolder = folderEl ? folderEl.value : "";
    var folderId = rawFolder === "" ? null : parseInt(rawFolder, 10);
    if (folderId !== null && isNaN(folderId)) {
      folderId = null;
    }
    var tagsEl = byId("bulkAddTags");
    var tagList = splitTags(tagsEl ? tagsEl.value : "");
    var queueEl = byId("bulkAddQueueNow");
    var queueNow = Boolean(queueEl && queueEl.checked);
    var items = selected.map(function (item) {
      return {
        url: item.url,
        site: item.site || null,
        key: item.key || null,
        name: item.name || null,
        tag_list: Array.isArray(item.tags) ? item.tags : []
      };
    });
    bulkState.submitting = true;
    syncBulkSubmitState();
    var isBundleImport = Boolean(bulkState.lastPayload && bulkState.lastPayload.bundle);
    var submitPromise;
    if (isBundleImport) {
      var rawBundle = bulkState.lastPayload.bundle;
      var selectedUrls = {};
      var selectedSiteKeys = {};
      selected.forEach(function (item) {
        if (item.url) {
          selectedUrls[String(item.url).trim().toLowerCase()] = true;
        }
        if (item.site && item.key) {
          selectedSiteKeys[String(item.site).trim().toLowerCase() + "|" + String(item.key).trim().toLowerCase()] = true;
        }
      });
      var filteredSources = Array.isArray(rawBundle.sources)
        ? rawBundle.sources.filter(function (src) {
          if (!src || typeof src !== "object") {
            return false;
          }
          var srcUrl = src.url ? String(src.url).trim().toLowerCase() : "";
          if (srcUrl && selectedUrls[srcUrl]) {
            return true;
          }
          var srcSite = src.site ? String(src.site).trim().toLowerCase() : "";
          var srcKey = src.key ? String(src.key).trim().toLowerCase() : "";
          if (srcSite && srcKey && selectedSiteKeys[srcSite + "|" + srcKey]) {
            return true;
          }
          return false;
        })
        : [];
      var filteredBundle = {};
      Object.keys(rawBundle).forEach(function (k) {
        filteredBundle[k] = rawBundle[k];
      });
      filteredBundle.sources = filteredSources;
      submitPromise = window.API.importListBundle({
        bundle: filteredBundle,
        parent_folder_id: folderId,
        queue_now: queueNow
      });
    } else {
      submitPromise = window.API.commitBulkSources({
        items: items,
        folder_id: folderId,
        tag_list: tagList,
        queue_now: queueNow
      });
    }
    submitPromise.then(function (result) {
      var counts = (result && result.counts) || {};
      var createdCount = counts.created !== undefined ? counts.created : ((result && result.created && result.created.length) || 0);
      var skippedCount = counts.skipped !== undefined ? counts.skipped : ((result && result.skipped && result.skipped.length) || 0);
      var queuedCount = (result && result.queued) || 0;
      var parts = ["추가 " + createdCount + "건"];
      if ((counts.folders_created || 0) > 0) {
        parts.push("폴더 " + counts.folders_created + "개");
      }
      if (skippedCount > 0) {
        parts.push("스킵 " + skippedCount + "건");
      }
      if (queuedCount > 0) {
        parts.push("수집 대기 " + queuedCount + "건");
      }
      showToast("일괄 추가 완료 · " + parts.join(" · "), "success");
      closeBulkAdd();
      if (window.DBExplorer) {
        if (window.DBExplorer.reload) {
          window.DBExplorer.reload();
        } else if (window.DBExplorer.refresh) {
          window.DBExplorer.refresh();
        }
      }
      if (window.SourceConsole && window.SourceConsole.isOpen && window.SourceConsole.isOpen()) {
        window.SourceConsole.refresh();
      }
      if (window.SiteSuggestions) {
        window.SiteSuggestions.invalidate();
      }
    }).catch(function (error) {
      showToast((error && error.message) || "일괄 추가에 실패했습니다.", "error");
    }).finally(function () {
      bulkState.submitting = false;
      syncBulkSubmitState();
    });
  }

  function bindBulkAddEvents() {
    if (bulkState.bound) {
      return;
    }
    var modal = byId("bulkAddModal");
    if (!modal) {
      return;
    }
    bulkState.bound = true;
    var dropZone = byId("bulkAddDropZone");
    var fileInput = byId("bulkAddFileInput");
    var textEl = byId("bulkAddText");
    var previewBtn = byId("bulkAddPreviewBtn");
    var submitBtn = byId("bulkAddSubmit");
    var cancelBtn = byId("bulkAddCancel");

    if (dropZone && fileInput) {
      dropZone.addEventListener("click", function (event) {
        if (event.target === fileInput) {
          return;
        }
        fileInput.value = "";
        fileInput.click();
      });
      dropZone.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          fileInput.value = "";
          fileInput.click();
        }
      });
      dropZone.addEventListener("dragover", function (event) {
        event.preventDefault();
        dropZone.classList.add("is-dragover");
      });
      dropZone.addEventListener("dragleave", function (event) {
        if (event.target === dropZone || !dropZone.contains(event.relatedTarget)) {
          dropZone.classList.remove("is-dragover");
        }
      });
      dropZone.addEventListener("drop", function (event) {
        event.preventDefault();
        dropZone.classList.remove("is-dragover");
        var files = event.dataTransfer && event.dataTransfer.files;
        if (files && files.length) {
          handleBulkFile(files[0]);
        }
      });
      fileInput.addEventListener("change", function () {
        if (fileInput.files && fileInput.files.length) {
          handleBulkFile(fileInput.files[0]);
        }
      });
    }
    if (textEl) {
      textEl.addEventListener("input", scheduleBulkTextPreview);
    }
    if (previewBtn) {
      previewBtn.addEventListener("click", function () {
        runBulkPreview(null);
      });
    }
    if (submitBtn) {
      submitBtn.addEventListener("click", submitBulkAdd);
    }
    if (cancelBtn) {
      cancelBtn.addEventListener("click", closeBulkAdd);
    }
    modal.addEventListener("mousedown", function (event) {
      if (event.target === modal) {
        closeBulkAdd();
      }
    });
  }

  function openBulkAdd(defaultFolderId) {
    var modal = byId("bulkAddModal");
    if (!modal) {
      return;
    }
    bindBulkAddEvents();
    bulkState.lastPayload = null;
    bulkState.previewSeq += 1;
    bulkState.submitting = false;
    var textEl = byId("bulkAddText");
    if (textEl) {
      textEl.value = "";
    }
    var fileInput = byId("bulkAddFileInput");
    if (fileInput) {
      fileInput.value = "";
    }
    var tagsEl = byId("bulkAddTags");
    if (tagsEl) {
      tagsEl.value = "";
    }
    var queueEl = byId("bulkAddQueueNow");
    if (queueEl) {
      queueEl.checked = false;
    }
    var dropZone = byId("bulkAddDropZone");
    if (dropZone) {
      dropZone.classList.remove("is-dragover");
    }
    resetBulkPreview();
    showModal("bulkAddModal");
    populateBulkFolders(defaultFolderId);
  }

  function closeSiteKeys() {
    hideModal("siteKeysModal");
  }

  var saveSiteKeysBusy = false;

  function saveSiteKeys() {
    if (saveSiteKeysBusy) {
      return;
    }
    var site = siteKeysState.site;
    if (!site) {
      closeSiteKeys();
      return;
    }
    var values = {};
    siteKeysState.keys.forEach(function (key) {
      if (!siteKeysState.dirty[key]) {
        return;
      }
      var input = byId("siteKey_" + key);
      if (input) {
        values[key] = input.value.trim();
      }
    });
    if (!Object.keys(values).length) {
      showToast("변경한 값이 없습니다.", "info");
      return;
    }
    var saveBtn = byId("siteKeysSave");
    saveSiteKeysBusy = true;
    if (saveBtn) {
      saveBtn.disabled = true;
    }
    window.API.setSiteCredentials(site, values).then(function (result) {
      showToast(
        site + " 자격증명을 저장했습니다" + ((result && result.saved && result.saved.length) ? " · " + result.saved.join(", ") : ""),
        "success"
      );
      renderSiteKeyFields(result);
    }).catch(function (error) {
      showToast(error.message || "저장 실패", "error");
    }).finally(function () {
      saveSiteKeysBusy = false;
      if (saveBtn) {
        saveBtn.disabled = false;
      }
    });
  }

  // 태그 입력 자동완성 — 실제로 쓰인 태그 + 분류 태그 고정 어휘를 서버에서 받아 제안한다.
  // 어휘는 `/api/tags`(models.tag_catalog) 한 곳에서 오고, 여기서는 캐럿 기준 토큰만 거른다.
  var TAG_SUGGEST_LIMIT = 8;
  var TAG_TOKEN_SPLIT = /[,\uFF0C\n\r]/;
  var tagCatalog = null;          // null: 아직 안 받음, []: 받았지만 비었음
  var tagCatalogRequest = null;
  var tagInput = null;
  var tagMenu = null;
  var tagMenuItems = [];
  var tagMenuIndex = -1;
  var tagMenuToken = null;
  // 그 소스 게시물(post_index)에 실제로 붙은 태그. 손으로 넣은 어휘(`/api/tags`)가
  // 7개뿐이라, 편집 중인 소스의 게시물 태그를 뒤에 채워 어휘를 만든다.
  var postTagSourceId = null;
  var postTags = [];
  var postTagRequest = null;

  function loadPostTags(sourceId) {
    var id = Number(sourceId);
    if (!id || id === postTagSourceId || postTagRequest) {
      return;
    }
    postTagSourceId = id;
    postTags = [];
    if (!window.API || !window.API.getSourcePostTags) {
      return;
    }
    postTagRequest = window.API.getSourcePostTags(id).then(function (data) {
      postTagRequest = null;
      if (postTagSourceId !== id) {
        return;
      }
      postTags = (data && data.tags) || [];
      if (tagInput && document.activeElement === tagInput) {
        openTagSuggest(tagInput);
      }
    }).catch(function () {
      postTagRequest = null;
      postTags = [];
    });
  }

  /** 중복 판정용 키 — 서버(utils.tag_key)와 같게 대소문자·상속 접미사를 무시한다. */
  function tagKey(token) {
    return String(token || "").trim().replace(/\.(iih|ih)$/i, "").toLowerCase();
  }

  // 상속 접미사 토글 — 접미사 없음(자체) / `.ih`(직계 자식만) / `.iih`(모든 하위).
  // 유효 태그 판정은 서버(utils.resolve_effective_tags)가 정본이라, 여기서는 접미사만
  // 붙이고 떼는 일만 한다.
  var TAG_SCOPE_SUFFIX = { self: "", ih: ".ih", iih: ".iih" };
  var TAG_SCOPE_LABELS = [["self", "자체"], ["ih", "1단계"], ["iih", "전체"]];
  var TAG_SCOPE_NOTE = {
    self: "이 항목에만",
    ih: "바로 아래 항목에만 물려줌",
    iih: "모든 하위 항목에 물려줌"
  };
  var tagScopeBar = null;
  var tagScopeValue = "self";

  function tagScopeOf(token) {
    var text = String(token || "").trim();
    if (/\.iih$/i.test(text)) {
      return "iih";
    }
    if (/\.ih$/i.test(text)) {
      return "ih";
    }
    return "self";
  }

  /** 토큰에서 상속 접미사만 뗀 이름 — 표기는 그대로 둔다. */
  function tagScopeName(token) {
    return String(token || "").trim().replace(/\.(iih|ih)$/i, "");
  }

  function tagScopeToken(token, scope) {
    var name = tagScopeName(token);
    if (!name) {
      return "";
    }
    return name + (TAG_SCOPE_SUFFIX[scope] || "");
  }

  function renderTagScope() {
    if (!tagScopeBar) {
      return;
    }
    Array.prototype.forEach.call(tagScopeBar.querySelectorAll(".tag-scope-btn"), function (button) {
      var active = button.getAttribute("data-scope") === tagScopeValue;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    var note = tagScopeBar.querySelector(".tag-scope-note");
    if (note) {
      note.textContent = TAG_SCOPE_NOTE[tagScopeValue] || "";
    }
  }

  function tagScopeBarFor(input) {
    if (tagScopeBar) {
      return tagScopeBar;
    }
    tagScopeBar = document.createElement("div");
    tagScopeBar.className = "tag-scope";
    tagScopeBar.setAttribute("role", "group");
    tagScopeBar.setAttribute("aria-label", "태그 상속 범위");
    TAG_SCOPE_LABELS.forEach(function (pair) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "tag-scope-btn";
      button.setAttribute("data-scope", pair[0]);
      button.textContent = pair[1];
      button.addEventListener("pointerdown", function (event) {
        // 입력 포커스를 지켜야 제안 목록이 닫히지 않는다(blur 가 먼저 온다).
        event.preventDefault();
        chooseTagScope(input, pair[0]);
      });
      tagScopeBar.appendChild(button);
    });
    var note = document.createElement("span");
    note.className = "tag-scope-note";
    tagScopeBar.appendChild(note);
    input.insertAdjacentElement("afterend", tagScopeBar);
    renderTagScope();
    return tagScopeBar;
  }

  /** 토글 선택 — 다음에 고를 태그의 접미사이자, 캐럿이 안에 있는 토큰의 접미사. */
  function chooseTagScope(input, scope) {
    if (!TAG_SCOPE_SUFFIX.hasOwnProperty(scope)) {
      return;
    }
    tagScopeValue = scope;
    renderTagScope();
    // 편집 중이 아니면 다음 태그에만 적용한다. 모달을 열자마자 누른 경우 캐럿이
    // 첫 토큰에 있어서, 그대로 두면 이미 넣어 둔 태그를 건드리게 된다.
    if (document.activeElement !== input) {
      return;
    }
    var token = tagTokenAt(input.value, input.selectionStart);
    if (!token.text || tagScopeOf(token.text) === scope) {
      return;
    }
    replaceTagToken(input, token, tagScopeToken(token.text, scope), false);
    syncTagScope(input, true);
  }

  /** 캐럿이 옮겨간 토큰의 접미사를 토글에 반영한다.
   *
   *  타이핑 중(``fromCaret`` 아님)에는 접미사가 보일 때만 반영해, 방금 고른 값을 글자마다
   *  되돌리지 않는다. 빈 토큰에서는 아무것도 하지 않는다 — 다음 태그의 설정이 남아야 한다.
   */
  function syncTagScope(input, fromCaret) {
    var token = tagTokenAt(input.value, input.selectionStart);
    if (!token.text) {
      return;
    }
    var scope = tagScopeOf(token.text);
    if (!fromCaret && scope === "self") {
      return;
    }
    if (scope !== tagScopeValue) {
      tagScopeValue = scope;
      renderTagScope();
    }
  }

  function loadTagCatalog() {
    if (tagCatalog || tagCatalogRequest || !window.API || !window.API.getTags) {
      return;
    }
    tagCatalogRequest = window.API.getTags().then(function (list) {
      tagCatalog = Array.isArray(list) ? list : [];
      tagCatalogRequest = null;
      // 첫 포커스 때는 어휘가 아직 없어 목록이 비어 있었다 — 받자마자 다시 띄운다.
      if (tagInput && document.activeElement === tagInput) {
        openTagSuggest(tagInput);
      }
    }).catch(function () {
      // 어휘를 못 받아도 입력은 그대로 동작해야 한다. 다음 포커스에 다시 시도한다.
      tagCatalogRequest = null;
    });
  }

  function isTagSeparator(char) {
    return TAG_TOKEN_SPLIT.test(char);
  }

  /** 캐럿이 속한 태그 토큰의 범위(쉼표·줄바꿈 기준). */
  function tagTokenAt(value, caret) {
    var text = String(value || "");
    var index = Math.max(0, Math.min(caret == null ? text.length : caret, text.length));
    var start = index;
    while (start > 0 && !isTagSeparator(text.charAt(start - 1))) {
      start -= 1;
    }
    var end = index;
    while (end < text.length && !isTagSeparator(text.charAt(end))) {
      end += 1;
    }
    var raw = text.slice(start, end);
    var lead = raw.length - raw.replace(/^\s+/, "").length;
    var trail = raw.length - raw.replace(/\s+$/, "").length;
    return { start: start + lead, end: end - trail, text: raw.trim() };
  }

  /** 접두사 일치를 먼저, 부분 일치를 뒤에 — 이미 입력한 태그는 뺀다. */
  function tagCandidates(query, used) {
    var needle = String(query || "").toLowerCase();
    var prefix = [];
    var inner = [];
    var seen = {};
    (tagCatalog || []).forEach(function (entry) {
      var name = String((entry && entry.name) || "");
      var key = tagKey(name);
      if (!key || used[key]) {
        return;
      }
      var at = needle ? key.indexOf(needle) : 0;
      if (at < 0) {
        return;
      }
      seen[key] = true;
      (at === 0 ? prefix : inner).push(entry);
    });
    var rows = prefix.concat(inner).slice(0, TAG_SUGGEST_LIMIT);
    if (rows.length < TAG_SUGGEST_LIMIT) {
      // 남는 자리는 그 소스 게시물의 태그로 채운다 — 손으로 넣은 적 없는 어휘가
      // 여기서 처음 생긴다. 출처를 배지로 표시해 기존 태그와 섞이지 않게 한다.
      var extra = [];
      (postTags || []).forEach(function (entry) {
        var name = String((entry && entry.name) || "");
        var key = tagKey(name);
        if (!key || used[key] || seen[key]) {
          return;
        }
        var at = needle ? key.indexOf(needle) : 0;
        if (at < 0) {
          return;
        }
        seen[key] = true;
        extra.push({ name: name, count: entry.count, hint: "", origin: "post" });
      });
      rows = rows.concat(extra.slice(0, TAG_SUGGEST_LIMIT - rows.length));
    }
    return rows;
  }

  function tagSuggestionMenu(input) {
    if (tagMenu) {
      return tagMenu;
    }
    var group = input.closest(".form-group") || input.parentNode;
    tagMenu = document.createElement("div");
    tagMenu.className = "tag-suggest";
    tagMenu.setAttribute("role", "listbox");
    group.classList.add("tag-field");
    group.appendChild(tagMenu);
    return tagMenu;
  }

  function closeTagSuggest() {
    if (!tagMenu) {
      return;
    }
    tagMenu.classList.remove("open");
    tagMenu.innerHTML = "";
    tagMenuItems = [];
    tagMenuIndex = -1;
    tagMenuToken = null;
  }

  function highlightTagItem() {
    tagMenuItems.forEach(function (item, index) {
      var active = index === tagMenuIndex;
      item.classList.toggle("active", active);
      item.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  /** 아래 공간이 모자라면 입력 칸 위로 뒤집는다(모달 스크롤 영역에 잘리지 않게). */
  function placeTagSuggest(input) {
    if (!tagMenu) {
      return;
    }
    tagMenu.classList.remove("up");
    tagMenu.style.bottom = "";
    var container = tagMenu.closest(".modal-content");
    var limit = container ? container.getBoundingClientRect().bottom : window.innerHeight;
    if (tagMenu.getBoundingClientRect().bottom <= limit) {
      return;
    }
    // 뒤집을 때는 그룹(라벨 포함)이 아니라 입력 칸 바로 위에 붙인다.
    var group = tagMenu.parentElement.getBoundingClientRect();
    var field = input.getBoundingClientRect();
    tagMenu.classList.add("up");
    tagMenu.style.bottom = Math.round(group.bottom - field.top + 4) + "px";
  }

  function tagItemMarkup(entry, needle) {
    var name = String(entry.name);
    var html = escapeHtml(name);
    if (needle) {
      var cut = name.toLowerCase().indexOf(needle);
      if (cut >= 0) {
        html = escapeHtml(name.slice(0, cut)) + "<b>" +
          escapeHtml(name.slice(cut, cut + needle.length)) + "</b>" +
          escapeHtml(name.slice(cut + needle.length));
      }
    }
    var hint = entry.hint
      ? '<span class="tag-suggest-hint">' + escapeHtml(entry.hint) + "</span>"
      : "";
    var origin = entry.origin === "post"
      ? '<span class="tag-suggest-origin">게시물</span>'
      : "";
    return '<span class="tag-suggest-name">' + html + "</span>" + hint + origin;
  }

  /** 토큰 범위를 새 이름으로 바꾸고 커서를 그 뒤에 둔다.
   *
   *  ``separate`` 면 마지막 토큰일 때 구분자까지 붙여 다음 태그를 바로 이어 쓸 수 있게
   *  한다. 상속 범위만 바꿀 때는 토큰 안에서 끝내야 하므로 붙이지 않는다.
   */
  function replaceTagToken(input, range, name, separate) {
    var value = input.value;
    var tail = value.slice(range.end);
    var next = value.slice(0, range.start) + name + tail;
    var caret = range.start + name.length;
    if (separate && !tail.replace(/\s+$/, "")) {
      next = value.slice(0, range.start) + name + ", ";
      caret = next.length;
    }
    input.value = next;
    input.focus();
    try {
      input.setSelectionRange(caret, caret);
    } catch (error) {
      // setSelectionRange 를 지원하지 않는 입력은 커서만 끝에 둔다.
    }
  }

  function applyTagSuggestion(input, name) {
    if (!name) {
      return;
    }
    var range = tagMenuToken || tagTokenAt(input.value, input.value.length);
    // 목록에서 고른 이름이 이미 접미사를 가지면 그것을, 아니면 토글 값을 쓴다.
    var picked = tagScopeValue === "self" ? tagScopeOf(name) : tagScopeValue;
    replaceTagToken(input, range, tagScopeToken(name, picked), true);
    closeTagSuggest();
  }

  function openTagSuggest(input) {
    loadTagCatalog();
    var token = tagTokenAt(input.value, input.selectionStart);
    var used = {};
    splitTags(input.value).forEach(function (item) {
      used[tagKey(item)] = true;
    });
    delete used[tagKey(token.text)];
    var items = tagCandidates(token.text, used);
    tagMenu = tagSuggestionMenu(input);
    tagMenu.innerHTML = "";
    tagMenuItems = [];
    if (!items.length) {
      closeTagSuggest();
      return;
    }
    tagMenuToken = token;
    var needle = token.text.toLowerCase();
    items.forEach(function (entry) {
      var item = document.createElement("div");
      item.className = "tag-suggest-item";
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", "false");
      item.setAttribute("data-value", String(entry.name));
      item.innerHTML = tagItemMarkup(entry, needle);
      item.addEventListener("pointerdown", function (event) {
        // preventDefault 로 입력 포커스를 지킨다(blur 가 먼저 메뉴를 닫지 않게).
        event.preventDefault();
        applyTagSuggestion(input, item.getAttribute("data-value"));
      });
      tagMenu.appendChild(item);
      tagMenuItems.push(item);
    });
    tagMenuIndex = 0;
    highlightTagItem();
    tagMenu.classList.add("open");
    placeTagSuggest(input);
  }

  function handleTagKeydown(input, event) {
    var open = Boolean(tagMenu && tagMenu.classList.contains("open"));
    if (!open) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        openTagSuggest(input);
      }
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      var step = event.key === "ArrowDown" ? 1 : -1;
      tagMenuIndex = (tagMenuIndex + step + tagMenuItems.length) % tagMenuItems.length;
      highlightTagItem();
      return;
    }
    if (event.key === "Enter" || event.key === "Tab") {
      var active = tagMenuItems[tagMenuIndex];
      event.preventDefault();
      if (active) {
        applyTagSuggestion(input, active.getAttribute("data-value"));
      }
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();  // 문서 keydown 의 모달 닫기까지 가지 않게
      closeTagSuggest();
    }
  }

  /** 상속 범위 키보드 이동도 토글에 반영한다(타이핑 중에는 접미사가 보일 때만). */
  var TAG_CARET_KEYS = /^(ArrowLeft|ArrowRight|Home|End)$/;

  function bindTagAutocomplete(input) {
    if (!input) {
      return;
    }
    tagInput = input;
    input.setAttribute("autocomplete", "off");
    tagScopeBarFor(input);
    input.addEventListener("input", function () {
      syncTagScope(input, false);
      openTagSuggest(input);
    });
    input.addEventListener("click", function () {
      syncTagScope(input, true);
      openTagSuggest(input);
    });
    input.addEventListener("focus", function () { openTagSuggest(input); });
    input.addEventListener("keyup", function (event) {
      if (TAG_CARET_KEYS.test(event.key)) {
        syncTagScope(input, true);
      }
    });
    input.addEventListener("blur", function () { closeTagSuggest(); });
    input.addEventListener("keydown", function (event) { handleTagKeydown(input, event); });
  }

  function updateUrlOpenBtn() {
    var btn = byId("entityUrlOpenBtn");
    var field = byId("entityUrl");
    if (!btn || !field) {
      return;
    }
    var url = (field.value || "").trim();
    btn.disabled = !/^https?:\/\//i.test(url);
  }

  function init() {
    if (window.UrlSync) {
      window.UrlSync.bind({ url: "entityUrl", site: "entitySite", key: "entityKey" });
    }
    var dcSiteField = byId("entitySite");
    if (dcSiteField) {
      dcSiteField.addEventListener("input", updateDcFilterVisibility);
      dcSiteField.addEventListener("change", updateDcFilterVisibility);
    }
    // UrlSync 는 주소에서 site 를 채울 때 input 이벤트를 보내지 않는다(디바운스 250ms).
    // 주소를 붙여넣으면 그 뒤에 다시 확인해 조건 칸을 드러낸다.
    var dcUrlField = byId("entityUrl");
    if (dcUrlField) {
      dcUrlField.addEventListener("input", function () {
        updateUrlOpenBtn();
        window.setTimeout(updateDcFilterVisibility, 400);
      });
      dcUrlField.addEventListener("change", updateUrlOpenBtn);
    }
    var urlOpenBtn = byId("entityUrlOpenBtn");
    if (urlOpenBtn) {
      urlOpenBtn.addEventListener("click", function () {
        var url = (byId("entityUrl").value || "").trim();
        if (/^https?:\/\//i.test(url)) {
          window.open(url, "_blank", "noopener,noreferrer");
        }
      });
    }
    ["entityDcSubjects", "entityDcAuthors", "entityDcCommentExclude", "entityDcRecommend", "entityDcExtraPages"].forEach(function (id) {
      var field = byId(id);
      if (field) {
        field.addEventListener("input", renderDcFilterHint);
      }
    });
    var dcConceptField = byId("entityDcConcept");
    if (dcConceptField) {
      dcConceptField.addEventListener("change", function () {
        if (byId("entityUrl").value.trim()) {
          byId("entityUrl").value = dcWithConcept(byId("entityUrl").value, dcConceptField.checked);
        }
        renderDcFilterHint();
      });
    }
    ["entityDcBody", "entityDcComments", "entityDcMetrics"].forEach(function (id) {
      var field = byId(id);
      if (field) {
        field.addEventListener("change", renderDcFilterHint);
      }
    });
    byId("entitySave").addEventListener("click", saveEntity);
    byId("entityCollectAllBtn").addEventListener("click", collectAllNow);
    [
      ["entityReactiveAddBtn", reactiveAdd],
      ["entityReactiveSaveBtn", reactiveSaveOnly],
      ["entityReactiveToggleBtn", reactiveToggle],
      ["entityReactiveDeleteBtn", reactiveDelete],
    ].forEach(function (pair) {
      var btn = byId(pair[0]);
      if (btn) {
        btn.addEventListener("click", pair[1]);
      }
    });
    bindTagAutocomplete(byId("entityTags"));
    var tabsBar = byId("entityTabs");
    if (tabsBar) {
      tabsBar.addEventListener("click", function (event) {
        var button = event.target.closest(".modal-tab");
        if (button && button.dataset.modalTab) {
          setModalTab(button.dataset.modalTab);
        }
      });
    }
    var altAdd = byId("entityAltAdd");
    if (altAdd) {
      altAdd.addEventListener("click", function () { addAltRow("alt", ""); });
    }
    var cmbAdd = byId("entityCmbAdd");
    if (cmbAdd) {
      cmbAdd.addEventListener("click", function () { addAltRow("cmb", ""); });
    }
    var altWrap = byId("entityAltWrap");
    if (altWrap) {
      altWrap.addEventListener("click", function (event) {
        var remove = event.target.closest("button[data-alt-remove]");
        if (remove) {
          var item = remove.closest(".alt-item");
          if (item) { item.remove(); }
        }
      });
    }
    var altSchedule = byId("entityAltSchedule");
    if (altSchedule) {
      altSchedule.addEventListener("change", updateAltIntervalVisibility);
    }
    var altSyncBtn = byId("entityAltSync");
    if (altSyncBtn) {
      altSyncBtn.addEventListener("click", syncAltNow);
    }
    var metaScanBtn = byId("entityMetaScanBtn");
    if (metaScanBtn) {
      metaScanBtn.addEventListener("click", function () {
        migrateMetadataNow(true);
      });
    }
    var metaMigrateBtn = byId("entityMetaMigrateBtn");
    if (metaMigrateBtn) {
      metaMigrateBtn.addEventListener("click", function () {
        migrateMetadataNow(false);
      });
    }
    var logList = byId("entityLogList");
    if (logList) {
      logList.addEventListener("click", handleEntityLogAction);
    }
    var logRefresh = byId("entityLogRefresh");
    if (logRefresh) {
      logRefresh.addEventListener("click", function () {
        if (current.target && current.target.id) {
          loadEntityLogs(current.target.id, "open");
        }
      });
    }
    byId("entityDateMode").addEventListener("change", function () {
      updateDateFixedVisibility();
    });
    Array.prototype.forEach.call(
      [byId("entityProfileGroup"), byId("entityProfile")],
      function (select) {
        if (select) {
          select.addEventListener("change", function () {
            renderProfileHint(current.target);
          });
        }
      }
    );
    byId("entityCancel").addEventListener("click", closeEntity);
    var modeLabel = byId("entityProfileModeLabel");
    if (modeLabel) {
      modeLabel.addEventListener("click", toggleProfileMode);
      modeLabel.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          toggleProfileMode();
        }
      });
    }
    byId("colSelectSave").addEventListener("click", saveColumns);
    byId("colSelectCancel").addEventListener("click", closeColumns);
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape") {
        return;
      }
      // 라이트박스가 열려 있으면 모달 Escape 를 무시한다.
      if (window.MediaLightbox && window.MediaLightbox.isOpen && window.MediaLightbox.isOpen()) {
        return;
      }
      var closed = false;
      if (!byId("entityModal").classList.contains("hidden")) {
        closeEntity();
        closed = true;
      } else if (byId("bulkAddModal") && !byId("bulkAddModal").classList.contains("hidden")) {
        closeBulkAdd();
        closed = true;
      } else if (!byId("colSelectModal").classList.contains("hidden")) {
        closeColumns();
        closed = true;
      } else if (!byId("siteKeysModal").classList.contains("hidden")) {
        closeSiteKeys();
        closed = true;
      }
      if (closed) {
        event.stopPropagation();
      }
    });
    var entityModal = byId("entityModal");
    entityModal.addEventListener("mousedown", function (event) {
      if (event.target === entityModal) {
        closeEntity();
      }
    });
    bindEntityFieldReset(entityModal);
    var colModal = byId("colSelectModal");
    colModal.addEventListener("mousedown", function (event) {
      if (event.target === colModal) {
        closeColumns();
      }
    });
    byId("siteKeysSave").addEventListener("click", saveSiteKeys);
    byId("siteKeysCancel").addEventListener("click", closeSiteKeys);
    var siteKeysModal = byId("siteKeysModal");
    siteKeysModal.addEventListener("mousedown", function (event) {
      if (event.target === siteKeysModal) {
        closeSiteKeys();
      }
    });
    bindBulkAddEvents();
  }

  window.Modals = {
    init: init,
    openFolder: openFolder,
    openSource: openSource,
    openBatchEdit: openBatchEdit,
    openColumns: openColumns,
    openSiteKeys: openSiteKeys,
    openBulkAdd: openBulkAdd,
    close: closeEntity
  };
})(window, document);
