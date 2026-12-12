/* LAFhvst home redesign mockups — data loader + shared render helpers.
   Data comes from data.json (snapshot built by _tmp_home_mock/build_data.py). */

(function (window) {
  "use strict";

  var SCREENS = [
    { id: "idx", href: "index.html", label: "비교 개요" },
    { id: "00", href: "/", label: "현재 홈", live: true },
    { id: "01", href: "01-command-deck.html", label: "01 관제 콘솔" },
    { id: "02", href: "02-activity-feed.html", label: "02 활동 피드" },
    { id: "03", href: "03-gallery-first.html", label: "03 갤러리 우선" },
    { id: "04", href: "04-kpi-bento.html", label: "04 정돈된 벤토" },
    { id: "05", href: "05-source-console.html", label: "05 소스 콘솔" }
  ];

  var SITE_COLORS = ["#f97316", "#38bdf8", "#a78bfa", "#34d399", "#fbbf24", "#f472b6", "#22d3ee", "#fb7185"];

  var MOCK = {};

  // ------------------------------------------------------------- loading
  MOCK.load = function () {
    if (!MOCK._promise) {
      MOCK._promise = fetch("data.json", { cache: "no-store" }).then(function (response) {
        if (!response.ok) {
          throw new Error("data.json " + response.status);
        }
        return response.json();
      });
    }
    return MOCK._promise;
  };

  MOCK.ready = function (id, render) {
    MOCK.mountTopbar(id);
    MOCK.load()
      .then(function (data) {
        MOCK.data = data;
        render(data);
      })
      .catch(function (error) {
        var canvas = document.querySelector(".mock-canvas");
        if (canvas) {
          canvas.insertAdjacentHTML(
            "afterbegin",
            '<p class="empty">데이터를 불러오지 못했습니다 · ' + MOCK.esc(error.message) + "</p>"
          );
        }
      });
  };

  // --------------------------------------------------------------- shell
  MOCK.mountTopbar = function (activeId) {
    var host = document.getElementById("mockTopbar");
    if (!host) {
      return;
    }
    var links = SCREENS.map(function (screen) {
      var cls = "is-live";
      if (screen.id === activeId) {
        cls = "is-active";
      }
      return (
        '<a class="' + cls + '" href="' + screen.href + '">' + MOCK.esc(screen.label) + "</a>"
      );
    }).join("");
    host.className = "mock-topbar";
    host.innerHTML =
      '<div class="mock-brand">LAFhvst<span>홈 재구성안</span></div>' +
      '<nav class="mock-switch">' + links + "</nav>";
  };

  MOCK.stamp = function (data) {
    return (
      "스냅샷 " +
      MOCK.clock(data && data.generated_at) +
      " · 소스 " +
      MOCK.num((data && data.sources ? data.sources.length : 0)) +
      "개"
    );
  };

  // ------------------------------------------------------------- helpers
  MOCK.esc = function (value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  };

  MOCK.num = function (value) {
    var n = Number(value || 0);
    return n.toLocaleString("ko-KR");
  };

  MOCK.dur = function (totalSeconds) {
    var s = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    var days = Math.floor(s / 86400);
    var hours = Math.floor((s % 86400) / 3600);
    var minutes = Math.floor((s % 3600) / 60);
    if (days > 0) {
      return days + "일" + (hours ? " " + hours + "시간" : "");
    }
    if (hours > 0) {
      return hours + "시간" + (minutes ? " " + minutes + "분" : "");
    }
    if (minutes > 0) {
      return minutes + "분";
    }
    return s + "초";
  };

  MOCK.clock = function (iso) {
    var text = String(iso || "");
    if (text.length < 16) {
      return text || "—";
    }
    return text.slice(5, 10) + " " + text.slice(11, 16);
  };

  MOCK.time = function (iso) {
    var text = String(iso || "");
    return text.length >= 16 ? text.slice(11, 16) : text;
  };

  MOCK.goalClock = function (iso) {
    var text = String(iso || "");
    return text.length >= 13 ? text.slice(5, 10) + " " + text.slice(11, 16) : text;
  };

  MOCK.rel = function (iso, baseIso) {
    if (!iso) {
      return "—";
    }
    var then = new Date(iso).getTime();
    var base = baseIso ? new Date(baseIso).getTime() : Date.now();
    if (isNaN(then)) {
      return "—";
    }
    var diff = Math.max(0, Math.round((base - then) / 1000));
    if (diff < 60) {
      return "방금";
    }
    return MOCK.dur(diff) + " 전";
  };

  MOCK.siteColor = function (site) {
    var name = String(site || "");
    var hash = 0;
    for (var i = 0; i < name.length; i += 1) {
      hash = (hash * 31 + name.charCodeAt(i)) % 100000;
    }
    return SITE_COLORS[hash % SITE_COLORS.length];
  };

  MOCK.siteChip = function (site) {
    var name = String(site || "?");
    return (
      '<span class="site-badge"><i style="background:' +
      MOCK.siteColor(name) +
      '"></i>' +
      MOCK.esc(name) +
      "</span>"
    );
  };

  MOCK.thumb = function (sourceId, alt) {
    return (
      '<img src="/api/sources/' + encodeURIComponent(sourceId) + '/thumbnail" loading="lazy" alt="' +
      MOCK.esc(alt || "") +
      '" onerror="MOCK.imgFail(this)">'
    );
  };

  MOCK.imgFail = function (img) {
    img.classList.add("is-missing");
  };

  MOCK.byId = function (data) {
    var map = {};
    (data.sources || []).forEach(function (source) {
      map[source.id] = source;
    });
    return map;
  };

  MOCK.statusChip = function (source) {
    if (!source) {
      return '<span class="chip is-mute">알 수 없음</span>';
    }
    if (source.status === "DELETED") {
      return '<span class="chip is-danger">종료 확인</span>';
    }
    if (source.status === "ENDED") {
      return '<span class="chip is-mute">종료</span>';
    }
    if (source.run_status === "error") {
      return '<span class="chip is-warn">에러</span>';
    }
    if (source.run_status === "running") {
      return '<span class="chip is-accent"><i class="dot live"></i>수집 중</span>';
    }
    if (source.cyc_option === 0) {
      return '<span class="chip is-mute">수동</span>';
    }
    return '<span class="chip is-ok">정상</span>';
  };

  MOCK.aiLabel = function (source) {
    var state = source && source.ai_state;
    if (state && state.label) {
      return state.label;
    }
    if (source && source.cyc_option === 0) {
      return "수동";
    }
    return "—";
  };

  MOCK.percent = function (part, whole) {
    var p = Number(part || 0);
    var w = Number(whole || 0);
    if (!w) {
      return 0;
    }
    return Math.max(0, Math.min(100, Math.round((p / w) * 100)));
  };

  // Bar chart used by the "정돈된 벤토" proposal.
  MOCK.bars = function (rows, options) {
    var opts = options || {};
    var key = opts.key || "date";
    var label = opts.label || function (row) {
      return String(row[key] || "").slice(5);
    };
    var max = 1;
    rows.forEach(function (row) {
      max = Math.max(max, Number(row.count) || 0);
    });
    var bars = rows.map(function (row) {
      var count = Number(row.count) || 0;
      var height = count > 0 ? Math.max(6, Math.round((count / max) * 100)) : 2;
      return (
        '<span class="mock-bar' + (count ? "" : " is-zero") + '" style="height:' + height +
        '%" title="' + MOCK.esc(label(row)) + " · " + count + '건"></span>'
      );
    }).join("");
    return '<div class="mock-bars">' + bars + "</div>";
  };

  MOCK.siteCounts = function (data) {
    var counts = {};
    (data.sources || []).forEach(function (source) {
      var site = source.site || "기타";
      counts[site] = (counts[site] || 0) + 1;
    });
    return Object.keys(counts)
      .map(function (site) {
        return { site: site, count: counts[site] };
      })
      .sort(function (a, b) {
        return b.count - a.count;
      });
  };

  MOCK.sum = function (list, pick) {
    return (list || []).reduce(function (total, item) {
      return total + (Number(pick ? pick(item) : item) || 0);
    }, 0);
  };

  window.MOCK = MOCK;
})(window);
