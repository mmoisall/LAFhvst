(function (window, document) {
  "use strict";

  // 화면 공용 토스트. 셸(index.html)과 독립 문서(posts.html)가 같이 쓴다.
  // 컨테이너(`#toastContainer`)가 문서에 없으면 여기서 만든다 — 문서마다 마크업을
  // 복사하지 않아도 되고, 이미 있으면 그대로 쓴다.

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

  var Toast = {
    show: function (message, type) {
      var box = container();
      if (!box) {
        return;
      }
      var toast = document.createElement("div");
      toast.className = "toast toast-" + (type || "info");
      toast.textContent = message;
      box.appendChild(toast);
      window.setTimeout(function () {
        toast.classList.add("toast-visible");
      }, 10);
      window.setTimeout(function () {
        toast.classList.remove("toast-visible");
        window.setTimeout(function () {
          toast.remove();
        }, 300);
      }, 3400);
    }
  };

  window.Toast = Toast;
})(window, document);
