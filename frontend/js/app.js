(function (window, document) {
  "use strict";

  // 토스트는 js/toast.js 가 정의한다(독립 문서 posts.html 도 같은 것을 쓴다).
  var Toast = window.Toast;

  function loadSettings() {
    return window.API.getSettings().then(function (settings) {
      var autoRefresh = document.getElementById("autoRefreshToggle");
      var maxLogCount = document.getElementById("maxLogCountInput");
      var logLevel = document.getElementById("systemLogLevelSelect");
      var offsetBuffer = document.getElementById("offsetBufferInput");
      var schedulerEnabled = document.getElementById("schedulerEnabledToggle");
      var maxConcurrency = document.getElementById("maxConcurrencyInput");

      if (autoRefresh) {
        autoRefresh.checked = Boolean(settings.autoRefresh);
      }
      if (maxLogCount && settings.maxLogCount != null) {
        maxLogCount.value = settings.maxLogCount;
      }
      if (logLevel && settings.systemLogLevel) {
        logLevel.value = settings.systemLogLevel;
      }
      if (offsetBuffer && settings.offset_buffer != null) {
        offsetBuffer.value = settings.offset_buffer;
      }
      if (schedulerEnabled) {
        schedulerEnabled.checked = settings.schedulerEnabled !== false;
      }
      if (maxConcurrency && settings.maxConcurrency != null) {
        maxConcurrency.value = settings.maxConcurrency;
      }
      renderSiteConcurrency(settings.siteConcurrency);
      var egressGate = document.getElementById("egressBudgetGateToggle");
      if (egressGate) {
        egressGate.checked = settings.egressBudgetGate !== false;
      }
      var egressRatio = document.getElementById("egressHeadroomRatioInput");
      if (egressRatio && settings.egressHeadroomRatio != null) {
        egressRatio.value = settings.egressHeadroomRatio;
      }
      var runRandomEnabled = document.getElementById("profileRunRandomEnabledToggle");
      if (runRandomEnabled) {
        runRandomEnabled.checked = settings.profileRunRandomEnabled === true;
      }
      var cycleJitterPct = document.getElementById("profileCycleJitterPctInput");
      if (cycleJitterPct && settings.profileCycleJitterPct != null) {
        cycleJitterPct.value = settings.profileCycleJitterPct;
      }
      var runDelayMin = document.getElementById("profileRunDelayMinInput");
      if (runDelayMin && settings.profileRunDelayMin != null) {
        runDelayMin.value = settings.profileRunDelayMin;
      }
      var runDelayMax = document.getElementById("profileRunDelayMaxInput");
      if (runDelayMax && settings.profileRunDelayMax != null) {
        runDelayMax.value = settings.profileRunDelayMax;
      }
      var twitterKeys = document.getElementById("twitterCanonicalKeysToggle");
      if (twitterKeys) {
        twitterKeys.checked = settings.twitterCanonicalKeys !== false;
      }
      var authLock = document.getElementById("twitterAuthLockMinutesInput");
      if (authLock && settings.twitterAuthLockMinutes != null) {
        authLock.value = settings.twitterAuthLockMinutes;
      }
      var dbThumbnails = document.getElementById("dbThumbnailsToggle");
      if (dbThumbnails) {
        dbThumbnails.checked = settings.dbThumbnails !== false;
      }
      var closeToTray = document.getElementById("closeToTrayToggle");
      if (closeToTray) {
        closeToTray.checked = settings.closeToTray !== false;
      }
      var checkUpdate = document.getElementById("checkUpdateOnStartToggle");
      if (checkUpdate) {
        checkUpdate.checked = settings.checkUpdateOnStart !== false;
      }
      var autoUpdate = document.getElementById("autoUpdateToggle");
      if (autoUpdate) {
        autoUpdate.checked = settings.autoUpdate === true;
      }
      var remoteAllowDestructive = document.getElementById("remoteAllowDestructiveToggle");
      if (remoteAllowDestructive) {
        remoteAllowDestructive.checked = settings.remoteAllowDestructive === true;
      }
      var remoteAutoStart = document.getElementById("remoteAutoStartToggle");
      if (remoteAutoStart) {
        remoteAutoStart.checked = settings.remoteAutoStart === true;
      }
      var remoteRelayUrl = document.getElementById("remoteRelayUrlInput");
      if (remoteRelayUrl && settings.remoteRelayUrl !== undefined) {
        remoteRelayUrl.value = settings.remoteRelayUrl || "";
      }
      var notifyUrl = document.getElementById("notifyWebhookUrlInput");
      if (notifyUrl && settings.notifyWebhookUrl !== undefined) {
        notifyUrl.value = settings.notifyWebhookUrl || "";
      }
      var notifyPreset = document.getElementById("notifyPresetSelect");
      if (notifyPreset && settings.notifyPreset) {
        notifyPreset.value = settings.notifyPreset;
      }
      var notifySuccess = document.getElementById("notifyOnSuccessToggle");
      if (notifySuccess) {
        notifySuccess.checked = settings.notifyOnSuccess === true;
      }
      var notifyError = document.getElementById("notifyOnErrorToggle");
      if (notifyError) {
        notifyError.checked = settings.notifyOnError !== false;
      }
      var notifyStop = document.getElementById("notifyOnSourceStopToggle");
      if (notifyStop) {
        notifyStop.checked = settings.notifyOnSourceStop !== false;
      }
      var notifyLocal = document.getElementById("notifyLocalToggle");
      if (notifyLocal) {
        notifyLocal.checked = settings.notifyLocal !== false;
      }
      var notifyInterval = document.getElementById("notifyMinIntervalInput");
      if (notifyInterval && settings.notifyMinIntervalSec != null) {
        notifyInterval.value = settings.notifyMinIntervalSec;
      }
      var drEnabled = document.getElementById("discordReportEnabledToggle");
      if (drEnabled) {
        drEnabled.checked = settings.discordReportEnabled === true;
      }
      var drUrl = document.getElementById("discordReportWebhookUrlInput");
      if (drUrl && settings.discordReportWebhookUrl !== undefined) {
        drUrl.value = settings.discordReportWebhookUrl || "";
      }
      var drInterval = document.getElementById("discordReportIntervalInput");
      if (drInterval && settings.discordReportIntervalMinutes != null) {
        drInterval.value = settings.discordReportIntervalMinutes;
      }
      var drIncludeRescued = document.getElementById("discordReportIncludeRescuedToggle");
      if (drIncludeRescued) {
        drIncludeRescued.checked = settings.discordReportIncludeRescued !== false;
      }
      var drMaxRescued = document.getElementById("discordReportMaxRescuedInput");
      if (drMaxRescued && settings.discordReportMaxRescuedImages != null) {
        drMaxRescued.value = settings.discordReportMaxRescuedImages;
      }
      var drSpoiler = document.getElementById("discordReportSpoilerToggle");
      if (drSpoiler) {
        drSpoiler.checked = settings.discordReportSpoiler !== false;
      }
      var drSkipEmpty = document.getElementById("discordReportSkipEmptyToggle");
      if (drSkipEmpty) {
        drSkipEmpty.checked = settings.discordReportSkipEmpty === true;
      }
      refreshNotifyStatus();
      refreshDiscordReportStatus();
      var browserChannel = document.getElementById("browserChannelSelect");
      if (browserChannel && settings.browserChannel) {
        browserChannel.value = settings.browserChannel;
      }
      var stealth = document.getElementById("stealthToggle");
      if (stealth) {
        stealth.checked = settings.stealthEnabled !== false;
      }
      var cleanup = document.getElementById("browserCleanupToggle");
      if (cleanup) {
        cleanup.checked = settings.browserCleanup !== false;
      }
      var itemCycOption = document.getElementById("itemCycOptionSelect");
      if (itemCycOption && settings.itemCycOption != null) {
        itemCycOption.value = String(settings.itemCycOption);
      }
      var itemCyc = document.getElementById("itemCycInput");
      if (itemCyc && settings.itemCyc != null) {
        itemCyc.value = settings.itemCyc;
      }
      var itemLogLevel = document.getElementById("itemLogLevelSelect");
      if (itemLogLevel && settings.itemLogLevel) {
        itemLogLevel.value = settings.itemLogLevel;
      }
      var itemConfigArgs = document.getElementById("itemConfigArgs");
      var itemConfigDateMode = document.getElementById("itemConfigDateMode");
      var itemConfig = settings.itemConfig || {};
      if (itemConfigArgs) {
        itemConfigArgs.value = Array.isArray(itemConfig.args) ? itemConfig.args.join("\n") : "";
      }
      if (itemConfigDateMode && itemConfig.date_mode) {
        itemConfigDateMode.value = itemConfig.date_mode;
      }
      var kdeBackfill = document.getElementById("kdeBackfillToggle");
      if (kdeBackfill) {
        kdeBackfill.checked = settings.kdeBackfillOnFirstRun !== false;
      }
      var kdeCluster = document.getElementById("kdeClusterInput");
      if (kdeCluster && settings.kdeClusterMinutes != null) {
        kdeCluster.value = settings.kdeClusterMinutes;
      }
      var itemRetryDelay = document.getElementById("itemRetryDelayInput");
      if (itemRetryDelay && settings.itemRetryDelay != null) {
        itemRetryDelay.value = settings.itemRetryDelay;
      }
      function setVal(id, value) {
        var el = document.getElementById(id);
        if (el && value != null) {
          el.value = value;
        }
      }
      var dateBasis = document.getElementById("itemDateBasisSelect");
      if (dateBasis && settings.itemDateBasis) {
        dateBasis.value = settings.itemDateBasis;
      }
      setVal("itemSleepMinInput", settings.itemSleepMin);
      setVal("itemSleepMaxInput", settings.itemSleepMax);
      setVal("itemSleepReqMinInput", settings.itemSleepRequestMin);
      setVal("itemSleepReqMaxInput", settings.itemSleepRequestMax);
      setVal("itemRetriesInput", settings.itemRetries);
      setVal("itemTimeoutInput", settings.itemTimeout);
      setVal("itemRunTimeoutInput", settings.itemRunTimeoutMinutes);
      setVal("itemStallTimeoutInput", settings.itemStallTimeoutMinutes);
      setVal("itemLimitRateInput", settings.itemLimitRate);
      var itemYaml = document.getElementById("itemMetadataYamlToggle");
      if (itemYaml) {
        itemYaml.checked = settings.itemMetadataYaml === true;
      }
      var titleAsName = document.getElementById("itemTitleAsNameToggle");
      if (titleAsName) {
        titleAsName.checked = settings.itemTitleAsName !== false;
      }
      var nameOnCollect = document.getElementById("itemNameUpdateOnCollectToggle");
      if (nameOnCollect) {
        nameOnCollect.checked = settings.itemNameUpdateOnCollect !== false;
      }
      setVal("altRootDirInput", settings.altRootDir || "");
      setVal("cmbRootDirInput", settings.cmbRootDir || "");
      var metaYaml = document.getElementById("metaYamlToggle");
      if (metaYaml) {
        metaYaml.checked = settings.itemMetadataYaml === true;
      }
      window.AppSettings = settings;
      savedSettings = collectSettings();
      updateDirtyCount();
      if (window.DBExplorer && window.DBExplorer.render) {
        window.DBExplorer.render();
      }
      if (window.Update && settings.checkUpdateOnStart !== false) {
        window.Update.check();
      }
    }).catch(function () {});
  }

  var savedSettings = null;

  var SITE_CONCURRENCY_MAX = 64;

  function normalizeSiteName(value) {
    return String(value == null ? "" : value).trim().toLowerCase();
  }

  function siteConcurrencyRows() {
    var list = document.getElementById("siteConcurrencyList");
    return list ? list.querySelectorAll(".site-concurrency-row") : [];
  }

  function appendSiteConcurrencyRow(site, limit) {
    var list = document.getElementById("siteConcurrencyList");
    var name = normalizeSiteName(site);
    if (!list || !name) {
      return null;
    }
    var row = document.createElement("div");
    row.className = "site-concurrency-row";
    row.dataset.site = name;

    var label = document.createElement("span");
    label.className = "site-concurrency-name";
    // 사이트 이름만 두면 어느 사이트인지 매번 읽어야 한다 — 아이콘 + 이름.
    label.innerHTML = siteIcon(name) + escapeHtml(name);

    var input = document.createElement("input");
    input.type = "number";
    input.min = "1";
    input.max = String(SITE_CONCURRENCY_MAX);
    input.value = String(Math.max(1, parseInt(limit, 10) || 1));
    input.setAttribute("aria-label", name + " 최대 동시 실행 개수");

    var remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn";
    remove.textContent = "제거";
    remove.addEventListener("click", function () {
      row.remove();
      updateDirtyCount();
    });

    row.appendChild(label);
    row.appendChild(input);
    row.appendChild(remove);
    list.appendChild(row);
    return row;
  }

  function renderSiteConcurrency(map) {
    var list = document.getElementById("siteConcurrencyList");
    if (!list) {
      return;
    }
    list.innerHTML = "";
    var limits = map && typeof map === "object" ? map : {};
    Object.keys(limits).sort().forEach(function (site) {
      appendSiteConcurrencyRow(site, limits[site]);
    });
  }

  function collectSiteConcurrency() {
    var result = {};
    Array.prototype.forEach.call(siteConcurrencyRows(), function (row) {
      var site = normalizeSiteName(row.dataset.site);
      var input = row.querySelector('input[type="number"]');
      var limit = parseInt(input ? input.value : "", 10);
      if (site && limit > 0) {
        result[site] = Math.min(limit, SITE_CONCURRENCY_MAX);
      }
    });
    return result;
  }

  function fillSiteConcurrencyOptions(sites) {
    var select = document.getElementById("siteConcurrencySiteSelect");
    if (!select) {
      return;
    }
    var used = (sites && sites.used) || [];
    var supported = (sites && sites.supported) || [];
    var seen = {};
    var groups = [
      { label: "사용 중", values: used },
      { label: "그 외 사이트", values: supported }
    ];
    select.innerHTML = "";
    groups.forEach(function (group) {
      var options = [];
      group.values.forEach(function (value) {
        var name = normalizeSiteName(value);
        if (!name || seen[name]) {
          return;
        }
        seen[name] = true;
        options.push(name);
      });
      if (!options.length) {
        return;
      }
      var optgroup = document.createElement("optgroup");
      optgroup.label = group.label;
      options.forEach(function (name) {
        var option = document.createElement("option");
        option.value = name;
        option.textContent = name;
        optgroup.appendChild(option);
      });
      select.appendChild(optgroup);
    });
  }

  function bindSiteConcurrencyEditor() {
    var addBtn = document.getElementById("siteConcurrencyAddBtn");
    var select = document.getElementById("siteConcurrencySiteSelect");
    var limitInput = document.getElementById("siteConcurrencyLimitInput");
    if (!addBtn || !select || !limitInput) {
      return;
    }
    addBtn.addEventListener("click", function () {
      var site = normalizeSiteName(select.value);
      var limit = parseInt(limitInput.value, 10);
      if (!site) {
        Toast.show("사이트를 선택하세요.", "error");
        return;
      }
      if (!(limit > 0)) {
        Toast.show("동시 실행 개수는 1 이상의 숫자여야 합니다.", "error");
        return;
      }
      var row = null;
      Array.prototype.forEach.call(siteConcurrencyRows(), function (item) {
        if (item.dataset.site === site) {
          row = item;
        }
      });
      if (!row) {
        row = appendSiteConcurrencyRow(site, limit);
      }
      var input = row ? row.querySelector('input[type="number"]') : null;
      if (input) {
        input.value = String(Math.min(limit, SITE_CONCURRENCY_MAX));
      }
      updateDirtyCount();
    });
    window.API.getSites().then(fillSiteConcurrencyOptions).catch(function () {});
  }

  function collectSettings() {
    var offsetBuffer = document.getElementById("offsetBufferInput");
    var maxConcurrency = document.getElementById("maxConcurrencyInput");
    var schedulerEnabled = document.getElementById("schedulerEnabledToggle");
    // 상한 값은 0 이 '무제한/끔'이라는 뜻이라 `|| 기본값` 으로 뭉뚱그리면 0 이 사라진다.
    // 비어 있을 때만 기본값을 쓴다.
    function minutes(id, fallback) {
      var el = document.getElementById(id);
      var value = el ? parseFloat(el.value) : NaN;
      return isNaN(value) ? fallback : Math.max(0, value);
    }
    function clampedNumber(id, fallback, minVal, maxVal, isInt) {
      var el = document.getElementById(id);
      var raw = el ? (isInt ? parseInt(el.value, 10) : parseFloat(el.value)) : NaN;
      var value = isNaN(raw) ? fallback : raw;
      return Math.max(minVal, Math.min(maxVal, value));
    }
    var runDelayMin = clampedNumber("profileRunDelayMinInput", 5, 0, 600, false);
    var runDelayMax = clampedNumber("profileRunDelayMaxInput", 30, 0, 600, false);
    if (runDelayMax < runDelayMin) {
      runDelayMax = runDelayMin;
    }
    var argsRaw = document.getElementById("itemConfigArgs")
      ? document.getElementById("itemConfigArgs").value : "";
    var argsList = argsRaw.split(/[\n,]/).map(function (token) {
      return token.trim();
    }).filter(function (token) {
      return token.length > 0;
    });
    var dateMode = document.getElementById("itemConfigDateMode")
      ? document.getElementById("itemConfigDateMode").value : "incremental";
    return {
      itemCycOption: parseInt(document.getElementById("itemCycOptionSelect").value, 10) || 0,
      itemCyc: parseInt(document.getElementById("itemCycInput").value, 10) || 1,
      itemLogLevel: document.getElementById("itemLogLevelSelect").value,
      itemConfig: { args: argsList, date_mode: dateMode },
      itemDateBasis: document.getElementById("itemDateBasisSelect")
        ? document.getElementById("itemDateBasisSelect").value : "filter",
      itemSleepMin: parseFloat((document.getElementById("itemSleepMinInput") || {}).value) || 1.3,
      itemSleepMax: parseFloat((document.getElementById("itemSleepMaxInput") || {}).value) || 8,
      itemSleepRequestMin: parseFloat((document.getElementById("itemSleepReqMinInput") || {}).value) || 5,
      itemSleepRequestMax: parseFloat((document.getElementById("itemSleepReqMaxInput") || {}).value) || 8,
      itemRetries: parseInt((document.getElementById("itemRetriesInput") || {}).value, 10) || 0,
      itemTimeout: parseFloat((document.getElementById("itemTimeoutInput") || {}).value) || 30,
      itemRunTimeoutMinutes: minutes("itemRunTimeoutInput", 120),
      itemStallTimeoutMinutes: minutes("itemStallTimeoutInput", 20),
      itemLimitRate: (document.getElementById("itemLimitRateInput") || {}).value || "",
      itemMetadataYaml: document.getElementById("itemMetadataYamlToggle")
        ? document.getElementById("itemMetadataYamlToggle").checked : false,
      itemTitleAsName: document.getElementById("itemTitleAsNameToggle")
        ? document.getElementById("itemTitleAsNameToggle").checked : true,
      itemNameUpdateOnCollect: document.getElementById("itemNameUpdateOnCollectToggle")
        ? document.getElementById("itemNameUpdateOnCollectToggle").checked : true,
      altRootDir: document.getElementById("altRootDirInput")
        ? document.getElementById("altRootDirInput").value.trim() : "",
      cmbRootDir: document.getElementById("cmbRootDirInput")
        ? document.getElementById("cmbRootDirInput").value.trim() : "",
      kdeBackfillOnFirstRun: document.getElementById("kdeBackfillToggle")
        ? document.getElementById("kdeBackfillToggle").checked : true,
      kdeClusterMinutes: document.getElementById("kdeClusterInput")
        ? (parseFloat(document.getElementById("kdeClusterInput").value) || 5) : 5,
      itemRetryDelay: document.getElementById("itemRetryDelayInput")
        ? (parseFloat(document.getElementById("itemRetryDelayInput").value) || 0) : 10,
      autoRefresh: document.getElementById("autoRefreshToggle").checked,
      maxLogCount: parseInt(document.getElementById("maxLogCountInput").value, 10) || 100,
      systemLogLevel: document.getElementById("systemLogLevelSelect").value,
      offset_buffer: offsetBuffer ? parseFloat(offsetBuffer.value) || 0 : 0,
      schedulerEnabled: schedulerEnabled ? schedulerEnabled.checked : true,
      maxConcurrency: maxConcurrency ? (parseInt(maxConcurrency.value, 10) || 3) : 3,
      siteConcurrency: collectSiteConcurrency(),
      egressBudgetGate: document.getElementById("egressBudgetGateToggle")
        ? document.getElementById("egressBudgetGateToggle").checked
        : true,
      egressHeadroomRatio: document.getElementById("egressHeadroomRatioInput")
        ? (parseFloat(document.getElementById("egressHeadroomRatioInput").value) || 0.9)
        : 0.9,
      profileRunRandomEnabled: document.getElementById("profileRunRandomEnabledToggle")
        ? document.getElementById("profileRunRandomEnabledToggle").checked
        : false,
      profileCycleJitterPct: clampedNumber("profileCycleJitterPctInput", 20, 0, 50, true),
      profileRunDelayMin: runDelayMin,
      profileRunDelayMax: runDelayMax,
      twitterCanonicalKeys: document.getElementById("twitterCanonicalKeysToggle")
        ? document.getElementById("twitterCanonicalKeysToggle").checked
        : true,
      twitterAuthLockMinutes:
        parseInt((document.getElementById("twitterAuthLockMinutesInput") || {}).value, 10) || 45,
      dbThumbnails: document.getElementById("dbThumbnailsToggle")
        ? document.getElementById("dbThumbnailsToggle").checked
        : true,
      closeToTray: document.getElementById("closeToTrayToggle")
        ? document.getElementById("closeToTrayToggle").checked
        : true,
      checkUpdateOnStart: document.getElementById("checkUpdateOnStartToggle")
        ? document.getElementById("checkUpdateOnStartToggle").checked
        : true,
      autoUpdate: document.getElementById("autoUpdateToggle")
        ? document.getElementById("autoUpdateToggle").checked
        : false,
      browserChannel: document.getElementById("browserChannelSelect")
        ? document.getElementById("browserChannelSelect").value
        : "auto",
      stealthEnabled: document.getElementById("stealthToggle")
        ? document.getElementById("stealthToggle").checked
        : true,
      browserCleanup: document.getElementById("browserCleanupToggle")
        ? document.getElementById("browserCleanupToggle").checked
        : true,
      remoteAllowDestructive: document.getElementById("remoteAllowDestructiveToggle")
        ? document.getElementById("remoteAllowDestructiveToggle").checked
        : false,
      remoteAutoStart: document.getElementById("remoteAutoStartToggle")
        ? document.getElementById("remoteAutoStartToggle").checked
        : false,
      remoteRelayUrl: document.getElementById("remoteRelayUrlInput")
        ? document.getElementById("remoteRelayUrlInput").value.trim()
        : "",
      notifyWebhookUrl: document.getElementById("notifyWebhookUrlInput")
        ? document.getElementById("notifyWebhookUrlInput").value.trim()
        : "",
      notifyPreset: document.getElementById("notifyPresetSelect")
        ? document.getElementById("notifyPresetSelect").value
        : "json",
      notifyOnSuccess: document.getElementById("notifyOnSuccessToggle")
        ? document.getElementById("notifyOnSuccessToggle").checked
        : false,
      notifyOnError: document.getElementById("notifyOnErrorToggle")
        ? document.getElementById("notifyOnErrorToggle").checked
        : true,
      notifyOnSourceStop: document.getElementById("notifyOnSourceStopToggle")
        ? document.getElementById("notifyOnSourceStopToggle").checked
        : true,
      notifyLocal: document.getElementById("notifyLocalToggle")
        ? document.getElementById("notifyLocalToggle").checked
        : true,
      notifyMinIntervalSec: document.getElementById("notifyMinIntervalInput")
        ? (parseInt(document.getElementById("notifyMinIntervalInput").value, 10) || 0)
        : 60,
      discordReportEnabled: document.getElementById("discordReportEnabledToggle")
        ? document.getElementById("discordReportEnabledToggle").checked
        : false,
      discordReportWebhookUrl: document.getElementById("discordReportWebhookUrlInput")
        ? document.getElementById("discordReportWebhookUrlInput").value.trim()
        : "",
      discordReportIntervalMinutes: document.getElementById("discordReportIntervalInput")
        ? (parseInt(document.getElementById("discordReportIntervalInput").value, 10) || 60)
        : 60,
      discordReportIncludeRescued: document.getElementById("discordReportIncludeRescuedToggle")
        ? document.getElementById("discordReportIncludeRescuedToggle").checked
        : true,
      discordReportMaxRescuedImages: document.getElementById("discordReportMaxRescuedInput")
        ? (parseInt(document.getElementById("discordReportMaxRescuedInput").value, 10) || 0)
        : 4,
      discordReportSpoiler: document.getElementById("discordReportSpoilerToggle")
        ? document.getElementById("discordReportSpoilerToggle").checked
        : true,
      discordReportSkipEmpty: document.getElementById("discordReportSkipEmptyToggle")
        ? document.getElementById("discordReportSkipEmptyToggle").checked
        : false
    };
  }

  function stableString(value) {
    if (value === null || value === undefined) {
      return "";
    }
    if (typeof value === "object") {
      try {
        return JSON.stringify(value);
      } catch (error) {
        return String(value);
      }
    }
    return String(value);
  }

  function updateDirtyCount() {
    var el = document.getElementById("settingsDirty");
    if (!el) {
      return;
    }
    if (!savedSettings) {
      el.textContent = "";
      return;
    }
    var current = collectSettings();
    var keys = {};
    Object.keys(savedSettings).forEach(function (k) { keys[k] = true; });
    Object.keys(current).forEach(function (k) { keys[k] = true; });
    var changed = 0;
    Object.keys(keys).forEach(function (key) {
      if (stableString(savedSettings[key]) !== stableString(current[key])) {
        changed += 1;
      }
    });
    el.textContent = changed > 0 ? changed + "개 변경됨" : "";
    el.classList.toggle("has-changes", changed > 0);
  }

  function bindDirtyTracking() {
    var form = document.getElementById("settingsForm");
    if (!form) {
      return;
    }
    form.addEventListener("input", updateDirtyCount);
    form.addEventListener("change", updateDirtyCount);
  }

  function saveSettings(event) {
    event.preventDefault();
    var payload = collectSettings();
    window.API.saveSettings(payload).then(function (settings) {
      window.AppSettings = settings || payload;
      savedSettings = payload;
      updateDirtyCount();
      if (window.DBExplorer && window.DBExplorer.render) {
        window.DBExplorer.render();
      }
      Toast.show("설정이 저장되었습니다.", "success");
    }).catch(function (error) {
      Toast.show(error.message || "설정 저장 실패", "error");
    });
  }

  function bindSettingsForm() {
    var form = document.getElementById("settingsForm");
    if (!form) {
      return;
    }
    form.addEventListener("submit", saveSettings);
  }

  function initSettingsToc() {
    var toc = document.getElementById("settingsToc");
    var form = document.getElementById("settingsForm");
    if (!toc || !form) {
      return;
    }
    var cards = Array.prototype.slice.call(form.querySelectorAll(".settings-card"));
    if (!cards.length) {
      toc.remove();
      return;
    }
    toc.innerHTML = "";
    cards.forEach(function (card, index) {
      if (!card.id) {
        card.id = "settings-section-" + (index + 1);
      }
      var heading = card.querySelector("h2");
      var label = heading ? heading.textContent.trim() : "설정 " + (index + 1);
      var button = document.createElement("button");
      button.type = "button";
      button.className = "settings-toc-item";
      button.textContent = label;
      button.dataset.target = card.id;
      button.addEventListener("click", function () {
        var target = document.getElementById(card.id);
        if (target) {
          target.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });
      toc.appendChild(button);
    });
    if (!("IntersectionObserver" in window)) {
      return;
    }
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) {
          return;
        }
        var buttons = toc.querySelectorAll(".settings-toc-item");
        Array.prototype.forEach.call(buttons, function (button) {
          var active = button.dataset.target === entry.target.id;
          button.classList.toggle("active", active);
          if (active) {
            button.setAttribute("aria-current", "true");
          } else {
            button.removeAttribute("aria-current");
          }
        });
      });
    }, { rootMargin: "-110px 0px -68% 0px", threshold: 0 });
    cards.forEach(function (card) { observer.observe(card); });
  }

  function metaPayload(dryRun) {
    var yamlEl = document.getElementById("metaYamlToggle");
    var altEl = document.getElementById("metaIncludeAltToggle");
    return {
      dry_run: Boolean(dryRun),
      yaml: yamlEl ? yamlEl.checked === true : undefined,
      include_alt: altEl ? altEl.checked === true : true
    };
  }

  function metaSummary(result, dryRun) {
    var total = (result && result.total) || {};
    var count = result && result.target_count != null ? result.target_count : 0;
    if (dryRun) {
      return "미리보기: 미격리 JSON " + (total.stray_before || 0) +
        "개 · 대상 " + count + "곳";
    }
    return "정리 완료: 이동 " + (total.moved || 0) +
      " · YAML " + (total.converted || 0) + " · 대상 " + count + "곳";
  }

  function runMetadataAll(dryRun) {
    var status = document.getElementById("metaStatusText");
    if (status) {
      status.textContent = "처리 중...";
    }
    window.API.metadataMigrateAll(metaPayload(dryRun)).then(function (result) {
      var text = metaSummary(result, dryRun);
      if (status) {
        status.textContent = text;
      }
      Toast.show(text, "success");
    }).catch(function (error) {
      if (status) {
        status.textContent = "";
      }
      Toast.show(error.message || "메타데이터 정리 실패", "error");
    });
  }

  function bindMetadataTools() {
    var scan = document.getElementById("metaScanAllBtn");
    if (scan) {
      scan.addEventListener("click", function () {
        runMetadataAll(true);
      });
    }
    var run = document.getElementById("metaMigrateAllBtn");
    if (run) {
      run.addEventListener("click", function () {
        runMetadataAll(false);
      });
    }
  }

  function bindConfigTools() {
    var button = document.getElementById("openGdlConfigBtn");
    if (!button) {
      return;
    }
    var pathText = document.getElementById("gdlConfigPathText");
    button.addEventListener("click", function () {
      button.disabled = true;
      window.API.openGalleryConfig().then(function (result) {
        if (pathText) {
          pathText.textContent = (result && result.path) || "";
        }
      }).catch(function (error) {
        Toast.show(error.message || "config 파일을 열지 못했습니다", "error");
      }).then(function () {
        button.disabled = false;
      });
    });
  }

  function refreshNotifyStatus() {
    var el = document.getElementById("notifyStateText");
    if (!el || !window.API.notifyStatus) {
      return;
    }
    window.API.notifyStatus().then(function (status) {
      if (!status || !status.enabled) {
        el.textContent = "알림이 꺼져 있습니다(웹훅 URL 없음).";
        return;
      }
      el.textContent = "알림 켜짐 · 형식 " + (status.preset || "json") +
        " · 대상 " + (status.url_host || "-");
    }).catch(function () {
      el.textContent = "알림 상태를 불러오지 못했습니다.";
    });
  }

  function refreshDiscordReportStatus() {
    var el = document.getElementById("discordReportStateText");
    if (!el || !window.API.notifyReportStatus) {
      return;
    }
    window.API.notifyReportStatus().then(function (status) {
      if (!status) {
        el.textContent = "정기 보고 상태를 불러오지 못했습니다.";
        return;
      }
      if (!status.enabled) {
        el.textContent = "정기 보고 꺼짐" +
          (status.last_at ? (" · 마지막 보고 " + fmtDateTime(status.last_at)) : "");
        return;
      }
      if (!status.webhook_configured) {
        el.textContent = "정기 보고 켜짐 · 웹훅 URL이 설정되지 않았습니다.";
        return;
      }
      var parts = [
        "정기 보고 켜짐",
        "주기 " + (status.interval_minutes || 60) + "분",
        "대상 " + (status.url_host || "-") + (status.using_fallback_url ? " (기본 Discord 웹훅)" : "")
      ];
      if (status.last_at) {
        parts.push("마지막 " + fmtDateTime(status.last_at));
      }
      if (status.next_at) {
        parts.push("다음 " + fmtDateTime(status.next_at));
      }
      el.textContent = parts.join(" · ");
    }).catch(function () {
      el.textContent = "정기 보고 상태를 불러오지 못했습니다.";
    });
  }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Only http(s) links become anchors — a source's url is external data.
  function safeUrl(value) {
    var url = String(value || "").trim();
    return /^https?:\/\//i.test(url) ? url : "";
  }

  // 사이트 이름 앞의 아이콘. 마크업은 db.js 칩 렌더러 하나만 쓴다.
  function siteIcon(site) {
    if (!site || !window.DBExplorer || !window.DBExplorer.siteChipHtml) {
      return "";
    }
    return window.DBExplorer.siteChipHtml(site) + " ";
  }

  function fmtDateTime(value) {
    if (!value) {
      return "-";
    }
    var date = new Date(value);
    if (isNaN(date.getTime())) {
      return String(value);
    }
    return date.toLocaleString();
  }

  function notifyEventLabel(event) {
    if (event === "success") {
      return "수집 완료";
    }
    if (event === "error") {
      return "수집 실패";
    }
    if (event === "test") {
      return "테스트";
    }
    if (event === "report") {
      return "정기 보고";
    }
    return event || "알림";
  }

  function notifyDeliveryText(item) {
    var hook = item.webhook || {};
    var parts = [];
    if (hook.ok) {
      parts.push("웹훅 전송");
    } else if (hook.error) {
      parts.push("웹훅 실패 " + hook.error);
    } else if (hook.skipped === "disabled") {
      parts.push("웹훅 꺼짐");
    } else if (hook.skipped === "event-disabled") {
      parts.push("이벤트 꺼짐");
    } else if (hook.skipped === "throttled") {
      parts.push("중복 억제");
    }
    if (item.local) {
      parts.push("로컬 알림");
    }
    return parts.length ? parts.join(" · ") : "-";
  }

  function renderNotifyRecent(items) {
    var list = document.getElementById("notifyRecentList");
    var empty = document.getElementById("notifyRecentEmpty");
    if (!list) {
      return;
    }
    list.innerHTML = (items || []).map(function (item) {
      return '<div class="trash-row">' +
        '<div class="trash-main">' +
        "<b>" + escapeHtml(notifyEventLabel(item.event)) + " · " +
        escapeHtml(item.title || "-") + "</b>" +
        '<span class="trash-meta">' + escapeHtml(fmtDateTime(item.at)) + " · " +
        escapeHtml(notifyDeliveryText(item)) +
        (item.message ? " · " + escapeHtml(item.message) : "") + "</span>" +
        "</div></div>";
    }).join("");
    if (empty) {
      empty.classList.toggle("hidden", Boolean(items && items.length));
    }
  }

  function refreshNotifyRecent() {
    if (!window.API || !window.API.notifyRecent) {
      return;
    }
    window.API.notifyRecent(20).then(function (payload) {
      renderNotifyRecent((payload && payload.events) || []);
    }).catch(function () {
      renderNotifyRecent([]);
    });
  }

  var SOURCE_STATUS_LABEL = {
    ACTIVE: "정상",
    ENDED: "종료·휴면",
    DELETED: "계정 소실"
  };
  var SOURCE_STATUS_ORDER = ["ACTIVE", "ENDED", "DELETED"];

  // 자동 판정 근거는 "auto: " 접두어로 저장된다. 사람이 지정한 상태와 구분해 보여 준다.
  function autoStatusReason(reason) {
    var text = String(reason || "");
    return text.indexOf("auto: ") === 0 ? text.slice(6) : "";
  }

  function sourceStatusSelect(sourceId, value) {
    var options = SOURCE_STATUS_ORDER.map(function (key) {
      return '<option value="' + key + '"' + (key === value ? " selected" : "") + ">" +
        escapeHtml(SOURCE_STATUS_LABEL[key]) + "</option>";
    }).join("");
    return '<select data-source-status-id="' + escapeHtml(sourceId) + '" ' +
      'aria-label="종료 소스 상태">' + options + "</select>";
  }

  function sourceStatusHeadline(item) {
    var name = item.name || ("소스 #" + item.id);
    return item.site ? item.site + " - " + name : name;
  }

  // 행의 '부모 폴더' — 다운로드 폴더를 담고 있는 폴더(`save_path`)다. 이름만으로는 어느
  // 폴더에 있던 소스인지 드러나지 않아 확인 대상과 확인완료를 오갈 때 헷갈렸다.
  // 루트 경로는 모든 소스가 공유해 구분에 도움이 안 되므로 루트 아래 이름만 보여 주고,
  // 전체 경로는 title 에 둔다(좁은 화면에서 경로가 행을 잡아먹지 않게).
  function sourceStatusFolderLabel(item) {
    var parent = String((item && item.save_path) || "").trim();
    if (!parent) {
      return "";
    }
    var root = String((item && item.root_name) || "").trim();
    if (!root) {
      return parent;
    }
    // root_name 은 `D:/LAF/[HVST]` 처럼 슬래시, save_path 는 역슬래시로 온다.
    var flat = function (text) {
      return text.replace(/\\/g, "/").replace(/\/+$/, "");
    };
    var base = flat(root);
    if (flat(parent) === base) {
      return parent;
    }
    if (flat(parent).indexOf(base + "/") === 0) {
      // 구분자 치환은 글자 수를 바꾸지 않으므로 원본에서 같은 위치를 잘라 낸다(역슬래시 유지).
      return parent.slice(base.length + 1);
    }
    return parent;
  }

  function sourceStatusFolderLine(item) {
    var label = sourceStatusFolderLabel(item);
    if (!label) {
      return "";
    }
    var parent = String((item && item.save_path) || "").trim();
    return '<span class="trash-folder" title="' +
      escapeHtml(parent ? "부모 폴더: " + parent : "저장 폴더를 찾을 수 없습니다") + '">' +
      escapeHtml(label) + "</span>";
  }

  // 트위터 키(`핸들 (id)`·숫자 ID)는 url 컬럼이 비어 있다. DB 목록과 같은 규칙을 쓰도록
  // db.js 의 sourceUrl 을 빌려 쓰고, 없을 때만 url 컬럼으로 물러난다.
  function sourceStatusUrl(item) {
    if (window.DBExplorer && window.DBExplorer.sourceUrl) {
      return window.DBExplorer.sourceUrl(item);
    }
    return (item && item.url) || "";
  }

  function sourceStatusOpenButtons(item) {
    var id = escapeHtml(item.id);
    var url = safeUrl(sourceStatusUrl(item));
    // 링크는 앵커로 둔다(가운데 클릭·새 창 열기가 앱 자체 처리 경로를 그대로 탄다).
    var link = url
      ? '<a class="btn btn-sm" href="' + escapeHtml(url) + '" target="_blank" rel="noopener" ' +
        'title="' + escapeHtml(url) + '" aria-label="소스 링크 열기">링크 열기</a>'
      : '<button class="btn btn-sm" type="button" disabled ' +
        'title="이 소스에는 열 주소가 없습니다" aria-label="소스 링크 열기">링크 열기</button>';
    return link +
      // 로그 탭의 '소스 위치로 이동'과 같은 경로(DB 탭 전환 + 해당 소스로 이동)를 쓴다.
      '<button class="btn btn-sm" type="button" data-source-locate="' + id + '" ' +
      'title="DB 탭에서 이 소스를 찾아갑니다" aria-label="소스 DB 위치">DB 위치</button>' +
      '<button class="btn btn-sm" type="button" data-source-reveal="' + id + '" ' +
      'title="저장 폴더를 탐색기로 엽니다" aria-label="소스 폴더 열기">폴더 열기</button>';
  }

  // '확인'은 소스를 지우지 않는다. 휴지통 대신 '확인완료'로 옮겨 목록에서만 치운다
  // (상태·수집 여부·다운로드 파일은 그대로고, 언제든 되돌릴 수 있다).
  function sourceStatusConfirmButton(item) {
    return '<button class="btn btn-sm" type="button" data-source-confirm="' +
      escapeHtml(item.id) + '" ' +
      'title="이 소스를 확인완료로 옮깁니다(상태·파일은 그대로). 되돌릴 수 있습니다" ' +
      'aria-label="소스를 확인완료로 옮기기">확인</button>';
  }

  // 확인완료 행에서만 보이는 두 버튼. 되돌리기는 확인 도장만 지우고, 휴지통 보관은
  // 예전 '확인'이 하던 DELETE(백업 스냅샷 + DB 행 삭제)를 그대로 쓴다.
  function sourceStatusConfirmedButtons(item) {
    var id = escapeHtml(item.id);
    return '<button class="btn btn-sm" type="button" data-source-unconfirm="' + id + '" ' +
      'title="확인완료를 되돌려 확인 대상으로 되돌립니다" ' +
      'aria-label="확인완료 되돌리기">되돌리기</button>' +
      '<button class="btn btn-sm danger" type="button" data-source-archive="' + id + '" ' +
      'data-source-name="' + escapeHtml(sourceStatusHeadline(item)) + '" ' +
      'title="이 소스를 휴지통에 보관합니다(다운로드한 파일은 그대로 남습니다)" ' +
      'aria-label="소스를 휴지통에 보관">휴지통으로</button>';
  }

  // 설정 목록은 기본 접힘이다. 펼 때만 조회하고(설정 탭을 오갈 때마다 나가던 요청 제거),
  // 접힌 채로는 Nav 의 refresh 호출도 요청을 만들지 않는다.
  var sourceStatusExpanded = false;
  var sourceStatusLoaded = false;

  function setSourceStatusExpanded(next) {
    sourceStatusExpanded = Boolean(next);
    var body = document.getElementById("sourceStatusBody");
    var toggle = document.getElementById("sourceStatusToggleBtn");
    var refresh = document.getElementById("sourceStatusRefreshBtn");
    var status = document.getElementById("sourceStatusText");
    if (body) {
      body.classList.toggle("hidden", !sourceStatusExpanded);
    }
    if (toggle) {
      toggle.setAttribute("aria-expanded", sourceStatusExpanded ? "true" : "false");
      toggle.textContent = sourceStatusExpanded ? "목록 접기" : "목록 보기";
    }
    if (refresh) {
      refresh.classList.toggle("hidden", !sourceStatusExpanded);
    }
    if (!sourceStatusExpanded && status) {
      status.textContent = "";
    }
  }

  function toggleSourceStatuses() {
    setSourceStatusExpanded(!sourceStatusExpanded);
    if (sourceStatusExpanded && !sourceStatusLoaded) {
      refreshSourceStatuses();
    }
  }

  function sourceStatusThumbHtml(item) {
    var id = item && item.id;
    if (!id) {
      return "";
    }
    var src = "/api/sources/" + encodeURIComponent(id) + "/thumbnail";
    return '<img class="source-status-thumb" data-media-path="' + escapeHtml(src) +
      '" alt="" decoding="async">';
  }

  function attachStatusThumbs(container) {
    if (!container) {
      return;
    }
    var imgs = container.querySelectorAll("img.source-status-thumb");
    Array.prototype.forEach.call(imgs, function (img) {
      img.addEventListener("load", function () {
        img.classList.add("is-loaded");
      }, { once: true });
      img.addEventListener("error", function () {
        img.classList.remove("is-loaded");
        img.remove();
      }, { once: true });
    });
    if (window.API && window.API.attachImages) {
      window.API.attachImages(container);
    }
    Array.prototype.forEach.call(imgs, function (img) {
      if (img.complete && img.naturalWidth > 0) {
        img.classList.add("is-loaded");
      }
    });
  }

  // 행 하나를 그린다. 확인필요/확인완료는 같은 모양이되 동작 버튼 묶음만 다르다
  // (자리 이동 비용을 줄이려고 순서는 링크 → DB 위치 → 폴더 열기로 고정).
  function sourceStatusRow(item, confirmed) {
    var autoReason = autoStatusReason(item.status_reason);
    var meta = [
      autoReason ? "자동 판정" : "직접 지정",
      autoReason || item.status_reason || SOURCE_STATUS_LABEL[item.status] || item.status
    ];
    if (item.status_changed_at) {
      meta.push(fmtDateTime(item.status_changed_at) + " 변경");
    }
    if (confirmed && item.confirmed_at) {
      meta.push(fmtDateTime(item.confirmed_at) + " 확인");
    }
    return '<div class="trash-row">' +
      '<div class="trash-main has-thumb">' +
      sourceStatusThumbHtml(item) +
      '<div class="source-status-info">' +
      "<b>" + siteIcon(item.site) + escapeHtml(sourceStatusHeadline(item)) + "</b>" +
      '<span class="trash-meta">' + escapeHtml(meta.join(" · ")) + "</span>" +
      sourceStatusFolderLine(item) +
      "</div></div>" +
      '<div class="trash-actions">' +
      sourceStatusOpenButtons(item) +
      (confirmed ? sourceStatusConfirmedButtons(item) : sourceStatusConfirmButton(item)) +
      sourceStatusSelect(item.id, item.status) +
      "</div></div>";
  }

  function renderSourceStatuses(items) {
    var list = document.getElementById("sourceStatusList");
    var empty = document.getElementById("sourceStatusEmpty");
    var status = document.getElementById("sourceStatusText");
    var confirmedList = document.getElementById("sourceConfirmedList");
    var confirmedEmpty = document.getElementById("sourceConfirmedEmpty");
    var confirmedCount = document.getElementById("sourceConfirmedCount");
    var group = document.getElementById("sourceConfirmedGroup");
    if (!list) {
      return;
    }
    var need = [];
    var done = [];
    (items || []).forEach(function (item) {
      if (!item) {
        return;
      }
      (item.confirmed_at ? done : need).push(item);
    });
    list.innerHTML = need.map(function (item) {
      return sourceStatusRow(item, false);
    }).join("");
    attachStatusThumbs(list);
    if (confirmedList) {
      confirmedList.innerHTML = done.map(function (item) {
        return sourceStatusRow(item, true);
      }).join("");
      attachStatusThumbs(confirmedList);
    }
    if (confirmedCount) {
      confirmedCount.textContent = String(done.length);
    }
    // 확인완료가 없으면 접이식 묶음 자체를 감춘다(빈 제목만 남으면 고장으로 보인다).
    if (group) {
      group.classList.toggle("hidden", !done.length);
    }
    if (confirmedEmpty) {
      confirmedEmpty.classList.toggle("hidden", Boolean(done.length));
    }
    if (status) {
      status.textContent = need.length ? need.length + "개" : "";
    }
    if (empty) {
      empty.classList.toggle("hidden", Boolean(need.length));
    }
  }

  function refreshSourceStatuses() {
    var list = document.getElementById("sourceStatusList");
    if (!sourceStatusExpanded || !list || !window.API || !window.API.getSources) {
      return;
    }
    var status = document.getElementById("sourceStatusText");
    if (status) {
      status.textContent = "불러오는 중…";
    }
    window.API.getSources().then(function (sources) {
      var stopped = (sources || []).filter(function (item) {
        return item && (item.status === "ENDED" || item.status === "DELETED");
      });
      sourceStatusLoaded = true;
      renderSourceStatuses(stopped);
    }).catch(function (error) {
      if (status) {
        status.textContent = "";
      }
      Toast.show(error.message || "종료 소스를 불러오지 못했습니다.", "error");
    });
  }

  function syncQuickAndHome() {
    if (quickStatusOpen) {
      refreshQuickStatusModal();
    }
    if (window.Home && window.Home.refreshLive) {
      window.Home.refreshLive();
    } else if (window.Home && window.Home.refresh) {
      window.Home.refresh();
    }
  }

  function applySourceStatus(select) {
    var sourceId = select.getAttribute("data-source-status-id");
    var value = select.value;
    if (!sourceId || !value) {
      return;
    }
    select.disabled = true;
    window.API.updateSource(sourceId, { status: value }).then(function (updated) {
      var name = updated && updated.name ? updated.name + " — " : "";
      Toast.show(name + (SOURCE_STATUS_LABEL[value] || value) + "(으)로 바꿨습니다.", "success");
      refreshSourceStatuses();
      if (window.DBExplorer && window.DBExplorer.refresh) {
        window.DBExplorer.refresh();
      }
      syncQuickAndHome();
    }).catch(function (error) {
      select.disabled = false;
      Toast.show(error.message || "상태를 바꾸지 못했습니다.", "error");
    });
  }

  function openSourceLocation(button) {
    var sourceId = button.getAttribute("data-source-reveal");
    if (!sourceId) {
      return;
    }
    // 탐색기 열기는 로컬(loopback) 전용이다. 원격 Android 는 LAF 갤러리 딥링크로 넘긴다.
    if (window.RemoteMode && (window.RemoteMode.handleReveal
      ? window.RemoteMode.handleReveal("source", sourceId)
      : window.RemoteMode.blockLocalOnly())) {
      return;
    }
    var restore = function () {
      button.disabled = false;
    };
    button.disabled = true;
    window.API.revealSource(sourceId).then(function () {
      restore();
      Toast.show("탐색기를 열었습니다.", "success");
    }).catch(function (error) {
      restore();
      Toast.show(error.message || "탐색기를 열 수 없습니다.", "error");
    });
  }

  // '확인' — 소스를 지우지 않고 '확인완료'로 옮긴다. 상태·수집 여부·파일은 그대로고
  // 언제든 되돌릴 수 있으므로 한 번 묻지 않는다.
  function confirmSource(button) {
    var sourceId = button.getAttribute("data-source-confirm");
    if (!sourceId) {
      return;
    }
    button.disabled = true;
    window.API.updateSource(sourceId, { confirmed: true }).then(function () {
      Toast.show("확인완료로 옮겼습니다. 되돌리기는 확인완료 목록에서 할 수 있습니다.", "success");
      refreshSourceStatuses();
      // DB 목록은 확인완료 소스를 회색으로 그린다 — 다시 읽어야 반영된다.
      if (window.DBExplorer && window.DBExplorer.refresh) {
        window.DBExplorer.refresh();
      }
      syncQuickAndHome();
    }).catch(function (error) {
      button.disabled = false;
      Toast.show(error.message || "확인완료로 옮기지 못했습니다.", "error");
    });
  }

  function undoConfirmSource(button) {
    var sourceId = button.getAttribute("data-source-unconfirm");
    if (!sourceId) {
      return;
    }
    button.disabled = true;
    window.API.updateSource(sourceId, { confirmed: false }).then(function () {
      Toast.show("확인 대상으로 되돌렸습니다.", "success");
      refreshSourceStatuses();
      if (window.DBExplorer && window.DBExplorer.refresh) {
        window.DBExplorer.refresh();
      }
      syncQuickAndHome();
    }).catch(function (error) {
      button.disabled = false;
      Toast.show(error.message || "되돌리지 못했습니다.", "error");
    });
  }

  // '휴지통으로' — 확인완료 행에서만 나온다. DELETE 가 먼저 휴지통 스냅샷을 만들고
  // DB 행만 지우므로(다운로드한 파일은 그대로) '삭제'가 아니라 '보관'이다. 실수로
  // 누르면 목록에서 사라지므로 한 번 묻는다.
  function archiveSource(button) {
    var sourceId = button.getAttribute("data-source-archive");
    if (!sourceId) {
      return;
    }
    var name = button.getAttribute("data-source-name") || "이 소스";
    var question = name + " 소스를 휴지통에 보관할까요?\n" +
      "다운로드한 파일은 그대로 남고, 휴지통에서 복원할 수 있습니다. " +
      "백업은 보관 정책(최근 7일 전부, 이후 하루/주/월 1건)에 따라 정리됩니다.";
    if (!window.confirm(question)) {
      return;
    }
    button.disabled = true;
    window.API.deleteSource(sourceId).then(function () {
      Toast.show("휴지통에 보관했습니다.", "success");
      refreshSourceStatuses();
      // 설정의 휴지통 카드가 펼쳐져 있으면 방금 보관한 항목까지 다시 읽는다.
      if (window.TrashPanel && window.TrashPanel.refreshIfOpen) {
        window.TrashPanel.refreshIfOpen();
      }
      if (window.DBExplorer && window.DBExplorer.refresh) {
        window.DBExplorer.refresh();
      }
      syncQuickAndHome();
    }).catch(function (error) {
      button.disabled = false;
      Toast.show(error.message || "휴지통에 보관하지 못했습니다.", "error");
    });
  }

  // DB 탭으로 옮겨 그 소스를 하이라이트한다(logs.js 의 locate-source 와 같은 경로).
  function locateSourceInDb(button) {
    var sourceId = button.getAttribute("data-source-locate");
    if (!sourceId) {
      return;
    }
    if (quickStatusOpen) {
      closeQuickStatusModal();
    }
    if (window.Nav && window.Nav.switchPage) {
      window.Nav.switchPage("db");
    }
    if (window.DBExplorer && window.DBExplorer.goToSource) {
      window.DBExplorer.goToSource(sourceId, false);
      return;
    }
    Toast.show("DB 탭에서 이 소스를 찾을 수 없습니다.", "error");
  }

  var quickStatusOpen = false;
  var quickStatusTab = "need";
  var quickStatusItems = [];

  function renderQuickStatusModal() {
    var list = document.getElementById("quickStatusList");
    var empty = document.getElementById("quickStatusEmpty");
    var needCount = document.getElementById("quickStatusNeedCount");
    var doneCount = document.getElementById("quickStatusDoneCount");
    var tabNeed = document.getElementById("quickStatusTabNeed");
    var tabDone = document.getElementById("quickStatusTabDone");
    if (!list) {
      return;
    }
    var need = [];
    var done = [];
    (quickStatusItems || []).forEach(function (item) {
      if (!item) {
        return;
      }
      (item.confirmed_at ? done : need).push(item);
    });
    if (needCount) {
      needCount.textContent = String(need.length);
    }
    if (doneCount) {
      doneCount.textContent = String(done.length);
    }
    var showingDone = quickStatusTab === "done";
    if (tabNeed) {
      tabNeed.classList.toggle("active", !showingDone);
      tabNeed.setAttribute("aria-selected", showingDone ? "false" : "true");
    }
    if (tabDone) {
      tabDone.classList.toggle("active", showingDone);
      tabDone.setAttribute("aria-selected", showingDone ? "true" : "false");
    }
    var rows = showingDone ? done : need;
    list.innerHTML = rows.map(function (item) {
      return sourceStatusRow(item, showingDone);
    }).join("");
    attachStatusThumbs(list);
    if (empty) {
      empty.classList.toggle("hidden", rows.length > 0);
      empty.textContent = showingDone
        ? "확인완료한 종료·소실 소스가 없습니다."
        : "미확인 종료·소실 소스가 없습니다.";
    }
  }

  function refreshQuickStatusModal() {
    var list = document.getElementById("quickStatusList");
    if (!list || !window.API || !window.API.getSources) {
      return Promise.resolve();
    }
    return window.API.getSources().then(function (sources) {
      quickStatusItems = (sources || []).filter(function (item) {
        return item && (item.status === "ENDED" || item.status === "DELETED");
      });
      renderQuickStatusModal();
    }).catch(function (error) {
      Toast.show((error && error.message) || "종료 소스를 불러오지 못했습니다.", "error");
    });
  }

  function openQuickStatusModal(tab) {
    var modal = document.getElementById("sourceStatusQuickModal");
    if (!modal) {
      return;
    }
    if (tab === "done" || tab === "need") {
      quickStatusTab = tab;
    }
    quickStatusOpen = true;
    modal.classList.remove("hidden");
    refreshQuickStatusModal();
  }

  function closeQuickStatusModal() {
    var modal = document.getElementById("sourceStatusQuickModal");
    quickStatusOpen = false;
    if (modal) {
      modal.classList.add("hidden");
    }
  }

  function bindQuickStatusModal() {
    var modal = document.getElementById("sourceStatusQuickModal");
    var list = document.getElementById("quickStatusList");
    var closeBtn = document.getElementById("quickStatusCloseBtn");
    var refreshBtn = document.getElementById("quickStatusRefreshBtn");
    var tabNeed = document.getElementById("quickStatusTabNeed");
    var tabDone = document.getElementById("quickStatusTabDone");
    if (list) {
      bindStatusRowEvents(list);
    }
    if (closeBtn) {
      closeBtn.addEventListener("click", closeQuickStatusModal);
    }
    if (refreshBtn) {
      refreshBtn.addEventListener("click", refreshQuickStatusModal);
    }
    if (tabNeed) {
      tabNeed.addEventListener("click", function () {
        quickStatusTab = "need";
        renderQuickStatusModal();
      });
    }
    if (tabDone) {
      tabDone.addEventListener("click", function () {
        quickStatusTab = "done";
        renderQuickStatusModal();
      });
    }
    if (modal) {
      modal.addEventListener("click", function (event) {
        if (event.target === modal) {
          closeQuickStatusModal();
        }
      });
    }
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && quickStatusOpen) {
        closeQuickStatusModal();
      }
    });
  }

  window.SourceStatusModal = {
    open: openQuickStatusModal,
    close: closeQuickStatusModal,
    refresh: refreshQuickStatusModal
  };

  function bindSourceStatusTools() {
    var toggle = document.getElementById("sourceStatusToggleBtn");
    if (toggle) {
      toggle.addEventListener("click", toggleSourceStatuses);
    }
    var refresh = document.getElementById("sourceStatusRefreshBtn");
    if (refresh) {
      refresh.addEventListener("click", refreshSourceStatuses);
    }
    // 확인필요·확인완료는 서로 다른 목록 엘리먼트라 위임을 양쪽에 붙인다. 한쪽에만
    // 붙이면 확인완료 묶음의 '되돌리기'·'휴지통으로'·상태 select 가 눌러도 무반응이다.
    ["sourceStatusList", "sourceConfirmedList"].forEach(function (id) {
      var list = document.getElementById(id);
      if (list) {
        bindStatusRowEvents(list);
      }
    });
  }

  function bindStatusRowEvents(list) {
    list.addEventListener("change", function (event) {
      var select = event.target.closest("select[data-source-status-id]");
      if (select) {
        applySourceStatus(select);
      }
    });
    list.addEventListener("click", function (event) {
      var reveal = event.target.closest("button[data-source-reveal]");
      if (reveal) {
        openSourceLocation(reveal);
        return;
      }
      var locate = event.target.closest("button[data-source-locate]");
      if (locate) {
        locateSourceInDb(locate);
        return;
      }
      var confirmBtn = event.target.closest("button[data-source-confirm]");
      if (confirmBtn) {
        confirmSource(confirmBtn);
        return;
      }
      var undoBtn = event.target.closest("button[data-source-unconfirm]");
      if (undoBtn) {
        undoConfirmSource(undoBtn);
        return;
      }
      var archiveBtn = event.target.closest("button[data-source-archive]");
      if (archiveBtn) {
        archiveSource(archiveBtn);
      }
    });
  }

  function bindNotifyTools() {
    var button = document.getElementById("notifyTestBtn");
    var result = document.getElementById("notifyTestResult");
    if (button) {
      button.addEventListener("click", function () {
        if (result) {
          result.textContent = "전송 중…";
        }
        window.API.notifyTest().then(function (payload) {
          refreshNotifyRecent();
          if (!result) {
            return;
          }
          if (payload && payload.ok) {
            result.textContent = "전송했습니다 (HTTP " + payload.status + ").";
          } else if (payload && payload.error === "no-url") {
            result.textContent = "웹훅 URL이 없습니다. 로컬 알림이 켜져 있으면 트레이에 표시됩니다.";
          } else {
            result.textContent = "실패: " +
              ((payload && (payload.error || payload.skipped)) || "unknown");
          }
        }).catch(function (error) {
          if (result) {
            result.textContent = "실패: " + (error.message || "");
          }
        });
      });
    }
    var clear = document.getElementById("notifyRecentClearBtn");
    if (clear) {
      clear.addEventListener("click", function () {
        clear.disabled = true;
        window.API.notifyRecentClear().then(function () {
          refreshNotifyRecent();
        }).catch(function (error) {
          Toast.show(error.message || "알림 기록을 지우지 못했습니다.", "error");
        }).then(function () {
          clear.disabled = false;
        });
      });
    }
    var reportBtn = document.getElementById("discordReportSendBtn");
    var reportResult = document.getElementById("discordReportSendResult");
    if (reportBtn) {
      reportBtn.addEventListener("click", function () {
        reportBtn.disabled = true;
        if (reportResult) {
          reportResult.textContent = "보고서 생성 및 전송 중…";
        }
        window.API.notifyReportSend().then(function (payload) {
          refreshNotifyRecent();
          refreshDiscordReportStatus();
          if (!reportResult) {
            return;
          }
          if (payload && payload.ok) {
            var att = payload.attached_count ? (", 구조 짤 " + payload.attached_count + "건 첨부") : "";
            reportResult.textContent = "전송했습니다 (HTTP " + payload.status + att + ").";
          } else if (payload && payload.error === "no-url") {
            reportResult.textContent = "Discord 웹훅 URL이 설정되지 않았습니다.";
          } else {
            reportResult.textContent = "실패: " +
              ((payload && (payload.error || payload.skipped)) || "unknown");
          }
        }).catch(function (error) {
          if (reportResult) {
            reportResult.textContent = "실패: " + (error.message || "");
          }
        }).then(function () {
          reportBtn.disabled = false;
        });
      });
    }
    var form = document.getElementById("settingsForm");
    if (form) {
      form.addEventListener("submit", function () {
        window.setTimeout(refreshNotifyStatus, 400);
        window.setTimeout(refreshDiscordReportStatus, 400);
      });
    }
  }

  // 설정 탭에 들어올 때마다 Nav 가 호출한다(최근 알림·자동 중지 목록 갱신).
  window.SettingsTools = {
    refreshNotify: refreshNotifyRecent,
    refreshSourceStatuses: refreshSourceStatuses
  };

  function initModule(name, method) {    var mod = window[name];
    if (!mod || typeof mod[method] !== "function") {
      return;
    }
    try {
      mod[method]();
    } catch (error) {
      if (window.console && console.warn) {
        console.warn(name + "." + method + "() 실패:", error);
      }
    }
  }

  // 탭 모듈은 부팅 때 전부 초기화하지 않는다. 각 모듈의 init 은 곧바로 자기 데이터를
  // 받아오므로(홈: 소스 전체 + 대시보드, 로그: 200건, 프로필: 학습 이력), 모든 탭을 한꺼번에
  // 깨우면 **보이는 탭의 첫 요청이 그 뒤로 밀린다**. 서버는 단일 프로세스라 이 요청들이
  // 겹치면 DB 탭 목록이 6초 넘게 뜨지 않는다(요청을 막고 재면 300ms).
  // 보이는 탭만 지금 초기화하고, 나머지는 그 탭을 처음 열 때 초기화한다.
  var LAZY_MODULES = {
    home: "Home",
    profiles: "Profiles",
    rules: "Rules",
    log: "Logs",
    peer: "Peer"
  };
  var startedModules = {};

  function initialTab() {
    var raw = (window.location.hash || "").replace(/^#\/?/, "");
    return raw.split("/")[0] || "home";
  }

  function ensureModule(tab) {
    var name = LAZY_MODULES[tab];
    if (!name || startedModules[name]) {
      return false;
    }
    startedModules[name] = true;
    initModule(name, "init");
    return true;
  }

  // Nav 가 탭을 바꿀 때 부른다. init 이 이미 데이터를 읽으므로 그 직후 refresh 를 또 부르지 않는다.
  window.ModuleBoot = { ensure: ensureModule };

  // 독립 문서(확인완료·추천 등)에서 `./?source=<id>` 로 넘어오면 DB 탭을 열고 그 소스로
  // 이동한다. 해시 라우팅(#/db/<folderId>)에는 소스 개념이 없어 쿼리로 넘긴다 —
  // 해시는 Router.dbGo(=navigateTo)가 채우므로 여기서는 건드리지 않는다.
  function sourceDeepLinkId() {
    var raw = "";
    try {
      raw = new window.URLSearchParams(window.location.search).get("source");
    } catch (error) {
      raw = "";
    }
    var value = parseInt(raw, 10);
    return isNaN(value) || value <= 0 ? null : value;
  }

  // `&edit=1` 은 이동한 뒤 편집 창까지 연다(추천 페이지의 '소스 편집').
  // 쿼리는 아래에서 지우므로 반드시 그 전에 읽는다.
  function sourceDeepLinkEdit() {
    try {
      return new window.URLSearchParams(window.location.search).get("edit") === "1";
    } catch (error) {
      return false;
    }
  }

  function applySourceDeepLink() {
    var sourceId = sourceDeepLinkId();
    if (sourceId === null) {
      return;
    }
    var openEditor = sourceDeepLinkEdit();
    // 새로고침·뒤로가기에서 같은 이동이 되풀이되지 않게 쿼리만 지운다(해시는 유지).
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", window.location.pathname + (window.location.hash || ""));
    }
    if (window.Nav && window.Nav.switchPage) {
      window.Nav.switchPage("db");
    }
    if (window.DBExplorer && window.DBExplorer.goToSource) {
      window.DBExplorer.goToSource(sourceId, openEditor);
    }
  }

  function init() {
    initModule("Help", "init");
    initModule("Nav", "init");
    initModule("Modals", "init");
    initModule("DBExplorer", "init");
    ensureModule(initialTab());
    initModule("Update", "init");
    initModule("RemotePanel", "init");
    initModule("Watcher", "init");
    initModule("SiteSuggestions", "ensure");
    initModule("Router", "init");
    applySourceDeepLink();
    bindSettingsForm();
    bindSiteConcurrencyEditor();
    initSettingsToc();
    bindDirtyTracking();
    bindMetadataTools();
    bindConfigTools();
    bindNotifyTools();
    bindSourceStatusTools();
    bindQuickStatusModal();
    loadSettings();
  }

  document.addEventListener("DOMContentLoaded", init);
})(window, document);
