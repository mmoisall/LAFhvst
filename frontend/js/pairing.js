/* 페어링 링크 파서 — 데스크톱이 보여주는 링크/토큰을 붙여넣었을 때 토큰·공개키를 뽑아낸다.
 *
 * 지원 형식
 *   1) 웹 링크(프래그먼트):  http://host:17363/pair.html#t=TOKEN&n=LAFhvst&e=...&v=2&pk=KEY
 *   2) 웹 링크(쿼리):        http://host:17363/pair.html?t=TOKEN&pk=KEY
 *   3) 앱 딥링크:            lafhvst://pair?v=2&n=LAFhvst&u=https%3A%2F%2F...&t=TOKEN&pk=KEY
 *   4) 토큰만:               <토큰 문자열>
 *
 * 링크의 호스트는 무시한다(토큰/공개키는 호스트와 무관). 따라서 DDNS·LAN·릴레이 주소가
 * 서로 달라도 붙여넣기만 하면 등록할 수 있다.
 *
 * 브라우저: window.PairingLink, Node(테스트): module.exports
 */
(function (root) {
  "use strict";

  var TOKEN_PATTERN = /^[A-Za-z0-9_-]{16,128}$/;

  function decode(value) {
    try {
      return decodeURIComponent(String(value || "").replace(/\+/g, "%20"));
    } catch (error) {
      return String(value || "");
    }
  }

  function parseQuery(text) {
    var out = {};
    String(text || "")
      .split("&")
      .forEach(function (part) {
        if (!part) {
          return;
        }
        var index = part.indexOf("=");
        var key = index >= 0 ? part.slice(0, index) : part;
        var value = index >= 0 ? part.slice(index + 1) : "";
        out[decode(key)] = decode(value);
      });
    return out;
  }

  function fromParts(parts, raw) {
    var token = String(parts.t || "").trim();
    if (!TOKEN_PATTERN.test(token)) {
      return null;
    }
    return {
      t: token,
      pk: String(parts.pk || "").trim(),
      n: String(parts.n || "").trim() || "LAFhvst",
      e: parts.e ? parseInt(parts.e, 10) || 0 : 0,
      source: raw
    };
  }

  function parse(value) {
    var text = String(value || "").trim();
    if (!text) {
      return null;
    }
    // 여러 줄로 붙여넣은 경우 첫 줄만 사용한다.
    var firstLine = text.split(/\r?\n/)[0].trim();
    if (firstLine) {
      text = firstLine;
    }

    if (text.indexOf("#") >= 0) {
      var fragment = text.slice(text.indexOf("#") + 1);
      var fromFragment = fromParts(parseQuery(fragment), "fragment");
      if (fromFragment) {
        return fromFragment;
      }
    }

    if (text.indexOf("?") >= 0) {
      var query = text.slice(text.indexOf("?") + 1).split("#")[0];
      var fromQuery = fromParts(parseQuery(query), "query");
      if (fromQuery) {
        return fromQuery;
      }
    }

    if (TOKEN_PATTERN.test(text)) {
      return { t: text, pk: "", n: "LAFhvst", e: 0, source: "token" };
    }
    return null;
  }

  var api = { parse: parse };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.PairingLink = api;
})(typeof window !== "undefined" ? window : globalThis);
