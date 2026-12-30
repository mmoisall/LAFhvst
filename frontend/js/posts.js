(function (window, document) {
  "use strict";

  // 글 본문·댓글 뷰어. 수집기가 남기는 `.metadata/posts/<갤러리>-<번호>.json` 을
  // 서버(`/api/post-records`)가 읽어 주고, 이 화면은 목록·상세만 그린다.
  // 목록은 게시일 최신순이고 검색어는 제목·본문·작성자·댓글을 훑는다.

  var PAGE = 50;
  // 디시 첨부는 이미지와 동영상이 섞인다. 동영상을 <img> 로 그리면 엑박이 된다.
  var VIDEO_EXT = /\.(mp4|webm|mov|m4v)$/i;

  var state = {
    sourceId: "",
    query: "",
    items: [],
    total: 0,
    offset: 0,
    sources: [],
    selected: null,
    // 불러온 상세 기록. 라이트박스에 게시물 메타(사이트·작성자·게시일·원문)를 넘기려면
    // 선택 키만으로는 부족해서 마지막 응답을 들고 있는다.
    detail: null,
    timer: null,
    busy: false,
    loaded: false
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Only http(s) links become anchors — a record's post_url is external data.
  function safeUrl(value) {
    var url = String(value || "").trim();
    return /^https?:\/\//i.test(url) ? url : "";
  }

  function toast(message, type) {
    if (window.Toast) {
      window.Toast.show(message, type);
    }
  }

  // 기록은 `2026-12-13T07:31:11` 형태다. 시간대 없는 로컬 시각이라 Date 로 파싱하지 않고
  // 문자열을 그대로 잘라 쓴다(파싱하면 실행 환경에 따라 하루씩 밀린다).
  function fmtDate(value) {
    var text = String(value || "");
    if (text.length < 16) {
      return text || "-";
    }
    return text.slice(0, 10) + " " + text.slice(11, 16);
  }

  // 목록은 작성자명을 문자열(`author`)로 주지만 상세는 `{name, id, ip}` 객체로 준다.
  function authorLabel(item) {
    var author = item && item.author;
    if (author && typeof author === "object") {
      return author.name || author.id || "익명";
    }
    return author || (item && item.author_id) || "익명";
  }

  // 확대 뷰에 넘길 게시물 메타. db.js 의 MediaLightbox 는 항목마다 이 키들을 읽어
  // 하단 바(사이트·작성자·게시일·원문 링크)를 그린다.
  function mediaMeta(post) {
    if (!post) {
      return { site: "", uploader: "", when: "", postUrl: "", sourceId: null };
    }
    var author = post.author;
    var uploader = author && typeof author === "object"
      ? authorLabel(post)
      : (author || post.uploader || "");
    var when = post.posted_at || post.date || "";
    return {
      site: post.site || "",
      uploader: String(uploader || ""),
      when: when ? fmtDate(when) : "",
      postUrl: safeUrl(post.post_url || post.url),
      sourceId: post.source_id || null
    };
  }

  function commentAuthor(comment) {
    var nick = String(comment.nick || "").trim();
    if (nick) {
      return nick;
    }
    var uid = String(comment.uid || "").trim();
    if (uid) {
      return uid;
    }
    var ip = String(comment.ip || "").trim();
    return ip ? ip + " (IP)" : "익명";
  }

  function commentText(comment) {
    var text = String(comment.text || "").trim();
    if (text) {
      return text;
    }
    if (comment.deleted) {
      return "(삭제된 댓글)";
    }
    if (comment.dccon) {
      return "(디시콘)";
    }
    return "(내용 없음)";
  }

  function renderSourceOptions() {
    var select = byId("postsSourceSelect");
    if (!select) {
      return;
    }
    var options = ['<option value="">전체 아이템</option>'];
    state.sources.forEach(function (source) {
      options.push(
        '<option value="' + esc(source.source_id) + '">' +
        esc(source.source_name || source.site) + " (" + esc(source.count) + ")</option>"
      );
    });
    select.innerHTML = options.join("");
    select.value = state.sourceId ? String(state.sourceId) : "";
  }

  function renderCount() {
    var node = byId("postsCount");
    if (!node) {
      return;
    }
    if (!state.total) {
      node.textContent = "";
      return;
    }
    var shown = state.items.length;
    node.textContent = shown < state.total
      ? shown + " / " + state.total + "건"
      : state.total + "건";
  }

  function rowHtml(item) {
    var sourceName = item.source_name || item.site || "";
    var comments = item.comments_collected || item.comment_total || 0;
    var commentsLabel = item.comment_total > item.comments_collected
      ? "댓글 " + item.comments_collected + "/" + item.comment_total
      : "댓글 " + comments;
    return '<article class="post-row" role="button" tabindex="0" ' +
      'data-source-id="' + esc(item.source_id) + '" data-post-id="' + esc(item.post_id) + '">' +
      '<div class="post-row-head">' +
        '<span class="post-row-date">' + esc(fmtDate(item.date)) + "</span>" +
        '<span class="post-row-source">' + esc(sourceName) + "</span>" +
        '<span class="post-row-comments">' + esc(commentsLabel) + "</span>" +
      "</div>" +
      '<div class="post-row-title">' + esc(item.title || "(제목 없음)") + "</div>" +
      (item.preview ? '<div class="post-row-preview">' + esc(item.preview) + "</div>" : "") +
      "</article>";
  }

  function render() {
    var list = byId("postsList");
    if (list) {
      list.innerHTML = state.items.map(rowHtml).join("");
    }
    var empty = byId("postsEmpty");
    if (empty) {
      empty.classList.toggle("hidden", state.items.length > 0);
      empty.textContent = state.loaded
        ? "조건에 맞는 글 기록이 없습니다."
        : "본문·댓글 기록이 없습니다. 수집이 한 번 돌면 채워집니다.";
    }
    var more = byId("postsMoreBtn");
    if (more) {
      more.classList.toggle("hidden", state.items.length >= state.total);
    }
    renderCount();
    markSelected();
  }

  function markSelected() {
    var rows = document.querySelectorAll("#postsList .post-row");
    Array.prototype.forEach.call(rows, function (row) {
      var same = state.selected &&
        String(row.getAttribute("data-source-id")) === String(state.selected.sourceId) &&
        String(row.getAttribute("data-post-id")) === String(state.selected.postId);
      row.classList.toggle("selected", Boolean(same));
    });
  }

  function closeDetail() {
    state.selected = null;
    state.detail = null;
    var box = byId("postsDetail");
    if (box) {
      box.classList.add("hidden");
      box.innerHTML = "";
    }
    markSelected();
  }

  function mediaHtml(detail) {
    var media = detail.media || [];
    if (!media.length) {
      return "";
    }
    return '<div class="post-detail-media">' + media.map(function (item) {
      // 확대 뷰는 이미지만 넘긴다 — 동영상은 자체 컨트롤로 재생한다.
      if (VIDEO_EXT.test(String(item.name || item.url || ""))) {
        return '<video class="post-detail-video" controls preload="metadata" ' +
          'data-media-path="' + esc(item.url) + '" aria-label="' + esc(item.name) + '"></video>';
      }
      return '<img class="post-detail-thumb" alt="' + esc(item.name) + '" ' +
        'data-media-path="' + esc(item.url) + '" ' +
        'data-media-name="' + esc(item.name) + '" loading="lazy">';
    }).join("") + "</div>";
  }

  function commentsHtml(detail) {
    var comments = detail.comments || [];
    var total = detail.comment_total || 0;
    var head = '<div class="post-comments-head">댓글 ' + comments.length +
      (total > comments.length ? " / " + total : "") + "</div>";
    if (!comments.length) {
      return head + '<p class="post-comments-empty">기록된 댓글이 없습니다.</p>';
    }
    var rows = comments.map(function (comment) {
      var depth = Math.max(0, parseInt(comment.depth, 10) || 0);
      var classes = "post-comment";
      if (comment.deleted) {
        classes += " deleted";
      }
      return '<li class="' + classes + '" style="margin-left:' +
        (Math.min(depth, 4) * 14) + 'px">' +
        '<div class="post-comment-head">' +
          "<b>" + esc(commentAuthor(comment)) + "</b>" +
          '<span class="post-comment-date">' + esc(String(comment.date || "")) + "</span>" +
        "</div>" +
        '<div class="post-comment-text">' + esc(commentText(comment)) + "</div>" +
        "</li>";
    }).join("");
    return head + '<ul class="post-comments">' + rows + "</ul>";
  }

  function renderDetail(detail) {
    var box = byId("postsDetail");
    if (!box) {
      return;
    }
    var url = safeUrl(detail.post_url);
    state.detail = detail;
    box.innerHTML =
      '<div class="post-detail-head">' +
        '<div class="post-detail-title">' + esc(detail.title || "(제목 없음)") + "</div>" +
        '<button class="btn icon-btn" type="button" data-detail-close title="닫기" aria-label="닫기">✕</button>' +
      "</div>" +
      '<dl class="post-detail-grid">' +
        "<div><dt>작성자</dt><dd>" + esc(authorLabel(detail)) + "</dd></div>" +
        "<div><dt>게시일</dt><dd>" + esc(fmtDate(detail.date)) + "</dd></div>" +
        "<div><dt>조회</dt><dd>" + esc(detail.views || 0) + "</dd></div>" +
        "<div><dt>추천</dt><dd>" + esc(detail.recommend || 0) + "</dd></div>" +
        (detail.dislike === null || detail.dislike === undefined
          ? ""
          : "<div><dt>비추</dt><dd>" + esc(detail.dislike) + "</dd></div>") +
        "<div><dt>댓글</dt><dd>" + esc(detail.comment_total || 0) + "</dd></div>" +
        "<div><dt>수집</dt><dd>" + esc(fmtDate(detail.collected_at)) + "</dd></div>" +
      "</dl>" +
      mediaHtml(detail) +
      '<div class="post-detail-body">' + esc(detail.body || "(본문 없음)") + "</div>" +
      commentsHtml(detail) +
      '<div class="post-detail-actions">' +
        (url ? '<a class="btn" href="' + esc(url) + '" target="_blank" ' +
          'rel="noopener noreferrer">원문 열기</a>' : "") +
        '<span class="post-detail-source">' +
          (detail.site && window.DBExplorer && window.DBExplorer.siteChipHtml
            ? window.DBExplorer.siteChipHtml(detail.site) + " "
            : "") +
          esc(detail.source_name || detail.site || "") + "</span>" +
      "</div>";
    box.classList.remove("hidden");
    if (window.API && window.API.attachImages) {
      window.API.attachImages(box);
    }
  }

  function openDetail(sourceId, postId) {
    state.selected = { sourceId: sourceId, postId: postId };
    state.detail = null;
    markSelected();
    var box = byId("postsDetail");
    if (box) {
      box.classList.remove("hidden");
      box.innerHTML = '<p class="post-detail-loading">불러오는 중…</p>';
    }
    window.API.getPostRecord(sourceId, postId).then(function (detail) {
      if (!state.selected || String(state.selected.postId) !== String(postId)) {
        return;
      }
      renderDetail(detail);
    }).catch(function (error) {
      if (box) {
        box.innerHTML = '<div class="post-detail-head"><div class="post-detail-title">' +
          esc(error.message || "게시물을 불러오지 못했습니다.") + "</div>" +
          '<button class="btn icon-btn" type="button" data-detail-close title="닫기" aria-label="닫기">✕</button>' +
          "</div>";
      }
    });
  }

  function load(reset) {
    if (state.busy) {
      return window.Promise.resolve();
    }
    state.busy = true;
    if (reset) {
      state.offset = 0;
      state.items = [];
    }
    var refresh = byId("postsRefreshBtn");
    if (refresh) {
      refresh.disabled = true;
    }
    return window.API.getPostRecords({
      sourceId: state.sourceId,
      query: state.query,
      limit: PAGE,
      offset: state.offset
    }).then(function (result) {
      var items = (result && result.items) || [];
      state.items = state.offset > 0 ? state.items.concat(items) : items;
      state.total = (result && result.total) || 0;
      state.sources = (result && result.sources) || [];
      state.loaded = true;
      renderSourceOptions();
      render();
    }).catch(function (error) {
      state.loaded = true;
      state.items = [];
      state.total = 0;
      render();
      toast(error.message || "글 기록을 불러오지 못했습니다.", "error");
    }).then(function () {
      state.busy = false;
      if (refresh) {
        refresh.disabled = false;
      }
    });
  }

  function handleRowActivate(event) {
    var row = event.target.closest(".post-row");
    if (!row) {
      return;
    }
    openDetail(row.getAttribute("data-source-id"), row.getAttribute("data-post-id"));
  }

  function init() {
    var select = byId("postsSourceSelect");
    if (select) {
      select.addEventListener("change", function () {
        state.sourceId = select.value;
        closeDetail();
        load(true);
      });
    }
    var search = byId("postsSearchInput");
    if (search) {
      search.addEventListener("input", function () {
        window.clearTimeout(state.timer);
        state.timer = window.setTimeout(function () {
          state.query = search.value.trim();
          load(true);
        }, 300);
      });
    }
    var refresh = byId("postsRefreshBtn");
    if (refresh) {
      refresh.addEventListener("click", function () {
        load(true);
      });
    }
    var more = byId("postsMoreBtn");
    if (more) {
      more.addEventListener("click", function () {
        if (state.busy || state.items.length >= state.total) {
          return;
        }
        state.offset = state.items.length;
        load(false);
      });
    }
    var list = byId("postsList");
    if (list) {
      list.addEventListener("click", handleRowActivate);
      list.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" && event.key !== " ") {
          return;
        }
        if (!event.target.closest(".post-row")) {
          return;
        }
        event.preventDefault();
        handleRowActivate(event);
      });
    }
    var detail = byId("postsDetail");
    if (detail) {
      detail.addEventListener("click", function (event) {
        if (event.target.closest("[data-detail-close]")) {
          closeDetail();
          return;
        }
        var thumb = event.target.closest(".post-detail-thumb");
        if (thumb && window.MediaLightbox && window.MediaLightbox.open) {
          var meta = mediaMeta(state.detail);
          var media = Array.prototype.map.call(
            detail.querySelectorAll(".post-detail-thumb"),
            function (img) {
              return {
                src: img.getAttribute("data-media-path") || "",
                site: meta.site,
                uploader: meta.uploader,
                when: meta.when,
                postUrl: meta.postUrl,
                sourceId: meta.sourceId
              };
            }
          );
          var index = Array.prototype.indexOf.call(
            detail.querySelectorAll(".post-detail-thumb"),
            thumb
          );
          window.MediaLightbox.open(media, index < 0 ? 0 : index);
        }
      });
    }
    // 라이트박스가 열려 있으면 Escape 는 그쪽 몫이다 — 상세는 그다음 눌림에 닫는다.
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !state.selected) {
        return;
      }
      if (window.MediaLightbox && window.MediaLightbox.isOpen &&
          window.MediaLightbox.isOpen()) {
        return;
      }
      var box = byId("postsDetail");
      if (!box || box.classList.contains("hidden")) {
        return;
      }
      closeDetail();
    });
    if (!window.API || !window.API.getPostRecords) {
      return;
    }
    load(true);
  }

  window.Posts = {
    init: init,
    refresh: function () {
      return load(true);
    }
  };
})(window, document);
