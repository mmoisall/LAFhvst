/* Shared helpers for the home redesign mockups. Renders from window.LAF_SNAPSHOT only,
   so every proposal shows the same captured numbers and no network access is needed. */
(function (window, document) {
  "use strict";

  var S = window.LAF_SNAPSHOT;
  var NOW = new Date(S.generatedAt);

  var ICON_BASE = "../../../frontend/icons/sites/";

  function esc(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function num(value) {
    return Number(value || 0).toLocaleString("ko-KR");
  }

  /* 107561 -> 10.8만, 65890 -> 6.6만, 2944 -> 2,944 */
  function short(value) {
    var n = Number(value || 0);
    if (n >= 10000) {
      var man = n / 10000;
      return (man >= 100 ? Math.round(man) : man.toFixed(1)) + "만";
    }
    return num(n);
  }

  function parse(iso) {
    if (!iso) {
      return null;
    }
    var text = String(iso);
    var date = new Date(text.indexOf("T") >= 0 || text.indexOf("-") > 0 ? text : text.replace(" ", "T"));
    return isNaN(date.getTime()) ? null : date;
  }

  function clock(iso) {
    var date = parse(iso);
    if (!date) {
      return "--:--";
    }
    return pad(date.getHours()) + ":" + pad(date.getMinutes());
  }

  function pad(n) {
    return (n < 10 ? "0" : "") + n;
  }

  function day(iso) {
    var date = parse(iso);
    if (!date) {
      return "-";
    }
    return pad(date.getMonth() + 1) + "." + pad(date.getDate());
  }

  function rel(iso) {
    var date = parse(iso);
    if (!date) {
      return "-";
    }
    var seconds = Math.max(0, Math.round((NOW - date) / 1000));
    if (seconds < 60) {
      return seconds + "초 전";
    }
    if (seconds < 3600) {
      return Math.round(seconds / 60) + "분 전";
    }
    if (seconds < 86400) {
      return Math.round(seconds / 3600) + "시간 전";
    }
    return Math.round(seconds / 86400) + "일 전";
  }

  function due(seconds) {
    var value = Math.max(0, Math.round(Number(seconds) || 0));
    if (value < 60) {
      return value + "초";
    }
    if (value < 3600) {
      return Math.round(value / 60) + "분";
    }
    var hours = Math.floor(value / 3600);
    return hours + "시간 " + Math.round((value % 3600) / 60) + "분";
  }

  function duration(seconds) {
    var value = Math.max(0, Math.round(Number(seconds) || 0));
    var h = Math.floor(value / 3600);
    var m = Math.floor((value % 3600) / 60);
    return h ? h + "시간 " + pad(m) + "분" : m + "분";
  }

  var ICONS = {
    twitter: "twitter.png",
    pixiv: "pixiv.png",
    tumblr: "tumblr.png",
    bluesky: "bluesky.png",
    deviantart: "deviantart.png",
    instagram: "instagram.png",
    kemono: "kemono.png",
    furaffinity: "furaffinity.png",
    e621: "e621.png",
    danbooru: "danbooru.png",
    gelbooru: "gelbooru.png",
    sankaku: "sankaku.png",
    naver: "naver.png",
    naverwebtoon: "naverwebtoon.png",
    baraag: "baraag.png",
    artstation: "artstation.png",
    "the-collection": "the-collection.png",
    "rule34.paheal": "rule34.paheal.png",
    inkbunny: "inkbunny.png"
  };

  function siteChip(site, label, withLabel) {
    var key = String(site || "").toLowerCase();
    var icon = ICONS[key];
    var text = label || (window.LAF_SITE_LABELS && window.LAF_SITE_LABELS[key]) || key || "기타";
    var mark = icon
      ? '<img src="' + ICON_BASE + icon + '" alt="">'
      : '<span class="fallback">' + esc(text.slice(0, 2)) + "</span>";
    return '<span class="site">' + mark + (withLabel === false ? "" : esc(text)) + "</span>";
  }

  function spark(values, options) {
    var opts = options || {};
    var max = 1;
    values.forEach(function (value) { max = Math.max(max, Number(value) || 0); });
    return '<div class="spark">' + values.map(function (value) {
      var height = Math.max(2, Math.round((Number(value) || 0) / max * 100));
      return '<i class="' + (value ? "on" : "") + '" style="height:' + height + '%"' +
        (opts.title ? ' title="' + esc(opts.title(value)) + '"' : "") + "></i>";
    }).join("") + "</div>";
  }

  function mount(target, html) {
    var node = document.querySelector(target);
    if (node) {
      node.innerHTML = html;
    }
    return node;
  }

  window.Mock = {
    S: S,
    NOW: NOW,
    esc: esc,
    num: num,
    short: short,
    clock: clock,
    day: day,
    rel: rel,
    due: due,
    duration: duration,
    siteChip: siteChip,
    spark: spark,
    mount: mount
  };
})(window, document);
