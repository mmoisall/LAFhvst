(function (window, document) {
  "use strict";

  var state = {
    data: null,
    timer: null,
    loading: false,
    workbenchOpen: false,
    heroCount: 5,
    scrollSpyBound: false,
    compactBound: false,
    compact: false,
    peek: false,
    peekTimer: null,
    anchorTimer: null,
    modalMedia: null
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function esc(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Only http(s) links become anchors — a post's url is external data.
  function safeUrl(value) {
    var url = String(value || "").trim();
    return /^https?:\/\//i.test(url) ? url : "";
  }

  function compact(value) {
    var number = Number(value) || 0;
    if (number >= 1000000) {
      return (number / 1000000).toFixed(1).replace(/\.0$/, "") + "M";
    }
    if (number >= 1000) {
      return (number / 1000).toFixed(1).replace(/\.0$/, "") + "k";
    }
    return String(Math.round(number * 10) / 10);
  }

  function fmtDate(iso) {
    if (!iso) {
      return "날짜 없음";
    }
    return String(iso).replace("T", " ").slice(0, 16);
  }

  function fmtGap(hours) {
    if (hours == null) {
      return "간격 정보 없음";
    }
    if (hours < 24) {
      return "중앙 간격 " + Math.round(hours) + "시간";
    }
    return "중앙 간격 " + (hours / 24).toFixed(1) + "일";
  }

  // --------------------------------------------------- URL & Data Normalizers
  function cleanUploaderName(raw, fallback) {
    var text = String(raw == null ? "" : raw).trim();
    var fb = String(fallback == null ? "" : fallback).trim();
    if (!text) {
      return fb ? cleanUploaderName(fb, "") : "";
    }
    if (/^https?:\/\//i.test(text)) {
      if (fb && !/^https?:\/\//i.test(fb)) {
        return fb;
      }
      var stripped = text.split("?")[0].split("#")[0].replace(/\/+$/, "");
      var parts = stripped.split("/");
      var last = parts[parts.length - 1] || text;
      return last;
    }
    return text;
  }

  function cleanPostUrl(url, site, uploader, postId) {
    var text = String(url == null ? "" : url).trim();
    if (!text) {
      return "";
    }
    var nested = text.match(/^https?:\/\/[^/]+\/.+?(https?:\/\/.+)$/i);
    if (nested && nested[1]) {
      return nested[1];
    }
    return text;
  }

  function calcEngagement(post) {
    if (post.engagement && post.engagement > 0) {
      return Number(post.engagement);
    }
    var likes = Number(post.likes) || 0;
    var rts = Number(post.retweets) || 0;
    var bms = Number(post.bookmarks) || 0;
    var replies = Number(post.replies) || 0;
    var quotes = Number(post.quotes) || 0;
    var views = Number(post.views) || 0;
    var notes = Number(post.notes) || 0;
    return Math.round((likes * 1 + rts * 2 + bms * 2 + replies * 1 + quotes * 1 + views * 0.001 + notes * 1) * 100) / 100;
  }

  function normalizePost(post) {
    if (!post) {
      return post;
    }
    var copy = Object.assign({}, post);
    copy.uploader = cleanUploaderName(copy.uploader, copy.uploader_name);
    copy.uploader_name = cleanUploaderName(copy.uploader_name, copy.uploader);
    copy.url = cleanPostUrl(copy.url, copy.site, copy.uploader_name || copy.uploader, copy.post_id);
    copy.engagement = calcEngagement(copy);
    if (!Array.isArray(copy.tags)) {
      copy.tags = [];
    }
    copy.media_count = Number(copy.media_count) || 1;
    return copy;
  }

  function normalizePayload(raw) {
    if (!raw) {
      return raw;
    }
    var data = Object.assign({}, raw);
    data.recent = (raw.recent || []).map(normalizePost);
    data.popular = (raw.popular || []).map(normalizePost);

    // 구 서버 프로세스(재시작 전)에서 engagement=0, score=1.0으로 내려올 때 클라이언트 정규화 보장
    var bySite = {};
    data.popular.forEach(function (post) {
      var key = post.site || "";
      if (!bySite[key]) {
        bySite[key] = [];
      }
      bySite[key].push(post);
    });
    Object.keys(bySite).forEach(function (siteKey) {
      var list = bySite[siteKey];
      var uniqueSet = {};
      list.forEach(function (item) {
        uniqueSet[item.engagement] = true;
      });
      var sortedVals = Object.keys(uniqueSet).map(Number).sort(function (a, b) { return a - b; });
      var rankMap = {};
      sortedVals.forEach(function (val, idx) {
        rankMap[val] = idx;
      });
      var span = sortedVals.length - 1;
      list.forEach(function (item) {
        if (span > 0) {
          item.score = Math.round((rankMap[item.engagement] / span) * 10000) / 10000;
        } else if (item.score == null) {
          item.score = 1.0;
        }
      });
    });
    data.popular.sort(function (a, b) {
      var sa = a.rank_score != null ? a.rank_score : (a.score != null ? a.score : 0);
      var sb = b.rank_score != null ? b.rank_score : (b.score != null ? b.score : 0);
      if (sb !== sa) {
        return sb - sa;
      }
      return (b.engagement || 0) - (a.engagement || 0);
    });

    // 내 소스 새 글 (fresh_drops) 하위 호환 생성
    if (Array.isArray(raw.fresh_drops) && raw.fresh_drops.length) {
      data.fresh_drops = raw.fresh_drops.map(normalizePost);
    } else {
      var seenSources = {};
      var drops = [];
      var overflow = [];
      data.recent.forEach(function (post) {
        var key = String(post.source_id || (post.site + ":" + post.uploader));
        if (!seenSources[key]) {
          seenSources[key] = true;
          drops.push(post);
        } else {
          overflow.push(post);
        }
      });
      data.fresh_drops = drops.concat(overflow).slice(0, 5);
    }

    // 드문 업로더 is_rare 필터 + 3장 미니 스트립 보강
    var allUploaders = (raw.rare_uploaders || []).map(function (u) {
      var copy = Object.assign({}, u);
      copy.uploader = cleanUploaderName(copy.uploader, copy.name);
      copy.name = cleanUploaderName(copy.name, copy.uploader);
      if (copy.best) {
        copy.best = normalizePost(copy.best);
      }
      if (!Array.isArray(copy.recent_thumbs) || !copy.recent_thumbs.length) {
        var matching = data.recent.concat(data.popular).filter(function (p) {
          return p.site === copy.site &&
            (p.uploader === copy.uploader || p.uploader_name === copy.name);
        });
        var thumbs = [];
        var seenThumb = {};
        matching.forEach(function (p) {
          if (p.thumbnail && !seenThumb[p.thumbnail] && thumbs.length < 3) {
            seenThumb[p.thumbnail] = true;
            thumbs.push(p.thumbnail);
          }
        });
        if (!thumbs.length && copy.thumbnail) {
          thumbs.push(copy.thumbnail);
        }
        copy.recent_thumbs = thumbs.slice(0, 3);
      }
      return copy;
    });
    var rareOnly = allUploaders.filter(function (u) { return Boolean(u.is_rare); });
    data.rare_uploaders = rareOnly.length ? rareOnly : allUploaders;

    data.collections = raw.collections || { folders: [], themes: [] };
    ["folders", "themes"].forEach(function (kind) {
      data.collections[kind] = (data.collections[kind] || []).map(function (group) {
        var copy = Object.assign({}, group);
        copy.posts = (group.posts || []).map(normalizePost);
        return copy;
      });
    });

    return data;
  }

  // 로드에 실패한 미디어는 대체 이미지를 그리지 않는다. 타일 자체의 배경만 남기고
  // 이미지를 숨겨, 없는 작품을 그럴듯한 그림으로 채우지 않도록 한다.
  function bindMissingMedia(root) {
    var container = root || document;
    var imgs = container.querySelectorAll("img[data-media-path]");
    Array.prototype.forEach.call(imgs, function (img) {
      if (img.dataset.missingBound) {
        return;
      }
      img.dataset.missingBound = "1";
      img.addEventListener("error", function () {
        img.classList.add("is-missing");
      });
    });
  }

  // --- 인증된 썸네일 --------------------------------------------------------
  // 원격(페어링) 접속에서는 `/api/posts/{id}/thumbnail` 도 기기 토큰을 요구하고,
  // `<img src>` 로는 헤더를 붙일 수 없어 401 이 된다. 바이트를 받아 objectURL 로 물리는
  // 일은 공용 클라이언트(js/api.js)가 맡는다 — 앱 셸 썸네일과 같은 경로·같은 캐시를 쓴다.
  // 데스크톱(loopback)은 토큰이 없어 예전처럼 src 로 둔다(추가 왕복 없음).
  function mediaNeedsAuth() {
    return Boolean(window.API && window.API.mediaNeedsAuth && window.API.mediaNeedsAuth());
  }

  function hydrateMedia(root) {
    if (window.API && window.API.attachImages) {
      window.API.attachImages(root);
    }
  }

  function releaseMedia() {
    if (window.API && window.API.releaseImages) {
      window.API.releaseImages();
    }
  }

  function request(path, options) {
    // 앱 셸(index.html)과 같은 공용 클라이언트를 쓴다. 기기 토큰(Bearer)·E2E 봉투·
    // 401 시 페어링 화면 이동이 여기 한 곳에만 있어야 원격에서도 "페어링된 기기"로 인식된다.
    if (window.API && window.API.request) {
      return window.API.request(path, options || {});
    }
    return Promise.reject(new Error("공용 API 클라이언트(js/api.js)가 로드되지 않았습니다."));
  }

  // ------------------------------------------------------------------ render
  // 이 페이지는 db.js 를 싣지 않으므로 칩 아이콘을 직접 만든다. 번들 아이콘
  // (frontend/icons/sites/<site>.png)은 정적 파일이라 파비콘 요청 실패와 무관하다.
  // 없는 사이트는 파일이 404 로 떨어지고, 아래 capture 리스너가 img 만 걷어낸다.
  document.addEventListener("error", function (event) {
    var img = event.target;
    if (img && img.tagName === "IMG" && img.getAttribute("data-site-fallback") === "1") {
      img.remove();
    }
  }, true);

  function siteIcon(site) {
    var key = String(site || "").toLowerCase().replace(/[^a-z0-9._-]/g, "");
    if (!key) {
      return "";
    }
    return '<img class="site-chip-img" alt="" loading="lazy" data-site-fallback="1"' +
      ' src="icons/sites/' + esc(key) + '.png">';
  }

  // 필터 알약용 아이콘. style.css 의 `.site-chip-img` 는 칩 타일 안에서 절대 배치라
  // 알약(글자 옆)에서는 다른 클래스로 둔다.
  function pillSiteIcon(site) {
    var key = String(site || "").toLowerCase().replace(/[^a-z0-9._-]/g, "");
    if (!key) {
      return "";
    }
    return '<img class="pill-site-icon" alt="" loading="lazy" data-site-fallback="1"' +
      ' src="icons/sites/' + esc(key) + '.png">';
  }

  function siteChip(site) {
    var name = String(site || "unknown").toLowerCase();
    return '<span class="site-chip" data-site="' + esc(name) + '">' +
      siteIcon(name) + esc(name) + "</span>";
  }

  function tagsMarkup(post, maxCount) {
    var tags = Array.isArray(post.tags) ? post.tags : [];
    if (!tags.length) {
      return "";
    }
    var limit = maxCount || 3;
    var slice = tags.slice(0, limit);
    var html = slice.map(function (tag) {
      var clean = String(tag).replace(/^#+/, "");
      return '<span class="rec-tag-pill" data-tag="' + esc(clean) + '">#' + esc(clean) + "</span>";
    }).join("");
    if (tags.length > limit) {
      html += '<span class="rec-tag-pill">+' + (tags.length - limit) + "</span>";
    }
    return '<div class="rec-tag-list">' + html + "</div>";
  }

  function metricsChips(post, kind) {
    var chips = [];
    if (kind === "popular" && (post.rank_score != null || post.score != null)) {
      var rankPct = Math.round((post.rank_score != null ? post.rank_score : post.score) * 100);
      chips.push('<span class="rec-chip hot">종합 랭킹 ' + rankPct + "%</span>");
    }
    if (post.has_engagement) {
      if (post.likes) {
        chips.push('<span class="rec-chip">♥ ' + compact(post.likes) + "</span>");
      }
      if (post.retweets) {
        chips.push('<span class="rec-chip">RT ' + compact(post.retweets) + "</span>");
      }
      if (post.bookmarks) {
        chips.push('<span class="rec-chip">★ ' + compact(post.bookmarks) + "</span>");
      }
      if (post.notes) {
        chips.push('<span class="rec-chip">노트 ' + compact(post.notes) + "</span>");
      }
      if (post.views && chips.length < 4) {
        chips.push('<span class="rec-chip">조회 ' + compact(post.views) + "</span>");
      }
      if (!chips.length) {
        chips.push('<span class="rec-chip subtle">가중 ' + compact(post.engagement) + "pt</span>");
      }
    } else {
      if (post.media_count > 1) {
        chips.push('<span class="rec-chip rare">연작 ' + post.media_count + "장</span>");
      }
      if (post.tags && post.tags.length) {
        chips.push('<span class="rec-chip subtle">태그 ' + post.tags.length + "개</span>");
      } else {
        chips.push('<span class="rec-chip subtle">' + (post.origin === "metadata" ? "메타 보존" : "아카이브 보존") + "</span>");
      }
    }
    return chips.join("");
  }

  // 소스 편집은 메인 앱의 편집 창(entityModal — 탭 5개)이 담당한다. 이 문서는 독립
  // 문서라 그 DOM 을 물려받지 못하므로, 부팅 딥링크로 넘겨 app.js 가 DB 탭을 열고
  // 편집 창까지 띄우게 한다(`edit=1`). `./` 는 릴레이 서브패스 마운트에서도 같은 배포.
  function sourceEditHref(sourceId) {
    return "./?source=" + encodeURIComponent(String(sourceId)) + "&edit=1";
  }

  function sourceEditLink(sourceId, label, title) {
    return '<a class="btn btn-sm" href="' + esc(sourceEditHref(sourceId)) + '"' +
      ' title="' + esc(title) + '"' +
      " data-source-edit=\"" + esc(String(sourceId)) + '">' + label + "</a>";
  }

  function postCard(post, index, kind) {
    var rank = "";
    if (kind === "popular" && index < 10) {
      rank = '<span class="rec-rank">#' + (index + 1) + "</span>";
    }
    var mediaBadge = post.media_count > 1
      ? '<span class="rec-media-badge">1/' + post.media_count + "장</span>"
      : "";
    var gauge = "";
    if (kind === "popular" && (post.rank_score != null || post.score != null)) {
      var rankValue = post.rank_score != null ? post.rank_score : post.score;
      var pct = Math.max(6, Math.round(Math.max(0, Math.min(1, rankValue)) * 100));
      gauge = '<div class="rec-gauge" title="종합 랭킹 ' + pct + '%"><span style="width:' + pct + '%"></span></div>';
    }
    // Magazine visual rhythm: mix 4:5 portrait and 16:9 landscape frames
    var ratioClass = (index % 5 === 1 || index % 5 === 3) ? "ratio-16-9" : "ratio-4-5";
    var titleText = post.title ? String(post.title).trim() : "";
    var titleHtml = titleText
      ? '<p class="rec-card-title">' + esc(titleText) + "</p>"
      : '<p class="rec-card-title" style="color:var(--text-muted)">' +
        esc((post.uploader_name || post.uploader || "작가") + " · #" + post.post_id) + "</p>";
    var folderPart = post.folder_name ? (" · 📁 " + post.folder_name) : "";
    var mediaPart = post.media_count > 1 ? (" · 미디어 " + post.media_count + "장") : "";

    return '<div class="rec-card-wrap">' +
      '<article class="rec-card ' + ratioClass + '" tabindex="0" role="button" data-post="' + post.id +
      '" aria-label="' + esc((post.uploader_name || post.uploader) + " " + (titleText || post.post_id)) + '">' +
      '<div class="rec-thumb-frame">' +
      rank + mediaBadge +
      '<img class="rec-thumb" loading="lazy" data-media-path="' + esc(post.thumbnail) +
      '" alt="' + esc(post.uploader_name || post.post_id) + '">' +
      "</div>" +
      '<div class="rec-card-body">' +
      '<div class="rec-card-head">' +
      '<span class="rec-name">' + esc(post.uploader_name || post.uploader || "-") + "</span>" +
      siteChip(post.site) +
      "</div>" +
      titleHtml +
      '<span class="rec-sub">' + esc(fmtDate(post.posted_at)) + esc(folderPart) + esc(mediaPart) + "</span>" +
      tagsMarkup(post, 3) +
      '<div class="rec-metrics">' + metricsChips(post, kind) + "</div>" +
      gauge +
      "</div></article></div>";
  }

  function renderHeroSpotlight(data) {
    var box = byId("heroSpotlight");
    if (!box) {
      return;
    }
    var heroPost = (data.popular && data.popular[0]) || (data.recent && data.recent[0]) || null;
    if (!heroPost) {
      box.innerHTML = '<div class="rec-state-box" style="width:100%">' +
        "<h3>표시할 하이라이트 작품이 없습니다</h3>" +
        "<p>선택한 기간 또는 검색 조건에 해당하는 게시물이 없습니다. 필터를 초기화하거나 색인 갱신을 실행해 보세요.</p>" +
        "</div>";
      return;
    }

    var titleText = heroPost.title
      ? String(heroPost.title).trim()
      : (heroPost.uploader_name || heroPost.uploader) + " 대표 아카이브 작품 (#" + heroPost.post_id + ")";
    var heroRank = heroPost.rank_score != null ? heroPost.rank_score : heroPost.score;
    var scorePct = heroRank != null ? Math.round(heroRank * 100) : 100;
    var folderInfo = heroPost.folder_name
      ? "소속 폴더 <strong>" + esc(heroPost.folder_name) + "</strong> · "
      : "";
    var descHtml = folderInfo +
      "작가 <strong>" + esc(heroPost.uploader_name || heroPost.uploader) + "</strong>님의 게시물입니다. " +
      (heroPost.has_engagement
        ? ("가중 반응 점수 <strong>" + compact(heroPost.engagement) + "pt</strong> · 종합 랭킹 상위권을 기록했습니다.")
        : "아카이브에 보존된 최신 미디어 게시물입니다.");

    var statsPills = [];
    if (heroRank != null && heroPost.has_engagement) {
      statsPills.push('<span class="rec-chip hot">종합 랭킹 ' + scorePct + "%</span>");
    }
    if (heroPost.ranking) {
      var rankParts = heroPost.ranking;
      statsPills.push('<span class="rec-chip subtle">반응 ' + Math.round((rankParts.reaction || 0) * 100) + "</span>");
      statsPills.push('<span class="rec-chip subtle">상승 ' + Math.round((rankParts.rising || 0) * 100) + "</span>");
      statsPills.push('<span class="rec-chip subtle">소스 ' + Math.round((rankParts.source_rank || 0) * 100) + "</span>");
      statsPills.push('<span class="rec-chip subtle">희소 ' + Math.round((rankParts.rarity || 0) * 100) + "</span>");
      if (rankParts.return_bonus) {
        statsPills.push('<span class="rec-chip subtle">복귀 ' + Math.round(rankParts.return_bonus * 100) + "</span>");
      }
    }
    if (heroPost.likes) {
      statsPills.push('<span class="rec-chip">♥ ' + compact(heroPost.likes) + "</span>");
    }
    if (heroPost.retweets) {
      statsPills.push('<span class="rec-chip">RT ' + compact(heroPost.retweets) + "</span>");
    }
    if (heroPost.bookmarks) {
      statsPills.push('<span class="rec-chip">★ ' + compact(heroPost.bookmarks) + "</span>");
    }
    if (heroPost.notes) {
      statsPills.push('<span class="rec-chip">노트 ' + compact(heroPost.notes) + "</span>");
    }
    if (heroPost.views) {
      statsPills.push('<span class="rec-chip">조회 ' + compact(heroPost.views) + "</span>");
    }
    statsPills.push('<span class="rec-chip">미디어 ' + (heroPost.media_count || 1) + "장</span>");

    box.innerHTML =
      '<article class="hero-spotlight" tabindex="0" data-post="' + heroPost.id + '">' +
      '<div class="hero-media">' +
      '<img data-media-path="' + esc(heroPost.thumbnail) + '" alt="' + esc(titleText) + '">' +
      '<div class="hero-float-badges">' +
      '<span class="hero-pill-badge">#1 · TODAY\'S SPOTLIGHT</span>' +
      siteChip(heroPost.site) +
      "</div>" +
      "</div>" +
      '<div class="hero-content">' +
      "<div>" +
      '<div class="hero-eyebrow-row">' +
      '<span class="ed-kicker" style="margin:0">FEATURED ARCHIVE PICK · ' + esc(fmtDate(heroPost.posted_at)) + "</span>" +
      "</div>" +
      '<h3 class="hero-title">' + esc(titleText) + "</h3>" +
      '<p class="hero-desc">' + descHtml + "</p>" +
      tagsMarkup(heroPost, 5) +
      "</div>" +
      "<div>" +
      '<div class="hero-stats">' + statsPills.join("") + "</div>" +
      '<div class="hero-actions">' +
      '<button type="button" class="btn btn-sm primary" data-hero-open="' + heroPost.id + '">작품 상세 보기</button>' +
      '<button type="button" class="btn btn-sm" data-filter-uploader="' + esc(heroPost.uploader || heroPost.uploader_name) + '">이 작가만 모아보기</button>' +
      (heroPost.source_id
        ? '<button type="button" class="btn btn-sm" data-reindex-source="' + heroPost.source_id + '">↻ 이 소스 색인</button>' +
          sourceEditLink(heroPost.source_id, "✎ 소스 편집", "메인 앱에서 이 소스 설정을 연다")
        : "") +
      "</div>" +
      "</div>" +
      "</div>" +
      "</article>";
  }

  function heroRankCard(post, rank) {
    var titleText = post.title ? String(post.title).trim() : ("게시물 #" + post.post_id);
    var rankValue = post.rank_score != null ? post.rank_score : post.score;
    return '<article class="hero-rank-card" tabindex="0" role="button" data-post="' + post.id + '">' +
      '<span class="hero-rank-num">#' + rank + '</span>' +
      '<img loading="lazy" data-media-path="' + esc(post.thumbnail) + '" alt="">' +
      '<div class="hero-rank-body">' +
      '<b>' + esc(post.uploader_name || post.uploader || "-") + '</b>' +
      '<span>' + esc(titleText) + '</span>' +
      '<small>' + (rankValue != null ? "랭킹 " + Math.round(rankValue * 100) : "아카이브") + '</small>' +
      '</div></article>';
  }

  function renderHeroRanks(data) {
    var strip = byId("heroRankStrip");
    if (!strip) {
      return;
    }
    var count = Math.max(1, Math.min(12, Number(state.heroCount) || 5));
    var source = (data.popular && data.popular.length) ? data.popular : (data.recent || []);
    var list = source.slice(1, count);
    if (!list.length || count <= 1) {
      strip.innerHTML = "";
      strip.classList.add("hidden");
      return;
    }
    strip.classList.remove("hidden");
    strip.innerHTML = list.map(function (post, index) {
      return heroRankCard(post, index + 2);
    }).join("");
  }

  function collectionMini(post) {
    var titleText = post.title ? String(post.title).trim() : ("게시물 #" + post.post_id);
    return '<article class="collection-card" tabindex="0" role="button" data-post="' + post.id + '">' +
      '<img loading="lazy" data-media-path="' + esc(post.thumbnail) + '" alt="' + esc(titleText) + '">' +
      '<b>' + esc(post.uploader_name || post.uploader || "-") + '</b>' +
      '<span>' + esc(titleText) + '</span></article>';
  }

  function renderCollections(data) {
    var wrap = byId("collectionGroups");
    var meta = byId("collectionsMeta");
    if (!wrap) {
      return;
    }
    var collections = data.collections || {};
    var folders = collections.folders || [];
    var themes = collections.themes || [];
    if (!folders.length && !themes.length) {
      wrap.innerHTML = '<div class="rec-empty">이 기간에 폴더/테마 묶음을 만들 게시물이 없습니다.</div>';
      if (meta) {
        meta.textContent = "0개 묶음";
      }
      return;
    }
    function block(label, groups, theme) {
      if (!groups.length) {
        return "";
      }
      return '<div class="collection-block">' +
        '<div class="collection-block-head"><h3>' + label + '</h3><span>' + groups.length + '개 묶음</span></div>' +
        groups.map(function (group) {
          var title = theme ? ("#" + group.title) : group.title;
          return '<div class="collection-group">' +
            '<div class="collection-group-head"><h4>' + esc(title) + '</h4><span>' + group.count + '건</span></div>' +
            '<div class="collection-strip">' + (group.posts || []).map(collectionMini).join("") + '</div>' +
            '</div>';
        }).join("") + '</div>';
    }
    wrap.innerHTML = block("폴더별 묶음", folders, false) + block("테마별 묶음", themes, true);
    if (meta) {
      meta.textContent = "폴더 " + folders.length + " · 테마 " + themes.length;
    }
  }

  function renderFreshDrops(data) {
    var grid = byId("freshGrid");
    var meta = byId("freshMeta");
    if (!grid) {
      return;
    }
    var drops = data.fresh_drops || [];
    if (meta) {
      meta.textContent = "소스별 최신 수집 " + drops.length + "건";
    }
    if (!drops.length) {
      grid.innerHTML = '<div class="rec-empty">이 기간에 새로 수집된 소스 게시물이 없습니다.</div>';
      return;
    }
    grid.innerHTML = drops.slice(0, 4).map(function (post) {
      var titleText = post.title
        ? String(post.title).trim()
        : "게시물 #" + post.post_id + (post.tags && post.tags.length ? (" · #" + post.tags[0]) : "");
      var badgeLabel = post.media_count > 1 ? ("NEW +" + post.media_count + "장") : "NEW";
      return '<div class="fresh-item" tabindex="0" role="button" data-post="' + post.id + '">' +
        '<img class="fresh-item-thumb" loading="lazy" data-media-path="' + esc(post.thumbnail) + '" alt="">' +
        '<div class="fresh-item-body">' +
        '<div class="fresh-item-top">' +
        '<span class="fresh-item-uploader">' + esc(post.uploader_name || post.uploader) + "</span>" +
        siteChip(post.site) +
        "</div>" +
        '<div class="fresh-item-title">' + esc(titleText) + "</div>" +
        '<div class="fresh-item-meta">' + esc(fmtDate(post.posted_at)) +
        (post.folder_name ? (" · " + esc(post.folder_name)) : "") + "</div>" +
        "</div>" +
        '<span class="fresh-new-badge">' + esc(badgeLabel) + "</span>" +
        "</div>";
    }).join("");
  }

  function uploaderCard(item) {
    var badge = item.is_rare
      ? '<span class="rec-chip rare">희소 업로더</span>'
      : '<span class="rec-chip">업로더</span>';

    var thumbs = Array.isArray(item.recent_thumbs) && item.recent_thumbs.length
      ? item.recent_thumbs.slice(0, 3)
      : (item.thumbnail ? [item.thumbnail] : []);

    var stripCells = [];
    for (var i = 0; i < 3; i += 1) {
      if (thumbs[i]) {
        stripCells.push(
          '<div class="uploader-strip-cell">' +
          '<img loading="lazy" data-media-path="' + esc(thumbs[i]) + '" alt="">' +
          "</div>"
        );
      } else {
        stripCells.push(
          '<div class="uploader-strip-cell uploader-strip-empty"><span>아카이브 대기</span></div>'
        );
      }
    }

    return '<article class="rec-uploader" tabindex="0" role="button" data-uploader="' +
      esc(item.uploader) + '" data-site="' + esc(item.site) +
      '" aria-label="' + esc((item.name || item.uploader) + " 작가 작품 필터링") + '">' +
      '<div class="rec-uploader-top">' +
      '<img class="rec-uploader-avatar" loading="lazy" data-media-path="' + esc(item.thumbnail) + '" alt="">' +
      '<div class="rec-uploader-info">' +
      '<div class="rec-uploader-title-row">' +
      "<strong>" + esc(item.name || item.uploader) + "</strong>" +
      siteChip(item.site) +
      "</div>" +
      '<span class="rec-sub">기간 내 ' + item.posts_in_range + "건 · " +
      esc(fmtGap(item.gap_median_hours)) + "</span>" +
      "</div>" +
      badge +
      "</div>" +
      '<div class="uploader-mini-strip" aria-label="최근 대표작 3장 스트립">' +
      stripCells.join("") +
      "</div>" +
      "</article>";
  }

  function emptyBox(title, desc, showReset) {
    return '<div class="rec-state-box">' +
      "<h3>" + esc(title) + "</h3>" +
      "<p>" + desc + "</p>" +
      '<div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:4px;">' +
      (showReset ? '<button type="button" class="btn btn-sm" data-action="reset-filters">필터 초기화</button>' : "") +
      '<button type="button" class="btn btn-sm primary" data-action="trigger-reindex">⚡ 색인 갱신 실행</button>' +
      "</div></div>";
  }

  function renderPills(data) {
    var daysVal = String(byId("recDays").value || "30");
    var periodWrap = byId("periodPills");
    if (periodWrap) {
      Array.prototype.forEach.call(periodWrap.querySelectorAll(".filter-pill"), function (btn) {
        btn.classList.toggle("active", btn.dataset.days === daysVal);
      });
    }

    var currentSite = byId("recSite").value || "";
    var stats = (data && data.stats) || {};
    var siteCounts = stats.sites || {};
    var sites = (data && data.sites) || Object.keys(siteCounts);

    var select = byId("recSite");
    var options = ['<option value="">전체 사이트</option>'];
    sites.forEach(function (site) {
      options.push('<option value="' + esc(site) + '">' + esc(site) + "</option>");
    });
    select.innerHTML = options.join("");
    select.value = currentSite;

    var sitePills = byId("sitePills");
    if (sitePills) {
      var totalWindow = stats.window_posts != null ? stats.window_posts : "";
      var pillHtml = [
        '<button type="button" class="filter-pill ' + (currentSite === "" ? "active" : "") +
        '" data-site="">전체 사이트' + (totalWindow !== "" ? " (" + totalWindow + ")" : "") + "</button>"
      ];
      sites.forEach(function (site) {
        var count = siteCounts[site];
        var isActive = currentSite === site ? "active" : "";
        pillHtml.push(
          '<button type="button" class="filter-pill ' + isActive + '" data-site="' + esc(site) + '">' +
          pillSiteIcon(site) +
          esc(site) + (count != null ? " (" + count + ")" : "") +
          "</button>"
        );
      });
      sitePills.innerHTML = pillHtml.join("");
    }

    // Active filter banner
    var queryVal = (byId("recQuery").value || "").trim();
    var clearBtn = byId("recQueryClear");
    if (clearBtn) {
      clearBtn.classList.toggle("hidden", !queryVal);
    }
    var activeBar = byId("activeFilterBar");
    var activeText = byId("activeFilterText");
    if (activeBar && activeText) {
      var parts = [];
      if (currentSite) {
        parts.push("사이트: " + currentSite);
      }
      if (queryVal) {
        parts.push("검색어: \"" + queryVal + "\"");
      }
      if (byId("recSensitive").checked) {
        parts.push("민감 포함");
      }
      if (parts.length) {
        activeText.textContent = "활성 필터 — " + parts.join(" · ");
        activeBar.classList.remove("hidden");
      } else {
        activeBar.classList.add("hidden");
      }
    }
  }

  function renderCoverageAndKpi(data) {
    var stats = (data && data.stats) || {};
    var indexedTotal = stats.indexed_posts || 0;
    var windowPosts = stats.window_posts || 0;
    var withEng = stats.window_with_engagement || 0;
    var sourcesCount = stats.indexed_sources || 0;
    var rate = windowPosts > 0 ? Math.round((withEng / windowPosts) * 1000) / 10 : 0;

    if (byId("kpiIndexedTotal")) {
      byId("kpiIndexedTotal").textContent = compact(indexedTotal) + "건";
    }
    if (byId("kpiWindowPosts")) {
      byId("kpiWindowPosts").textContent = compact(windowPosts) + "건";
    }
    if (byId("kpiCoverageRate")) {
      byId("kpiCoverageRate").textContent = rate + "%";
    }
    if (byId("kpiSourcesCount")) {
      byId("kpiSourcesCount").textContent = sourcesCount + "개";
    }

    var covText = byId("coverageText");
    var covBadge = byId("coverageBadge");
    if (covText) {
      covText.innerHTML =
        "현재 조회 기간 내 게시물 <strong>" + windowPosts + "건</strong> 중 반응 지표(좋아요·RT·북마크) 보유분은 " +
        "<strong>" + withEng + "건(" + rate + "%)</strong>입니다. " +
        "반응 지표가 없는 사이트·게시물은 <strong>작품 제목·태그·희소 주기</strong>를 기반으로 보완 큐레이션됩니다.";
    }
    if (covBadge) {
      covBadge.textContent = "COVERAGE " + rate + "%";
    }
  }

  function showSkeletons() {
    var skelCards = [1, 2, 3, 4, 5, 6].map(function () {
      return '<div class="skeleton-pulse"></div>';
    }).join("");
    if (byId("heroSpotlight") && !state.data) {
      byId("heroSpotlight").innerHTML = '<div class="skeleton-pulse" style="width:100%;min-height:300px;"></div>';
    }
    if (byId("popularGrid") && !state.data) {
      byId("popularGrid").innerHTML = skelCards;
    }
    if (byId("rareGrid") && !state.data) {
      byId("rareGrid").innerHTML = [1, 2, 3].map(function () {
        return '<div class="skeleton-pulse" style="min-height:170px;"></div>';
      }).join("");
    }
    if (byId("recentGrid") && !state.data) {
      byId("recentGrid").innerHTML = skelCards;
    }
  }

  function render() {
    var data = state.data;
    if (!data) {
      return;
    }
    var stats = data.stats || {};
    var hasFilter = Boolean(byId("recSite").value || (byId("recQuery").value || "").trim());

    renderPills(data);
    renderCoverageAndKpi(data);
    renderHeroSpotlight(data);
    renderHeroRanks(data);
    renderFreshDrops(data);
    renderCollections(data);

    byId("recentMeta").textContent = (data.recent || []).length + "건 표시 · 최신 업로드 순";
    byId("popularMeta").textContent = (data.popular || []).length + "건 표시 · 반응·상승·소스·희소·복귀 종합";
    byId("rareMeta").textContent = (data.rare_uploaders || []).length + "명 선정 · 희소 주기 & 최근작 3장 스트립";

    byId("recentGrid").innerHTML = (data.recent || []).length
      ? data.recent.map(function (post, index) {
          return postCard(post, index, "recent");
        }).join("")
      : emptyBox(
          "조건에 맞는 최신 게시물이 없습니다",
          "선택한 기간이나 검색 조건에 색인된 게시물이 없습니다. <b>색인 갱신</b>을 실행하거나 필터를 초기화해 보세요.",
          hasFilter
        );

    byId("popularGrid").innerHTML = (data.popular || []).length
      ? data.popular.map(function (post, index) {
          return postCard(post, index, "popular");
        }).join("")
      : emptyBox(
          "반응 지표(좋아요·RT·북마크)가 있는 게시물이 없습니다",
          "이 기간(" + (stats.window_posts || 0) + "건 중 지표 보유 " +
          (stats.window_with_engagement || 0) + "건)에는 반응 메타데이터가 포함된 게시물이 없습니다. 아래 최신 타임라인이나 희소 업로더 섹션을 확인해 보세요.",
          hasFilter
        );

    byId("rareGrid").innerHTML = (data.rare_uploaders || []).length
      ? data.rare_uploaders.map(uploaderCard).join("")
      : emptyBox(
          "조건에 맞는 희소 업로더가 없습니다",
          "이 기간에 활동한 희소 업로더 정보가 없습니다.",
          hasFilter
        );

    var rangeLabel = data.days > 0 ? "최근 " + data.days + "일" : "전체 기간";
    byId("recStatus").textContent =
      rangeLabel + " · 색인 " + (stats.indexed_posts || 0) + "건 (기간 내 " +
      (stats.window_posts || 0) + "건 · 지표 보유 " + (stats.window_with_engagement || 0) +
      "건) · 소스 " + (stats.indexed_sources || 0) + "개" +
      (stats.last_indexed_at ? " · 마지막 색인 " + fmtDate(stats.last_indexed_at) : "");

    bindMissingMedia(document);
    hydrateMedia(document);
  }

  // ------------------------------------------------------------------- modal
  function findPostById(postId) {
    var data = state.data || {};
    var pool = (data.popular || []).concat(data.recent || []).concat(data.fresh_drops || []);
    var collectionGroups = ((data.collections || {}).folders || []).concat((data.collections || {}).themes || []);
    collectionGroups.forEach(function (group) {
      pool = pool.concat(group.posts || []);
    });
    for (var i = 0; i < pool.length; i += 1) {
      if (String(pool[i].id) === String(postId)) {
        return pool[i];
      }
    }
    var rare = data.rare_uploaders || [];
    for (var j = 0; j < rare.length; j += 1) {
      if (rare[j].best && String(rare[j].best.id) === String(postId)) {
        return rare[j].best;
      }
      var recents = rare[j].recent_posts || [];
      for (var k = 0; k < recents.length; k += 1) {
        if (String(recents[k].id) === String(postId)) {
          return recents[k];
        }
      }
    }
    return null;
  }

  // --- 모달 미디어 넘겨보기 --------------------------------------------------
  // 여러 장인 게시물은 한 장만 보여주면 나머지를 볼 방법이 없다. 목록은 서버가 파일명으로
  // 다시 묶어 주고(/api/posts/{id}/media), 도착 전에는 대표 썸네일 한 장만 보인다.
  function ensureModalMediaNav() {
    var box = document.querySelector("#recModal .rec-modal-media");
    if (!box) {
      return null;
    }
    if (!byId("recModalPrev")) {
      box.insertAdjacentHTML(
        "beforeend",
        '<button class="rec-modal-nav is-prev" id="recModalPrev" type="button"' +
          ' data-modal-media="-1" aria-label="이전 이미지">‹</button>' +
          '<button class="rec-modal-nav is-next" id="recModalNext" type="button"' +
          ' data-modal-media="1" aria-label="다음 이미지">›</button>' +
          '<span class="rec-modal-pos" id="recModalPos" aria-live="polite"></span>'
      );
    }
    return box;
  }

  function paintModalMedia() {
    var media = state.modalMedia;
    var img = byId("recModalImage");
    if (!media || !img || !media.items.length) {
      return;
    }
    var total = media.items.length;
    media.index = Math.min(Math.max(media.index, 0), total - 1);
    var item = media.items[media.index];
    // 원격에서는 원본(full=1) 대신 축소본을 쓴다 — 대역폭과 E2E 봉투 크기(6MB) 한계.
    var path = item.url + (mediaNeedsAuth() ? "" : "?full=1");
    img.classList.remove("is-missing");
    img.dataset.mediaPath = path;
    img.alt = item.name || "";
    if (window.API && window.API.attachImage) {
      window.API.attachImage(img, path);
    } else {
      img.src = path;
    }
    bindMissingMedia(byId("recModal"));
    var box = ensureModalMediaNav();
    if (box) {
      box.classList.toggle("has-nav", total > 1);
    }
    var pos = byId("recModalPos");
    if (pos) {
      pos.textContent = total > 1 ? media.index + 1 + " / " + total : "";
    }
  }

  function stepModalMedia(delta) {
    var media = state.modalMedia;
    if (!media || media.items.length < 2 || !delta) {
      return;
    }
    media.index = (media.index + delta + media.items.length) % media.items.length;
    paintModalMedia();
  }

  function loadModalMedia(post) {
    if (!state.modalMedia) {
      return;
    }
    var token = {};
    state.modalMedia.token = token;
    request("/api/posts/" + encodeURIComponent(post.id) + "/media")
      .then(function (data) {
        var items = ((data && data.items) || []).map(function (entry) {
          return { url: entry.url, name: entry.name || "" };
        });
        // 그 사이 다른 게시물을 열었으면 늦게 온 목록은 버린다.
        if (!items.length || !state.modalMedia || state.modalMedia.token !== token) {
          return;
        }
        state.modalMedia.items = items;
        state.modalMedia.index = 0;
        paintModalMedia();
      })
      .catch(function () {
        /* 목록을 못 받으면 대표 썸네일 한 장으로 남는다 */
      });
  }

  function openModal(postId) {
    var post = findPostById(postId);
    if (!post) {
      return;
    }
    var modalImg = byId("recModalImage");
    modalImg.classList.remove("is-missing");
    modalImg.alt = post.uploader_name || post.post_id;
    state.modalMedia = {
      items: [{ url: post.thumbnail, name: post.uploader_name || post.post_id || "" }],
      index: 0
    };
    paintModalMedia();
    if ((post.media_count || 0) > 1) {
      loadModalMedia(post);
    }

    var rows = [
      ["업로더", (post.uploader_name || post.uploader || "-") +
        (post.uploader && post.uploader !== post.uploader_name ? " (" + post.uploader + ")" : "")],
      ["사이트", post.site || "-"],
      ["소속 폴더", post.folder_name || "기본 루트"],
      ["게시 시각", fmtDate(post.posted_at)],
      ["게시물 ID", post.post_id || "-"],
      ["미디어 수", (post.media_count || 1) + "개 파일"],
      ["좋아요 / RT", post.has_engagement ? ("♥ " + compact(post.likes) + " · RT " + compact(post.retweets)) : "미수집"],
      ["북마크 / 조회", post.has_engagement ? ("★ " + compact(post.bookmarks) + " · 조회 " + compact(post.views)) : "미수집"],
      ["노트(텀블러)", post.notes ? compact(post.notes) + "개 (좋아요+리블로그 합계)" : "-"],
      ["가중 반응 점수", post.has_engagement
        ? (compact(post.engagement) + " pt" + (post.score != null ? " (백분위 " + Math.round(post.score * 100) + "%)" : ""))
        : "-"],
      ["메타 출처", post.origin === "metadata" ? "gallery-dl .metadata JSON" : "파일명 / mtime 파싱"]
    ];

    var body = '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding-right:32px;">' +
      siteChip(post.site) +
      '<span class="muted" style="font-size:11px;">ID #' + esc(post.id) + "</span></div>";

    body += '<h3 id="recModalTitle">' + esc(post.uploader_name || post.uploader || "게시물") + "</h3>";
    if (post.title) {
      body += '<p class="rec-modal-title-sub">' + esc(String(post.title).slice(0, 400)) + "</p>";
    }

    body += '<div class="rec-kv-grid">';
    rows.forEach(function (pair) {
      body += "<b>" + esc(pair[0]) + "</b><span>" + esc(pair[1]) + "</span>";
    });
    body += "</div>";

    if (post.tags && post.tags.length) {
      body += "<div><b style=\"font-size:11px;color:var(--text-muted);display:block;margin-bottom:4px;\">태그 (클릭 시 검색)</b>" +
        tagsMarkup(post, 18) + "</div>";
    }

    body += '<div class="rec-modal-actions">';
    if (post.source_id) {
      body += '<button type="button" class="btn btn-sm primary" data-collect-source="' + post.source_id + '">⚡ 이 소스 즉시 수집</button>';
      body += '<button type="button" class="btn btn-sm" data-reindex-source="' + post.source_id + '">↻ 이 소스 색인 갱신</button>';
      body += sourceEditLink(post.source_id, "✎ 소스 편집", "메인 앱에서 이 소스 설정을 연다");
    }
    body += '<button type="button" class="btn btn-sm" data-filter-uploader="' + esc(post.uploader || post.uploader_name) + '">🔍 이 작가만 보기</button>';
    var postUrl = safeUrl(post.url);
    if (postUrl) {
      body += '<a class="btn btn-sm rec-link" href="' + esc(postUrl) +
        '" target="_blank" rel="noopener noreferrer">원문 열기 ↗</a>';
    }
    body += "</div>";

    byId("recModalBody").innerHTML = body;
    byId("recModal").classList.remove("hidden");
  }

  function closeModal() {
    byId("recModal").classList.add("hidden");
    byId("recModalImage").src = "";
    state.modalMedia = null;
    var box = document.querySelector("#recModal .rec-modal-media");
    if (box) {
      box.classList.remove("has-nav");
    }
  }

  // -------------------------------------------------------------------- load
  function load() {
    var days = byId("recDays").value;
    var site = byId("recSite").value;
    var query = byId("recQuery").value.trim();
    var params = ["days=" + encodeURIComponent(days), "limit=48"];
    if (site) {
      params.push("site=" + encodeURIComponent(site));
    }
    if (query) {
      params.push("q=" + encodeURIComponent(query));
    }
    // 체크 상태를 항상 보낸다 — 생략하면 서버 기본값(recommendIncludeSensitive)이 적용돼
    // 화면에서 끈 것과 다른 목록이 나온다. 끈 상태는 성인 표시와 explicit 등급을 함께 뺀다.
    params.push(byId("recSensitive").checked ? "include_sensitive=1" : "include_sensitive=0");
    state.loading = true;
    byId("recStatus").textContent = "색인 데이터를 불러오는 중…";
    showSkeletons();

    return request("/api/recommendations?" + params.join("&"))
      .then(function (raw) {
        state.loading = false;
        state.data = normalizePayload(raw);
        render();
      })
      .catch(function (error) {
        state.loading = false;
        var msg = error.message || "불러오기 실패";
        byId("recStatus").textContent = "오류: " + msg;
        if (byId("popularGrid")) {
          byId("popularGrid").innerHTML =
            '<div class="rec-state-box error">' +
            "<h3>추천 데이터를 불러오지 못했습니다</h3>" +
            "<p>" + esc(msg) + "</p>" +
            '<button type="button" class="btn btn-sm primary" data-action="retry-load">↻ 다시 시도</button>' +
            "</div>";
        }
      });
  }

  function reindex(sourceId) {
    var button = byId("recIndex");
    if (button) {
      button.disabled = true;
    }
    byId("recStatus").textContent = sourceId
      ? ("소스 #" + sourceId + " 색인 갱신 중…")
      : "전체 소스 색인 갱신 중… (파일 수에 따라 시간이 걸립니다)";
    var body = sourceId ? { source_id: Number(sourceId) } : {};
    return request("/api/recommendations/refresh", { method: "POST", body: body })
      .then(function (result) {
        var summary = (result && result.result) || {};
        byId("recStatus").textContent =
          "색인 완료 · 신규 " + (summary.created || 0) + " / 갱신 " + (summary.updated || 0);
        return load();
      })
      .catch(function (error) {
        byId("recStatus").textContent = error.message || "색인 실패";
      })
      .finally(function () {
        if (button) {
          button.disabled = false;
        }
      });
  }

  function triggerSourceCollect(sourceId, btnEl) {
    if (!sourceId) {
      return;
    }
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "수집 요청 중…";
    }
    request("/api/sources/download", { method: "POST", body: { source_id: Number(sourceId) } })
      .then(function () {
        if (btnEl) {
          btnEl.textContent = "✓ 수집 큐 등록됨";
        }
        byId("recStatus").textContent = "소스 #" + sourceId + " 수집 요청이 등록되었습니다.";
      })
      .catch(function (error) {
        if (btnEl) {
          btnEl.disabled = false;
          btnEl.textContent = "⚡ 이 소스 즉시 수집";
        }
        byId("recStatus").textContent = "수집 요청 실패: " + (error.message || "");
      });
  }

  function resetFilters() {
    byId("recSite").value = "";
    byId("recQuery").value = "";
    byId("recSensitive").checked = false;
    load();
  }

  function applyUploaderFilter(uploaderKeyOrName) {
    if (!uploaderKeyOrName) {
      return;
    }
    closeModal();
    byId("recQuery").value = uploaderKeyOrName;
    load().then(function () {
      var recentSec = byId("secRecent");
      if (recentSec && recentSec.scrollIntoView) {
        recentSec.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  }

  function setupHeroCount() {
    var input = byId("heroCount");
    var saved = 0;
    try {
      saved = parseInt(window.localStorage.getItem("recHeroCount") || "0", 10) || 0;
    } catch (error) {
      saved = 0;
    }
    state.heroCount = Math.max(1, Math.min(12, saved || 5));
    if (!input) {
      return;
    }
    input.value = String(state.heroCount);
    function update() {
      var value = parseInt(input.value, 10) || 5;
      state.heroCount = Math.max(1, Math.min(12, value));
      input.value = String(state.heroCount);
      try {
        window.localStorage.setItem("recHeroCount", String(state.heroCount));
      } catch (error) {
        /* storage unavailable */
      }
      if (state.data) {
        renderHeroRanks(state.data);
      }
    }
    input.addEventListener("change", update);
    input.addEventListener("input", function () {
      var value = parseInt(input.value, 10);
      if (value >= 1 && value <= 12) {
        update();
      }
    });
  }

  // 스크롤하면 상단 마스트헤드를 접어 고정 헤더가 차지하는 넓이를 줄인다.
  // 내릴 때 84px, 올릴 때 24px 로 임계값을 나눠 경계에서 깜빡이지 않게 한다.
  var HEADER_COMPACT_AT = 84;
  var HEADER_EXPAND_AT = 24;
  // 헤더 높이 전환이 끝날 때까지의 여유(max-height 전환 180ms + 프레임 여유).
  var HEADER_SETTLE_MS = 260;
  // 접힌 헤더에 마우스를 올리거나 손가락으로 만지면 접었던 줄을 원래 순서대로 도로
  // 펼쳐 보여준다. 펼치면 필터 칩이 그만큼 내려가므로, 칩(도구막대) 위에서 시작한
  // 포인터·터치로는 펼치지 않는다 — 누르려던 칩이 손가락 밑에서 빠지고 클릭이
  // 마스트헤드 버튼으로 새기 때문이다. 손을 뗀 뒤에는 HEADER_PEEK_MS 뒤에 다시 접힌다.
  var HEADER_PEEK_MS = 1600;

  function recHeader() {
    return document.querySelector(".rec-header");
  }

  function setPeek(on, holdMs) {
    if (state.peekTimer) {
      window.clearTimeout(state.peekTimer);
      state.peekTimer = null;
    }
    var header = recHeader();
    if (!header) {
      return;
    }
    if (!on || !state.compact) {
      state.peek = false;
      header.classList.remove("is-peek");
      return;
    }
    if (!state.peek) {
      state.peek = true;
      header.classList.add("is-peek");
    }
    if (holdMs) {
      state.peekTimer = window.setTimeout(function () {
        state.peekTimer = null;
        setPeek(false);
      }, holdMs);
    }
  }

  // 헤더 높이가 바뀌는 동안 스크롤 앵커링을 끈다(frontend/css/recommend.css 의
  // body.rec-no-anchor). 앵커링이 줄어든/늘어난 높이만큼 scrollY 를 보정하는데, 그
  // 값이 접힘 임계값(84px)을 넘나들어 접힘과 펼침이 왕복하며 덜덜 떨렸다.
  function holdAnchor() {
    var body = document.body;
    if (!body) {
      return;
    }
    body.classList.add("rec-no-anchor");
    if (state.anchorTimer) {
      window.clearTimeout(state.anchorTimer);
    }
    state.anchorTimer = window.setTimeout(function () {
      state.anchorTimer = null;
      body.classList.remove("rec-no-anchor");
    }, HEADER_SETTLE_MS);
  }

  function setCompact(compact) {
    if (state.compact === compact) {
      return;
    }
    state.compact = compact;
    var header = recHeader();
    if (header) {
      header.classList.toggle("is-compact", compact);
    }
    if (!compact) {
      // 다시 펼쳐졌으면 peek 은 뜻이 없다(클래스가 남으면 다음 접힘에서 되살아난다).
      setPeek(false);
    }
    holdAnchor();
  }

  function setupCompactHeader() {
    if (state.compactBound) {
      return;
    }
    function sync() {
      var top = window.scrollY || window.pageYOffset || 0;
      if (top > HEADER_COMPACT_AT) {
        setCompact(true);
      } else if (top < HEADER_EXPAND_AT) {
        setCompact(false);
      }
    }
    var header = recHeader();
    if (header) {
      // 도구막대(필터 칩) 위인지 판정한다.
      function overControls(target) {
        return !!(target && target.closest && target.closest(".rec-controls"));
      }
      // 마우스는 칩이 아닌 헤더 영역에 올리면 펼치고, 헤더를 벗어나면 접는다.
      // 일단 펼친 뒤에는 칩 위로 내려가도 접지 않는다(칩을 고르러 가는 중이다).
      header.addEventListener("pointermove", function (event) {
        if (event.pointerType !== "mouse" || !state.compact) {
          return;
        }
        if (!overControls(event.target)) {
          setPeek(true);
        }
      });
      header.addEventListener("pointerleave", function (event) {
        if (event.pointerType === "mouse") {
          setPeek(false);
        }
      });
      // 터치는 만지는 동안 펼치고, 뗀 뒤 잠시 둔다. 다만 칩에서 시작한 터치는
      // 펼치지 않는다 — 펼치면 칩이 내려가 그 탭이 사라진다(두 번 눌러야 반응).
      var peekTouchFromControls = false;
      header.addEventListener("touchstart", function (event) {
        peekTouchFromControls = overControls(event.target);
        if (!peekTouchFromControls) {
          setPeek(true);
        }
      }, { passive: true });
      header.addEventListener("touchend", function () {
        if (peekTouchFromControls) {
          peekTouchFromControls = false;
          return;
        }
        setPeek(true, HEADER_PEEK_MS);
      }, { passive: true });
      header.addEventListener("touchcancel", function () {
        peekTouchFromControls = false;
        setPeek(false);
      }, { passive: true });
      // 사용자가 실제로 넘길 때만 펼침을 접는다. scroll 이벤트로 판정하면 안 된다 —
      // 헤더가 펼쳐질 때 스크롤 앵커링이 scrollY 를 보정해 스크롤이 발생하고,
      // 그걸 사용자 스크롤로 읽으면 펼치자마자 접혀 깜빡인다.
      window.addEventListener("wheel", function () {
        setPeek(false);
      }, { passive: true });
      window.addEventListener("touchmove", function () {
        setPeek(false);
      }, { passive: true });
    }
    window.addEventListener("scroll", sync, { passive: true });
    state.compactBound = true;
    sync();
  }

  function setupSectionSpy() {
    if (state.scrollSpyBound) {
      return;
    }
    var title = byId("recSpyTitle");
    var meta = byId("recSpyMeta");
    var pageTitle = byId("recPageTitle");
    if (!title || !meta) {
      return;
    }
    var sections = [
      ["heroSection", "freshMeta"],
      ["secPopular", "popularMeta"],
      ["secRare", "rareMeta"],
      ["secCollections", "collectionsMeta"],
      ["secRecent", "recentMeta"]
    ].map(function (entry) {
      var section = byId(entry[0]);
      var metaEl = byId(entry[1]);
      var heading = section ? section.querySelector("h2") : null;
      return section && heading ? {
        section: section,
        title: heading.textContent.trim(),
        meta: metaEl
      } : null;
    }).filter(Boolean);
    if (!sections.length) {
      return;
    }
    var frame = null;
    function update() {
      frame = null;
      // 헤더 높이는 접힘 상태에 따라 달라진다(데스크톱 279px ↔ 약 111px). 고정값을
      // 쓰면 접힌 뒤에도 다음 섹션을 미리 잡아 표시등 제목이 앞서 바뀐다.
      var header = recHeader();
      var headerHeight = header ? header.offsetHeight : 200;
      var offset = (window.scrollY || window.pageYOffset || 0) + headerHeight + 28;
      var active = null;
      for (var i = 0; i < sections.length; i += 1) {
        if (sections[i].section.offsetTop <= offset) {
          active = sections[i];
        }
      }
      if (!active) {
        title.textContent = "오늘의 아카이브 큐레이션";
        if (pageTitle) {
          pageTitle.textContent = "오늘의 아카이브 큐레이션";
        }
        meta.textContent = "아카이브 큐레이션 · 추천";
        return;
      }
      title.textContent = active.title;
      if (pageTitle) {
        pageTitle.textContent = active.title;
      }
      meta.textContent = active.meta ? (active.meta.textContent || "") : "";
    }
    window.addEventListener("scroll", function () {
      if (!frame) {
        frame = window.requestAnimationFrame(update);
      }
    }, { passive: true });
    state.scrollSpyBound = true;
    update();
  }

  function bind() {
    setupHeroCount();
    setupSectionSpy();
    setupCompactHeader();
    // 인증 썸네일(objectURL)은 브라우저 캐시에 남지 않으므로 페이지를 떠날 때 해제한다.
    window.addEventListener("pagehide", releaseMedia);
    byId("recDays").addEventListener("change", load);
    byId("recSite").addEventListener("change", load);
    byId("recSensitive").addEventListener("change", load);
    byId("recReload").addEventListener("click", load);
    byId("recIndex").addEventListener("click", function () {
      reindex();
    });

    byId("recQuery").addEventListener("input", function () {
      var clearBtn = byId("recQueryClear");
      if (clearBtn) {
        clearBtn.classList.toggle("hidden", !byId("recQuery").value.trim());
      }
      if (state.timer) {
        window.clearTimeout(state.timer);
      }
      state.timer = window.setTimeout(load, 320);
    });

    if (byId("recQueryClear")) {
      byId("recQueryClear").addEventListener("click", function () {
        byId("recQuery").value = "";
        byId("recQueryClear").classList.add("hidden");
        load();
      });
    }

    if (byId("btnResetFilters")) {
      byId("btnResetFilters").addEventListener("click", resetFilters);
    }

    if (byId("btnToggleWorkbench")) {
      byId("btnToggleWorkbench").addEventListener("click", function () {
        state.workbenchOpen = !state.workbenchOpen;
        var drawer = byId("workbenchDrawer");
        if (drawer) {
          drawer.classList.toggle("hidden", !state.workbenchOpen);
        }
        byId("btnToggleWorkbench").setAttribute("aria-expanded", state.workbenchOpen ? "true" : "false");
      });
    }

    if (byId("wbBtnReindexAll")) {
      byId("wbBtnReindexAll").addEventListener("click", function () {
        reindex();
      });
    }

    document.addEventListener("click", function (event) {
      var target = event.target;
      if (!target || !target.closest) {
        return;
      }

      // Period pill click
      var periodPill = target.closest("#periodPills .filter-pill[data-days]");
      if (periodPill) {
        byId("recDays").value = periodPill.dataset.days;
        load();
        return;
      }

      // Site pill click
      var sitePill = target.closest("#sitePills .filter-pill[data-site]");
      if (sitePill) {
        byId("recSite").value = sitePill.dataset.site || "";
        load();
        return;
      }

      // C Workbench preset click
      var presetBtn = target.closest(".filter-pill[data-preset]");
      if (presetBtn) {
        var preset = presetBtn.dataset.preset;
        if (preset === "all") {
          resetFilters();
        } else {
          byId("recSite").value = preset;
          load();
        }
        return;
      }

      // Tag pill click -> filter by tag
      var tagPill = target.closest(".rec-tag-pill[data-tag]");
      if (tagPill) {
        event.stopPropagation();
        closeModal();
        byId("recQuery").value = tagPill.dataset.tag || "";
        load();
        return;
      }

      // Action buttons (reset / retry / reindex / collect / filter-uploader)
      var actionBtn = target.closest("[data-action]");
      if (actionBtn) {
        var act = actionBtn.dataset.action;
        if (act === "reset-filters") {
          resetFilters();
        } else if (act === "trigger-reindex") {
          reindex();
        } else if (act === "retry-load") {
          load();
        }
        return;
      }

      var filterAuthorBtn = target.closest("[data-filter-uploader]");
      if (filterAuthorBtn) {
        event.stopPropagation();
        applyUploaderFilter(filterAuthorBtn.dataset.filterUploader);
        return;
      }

      var reindexSrcBtn = target.closest("[data-reindex-source]");
      if (reindexSrcBtn) {
        event.stopPropagation();
        reindex(reindexSrcBtn.dataset.reindexSource);
        return;
      }

      var collectSrcBtn = target.closest("[data-collect-source]");
      if (collectSrcBtn) {
        event.stopPropagation();
        triggerSourceCollect(collectSrcBtn.dataset.collectSource, collectSrcBtn);
        return;
      }

      var heroOpenBtn = target.closest("[data-hero-open]");
      if (heroOpenBtn) {
        event.stopPropagation();
        openModal(heroOpenBtn.dataset.heroOpen);
        return;
      }

      var mediaStep = target.closest("[data-modal-media]");
      if (mediaStep) {
        event.stopPropagation();
        stepModalMedia(Number(mediaStep.dataset.modalMedia) || 0);
        return;
      }

      var card = target.closest(
        ".rec-card, .fresh-item, .hero-spotlight, .hero-rank-card, .collection-card"
      );
      if (card && card.dataset.post) {
        openModal(card.dataset.post);
        return;
      }

      var uploader = target.closest(".rec-uploader");
      if (uploader) {
        applyUploaderFilter(uploader.dataset.uploader || "");
        return;
      }

      if (target === byId("recModal")) {
        closeModal();
      }
    });

    byId("recModalClose").addEventListener("click", closeModal);

    // Keyboard accessibility: Enter / Space on cards, Escape on modal
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeModal();
        return;
      }
      // 모달이 열려 있으면 좌우 키로 게시물의 미디어를 넘긴다.
      if (
        (event.key === "ArrowLeft" || event.key === "ArrowRight") &&
        !byId("recModal").classList.contains("hidden")
      ) {
        event.preventDefault();
        stepModalMedia(event.key === "ArrowLeft" ? -1 : 1);
        return;
      }
      if (event.key === "Enter" || event.key === " ") {
        var active = document.activeElement;
        if (!active || !active.classList) {
          return;
        }
        if (
          active.classList.contains("rec-card") ||
          active.classList.contains("fresh-item") ||
          active.classList.contains("hero-spotlight") ||
          active.classList.contains("hero-rank-card") ||
          active.classList.contains("collection-card")
        ) {
          event.preventDefault();
          openModal(active.dataset.post);
        } else if (active.classList.contains("rec-uploader")) {
          event.preventDefault();
          applyUploaderFilter(active.dataset.uploader || "");
        }
      }
    });
  }

  bind();
  load();
})(window, document);
