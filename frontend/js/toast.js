(function (window, document) {
  "use strict";

  // 화면 공용 토스트. 셸(index.html)과 독립 문서(posts.html)가 같이 쓴다.
  // 컨테이너(`#toastContainer`)가 문서에 없으면 여기서 만든다 — 문서마다 마크업을
  // 복사하지 않아도 되고, 이미 있으면 그대로 쓴다.

  var MAX_TOASTS = 5;
  var DURATION_DEFAULT = 3400;
  var DURATION_ERROR = 5500;
  var RESUME_MIN_REMAINING = 1500;

  function container() {
    var node = document.getElementById("toastContainer");
    if (node) {
      return node;
    }
    if (!document.body) {
      return null;
    }
    node = document.createElement("div");
    node.id = "toastContainer";
    node.className = "toast-container";
    node.setAttribute("aria-live", "polite");
    document.body.appendChild(node);
    return node;
  }

  function dismiss(toast) {
    if (!toast || !toast.parentNode) {
      return;
    }
    if (toast._lafTimer) {
      window.clearTimeout(toast._lafTimer);
      toast._lafTimer = null;
    }
    toast.classList.remove("toast-visible");
    window.setTimeout(function () {
      if (toast.parentNode) {
        toast.remove();
      }
    }, 300);
  }

  var Toast = {
    show: function (message, type) {
      var box = container();
      if (!box) {
        return;
      }
      // 최대 동시 표시 5개 — 넘치면 가장 오래된 것부터 제거.
      while (box.children.length >= MAX_TOASTS) {
        box.firstElementChild.remove();
      }
      var isError = type === "error";
      var duration = isError ? DURATION_ERROR : DURATION_DEFAULT;
      var toast = document.createElement("div");
      toast.className = "toast toast-" + (type || "info");
      toast.setAttribute("role", isError ? "alert" : "status");

      var msg = document.createElement("span");
      msg.className = "toast-msg";
      msg.textContent = message;
      toast.appendChild(msg);

      var closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "toast-close";
      closeBtn.setAttribute("aria-label", "알림 닫기");
      closeBtn.textContent = "×";
      closeBtn.addEventListener("click", function () {
        dismiss(toast);
      });
      toast.appendChild(closeBtn);

      box.appendChild(toast);
      window.setTimeout(function () {
        toast.classList.add("toast-visible");
      }, 10);

      var remaining = duration;
      var startedAt = Date.now();

      function schedule(delay) {
        if (toast._lafTimer) {
          window.clearTimeout(toast._lafTimer);
        }
        startedAt = Date.now();
        toast._lafTimer = window.setTimeout(function () {
          dismiss(toast);
        }, delay);
      }

      function pause() {
        if (toast._lafTimer) {
          remaining -= Date.now() - startedAt;
          window.clearTimeout(toast._lafTimer);
          toast._lafTimer = null;
        }
      }

      function resume() {
        if (remaining > RESUME_MIN_REMAINING) {
          schedule(remaining);
        } else {
          dismiss(toast);
        }
      }

      toast.addEventListener("mouseenter", pause);
      toast.addEventListener("mouseleave", resume);
      toast.addEventListener("focusin", pause);
      toast.addEventListener("focusout", resume);

      schedule(duration);
    }
  };

  window.Toast = Toast;
})(window, document);
