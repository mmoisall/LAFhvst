"""디시인사이드 수집.

gallery-dl의 dcinside 추출기는 게시물 URL 하나만 처리하고, 이미지도 인라인 뷰
(`dcimg*.dcinside.co.kr/viewimage.php`)만 잡는다. 게시물 원본은 첨부 파일
(`image.dcinside.com/download.php`)로 내려오고 축소본보다 화질이 좋은데, 그 요청에는
게시물 URL의 Referer가 필요하다. 목록을 훑어 원본을 받으려면 순회와 Referer 처리가
필요하므로 앱이 직접 수집한다.

수집 대상(`parse_target`)은 디시 주소 네 가지를 그대로 받는다.

    갤러리    https://gall.dcinside.com/board/lists/?id=<board>
    검색      같은 목록 URL + `s_type=search_subject&s_keyword=<검색어>`
    갤로그    https://gallog.dcinside.com/<uid>/posting
    게시물    https://gall.dcinside.com/board/view/?id=<board>&no=<번호>

산출물은 gallery-dl 수집과 파일명 규약을 맞춘다.

    {YYYY-MM-DD HHMMSS} - {작성자} - dcinside - {게시물번호}-{순번}({제목} - {원본 첨부파일명}).{ext}
    .metadata/posts/{갤러리}-{게시물번호}.json   (본문·댓글·지표)
    .metadata/.dc_incomplete_{게시물번호}          (첨부 일부만 받은 글 — 다음 실행이 재시도)

글 기록은 미디어와 분리해 `.metadata/posts/` 에 게시물 1건당 1파일로 둔다. 같은 본문·
댓글이 이미지 수만큼 중복되지 않고, 텍스트만 있는 글도 흔적이 남는다. 미디어별
`.metadata/<파일명>.json` 은 쓰지 않는다 — 글 기록이 같은 값(제목·작성자·추천·조회·댓글
수·주소)을 이미 갖고 있어 이미지 수만큼 복제할 이유가 없다. 색인·감사도 글 기록을 읽는다.

원본 첨부파일명은 DC가 게시물의 "원본 첨부파일"로 보여 주는 이름 그대로 남긴다. 파일명
에서는 괄호 안에 붙인다(규약 유지).
DC는 이미지 첨부를 업로드 시 UUID(`01a26c61-b5f7-73d4-b186-c4a3a050ffe1.jpg`)로 바꿔
저장하므로 게시자가 쓴 이름(`IMG_0500.jpg`)이 남는 경우는 문서 첨부뿐이다. 어느 쪽이든
이름이 잘리면 원문과 대조할 수 없어 첨부 이름은 통째로 두고 제목을 줄인다.
본문에 인라인으로만 박힌 이미지(첨부 목록 `appending_file` 이 없는 글)는 페이지에 이름이
없지만, 파일 응답 헤더(`Content-Disposition`)에 저장 이름이 오므로 그것을 쓴다.

그래서 색인(`post_index`)·감사(`post_audit`)·추천이 gallery-dl 수집물과 동일하게
동작한다. 메타데이터에는 `board`와 `post_url`이 들어가므로 원격 소실 확인도 가능하다.

주의: 파일명의 게시물 번호는 갤러리 안에서만 유일하다. 갤로그처럼 여러 갤러리를
한 폴더에 모으면 서로 다른 갤러리의 같은 번호가 같은 게시물로 취급된다. 갤러리 ID는
메타데이터(`board`)와 색인(`post_url`)에 남으므로 원문 확인은 그쪽으로 한다.
"""

from __future__ import annotations

import html as html_lib
import http.cookiejar
import json
import os
import random
import re
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, unquote, urlencode, urlparse

import requests

from . import post_store, site_url, utils

SITE = "dcinside"
ROOT = "https://gall.dcinside.com"
GALLOG_ROOT = "https://gallog.dcinside.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 수집 대상 종류. 주소 모양이 곧 종류다.
KIND_GALLERY = "gallery"
KIND_SEARCH = "search"
KIND_GALLOG = "gallog"
KIND_POST = "post"

# 목록 1페이지 = 50건(갤러리) / 20건(검색·갤로그). 실측값이다.
GALLERY_PAGE_SIZE = 50
COMPACT_PAGE_SIZE = 20
# 목록 요청을 다시 조립할 때 버리는 파라미터(갤러리 ID·페이지는 우리가 정한다).
_DROP_PARAMS = (
    "id",
    "page",
    "p",
    "s_page",
    "no",
    # 모바일 검색 전용. 데스크톱 목록에 붙이면 의미가 없거나 무시된다.
    "serval",
    "recommend",
    "headid",
)
# 옛 디시 링크의 검색 종류 이름. 현행 값은 search_subject 계열이고, 옛 값은 서버가
# 무시해서 **갤러리 전체 목록**이 내려온다. 붙여넣은 링크가 조용히 전체 수집이 되지
# 않도록 현행 이름으로 옮긴다.
_SEARCH_TYPE_ALIASES = {
    "search_title": "search_subject",
    "search_title_memo": "search_subject_memo",
    "search_content": "search_memo",
    "search_nick": "search_name",
    "search_reply": "search_comment",
}
# 현행 검색 종류. 이 밖의 값(빈 값·옛 이름·오타)을 보내면 디시는 검색을 적용하지 않고
# 목록을 내려준다. 붙여넣은 링크의 검색어를 살리려면 유효한 값으로 바꿔 보낸다.
_SEARCH_TYPES = frozenset(
    ("search_subject", "search_subject_memo", "search_memo", "search_name", "search_comment")
)
# 모바일 검색은 파라미터 이름이 다르다(`?s_type=name&serval=<검색어>`). 그대로 데스크톱
# 목록에 넘기면 디시가 조건을 무시하고 갤러리 전체를 내려준다. 그래서 이름을 옮긴다.
_MOBILE_SEARCH_TYPES = {
    "name": "search_name",
    "subject": "search_subject",
    "memo": "search_memo",
    "subject_memo": "search_subject_memo",
    "comment": "search_comment",
}
# 디시는 검색어를 `.EC.96.B4.EC.8A.A4...`(UTF-8 바이트의 점-헥스)로도 적는다. 서버는 이
# 표기를 그대로 해석하므로 요청 자체는 되지만, 주소를 저장·표시하면 검색어를 읽을 수 없고
# 로그에서 어떤 조건으로 긁었는지 확인할 수 없다. 파싱 단계에서 글자로 되돌린다.
_DOT_HEX_RE = re.compile(r"(?:\.(?:[0-9A-Fa-f]{2}))+")

# 페이지를 멈추는 조건은 둘 중 하나다 — 목록 끝(한 페이지가 덜 찼다) 또는 날짜 기준
# 통과(컷오프보다 오래된 글). 고정 상한을 두면 갤러리가 커질수록 과거 글을 놓치므로
# 증분은 컷오프를 지날 때까지, 전체 수집은 목록 끝까지 훑는다. 아래 값은 그 둘이 오지
# 않는 상황(디시가 같은 페이지를 계속 돌려주는 등)에서 무한 순회에 빠지지 않게 하는
# 안전선이다. 수집 범위가 아니라 폭주 방지선이므로 50건/쪽 × 20만 = 1,000만 건으로,
# 국내 최대 갤러리(약 300만 건)보다 훨씬 크다.
RUNAWAY_MAX_PAGES = 200_000
# 역스캔을 이어받을 때 매번 다시 보는 최신 페이지 수(새 글 확인용).
HEAD_RESCAN_PAGES = 2
# 증분 수집이 날짜 기준을 지난 뒤 더 볼 페이지 수의 상한. 몇 쪽을 더 볼지는 소스 설정
# (`incremental_extra_pages`)이 정하고, 이 값은 폭주 방지선이다.
EXTRA_PAGES_MAX = 50
# 소스 설정이 비어 있을 때 더 볼 페이지 수. 목록에서 글이 지워지면 아래 글이 위로 밀려
# 기준 시점(마지막 성공)보다 과거가 되므로, 설정을 건드리지 않은 소스도 이만큼은 더 본다.
# 50행 × 3쪽 = 150행이라 하루 540글이 올라오는 갤러리에서 약 6.7시간을 덮는다.
DEFAULT_EXTRA_PAGES = 3
DEFAULT_SLEEP = (1.0, 1.8)
DEFAULT_TIMEOUT = 60
# Referer 없이 download.php를 호출하면 200에 **0바이트**로 응답한다. 실패를
# 조용히 빈 파일로 저장하지 않도록 최소 크기를 둔다.
MIN_IMAGE_BYTES = 64
# 과거 페이지를 수백 장 훑으면 디시가 일시적으로 429·5xx 를 준다. 한 번 받고 포기하면
# 그 소스는 "목록이 비었다"로 끝나므로, 다시 시도하고 간격을 늘린다.
RETRY_STATUS = frozenset((429, 500, 502, 503, 504))
# 차단·장애로 게시물 조회가 연달아 실패하면 남은 글을 계속 두드리지 않고 멈춘다.
# 한 건씩 실패하는 것(삭제된 글)과 갑자기 전부 실패하는 것(차단)은 다르게 다룬다.
MAX_CONSECUTIVE_FAILURES = 5
# 200 으로 오지만 목록 대신 차단·인증 안내가 오는 경우. 목록이 비었다고 넘기면
# 그 소스는 영원히 신규 0건인 "정상" 상태가 된다.
BLOCK_MARKERS = (
    "비정상적인 접근",
    "접근이 차단",
    "차단된 IP",
    "자동입력 방지",
    "잠시 후 다시 시도",
    "성인인증이 필요",
    "로그인 후 이용",
)

_ROW_RE = re.compile(r'<tr[^>]*class="ub-content[^"]*"[^>]*>.*?</tr>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")
# 본문 안에 섞이는 스크립트·스타일. 태그만 지우면 스크립트 **내용**이 본문으로 남는다.
_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.S | re.I)
_WS_RE = re.compile(r"[ \t\r\n\u00a0]+")
_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_EXT_RE = re.compile(r"\.([A-Za-z0-9]{2,5})$")
# 첨부 링크에 파일명이 없을 때 후보로 올라오는 서버 스크립트 이름·확장자.
_SCRIPT_NAMES = ("download.php", "viewimage.php", "viewimagePop.php", "dccon.php")
_SCRIPT_EXTS = ("php", "html", "htm")
_IMAGE_HOSTS = ("dcimg", "image.dcinside.com")
# 갤로그 목록의 게시물 링크. 마이너 갤러리는 `/mgallery/board/view` 로 온다.
_GALLOG_LINK_RE = re.compile(
    r'href="(https://gall\.dcinside\.com/[^"]*?[?&]id=([A-Za-z0-9_]+)&(?:amp;)?no=(\d+)[^"]*)"'
)
# 갤로그 검색 폼의 숨은 토큰. `?keyword=` 만 보내면 200 + 빈 목록이 온다(검색이 적용되지
# 않은 것이 아니라 결과가 없다고 보이는 상태). 토큰은 세션마다 새로 발급된다.
_GALLOG_TOKEN_RE = re.compile(r'name="service_code"\s+value="([0-9A-Za-z]+)"')

# 댓글 목록 AJAX. 게시물 페이지가 발급한 `e_s_n_o`·`cvt` 토큰과 `cmt_id`/`cmt_no`(갤러리 ID·
# 게시물 번호)를 **모두** 실어야 JSON 이 온다. 하나라도 비면 200 +
# "정상적인 접근이 아닙니다."(14바이트)만 돌아온다. 마이너 갤러리도 경로는 `/board/comment/`
# 이고 구분은 `_GALLTYPE_`(M/A) 값으로 한다.
COMMENT_URL = ROOT + "/board/comment/"
# 한 번에 받을 댓글 페이지 수 상한. 댓글이 수천 개 달린 공지·장문 글에서 요청이 끝없이
# 늘지 않게 막는다(실측: 쪽당 70건 안팎, 1,366건짜리 글은 20쪽에서 전부 받았다).
COMMENT_MAX_PAGES = 20
# 글 단위 기록(본문·댓글)을 모아 두는 `.metadata` 하위 폴더.
POST_DIRNAME = "posts"
# 동영상 첨부의 포스터(썸네일)를 모아 두는 `.metadata` 하위 폴더. 원본과 같은 폴더에
# 두면 포스터가 첨부 하나로 세어져 뷰어에 같은 영상이 두 번 뜨므로 `.metadata` 안에 둔다.
POSTER_DIRNAME = "posters"
# 첨부 일부만 받은 게시물 표식. `.metadata` 안에 두어 미디어로 세어지지 않게 하고,
# 이름으로 게시물 번호를 되읽는다.
INCOMPLETE_PREFIX = ".dc_incomplete_"


# --------------------------------------------------------------------- 정규화
def is_dcinside(site) -> bool:
    return site_url.normalize_site(site) == SITE


def _query_of(parsed) -> dict:
    return {
        name: values[0] for name, values in parse_qs(parsed.query, keep_blank_values=True).items()
    }


def _paths_of(path: str) -> list[str]:
    return [part for part in (path or "").split("/") if part]


def _board_from_path(path: str) -> str | None:
    """`/board/<board>`, `/mini/<board>`, `/mgallery/<board>` 처럼 경로에 담긴 ID."""
    segments = _paths_of(path)
    if len(segments) >= 2 and segments[0] in ("board", "mini", "mgallery", "person"):
        return segments[1]
    return None


def _page_size(params: dict, default: int) -> int:
    try:
        listed = int(str(params.get("list_num") or "").strip())
    except (TypeError, ValueError):
        listed = 0
    return listed if listed > 0 else default


def _decode_dot_hex(value) -> str:
    """`.EC.96.B4` 같은 점-헥스 검색어를 글자로 되돌린다(해석 실패하면 원문)."""
    text = str(value or "").strip()
    if not text or not _DOT_HEX_RE.fullmatch(text):
        return text
    try:
        return bytes.fromhex("".join(re.findall(r"[0-9A-Fa-f]{2}", text))).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return text


def _gallog_target(uid: str, path: str = "/posting", query=None) -> dict:
    suffix = "/" + "/".join(_paths_of(path)) if _paths_of(path) else "/posting"
    params = {
        name: value for name, value in (query or {}).items() if name not in _DROP_PARAMS
    }
    return {
        "kind": KIND_GALLOG,
        "uid": uid,
        "path": suffix,
        "board": None,
        "prefix": "",
        "params": params,
        "page_size": _page_size(params, COMPACT_PAGE_SIZE),
    }


def _target_from_url(url: str) -> dict | None:
    parsed = urlparse(url if "//" in url else "https://" + url)
    host = (parsed.netloc or "").lower()
    if "dcinside" not in host:
        return None
    query = _query_of(parsed)
    # 검색어만 점-헥스로 오는 경우가 있다(디시가 스스로 만드는 표기). 글자로 되돌려 둔다.
    for name in ("s_keyword", "serval", "keyword"):
        if query.get(name):
            query[name] = _decode_dot_hex(query[name])
    path = parsed.path or ""
    if host.startswith("gallog."):
        segments = _paths_of(path)
        if not segments:
            return None
        # 갤로그 첫 경로 조각이 사용자 ID다. 이후 경로(/posting·/comment·/posting/minor)는
        # 그대로 살려서 같은 탭을 계속 훑는다.
        return _gallog_target(segments[0], "/" + "/".join(segments[1:]), query)
    board = str(query.get("id") or "").strip() or (_board_from_path(path) or "")
    prefix = "mgallery/" if "/mgallery/" in path else ""
    # 모바일 작성자 검색(`m.dcinside.com/board/<갤>?s_type=name&serval=<닉>`)은 검색어가
    # `serval`, 종류가 `name`·`memo` 같은 짧은 이름이다. 데스크톱 이름으로 옮긴다.
    mobile_keyword = str(query.get("serval") or "").strip()
    if mobile_keyword and not str(query.get("s_keyword") or "").strip():
        query["s_keyword"] = mobile_keyword
        query["s_type"] = _MOBILE_SEARCH_TYPES.get(
            str(query.get("s_type") or "").strip().lower(), "search_subject"
        )
    no = str(query.get("no") or "").strip()
    if not board:
        return None
    if no:
        return {
            "kind": KIND_POST,
            "board": board,
            "no": no,
            "prefix": prefix,
            "params": {},
            "page_size": GALLERY_PAGE_SIZE,
        }
    params = {name: value for name, value in query.items() if name not in _DROP_PARAMS}
    search_type = str(params.get("s_type") or "").strip()
    if search_type in _SEARCH_TYPE_ALIASES:
        search_type = _SEARCH_TYPE_ALIASES[search_type]
    keyword = str(params.get("s_keyword") or "").strip()
    if keyword:
        # 검색어만 있고 `s_type` 이 없거나 모르는 값이면 디시는 검색을 적용하지 않고
        # 목록을 그대로 준다(200, 조건만 무시). 붙여넣은 링크가 조용히 "갤러리 전체"
        # 수집이 되지 않도록 유효한 검색 종류로 바꿔 보낸다.
        params["s_type"] = search_type if search_type in _SEARCH_TYPES else "search_subject"
        return {
            "kind": KIND_SEARCH,
            "board": board,
            "prefix": prefix,
            "params": params,
            "page_size": _page_size(params, COMPACT_PAGE_SIZE),
        }
    return {
        "kind": KIND_GALLERY,
        "board": board,
        "prefix": prefix,
        "params": params,
        "page_size": _page_size(params, GALLERY_PAGE_SIZE),
    }


def parse_target(value) -> dict | None:
    """소스 dict 또는 URL 문자열 → 수집 대상 명세.

    돌려주는 dict 는 `kind`(gallery·search·gallog·post)와 목록 재조립에 필요한 값이다.

    - 갤러리·검색: `board`, `prefix`(`mgallery/`), `params`(말머리·정렬 등 목록 쿼리)
    - 갤로그: `uid`, `path`(`/posting`, `/comment` …), `params`(`keyword`·`cno`)
    - `page_size`: 실측한 한 페이지 게시물 수. 마지막 페이지 판정에 쓴다.

    주소를 못 읽으면 `key`만 있는 소스(예: `key=furry`)를 갤러리로 본다.
    """
    if isinstance(value, dict):
        source = value
        url = str(source.get("url") or "").strip()
    else:
        source = {}
        url = str(value or "").strip()
    if url:
        target = _target_from_url(url)
        if target is not None:
            return target
    key = str(source.get("key") or "").strip()
    if key.startswith(KIND_GALLOG + "/"):
        uid = key.split("/", 1)[1].strip()
        if uid:
            return _gallog_target(uid)
        return None
    if key and "/" not in key and "?" not in key:
        return {
            "kind": KIND_GALLERY,
            "board": key,
            "prefix": "",
            "params": {},
            "page_size": GALLERY_PAGE_SIZE,
        }
    return None


def target_url(target: dict, page: int = 1) -> str:
    """대상 명세 + 페이지 번호 → 실제 요청 URL."""
    params = dict(target.get("params") or {})
    if target.get("kind") == KIND_GALLOG:
        params["p"] = str(page)
        return "%s/%s%s?%s" % (
            GALLOG_ROOT,
            target.get("uid") or "",
            target.get("path") or "/posting",
            urlencode(params),
        )
    params["id"] = target.get("board") or ""
    params["page"] = str(page)
    return "%s/%sboard/lists/?%s" % (
        ROOT,
        target.get("prefix") or "",
        urlencode(params),
    )


def walk_target(target: dict) -> dict | None:
    """검색·목록 대상 → 갤러리 목록 역스캔 대상(검색 조건 없이 목록만).

    말머리로 좁힌 검색은 디시가 페이지 파라미터를 무시해서 1페이지(5건)에서 끝나고,
    검색 인덱스도 89건쯤에서 끊긴다. 과거 글은 조건이 다른 문제가 아니라 **검색으로
    닿지 않는다**. 그래서 전체 수집은 갤러리 목록을 끝까지 내려가면서 행을 로컬
    필터(`collection_filters`)로 거른다.

    `개념글`(`exception_mode=recommend`)은 검색 조건이 아니라 목록 자체의 성질이라
    역스캔에도 그대로 넘긴다. 검색 파라미터는 버린다(페이지가 무시된다).
    """
    if not target or target.get("kind") not in (KIND_SEARCH, KIND_GALLERY):
        return None
    board = str(target.get("board") or "").strip()
    if not board:
        return None
    params = {}
    if str((target.get("params") or {}).get("exception_mode") or "") == "recommend":
        params["exception_mode"] = "recommend"
    return {
        "kind": KIND_GALLERY,
        "board": board,
        "prefix": target.get("prefix") or "",
        "params": params,
        "page_size": GALLERY_PAGE_SIZE,
    }


def view_url(board: str, prefix: str, no) -> str:
    return "%s/%sboard/view/?id=%s&no=%s" % (ROOT, prefix or "", board, no)


def served_page(url) -> int:
    """응답이 실제로 보여준 목록 페이지 번호.

    디시는 범위를 넘는 페이지를 빈 목록 대신 **마지막 페이지**로 되돌려 준다(실측:
    `page=99999` → `page=40042`). 그래서 되돌려 받은 번호가 요청보다 작으면 그
    페이지가 목록의 끝이다. 빈 목록을 기다리며 수만 쪽을 내려갈 필요가 없다.
    """
    match = re.search(r"[?&](?:page|p)=(\d+)", str(url or ""))
    if not match:
        return 0
    try:
        return int(match.group(1))
    except ValueError:
        return 0


def board_prefix(url) -> str:
    """목록 응답 URL에서 마이너 갤러리 여부를 읽는다."""
    return "mgallery/" if "/mgallery/" in (url or "") else ""



# ----------------------------------------------------------------------- 파싱
def _text(fragment) -> str:
    plain = _TAG_RE.sub(" ", fragment or "")
    return _WS_RE.sub(" ", html_lib.unescape(plain)).strip()


def _int(value) -> int:
    digits = re.sub(r"[^0-9]", "", str(value or ""))
    return int(digits) if digits else 0


def _parse_day(raw) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%y.%m.%d %H:%M:%S",
        "%y.%m.%d",
        # 갤로그 목록은 `2026.12.14` 처럼 연도를 네 자리로 준다.
        "%Y.%m.%d",
        # 갤러리 목록의 날짜 칸은 `26/12/14` 꼴이다. 이 형식을 못 읽으면 게시물 날짜가
        # 전부 None 이 되어 증분 수집의 컷오프 판정이 **한 번도** 걸리지 않는다.
        "%y/%m/%d %H:%M:%S",
        "%y/%m/%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d",
        "%y.%m.%d %H:%M",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    # 당일 글의 날짜 칸은 시각만 적는다(`13:22`). 목록이 최신순이라 오늘로 본다.
    clock = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if clock:
        now = datetime.now()
        return now.replace(
            hour=int(clock.group(1)),
            minute=int(clock.group(2)),
            second=int(clock.group(3) or 0),
            microsecond=0,
        )
    # 올해 글은 `12.14` 처럼 월·일만 적는다.
    month_day = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", text)
    if month_day:
        now = datetime.now()
        try:
            parsed = datetime(now.year, int(month_day.group(1)), int(month_day.group(2)))
        except ValueError:
            return None
        # 연도가 없는 표기는 **작년** 글에도 쓰인다. 1월에 보는 `12.28` 은 올해 12월이
        # 아니라 작년 12월이다. 올해로 읽은 날짜가 아직 오지 않았다면(내일 이후) 작년으로
        # 당긴다. 이걸 두면 12월 글이 11개월 뒤 날짜로 들어가 증분 컷오프가 통째로 어긋난다.
        if parsed > now + timedelta(days=1):
            try:
                return parsed.replace(year=parsed.year - 1)
            except ValueError:
                # 2월 29일 + 평년. 그 해에 없는 날짜이므로 28일로 당겨 둔다.
                return parsed.replace(year=parsed.year - 1, day=28)
        return parsed
    return utils.parse_datetime(text)


def parse_list_page(page: str) -> list[dict]:
    """갤러리 목록 HTML → 게시물 목록(최신순, 게시물 dict)."""
    posts: list[dict] = []
    for row in _ROW_RE.findall(page or ""):
        match = re.search(r'data-no="(\d+)"', row)
        if not match:
            continue
        title_cell = re.search(r'<td class="gall_tit[^"]*">(.*?)</td>', row, re.S)
        title_html = title_cell.group(1) if title_cell else ""
        title_html = re.sub(r'<a class="reply_numbox".*?</a>', " ", title_html, flags=re.S)
        comments = 0
        reply = re.search(r'<span class="reply_num">\s*\[([\d,]+)\]', row)
        if reply:
            comments = _int(reply.group(1))
        writer = re.search(r'<td class="gall_writer[^"]*"([^>]*)>', row)
        attributes = writer.group(1) if writer else ""
        date_match = re.search(r'class="gall_date"[^>]*title="([^"]+)"', row)
        if not date_match:
            date_match = re.search(r'class="gall_date"[^>]*>\s*([^<]+)<', row)
        posts.append(
            {
                "no": match.group(1),
                "title": _text(title_html),
                "comments": comments,
                "posted": _parse_day(date_match.group(1) if date_match else ""),
                "nick": _attr(attributes, "data-nick"),
                "uid": _attr(attributes, "data-uid"),
                "ip": _attr(attributes, "data-ip"),
                "views": _int(_cell(row, "gall_count")),
                "recommend": _int(_cell(row, "gall_recommend")),
                "type": _attr(row, "data-type"),
                # 말머리. 갤러리 목록에서만 있고 검색·갤로그 행에는 없다.
                "subject": _cell(row, "gall_subject"),
            }
        )
    return posts


def _attr(fragment: str, name: str) -> str:
    match = re.search(r'%s="([^"]*)"' % re.escape(name), fragment or "")
    return html_lib.unescape(match.group(1)).strip() if match else ""


def _div_inner(page: str, marker: str) -> str:
    """`marker` 로 시작하는 `<div>` 의 **내부 HTML**.

    본문(`.write_div`)은 안에 div 가 여러 겹 들어 있고 뒤에 무엇이 오는지도 글마다
    다르다. 종료 지점을 정규식으로 짐작하면(`</div>` 다음이 특정 마크업이라고 가정)
    스크립트 템플릿까지 삼킨다. 여기서는 div 중첩 수를 세어 정확히 닫는 지점을 찾는다.
    """
    start = (page or "").find(marker)
    if start < 0:
        return ""
    body_start = page.find(">", start)
    if body_start < 0:
        return ""
    body_start += 1
    depth = 1
    for match in re.finditer(r"<div\b|</div>", page[body_start:]):
        if match.group(0) == "</div>":
            depth -= 1
            if depth == 0:
                return page[body_start : body_start + match.start()]
        else:
            depth += 1
    return ""


def _cell(row: str, class_name: str) -> str:
    match = re.search(r'<td class="%s"[^>]*>(.*?)</td>' % class_name, row, re.S)
    return _text(match.group(1)) if match else ""


def _tag_text(page: str, class_name: str) -> str:
    """`class` 에 `class_name` 이 든 **아무 태그**의 글자.

    목록 행은 `<td class="gall_count">` 이지만 게시물 페이지는 `<span class="gall_count">`
    로 준다. `_cell` 은 `<td>` 만 보므로 게시물 페이지의 조회·추천을 놓쳤고, 그래서 글 단위
    기록의 조회·추천이 전부 0 이었다.
    """
    match = re.search(
        r'<(?P<tag>[a-zA-Z]+)[^>]*class="[^"]*\b%s\b[^"]*"[^>]*>(?P<inner>.*?)</(?P=tag)>'
        % re.escape(class_name),
        page or "",
        re.S,
    )
    return _text(match.group("inner")) if match else ""


def _view_views(page: str) -> int:
    """게시물 페이지의 조회수.

    상단 요약은 `조회 803` 처럼 라벨이 붙는다. 같은 클래스가 아래 관련 글 목록에도 숫자만
    달고 나오므로, 라벨이 있는 칸을 먼저 찾아 다른 글의 조회수를 집지 않게 한다.
    """
    labeled = re.search(r'class="[^"]*\bgall_count\b[^"]*"[^>]*>\s*조회\s*([\d,]+)', page or "")
    if labeled:
        return _int(labeled.group(1))
    return _int(_tag_text(page, "gall_count"))


def vote_counts(page: str) -> dict:
    """게시물 페이지의 추천·비추천 수 → `{"up", "down"}`.

    투표 상자의 실제 값은 `id="recommend_view_up_<번호>"`·`id="recommend_view_down_<번호>"`
    이고, 상단 요약은 `<span class="gall_reply_num">추천 31</span>` 이다.

    비추천 칸은 일반 갤러리에만 있고 마이너 갤러리 응답에는 아예 없다. 그때 0 을 넣으면
    "비추 0" 이라는 거짓 정보가 되므로 `down` 은 **None** 으로 남긴다.
    """
    text = page or ""
    up = None
    down = None
    for match in re.finditer(r'id="recommend_view_(up|down)_\d+"[^>]*>([^<]*)<', text):
        value = _int(match.group(2))
        if match.group(1) == "up" and up is None:
            up = value
        elif match.group(1) == "down" and down is None:
            down = value
    if up is None:
        summary = _tag_text(text, "gall_reply_num")
        up = _int(summary) if summary else 0
    return {"up": up or 0, "down": down}


def _attachment_name(url: str, label: str) -> str:
    """첨부의 **원본 파일명**.

    DC 는 `f_no` 에 원본 이름(`IMG_0500.jpg`)을 넣지만, 경로에 따라 해시를 주고
    진짜 이름은 링크 텍스트에만 있는 경우가 있다. 확장자가 붙은 쪽이 원본 이름이다.
    `download.php`·`viewimage.php` 같은 스크립트 이름은 파일명이 아니므로 버린다.
    """
    query = parse_qs(urlparse(url).query)
    candidates = [(query.get(key) or [""])[0] for key in ("f_no", "filename", "filenames")]
    candidates.append(label)
    candidates.append(os.path.basename(urlparse(url).path))
    names = [html_lib.unescape(value or "").strip() for value in candidates]
    names = [value for value in names if value and value not in _SCRIPT_NAMES]
    for value in names:
        extension = _EXT_RE.search(value)
        if extension and extension.group(1).lower() not in _SCRIPT_EXTS:
            return value
    return names[0] if names else ""


def _content_disposition_name(headers) -> str:
    """파일 응답 헤더의 원본 이름(`Content-Disposition`).

    본문에 인라인으로만 박힌 이미지는 `appending_file` 목록이 없어 페이지 어디에도
    이름이 없다. 그런 글도 DC 는 파일 응답 헤더에 저장 이름을 함께 준다
    (`attachment; filename=1796745782.jpg`). 첨부 글에서는 같은 값이 `f_no` 에도
    있으므로, 페이지에서 읽은 이름이 없을 때만 쓰는 보조 수단이다.
    """
    raw = ""
    if hasattr(headers, "get"):
        raw = headers.get("Content-Disposition") or ""
    raw = str(raw or "").strip()
    if not raw:
        return ""
    # RFC 5987 형식(`filename*=UTF-8''%ED%8C%9C.jpg`)이 있으면 그쪽이 우선이다.
    extended = re.search(r"filename\*\s*=\s*([^;]+)", raw, re.I)
    if extended:
        value = extended.group(1).strip().strip('"')
        if "''" in value:
            value = value.split("''", 1)[1]
        value = unquote(value, encoding="utf-8", errors="replace").strip()
        if value:
            return value
    plain = re.search(r'filename\s*=\s*"?([^";]+)"?', raw, re.I)
    return unquote(plain.group(1)).strip() if plain else ""


def _extension(name: str, url: str = "") -> str:
    match = _EXT_RE.search(name or "")
    if match:
        return match.group(1).lower()
    match = _EXT_RE.search(urlparse(url or "").path)
    return match.group(1).lower() if match else "jpg"


def _video_attachments(page: str) -> list[dict]:
    """본문의 동영상 첨부 → `[{"url", "name"}]`.

    디시는 첨부 동영상을 `<video class="dc_mv" poster="https://dcm1.dcinside.co.kr/
    viewmovie.php?...&type=jpg&ss=4">` 로만 내려보내고 `src` 를 비워 둔다(재생은 페이지
    스크립트가 붙인다). 같은 주소의 `type` 만 `mp4` 로 바꾸면 원본 영상이 온다.
    이름은 쿼리의 `key` 에서 만든다 — 맨 앞 `d` 는 서버가 붙이는 접두어다.
    """
    found: list[dict] = []
    for tag in re.finditer(r'<video[^>]*\bposter="([^"]+)"', page or "", re.S):
        poster = html_lib.unescape(tag.group(1)).strip()
        if "viewmovie.php" not in poster:
            continue
        url = re.sub(r"type=jpe?g", "type=mp4", poster)
        key = (parse_qs(urlparse(poster).query).get("key") or [""])[0]
        key = key.lstrip("d")
        name = (key or "video") + ".mp4"
        if not any(item["url"] == url for item in found):
            # `poster` 는 영상의 첫 프레임(정지 화면)이다. 원본 영상과 같은 서버가 주므로
            # 썸네일로 저장해 두면 갤러리 타일에서 빈 칸 대신 그림이 뜬다.
            found.append({"url": url, "name": name, "poster": poster})
    return found


def parse_view_page(page: str) -> dict:
    """게시물 HTML → 제목·작성자·날짜·첨부/인라인 이미지."""
    page = page or ""
    title = ""
    heading = re.search(r'<span class="title_subject">(.*?)</span>\s*(?:<span|<h3|</h3)', page, re.S)
    if heading:
        title = _text(heading.group(1))
    if not title:
        headline = re.search(r'"headline":"(.*?)",', page, re.S)
        if headline:
            title = _text(headline.group(1))
            # JSON-LD 제목은 `{제목} - {갤러리명}` 꼴이다.
            title = re.sub(r"\s+-\s+[^-]+$", "", title).strip()

    writer = re.search(r'<div class="gall_writer[^"]*"([^>]*)>', page)
    attributes = writer.group(1) if writer else ""

    date_value = ""
    date_tag = re.search(r'class="gall_date"[^>]*title="([^"]+)"', page)
    if date_tag:
        date_value = date_tag.group(1)
    else:
        iso = re.search(r'"datePublished":"([^"]+)"', page)
        if iso:
            date_value = iso.group(1).replace("T", " ").split("+")[0]

    body = ""
    fragment = _div_inner(page, '<div class="write_div') or _div_inner(page, '<div id="write_div"')
    if fragment:
        # 본문 안에 섞인 스크립트 템플릿(`dc official App` 같은 문구가 들어 있다)은 본문이
        # 아니다. 태그를 지우면 텍스트만 남아 제목·검색어에 섞이므로 먼저 통째로 버린다.
        cleaned = _SCRIPT_RE.sub(" ", fragment)
        body = _text(re.sub(r"<br\s*/?>", "\n", cleaned))

    attachments: list[dict] = []
    block = re.search(r'class="appending_file[^"]*"[^>]*>(.*?)</ul>', page, re.S)
    if block:
        for link in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block.group(1), re.S):
            url = html_lib.unescape(link.group(1)).strip()
            if "download.php" not in url and "image.dcinside" not in url:
                continue
            name = _attachment_name(url, _text(link.group(2)))
            if not name:
                continue
            attachments.append({"url": url, "name": name})

    # 동영상 첨부는 `<video class="dc_mv" controls poster="...">` 로 오고 **src 가 없다**.
    # 실제 파일은 포스터 URL 의 `type=jpg` 를 `type=mp4` 로 바꾼 주소가 준다
    # (확인: 200 + video/mp4, 아카이브 사본과 같은 바이트). 이 경로를 놓치면 동영상 글은
    # 본문·댓글만 남고 첨부가 사라진다.
    for video in _video_attachments(fragment or page):
        if not any(item["url"] == video["url"] for item in attachments):
            attachments.append(video)

    inline: list[str] = []
    images = fragment or ""
    for tag in re.finditer(r"<img[^>]*>", images, re.S):
        raw = _attr(tag.group(0), "data-original") or _attr(tag.group(0), "src")
        if not raw:
            continue
        url = raw if raw.startswith("http") else "https:" + raw.lstrip(".")
        if not any(host in url for host in _IMAGE_HOSTS):
            continue
        if url not in inline:
            inline.append(url)

    votes = vote_counts(page)
    return {
        "title": title,
        "posted": _parse_day(date_value),
        "nick": _attr(attributes, "data-nick"),
        "uid": _attr(attributes, "data-uid"),
        "ip": _attr(attributes, "data-ip"),
        "body": body,
        "views": _view_views(page),
        "recommend": votes["up"],
        # 마이너 갤러리 응답에는 비추천 칸이 없다. 0 이 아니라 None 이다.
        "dislike": votes["down"],
        "attachments": attachments,
        "inline": inline,
    }


# --------------------------------------------------------------------- 댓글
def _hidden_value(page: str, name: str) -> str:
    """게시물 페이지의 숨은 input 값(`e_s_n_o`·`cvt`)."""
    match = re.search(r'id="%s"[^>]*?value="([^"]*)"' % re.escape(name), page or "")
    return html_lib.unescape(match.group(1)).strip() if match else ""


def _comment_text(memo: str) -> str:
    """댓글 본문 HTML → 글자.

    디시콘(움직이는 GIF·동영상)은 `<video>`·`<img>` 태그로만 오고 글자는 없다. 태그를
    지우면 빈 문자열이 되므로 디시콘 여부는 `parse_comments_payload` 가 따로 표시한다.
    """
    cleaned = _SCRIPT_RE.sub(" ", memo or "")
    cleaned = re.sub(r"<br\s*/?>", "\n", cleaned, flags=re.I)
    cleaned = _TAG_RE.sub("", cleaned)
    cleaned = html_lib.unescape(cleaned)
    cleaned = re.sub(r"[ \t\u00a0]+", " ", cleaned)
    lines = [line.strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def parse_comments_payload(text: str) -> dict:
    """댓글 AJAX 응답(JSON) → `{"total", "items", "error"}`.

    응답은 `{"total_cnt":23,"comments":[{...}]}` 이고 항목 하나가 댓글 또는 답글이다.
    `c_no` 가 부모 댓글 번호, `depth` 가 0(댓글)·1 이상(답글)이다. `total_cnt` 는 답글을
    빼고 세는 경우가 있어 실제 항목 수와 다르다(실측 23 vs 26). 페이징을 멈추려면 둘 중
    큰 쪽을 봐야 하므로 `max` 로 맞춘다.
    """
    payload = (text or "").strip()
    if not payload:
        return {"total": 0, "items": [], "error": "빈 응답"}
    try:
        data = json.loads(payload)
    except ValueError:
        marker = blocked_marker(payload)
        return {
            "total": 0,
            "items": [],
            "error": marker or "댓글이 JSON 이 아닙니다(%d바이트)" % len(payload),
        }
    if not isinstance(data, dict):
        return {"total": 0, "items": [], "error": "댓글 응답 형식이 다릅니다"}

    items: list[dict] = []
    for raw in data.get("comments") or []:
        if not isinstance(raw, dict):
            continue
        memo = str(raw.get("memo") or "")
        items.append(
            {
                "no": str(raw.get("no") or "").strip(),
                "parent": str(raw.get("c_no") or "").strip(),
                "depth": _int(raw.get("depth")),
                "nick": str(raw.get("name") or "").strip(),
                "uid": str(raw.get("user_id") or "").strip(),
                "ip": str(raw.get("ip") or "").strip(),
                "date": str(raw.get("reg_date") or "").strip(),
                "text": _comment_text(memo),
                "dccon": bool(re.search(r"<(?:img|video)\b", memo, re.I)),
                "deleted": str(raw.get("del_yn") or "").upper() == "Y"
                or str(raw.get("is_delete") or "") == "1",
            }
        )
    return {"total": max(_int(data.get("total_cnt")), len(items)), "items": items, "error": ""}


# -------------------------------------------------------------------- 갤로그
def parse_gallog_page(page: str) -> list[dict] | None:
    """갤로그 목록 HTML → 게시물 목록.

    갤로그 골격은 있는데 글이 없으면 빈 목록(`[]`)이다 — 공개 글이 0건인 사용자도
    정상 사용자다. 갤로그 페이지가 아예 아니면 None.

    갤로그(`/posting`, `/comment`)는 갤러리 목록과 마크업이 다르다. 항목이 `<li
    data-no>`이고, 안의 링크가 **게시물 원문**(`board/view?id=`·`no=`)을 가리킨다.
    그 링크에서 갤러리 ID와 게시물 번호를 읽으므로 한 갤로그에 섞인 여러 갤러리를
    그대로 처리할 수 있다. `data-no`는 갤로그 항목 번호라 게시물 번호가 아니다.

    목록에는 날짜만 있고 시각이 없다(`date_only`). 파일명·메타데이터 시각은 게시물
    페이지에서 읽는다.
    """
    if 'class="cont_listbox"' not in (page or ""):
        # 목록 컨테이너가 없다. 갤로그 골격(`gallog_wrap`)이 보이면 공개 글이 없는
        # 것이다(비공개·미니갤 글은 작성자만 볼 수 있다). 골격조차 없으면 목록 대신
        # 안내 페이지가 온 것이므로 구분해서 알린다.
        return [] if "gallog_wrap" in (page or "") else None
    body = page.split('class="cont_listbox"', 1)[1]
    posts: list[dict] = []
    seen: set[str] = set()
    for chunk in re.split(r"(?=<li\b)", body):
        header = re.match(r"<li\b([^>]*)>", chunk)
        if not header:
            continue
        link = _GALLOG_LINK_RE.search(chunk)
        if not link:
            continue
        href, board, no = link.group(1), link.group(2), link.group(3)
        if no in seen:
            continue
        seen.add(no)
        heading = re.search(r'<div class="galltit">(.*?)</div>', chunk, re.S)
        # 제목 옆 `[댓글수]`는 별도 표식이다. 그대로 두면 제목에 섞여 들어간다.
        title_html = re.sub(
            r'<span class="comment_num">.*?</span>',
            " ",
            heading.group(1) if heading else "",
            flags=re.S,
        )
        title = _text(title_html)
        reply = re.search(r'<span class="comment_num">\s*\[([\d,]+)\]', chunk)
        date_match = re.search(r'<span class="date">([^<]+)</span>', chunk)
        gallery_name = re.search(r'<span class="gall_name">([^<]*)</span>', chunk)
        posts.append(
            {
                "no": no,
                "board": board,
                "prefix": "mgallery/" if "/mgallery/" in href else "",
                "title": title,
                "comments": _int(reply.group(1)) if reply else 0,
                "posted": _parse_day(date_match.group(1) if date_match else ""),
                "date_only": True,
                "nick": "",
                "uid": "",
                "ip": "",
                "views": 0,
                "recommend": 0,
                "type": "",
                "gallery": _text(gallery_name.group(1)) if gallery_name else "",
                "post_url": href,
            }
        )
    return posts


def _gallog_service_code(session, url: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    """갤로그 검색 토큰(`service_code`)을 목록 페이지에서 읽는다."""
    try:
        page = session.get(url, timeout=timeout)
    except requests.RequestException:
        return ""
    match = _GALLOG_TOKEN_RE.search(getattr(page, "text", "") or "")
    return match.group(1) if match else ""


def _is_notice(post: dict) -> bool:
    """목록의 공지·고정글.

    `data-type="icon_notice"` 로 오고 `no`(게시물 번호)도 정상으로 달려 있다. 날짜만
    보면 몇 년 전 글이므로 증분 수집의 컷오프 판정을 1페이지에서 뒤집고, 전체 수집이면
    공지를 게시물처럼 내려받는다. 두 판정 모두에서 뺀다.
    """
    return "notice" in str(post.get("type") or "").lower()


def source_config(source) -> dict:
    """소스 dict 에서 병합된 config 를 꺼낸다(JSON 문자열도 받는다)."""
    merged: dict = {}
    for key in ("config", "effective_config"):
        raw = (source or {}).get(key)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw or "{}")
            except ValueError:
                raw = None
        if isinstance(raw, dict):
            merged.update(raw)
    return merged


def _text_list(value) -> list[str]:
    """config 의 필터 값(문자열·목록)을 비교용 소문자 목록으로 만든다."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    return [
        str(item).strip().casefold()
        for item in items
        if str(item or "").strip()
    ]


# 말머리가 없는 갤러리의 글을 고르는 값. 목록 행의 `gall_subject` 가 빈 갤러리가 있고
# (일반 갤러리 다수·마이너 일부), 그런 갤도 작성자·추천 조건으로 걸러 받고 싶다.
SUBJECT_NONE = "없음"
_SUBJECT_NONE_ALIASES = frozenset((SUBJECT_NONE, "none", "-"))


def _normalize_subject(value) -> str:
    """필터 값·목록 행의 말머리 → 비교용 키. 빈 말머리는 `없음` 으로 모은다."""
    text = str(value or "").strip().casefold()
    if not text or text in _SUBJECT_NONE_ALIASES:
        return SUBJECT_NONE
    return text


def collection_filters(source) -> dict:
    """소스 config 의 로컬 필터(말머리·작성자).

    디시 검색은 인덱스에 잡힌 글만 돌려주고(수백 건에서 끊긴다), 말머리로 좁힌 검색은
    페이지 파라미터를 아예 무시한다. 검색으로 닿지 않는 과거 글은 갤러리 목록을 끝까지
    훑으면서 목록 행을 걸러 찾는 수밖에 없다. 그때 쓸 조건이 이 값들이다.

    ``filter_subject``(말머리)와 ``filter_author``(닉네임·고정 아이디·IP 중 아무거나)
    둘 다 있으면 모두 만족해야 한다.

    ``filter_subject_recommend`` 는 말머리별 추천 하한이다(`{"일반": 10}`). 그림글은
    ``창작`` 말머리에만 있지 않아서(일반·대회에도 있다) 말머리를 넓히면 잡담까지 딸려
    온다. 그때 말머리마다 "이만큼 추천받은 것만" 이라는 문턱을 둔다.

    말머리가 없는 갤러리(목록 행의 ``gall_subject`` 가 빈 갤러리)는 ``없음`` 으로 고른다.
    """
    config = source_config(source)
    return {
        "subject": [_normalize_subject(item) for item in _text_list(config.get("filter_subject"))],
        "author": _text_list(config.get("filter_author")),
        "subject_recommend": _recommend_floor(config.get("filter_subject_recommend")),
    }


def _recommend_floor(value) -> dict:
    """설정의 말머리별 추천 하한 → ``{말머리(소문자): 최소 추천수}``."""
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            value = None
    if not isinstance(value, dict):
        return {}
    floor: dict[str, int] = {}
    for name, minimum in value.items():
        key = str(name or "").strip().casefold()
        try:
            count = int(minimum)
        except (TypeError, ValueError):
            continue
        if key:
            floor[key] = max(0, count)
    return floor


# ------------------------------------------------------------------- 키 스펙
# 수집 조건은 메모 문장이 아니라 키 한 줄로 적는다. 사람이 읽고 코드가 그대로
# 해석하므로, 메모에 적어 둔 지시를 사람이 다시 읽어 설정으로 옮겨 적을 일이 없다.
#
#     gallery(minor):furry, search(writer):어스름빛, 개념글, 말머리:창작+일반(추천>9)
#
# 토큰은 `,` 로 나눈다. 값이 여럿이면 `+` 로 잇는다(`작성자:어스름빛+fer1597`).
#
#     gallery(minor|major):<갤러리 ID>   마이너/일반 갤러리
#     search(<종류>):<검색어>            검색 대상 — search_name·search_subject …
#     말머리:<이름>  (head:)             목록 행 로컬 필터(말머리)
#     작성자:<이름>  (writer:)           목록 행 로컬 필터(작성자)
#     개념글                             개념글만(exception_mode=recommend)
#
# 말머리 뒤에 `(추천>N)` 을 붙이면 그 말머리에만 추천 하한이 걸린다. 창작 글은 다 받고
# 일반 글은 추천 10 이상만 받는 식이다(`말머리:창작+일반(추천>9)`).
KEY_SPEC_CONCEPT = "개념글"
KEY_SPEC_SEARCH_TYPES = {
    "writer": "search_name",
    "작성자": "search_name",
    "name": "search_name",
    "nick": "search_name",
    "title": "search_subject",
    "제목": "search_subject",
    "subject": "search_subject",
    "말머리": "search_subject",
    "content": "search_memo",
    "내용": "search_memo",
    "comment": "search_comment",
    "댓글": "search_comment",
    "all": "search_subject_memo",
}
# 스펙으로 다시 적을 때 쓰는 이름. 읽기 쉬운 쪽 하나만 고른다.
KEY_SPEC_SEARCH_LABELS = {
    "search_name": "writer",
    "search_subject": "title",
    "search_memo": "content",
    "search_comment": "comment",
    "search_subject_memo": "all",
}
KEY_SPEC_SUBJECT_LABELS = ("말머리", "head")
KEY_SPEC_AUTHOR_LABELS = ("작성자", "writer", "author", "nick")
# 댓글 작성자 배제. 갤러리에는 뉴스 링크를 도배하는 봇(`댓글돌이`)이 있어 댓글 수를
# 부풀리고 뷰어를 링크 목록으로 만든다. 닉네임은 바뀌므로 고정 아이디·IP 까지 `작성자`
# 필터와 같은 방식으로 본다.
KEY_SPEC_COMMENT_EXCLUDE_LABELS = ("댓글제외", "comment-exclude", "comment_exclude")
# 말머리별 추천 하한은 말머리 토큰에 괄호로 붙인다 — `말머리:창작+일반(추천>9)`.
# 말머리를 넓히면(창작 → 창작+일반) 잡담까지 딸려 오므로, 넓힌 말머리에만 문턱을 둔다.
KEY_SPEC_RECOMMEND_LABEL = "추천>"
_KEY_SPEC_RECOMMEND_RE = re.compile(r"^(?P<name>.+?)\(\s*추천\s*(?P<op>>=|>|≥)\s*(?P<min>\d+)\s*\)$")
_KEY_SPEC_SPLIT_RE = re.compile(r"[,\n]")
_KEY_SPEC_VALUE_RE = re.compile(r"[+＋]")


def _spec_values(text) -> list[str]:
    """`어스름빛+fer1597` 처럼 한 토큰에 담은 여러 값을 나눈다."""
    return [
        part.strip()
        for part in _KEY_SPEC_VALUE_RE.split(str(text or ""))
        if part.strip()
    ]


def _raw_list(value) -> list[str]:
    """config 의 필터 값을 저장 표기 그대로(소문자화 없이) 목록으로 만든다."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    return [str(item).strip() for item in items if str(item or "").strip()]


def render_key_spec(spec: dict) -> str:
    """대상 명세 → 키 스펙 한 줄. `parse_key_spec` 과 왕복한다."""
    kind = spec.get("kind") or KIND_GALLERY
    if kind == KIND_GALLOG:
        return "gallog:%s" % (spec.get("uid") or "?")
    if kind == KIND_POST:
        return "post:%s/%s" % (spec.get("board") or "?", spec.get("no") or "?")
    parts = []
    board = str(spec.get("board") or "").strip()
    if board:
        parts.append(
            "gallery(%s):%s"
            % ("minor" if (spec.get("prefix") or "") == "mgallery/" else "major", board)
        )
    params = spec.get("params") or {}
    keyword = str(params.get("s_keyword") or "").strip()
    if keyword:
        label = KEY_SPEC_SEARCH_LABELS.get(str(params.get("s_type") or ""), "title")
        parts.append("search(%s):%s" % (label, keyword))
    if str(params.get("exception_mode") or "") == "recommend":
        parts.append(KEY_SPEC_CONCEPT)
    filters = spec.get("filters") or {}
    floor = _recommend_floor(filters.get("subject_recommend"))
    for label, values, gated in (
        (KEY_SPEC_SUBJECT_LABELS[0], filters.get("subject"), True),
        (KEY_SPEC_AUTHOR_LABELS[0], filters.get("author"), False),
    ):
        items = [
            _key_spec_subject(item, floor) if gated else str(item).strip()
            for item in (values or [])
            if str(item or "").strip()
        ]
        if items:
            parts.append("%s:%s" % (label, "+".join(items)))
    excludes = [
        str(item).strip()
        for item in (filters.get("comment_exclude") or [])
        if str(item or "").strip()
    ]
    if excludes:
        parts.append("%s:%s" % (KEY_SPEC_COMMENT_EXCLUDE_LABELS[0], "+".join(excludes)))
    return ", ".join(parts)


def _key_spec_subject(name, floor: dict) -> str:
    """말머리 1개 → 스펙 표기. 추천 하한이 있으면 `일반(추천>9)` 로 붙인다."""
    text = str(name or "").strip()
    minimum = floor.get(text.casefold())
    if not minimum:
        return text
    return "%s(%s%d)" % (text, KEY_SPEC_RECOMMEND_LABEL, max(0, minimum - 1))


def parse_key_spec(value) -> dict | None:
    """키 스펙 한 줄 → 수집 명세. 스펙이 아니면 None.

    돌려주는 dict 는 `parse_target` 과 같은 자리(`kind`·`board`·`prefix`·`params`)에
    `filters`(목록 행 로컬 필터)와 `text`(정규화된 스펙)를 더한 모양이다. 갤러리 ID 가
    없으면 주소를 만들 수 없으므로 None — 검색어만 적은 스펙은 받지 않는다.
    """
    text = str(value or "").strip()
    # 붙여넣은 주소는 스펙이 아니다. `:` 가 있어도 프로토콜이 먼저다.
    if not text or "://" in text:
        return None
    board = ""
    prefix = ""
    params: dict = {}
    filters: dict = {
        "subject": [],
        "author": [],
        "subject_recommend": {},
        "comment_exclude": [],
    }
    found = False
    for chunk in _KEY_SPEC_SPLIT_RE.split(text):
        token = chunk.strip()
        if not token:
            continue
        label, separator, raw = token.partition(":")
        label = label.strip()
        value_text = raw.strip()
        if not separator:
            if label.casefold() == KEY_SPEC_CONCEPT.casefold():
                params["exception_mode"] = "recommend"
                found = True
            continue
        if not value_text:
            continue
        base, _, meta = label.partition("(")
        base = base.strip().casefold()
        meta = meta.rstrip(")").strip().casefold()
        if base == "gallery":
            board = value_text.lstrip("@").strip()
            prefix = "mgallery/" if meta in ("minor", "마이너") else ""
            found = bool(board) or found
        elif base == "search":
            params["s_type"] = KEY_SPEC_SEARCH_TYPES.get(meta) or "search_subject"
            params["s_keyword"] = value_text
            found = True
        elif base in KEY_SPEC_SUBJECT_LABELS:
            for name in _spec_values(value_text):
                gated = _KEY_SPEC_RECOMMEND_RE.match(name)
                if gated:
                    minimum = int(gated.group("min"))
                    if gated.group("op") == ">":
                        minimum += 1
                    plain = gated.group("name").strip()
                    filters["subject_recommend"][plain.casefold()] = minimum
                    name = plain
                filters["subject"].append(name)
            found = True
        elif base in KEY_SPEC_AUTHOR_LABELS:
            filters["author"].extend(_spec_values(value_text))
            found = True
        elif base in KEY_SPEC_COMMENT_EXCLUDE_LABELS:
            filters["comment_exclude"].extend(_spec_values(value_text))
            found = True
    if not found or not board:
        return None
    kind = KIND_SEARCH if params.get("s_keyword") else KIND_GALLERY
    spec = {
        "kind": kind,
        "board": board,
        "prefix": prefix,
        "params": params,
        "filters": filters,
        "page_size": _page_size(params, GALLERY_PAGE_SIZE if kind == KIND_GALLERY else COMPACT_PAGE_SIZE),
    }
    spec["text"] = render_key_spec(spec)
    return spec


def key_spec(source) -> str:
    """소스의 지금 설정 → 키 스펙 한 줄.

    저장 값을 읽는 게 아니라 주소·config 에서 매번 계산한다. 메모처럼 사람이 손으로
    적어 두는 값이 수집 조건과 어긋날 자리를 없애기 위해서다.
    """
    target = parse_target(source) or {}
    config = source_config(source)
    spec = dict(target)
    spec["filters"] = {
        "subject": _raw_list(config.get("filter_subject")),
        "author": _raw_list(config.get("filter_author")),
        "subject_recommend": _recommend_floor(config.get("filter_subject_recommend")),
        "comment_exclude": _raw_list(config.get("filter_comment_exclude")),
    }
    return render_key_spec(spec)


def expand_key_spec(payload, *, site=None) -> dict | None:
    """소스 payload 의 `key`(또는 `url`)가 키 스펙이면 url·key·config 로 펼친다.

    스펙이 아니면 None — 부르는 쪽은 payload 를 그대로 쓴다. 스펙의 말머리·작성자는
    저장된 필터를 **대체**한다(적어 둔 스펙이 곧 지시이므로, 예전 값이 남아 조건이
    겹치는 편이 더 위험하다).
    """
    if not isinstance(payload, dict):
        return None
    resolved_site = str(site or payload.get("site") or "").strip()
    if resolved_site and not is_dcinside(resolved_site):
        return None
    spec = parse_key_spec(payload.get("key")) or parse_key_spec(payload.get("url"))
    if spec is None:
        return None
    config = payload.get("config")
    config = dict(config) if isinstance(config, dict) else {}
    for name, values in (
        ("filter_subject", spec["filters"]["subject"]),
        ("filter_author", spec["filters"]["author"]),
    ):
        if values:
            config[name] = ", ".join(values)
    # 말머리를 적었으면 그 하한도 스펙이 정한 값으로 맞춘다. 적지 않은 스펙에서 예전
    # 하한이 남아 있으면, 문턱이 조용히 붙은 채로 수집이 돈다.
    if spec["filters"]["subject"]:
        config["filter_subject_recommend"] = dict(spec["filters"].get("subject_recommend") or {})
    # 댓글 배제는 적었을 때만 건다. 키 칸을 다른 이유로 고쳐 저장했다고 해서 이미 걸어 둔
    # 배제가 조용히 풀리면, 봇 댓글이 다시 쌓이기 시작한다(설정 화면에서 지울 수 있다).
    excludes = spec["filters"].get("comment_exclude") or []
    if excludes:
        config["filter_comment_exclude"] = ", ".join(excludes)
    params = dict(spec.get("params") or {})
    params["id"] = spec["board"]
    return {
        "site": resolved_site or SITE,
        "key": spec["board"],
        "url": "%s/%sboard/lists/?%s"
        % (ROOT, spec.get("prefix") or "", urlencode(params)),
        "config": config,
    }


def _config_flag(source, name: str) -> bool:
    """config 의 켜기/끄기 값. 설정이 없으면 켜짐으로 본다.

    기본을 켜짐으로 두는 이유는, 설정이 없는 기존 소스가 조용히 덜 모으기 시작하면
    기록이 반쪽이 된 걸 나중에야 알게 되기 때문이다. 끄는 쪽은 명시적으로 적는다.
    """
    value = source_config(source).get(name)
    if value is None:
        return True
    return str(value).strip().casefold() not in ("0", "false", "no", "off", "")


def comments_enabled(source) -> bool:
    """댓글까지 남길지. config `collect_comments` 가 false 일 때만 끈다.

    기본값이 켜짐인 이유는 목록 행이 이미 댓글 수를 알려주기 때문이다. 댓글이 0건인 글에는
    요청을 하나도 더 보내지 않으므로, 켜 두어도 실제 비용은 댓글이 달린 글 수만큼이다.
    이 값을 끄는 것이 세 항목 중 유일하게 요청 수를 줄인다(본문·지표는 이미 받은 게시물
    페이지에서 읽는 값이라 요청이 늘지 않는다).
    """
    return _config_flag(source, "collect_comments")


def body_enabled(source) -> bool:
    """본문을 글 기록에 남길지. config `collect_body`."""
    return _config_flag(source, "collect_body")


def metrics_enabled(source) -> bool:
    """추천·비추·조회 지표를 글 기록에 남길지. config `collect_metrics`.

    끄면 글 기록에 `views`·`recommend`·`dislike` 가 없다. 색인은 이 값이 없으면 0 으로
    보고(추천 순위에서 뒤로 밀린다), 뷰어는 지표 줄을 비워 둔다.
    """
    return _config_flag(source, "collect_metrics")


def comment_exclusions(source) -> list[str]:
    """댓글에서 뺄 작성자 목록. config ``filter_comment_exclude``.

    갤러리에는 같은 댓글(뉴스 링크·짤)을 반복해서 다는 계정이 있고, 이 작가 글에서는
    ``댓글돌이`` 하나가 댓글의 13%를 차지했다. 그대로 두면 댓글 수가 부풀고 뷰어가
    링크 목록이 된다. 닉네임·고정 아이디·IP 중 하나라도 맞으면 그 작성자로 본다.
    """
    return _text_list(source_config(source).get("filter_comment_exclude"))


def incremental_extra_pages(source) -> int:
    """증분 수집이 날짜 기준을 지난 뒤 더 볼 목록 페이지 수(0~EXTRA_PAGES_MAX).

    디시 목록은 글이 삭제되면 아래 글이 위로 밀린다. 1페이지에서 날짜 기준을 만나자마자
    멈추면, 밀려 내려온 새 글이 다음 실행의 기준 시점(마지막 성공)보다 과거가 되어
    영영 수집되지 않는다. 소스 설정 ``incremental_extra_pages`` 로 몇 쪽까지 더 볼지
    정한다. 0 이면 그 페이지에서 바로 멈춘다.

    설정이 없거나 숫자가 아니면 ``DEFAULT_EXTRA_PAGES`` 로 본다. 새 소스가 아무 설정 없이
    만들어졌을 때 이 구멍이 그대로 남는 쪽이 더 위험하기 때문이다. 0 을 적으면 꺼진다.
    """
    raw = source_config(source).get("incremental_extra_pages")
    text = str(raw if raw is not None else "").strip()
    if not text:
        return DEFAULT_EXTRA_PAGES
    try:
        value = int(float(text))
    except (TypeError, ValueError):
        return DEFAULT_EXTRA_PAGES
    return max(0, min(EXTRA_PAGES_MAX, value))


def post_selected(post: dict, filters: dict | None) -> bool:
    """목록 행이 로컬 필터를 통과하는가.

    작성자는 닉네임이 바뀌고 익명 글은 IP 로만 구분된다. 목록 행이 주는 값
    (`data-nick`·`data-uid`·`data-ip`) 중 하나라도 맞으면 같은 작성자로 본다.
    """
    if not filters:
        return True
    subjects = filters.get("subject") or []
    # 말머리가 없는 글은 `없음` 으로 본다. 목록 행이 빈 말머리를 주는 갤러리에서
    # 말머리 필터를 비우지 않고도 그 글만(또는 함께) 고를 수 있다.
    subject = _normalize_subject(post.get("subject"))
    if subjects and subject not in subjects:
        return False
    # 말머리별 추천 하한. 목록 행이 추천 수를 안 주면 0 으로 보고 거른다 — 문턱을
    # 넘었다고 잘못 판정해 잡담을 들이는 쪽보다 놓치는 쪽이 낫다(동기화가 따로 메운다).
    floor = filters.get("subject_recommend") or {}
    if floor:
        minimum = floor.get(subject)
        if minimum is not None and int(post.get("recommend") or 0) < minimum:
            return False
    authors = filters.get("author") or []
    if authors:
        candidates = {
            str(post.get(field) or "").strip().casefold()
            for field in ("nick", "uid", "ip")
        }
        if not (candidates & set(authors)):
            return False
    return True


def _older_than(posted, cutoff, date_only=False) -> bool:
    """컷오프보다 오래된 게시물인가.

    갤로그 목록은 날짜만 주므로 그대로 비교하면 같은 날 새 글이 잘린다. 시각을 모르면
    날짜만 비교한다.
    """
    if posted is None or cutoff is None:
        return False
    if date_only:
        return posted.date() < cutoff.date()
    return posted < cutoff


# -------------------------------------------------------------------- 파일명
def safe_filename_part(value, limit: int | None = None) -> str:
    """파일명 조각 정리. 괄호·구분자는 앱 파서가 쓰므로 제거한다."""
    text = _ILLEGAL_RE.sub("", _WS_RE.sub(" ", str(value or "")))
    text = text.replace("(", "").replace(")", "").strip(" .-")
    if limit and len(text) > limit:
        text = text[:limit].rstrip(" .-")
    return text


def build_filename(posted, author, no, num, title, ext, original=None) -> str:
    stamp = (posted or datetime.now()).strftime("%Y-%m-%d %H%M%S")
    name = safe_filename_part(author, 40) or "ㅇㅇ"
    subject = safe_filename_part(title, 60) or "dcinside"
    # 원본 첨부파일 이름(`IMG_0500.jpg` → `IMG_0500`)은 괄호 **안**에 붙인다. 괄호 밖에
    # 붙이면 `{번호}-{순번}(...)` 규약이 깨져 색인·중복 판정이 파일명을 읽지 못한다.
    # DC 는 이미지 첨부를 UUID(`01a26c61-b5f7-73d4-b186-c4a3a050ffe1.jpg`)로 저장하고 그
    # 이름을 "원본 첨부파일"로 보여 준다. 중간에서 자르면 원문과 대조할 수 없으므로 첨부
    # 이름은 통째로 두고, 남는 길이만큼만 제목을 줄인다.
    attachment = safe_filename_part(os.path.splitext(str(original or ""))[0], 40)
    if attachment and attachment != subject:
        budget = max(0, 90 - len(attachment) - 3)
        title_part = subject[:budget].rstrip(" .-")
        subject = "%s - %s" % (title_part, attachment) if title_part else attachment
    extension = (ext or "jpg").lower().lstrip(".") or "jpg"
    return "%s - %s - dcinside - %s-%d(%s).%s" % (stamp, name, no, num, subject, extension)


# --------------------------------------------------------------------- 수집
def build_session(cookie_path: str | None = None, proxy: str | None = None) -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
        }
    )
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    if cookie_path and os.path.isfile(cookie_path):
        jar = http.cookiejar.MozillaCookieJar(cookie_path)
        try:
            jar.load(ignore_discard=True, ignore_expires=True)
            session.cookies.update(jar)
        except (OSError, http.cookiejar.LoadError):
            pass
    return session


def blocked_marker(page: str) -> str:
    """차단·인증 안내가 섞인 응답이면 그 문구. 목록이 빈 것과 구분하는 데 쓴다."""
    text = page or ""
    for marker in BLOCK_MARKERS:
        if marker in text:
            return marker
    return ""


def _fetch(session, url: str, *, timeout: int, retries: int, headers=None, data=None):
    """페이지 1건 요청 → (응답, 실패 사유).

    과거 페이지를 훑는 동안 디시는 429·5xx 를 섞어 준다. 한 번 받고 포기하면 그 소스는
    "목록이 비었다"로 끝나므로 간격을 늘려 다시 시도한다. 재시도로도 안 되면 응답 대신
    사유를 돌려주고 호출부가 오류로 남긴다.

    `data` 를 주면 POST 로 보낸다. 댓글 목록 AJAX 가 POST 만 받는다.
    """
    attempts = max(1, int(retries or 0) + 1)
    reason = ""
    for attempt in range(1, attempts + 1):
        try:
            if data is None:
                response = session.get(url, timeout=timeout, headers=headers)
            else:
                response = session.post(url, data=data, timeout=timeout, headers=headers)
        except requests.RequestException as exc:
            reason = "요청 실패: %s" % exc.__class__.__name__
        else:
            if response.status_code in RETRY_STATUS:
                reason = "HTTP %d" % response.status_code
            elif response.status_code == 200 and not (response.text or "").strip():
                # 디시는 요청이 몰리면 200 + **0바이트**로 답한다. 목록 끝(0건 페이지)도
                # 골격 HTML 은 오므로 빈 본문은 차단이다. 끝으로 오인하지 않게 재시도한다.
                reason = "빈 응답(HTTP 200)"
            else:
                return response, ""
            if attempt >= attempts:
                return None, reason
        if attempt < attempts:
            time.sleep(min(30.0, 2 ** attempt) + random.random())
    return None, reason or "알 수 없는 오류"


def filter_comments(items, exclude=None) -> tuple[list[dict], int]:
    """배제 목록에 걸린 댓글과 그 답글을 뺀다 → `(남은 댓글, 뺀 수)`.

    답글은 부모 번호로만 붙는다. 부모를 빼 놓고 답글을 남기면 화면에서 붙을 자리가 없는
    줄이 남으므로 함께 뺀다. 디시는 부모를 먼저 주므로 한 번만 훑어도 되지만, 순서가
    뒤집힌 응답이 와도 새지 않게 부모가 빠질 때까지 되풀이한다.
    """
    wanted = {str(value).strip().casefold() for value in (exclude or [])} - {""}
    if not wanted:
        return [item for item in (items or []) if isinstance(item, dict)], 0
    pending = [item for item in (items or []) if isinstance(item, dict)]
    dropped: set[str] = set()
    removed = 0
    while True:
        kept: list[dict] = []
        changed = False
        for item in pending:
            identity = {
                str(item.get(field) or "").strip().casefold()
                for field in ("nick", "uid", "ip")
            } - {""}
            parent = str(item.get("parent") or "").strip()
            if identity & wanted or (parent and parent in dropped):
                number = str(item.get("no") or "").strip()
                if number:
                    dropped.add(number)
                removed += 1
                changed = True
                continue
            kept.append(item)
        pending = kept
        if not changed:
            return pending, removed


def fetch_comments(
    session,
    page_url: str,
    page_html: str,
    board: str,
    no,
    *,
    prefix: str = "",
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = 2,
    sleep_request=None,
    cancelled=None,
    max_pages: int = COMMENT_MAX_PAGES,
    exclude=None,
) -> dict:
    """게시물 1건의 댓글 전체 → `{"total", "items", "excluded", "error"}`.

    게시물 페이지에서 읽은 `e_s_n_o`·`cvt` 토큰이 없으면 요청 자체가 거부되므로(200 +
    "정상적인 접근이 아닙니다.") 페이지를 이미 받은 호출부가 그 HTML 을 넘긴다.
    """
    token = _hidden_value(page_html, "e_s_n_o")
    if not token:
        return {
            "total": 0,
            "items": [],
            "error": "댓글 토큰(e_s_n_o)이 없습니다(차단·비로그인 응답)",
        }
    headers = {
        "Referer": page_url,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    }
    base = {
        "id": board,
        "no": str(no),
        # 비우면 거부된다. 갤러리 ID·게시물 번호를 그대로 넣는다.
        "cmt_id": board,
        "cmt_no": str(no),
        "focus_cno": "",
        "focus_pno": "",
        "e_s_n_o": token,
        "cvt": _hidden_value(page_html, "cvt"),
        "sort": "D",
        "prevCnt": "",
        "_GALLTYPE_": "M" if "mgallery/" in (prefix or "") else "",
        "secret_article_key": "",
        "clean": "",
        "nptest": "",
    }

    items: list[dict] = []
    # 이미 담은 댓글 번호. 마지막 쪽을 넘겨 요청하면 같은 댓글이 다시 오므로 걸러 낸다.
    seen: set[str] = set()
    total = 0
    error = ""
    for page in range(1, max(1, int(max_pages)) + 1):
        if cancelled is not None and cancelled():
            break
        response, failure = _fetch(
            session,
            COMMENT_URL,
            timeout=timeout,
            retries=retries,
            headers=headers,
            data=dict(base, comment_page=str(page)),
        )
        if response is None:
            error = "댓글 조회 실패: %s" % failure
            break
        parsed = parse_comments_payload(response.text)
        if parsed["error"]:
            error = parsed["error"]
            break
        page_items = parsed["items"]
        total = max(total, parsed["total"])
        fresh = [item for item in page_items if not item["no"] or item["no"] not in seen]
        for item in fresh:
            if item["no"]:
                seen.add(item["no"])
        items.extend(fresh)
        # 빈 페이지이거나, 새 댓글이 하나도 없거나(마지막 쪽을 넘겨 같은 쪽을 받았다),
        # 받은 수가 전체에 닿으면 그만 넘긴다. 쪽당 건수는 글마다 다르므로(실측 70건 안팎)
        # 건수로 끝을 계산하지 않는다.
        if not fresh or len(items) >= total:
            break
        # 댓글 페이지 요청도 사이트 요청이다. 목록·게시물과 같은 간격을 둔다.
        if not _sleep_between(sleep_request, cancelled):
            break
    # 배제는 페이징이 끝난 뒤에 건다. 쪽을 넘길지 판단하는 값(`total`·항목 수)은 서버가
    # 준 원본이어야 한다 — 미리 빼면 "전체에 닿았다"는 조건이 영영 성립하지 않는다.
    raw_total = max(total, len(items))
    kept, removed = filter_comments(items, exclude)
    # 남은 댓글이 전체에 닿지 못한 채 끝났다면(차단·상한) 그 사실은 남긴다. 빼고 남은
    # 수를 전체로 쓰면 뷰어가 "덜 받았다"를 표시할 근거를 잃는다.
    return {
        "total": max(len(kept), raw_total - removed),
        "items": kept,
        "excluded": removed,
        "error": error,
    }



def resolve_cutoff(date_after=None, date_filter=None) -> datetime | None:
    """수집 시작 시점. `date-after`(YYYY-MM-DD)와 gallery-dl 필터식 둘 다 받는다."""
    for raw in (date_after, date_filter):
        text = str(raw or "").strip()
        if not text:
            continue
        if re.fullmatch(r"\d{4},\d{1,2},\d{1,2}(,\d{1,2},\d{1,2},\d{1,2})?", text):
            parts = [int(part) for part in text.split(",")]
            while len(parts) < 6:
                parts.append(0)
            try:
                return datetime(*parts[:6])
            except ValueError:
                continue
        parsed = utils.parse_datetime(text)
        if parsed is not None:
            return parsed
    return None


def incomplete_marker_path(directory: str, no) -> str:
    """첨부 일부만 받은 게시물의 표식 파일 경로."""
    return os.path.join(
        str(directory or ""), utils.METADATA_DIRNAME, INCOMPLETE_PREFIX + str(no)
    )


def mark_incomplete(directory: str, no) -> None:
    """게시물을 다 받지 못했다고 표시한다. 다음 실행이 이 글을 다시 시도한다."""
    path = incomplete_marker_path(directory, no)
    try:
        utils.ensure_dir(os.path.dirname(path))
        with open(path, "a", encoding="utf-8"):
            pass
    except OSError:
        # 표식을 못 남겨도 수집을 멈추지 않는다. 최악의 경우 예전처럼 파일 기준으로
        # 건너뛰지만, 다운로드 자체를 실패시키지는 않는다.
        pass


def clear_incomplete(directory: str, no) -> None:
    """게시물의 첨부를 모두 받았으므로 표식을 지운다."""
    path = incomplete_marker_path(directory, no)
    try:
        os.remove(path)
    except OSError:
        pass


def incomplete_post_ids(directory: str) -> set[str]:
    """첨부 일부만 받아 둔 게시물 번호(`.metadata/.dc_incomplete_<no>`)."""
    folder = os.path.join(str(directory or ""), utils.METADATA_DIRNAME)
    found: set[str] = set()
    try:
        names = os.listdir(folder)
    except OSError:
        return found
    for name in names:
        if name.startswith(INCOMPLETE_PREFIX):
            post_id = name[len(INCOMPLETE_PREFIX) :].strip()
            if post_id:
                found.add(post_id)
    return found


def existing_post_ids(directory: str) -> set[str]:
    """이미 저장된 게시물 번호. 파일명 규약에서 읽으므로 DB 없이도 판정된다.

    첨부가 여러 개인 글은 **일부만** 받고 실패할 수 있다. 그러면 파일명만으로는 이미
    받은 글로 보여 다음 실행이 그 글을 영영 건너뛴다(남은 첨부는 영원히 빠진다).
    그래서 부분 실패 표식이 있는 번호는 빼서 재시도 대상으로 남긴다.
    """
    from .post_index import parse_filename

    found: set[str] = set()
    if not directory or not os.path.isdir(directory):
        return found
    for root, dirs, files in os.walk(directory):
        dirs[:] = [name for name in dirs if name not in utils.EXCLUDED_DIRNAMES]
        for name in files:
            lowered = name.lower()
            if lowered.endswith(".part") or lowered.endswith(".json"):
                continue
            post_id = parse_filename(name).get("post_id")
            if post_id:
                found.add(str(post_id))
    return found - incomplete_post_ids(directory)


def _sleep_between(sleep_request, cancelled) -> bool:
    low, high = DEFAULT_SLEEP
    if isinstance(sleep_request, (list, tuple)) and sleep_request:
        try:
            low = float(sleep_request[0])
            high = float(sleep_request[-1])
        except (TypeError, ValueError):
            low, high = DEFAULT_SLEEP
    delay = random.uniform(min(low, high), max(low, high))
    waited = 0.0
    while waited < delay:
        if cancelled is not None and cancelled():
            return False
        time.sleep(min(0.2, delay - waited))
        waited += 0.2
    return True


def _sniff_extension(payload: bytes) -> str:
    """내려받은 바이트로 확장자를 판정한다.

    DC 의 인라인 이미지 URL 은 `viewimage.php`·`dccon.php` 처럼 확장자가 없어서
    URL 만 보고 붙이면 `.php` 가 된다(짤방·움직이는 GIF 에서 실제로 그랬다).
    """
    head = payload[:16]
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG"):
        return "png"
    if head.startswith(b"GIF8"):
        return "gif"
    if head.startswith(b"RIFF") and payload[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"BM"):
        return "bmp"
    if payload[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "webm"
    return ""


def _download(session, url: str, temp: str, referer: str, *, retries: int = 2, timeout: int = DEFAULT_TIMEOUT):
    """이미지 1건을 `temp` 로 내려받는다 → (성공, 사유, 스니핑한 확장자, 원본 이름)."""
    reason = ""
    attempts = max(1, int(retries or 1) + 1)
    for attempt in range(attempts):
        try:
            response = session.get(url, headers={"Referer": referer}, timeout=timeout)
        except requests.RequestException as exc:
            reason = "요청 실패: %s" % exc.__class__.__name__
            time.sleep(min(4.0, 0.8 * (attempt + 1)))
            continue
        if response.status_code != 200:
            reason = "HTTP %d" % response.status_code
            if response.status_code in (403, 404):
                break
            time.sleep(min(4.0, 0.8 * (attempt + 1)))
            continue
        payload = response.content or b""
        if len(payload) < MIN_IMAGE_BYTES:
            # Referer 누락·차단 시 DC 가 200 + 0바이트로 응답한다.
            reason = "빈 응답(%d바이트) — Referer 거부 가능" % len(payload)
            break
        try:
            utils.ensure_dir(os.path.dirname(temp) or ".")
            with open(temp, "wb") as handle:
                handle.write(payload)
        except OSError as exc:
            reason = "저장 실패: %s" % exc
            break
        return True, "", _sniff_extension(payload), _content_disposition_name(response.headers)
    try:
        if os.path.exists(temp):
            os.remove(temp)
    except OSError:
        pass
    return False, reason or "알 수 없는 오류", "", ""


def poster_path(directory: str, media_name: str, ext: str = "jpg") -> str:
    """동영상 첨부 1건의 포스터 경로 — 미디어 파일명의 확장자만 바꿔 둔다.

    파일명 규약(`{번호}-{순번}(...)`)을 그대로 물려받으므로 서버는 대표 미디어 이름만
    으로 포스터를 찾는다. 색인·집계는 `.metadata` 를 제외하므로 첨부 수가 늘지 않는다.
    """
    stem = os.path.splitext(os.path.basename(str(media_name or "")))[0]
    return os.path.join(directory, utils.METADATA_DIRNAME, POSTER_DIRNAME, "%s.%s" % (stem, ext))


def find_poster(directory: str, media_name: str) -> str | None:
    """저장된 포스터 경로(없으면 None). 확장자는 내려받은 바이트가 정한다."""
    stem = os.path.splitext(os.path.basename(str(media_name or "")))[0]
    if not stem:
        return None
    folder = os.path.join(directory, utils.METADATA_DIRNAME, POSTER_DIRNAME)
    for extension in ("jpg", "png", "gif", "webp"):
        candidate = os.path.join(folder, "%s.%s" % (stem, extension))
        if os.path.isfile(candidate):
            return candidate
    return None


def _save_poster(
    session,
    directory: str,
    media_name: str,
    poster_url: str,
    referer: str,
    *,
    retries: int = 1,
    timeout: int = DEFAULT_TIMEOUT,
) -> str | None:
    """동영상 첨부의 포스터를 썸네일로 저장한다 → 저장 경로(실패하면 None).

    포스터는 없어도 영상은 재생되므로 실패를 수집 오류로 세지 않는다. 확장자를 모르면
    받은 바이트로 판정하고, 그래도 모르면 `jpg` 로 둔다.
    """
    if not poster_url:
        return None
    saved = find_poster(directory, media_name)
    if saved:
        return saved
    temp = poster_path(directory, media_name, "part")
    ok, _reason, sniffed, _remote = _download(
        session, poster_url, temp, referer, retries=retries, timeout=timeout
    )
    if not ok:
        return None
    target = poster_path(directory, media_name, sniffed or "jpg")
    try:
        utils.ensure_dir(os.path.dirname(target))
        os.replace(temp, target)
    except OSError:
        try:
            os.remove(temp)
        except OSError:
            pass
        return None
    return target


def records_directory(directory: str) -> str:
    """글 기록 폴더(`.metadata/posts`)."""
    return os.path.join(str(directory or ""), utils.METADATA_DIRNAME, POST_DIRNAME)


def post_file_path(directory: str, board, no) -> str:
    """게시물 1건의 본문·댓글 기록 경로(쓰기용).

    이름은 사이트 공통 규칙(`<site>-<번호>.json`)을 쓴다. 예전에는 갤러리 이름을
    접두사로 썼고(`<갤러리>-<번호>.json`), 그 이름으로 남은 기록은 `post_file_find`
    가 찾는다(`post_store.find_path`).
    """
    return post_store.record_path(directory, SITE, no)


def post_file_find(directory: str, board, no) -> str | None:
    """이 갤러리 글의 기록 경로. 새 이름 → 옛 이름(`<갤러리>-<번호>.json`) 순으로 본다.

    새 이름에는 갤러리가 없으므로 **기록 안의 `board` 로 확인**한다. 한 폴더에 갤러리 둘을
    모으면(갤로그) 같은 번호가 겹칠 수 있고, 그때 다른 갤러리의 기록을 이 글의 것으로
    쓰면 지표·주소가 엉뚱하게 붙는다.
    """
    candidates = [post_store.record_path(directory, SITE, no)]
    if board:
        candidates.append(post_store.legacy_path(directory, board, no))
    for path in candidates:
        if not os.path.isfile(path):
            continue
        record = post_store.read(path)
        if record is None:
            # 깨진 기록은 남의 갤러리 것인지 알 수 없다. 예전처럼 "있다"로 본다.
            return path
        stored = str(record.get("board") or "").strip()
        if board and stored and stored != board:
            continue
        return path
    return None


def post_records(directory: str) -> dict[str, dict]:
    """`.metadata/posts/*.json` 을 게시물 번호 → 기록으로 읽는다.

    미디어별 `.metadata/<파일명>.json` 을 쓰지 않으므로, 색인(`post_index`)이 반영 지표·
    게시 주소·작성자를 이 기록에서 얻는다. 읽기 실패는 건너뛴다(색인에 파일명 폴백이 있다).
    사이트별 미디어 JSON 을 합친 기록(`<site>-<번호>.json`)도 같은 폴더에 있으므로
    `post_store` 에 맡긴다 — 이름 규칙이 둘이어도 읽는 쪽은 하나다.
    """
    return post_store.load(directory)


def post_record_paths(directory: str) -> dict[str, str]:
    """게시물 번호 → 기록 파일 경로. 파일을 열지 않고 이름만 쓴다(감사 격리용)."""
    return post_store.paths(directory)


def write_post_file(
    directory: str,
    board: str,
    prefix: str,
    post: dict,
    detail: dict,
    comments: dict | None = None,
    has_media: bool = False,
    want_body: bool = True,
    want_comments: bool = True,
    want_metrics: bool = True,
) -> str | None:
    """게시물 1건의 본문·댓글·지표를 `.metadata/posts/<site>-<번호>.json` 으로 남긴다.

    이 파일이 게시물의 유일한 기록이다(미디어별 `.metadata/<파일명>.json` 은 쓰지 않는다).
    그래서 남길 본문·댓글이 없어도 첨부가 있는 글은 쓴다 — 지표·주소·작성자를 색인과 감사가
    이 기록에서 읽는다. 본문도 첨부도 없는 글만 건너뛴다.

    `want_*` 는 소스 설정(`collect_body`·`collect_comments`·`collect_metrics`)이다. 끈 항목은
    키 자체를 쓰지 않는다 — 빈 문자열이나 0 으로 남기면 "수집했는데 비어 있었다"와
    "수집하지 않았다"가 구분되지 않는다.
    """
    items = list((comments or {}).get("items") or []) if want_comments else []
    body = (detail.get("body") or "") if want_body else ""
    if not body and not items and not has_media:
        return None
    posted = detail.get("posted") or post.get("posted")
    record = {
        # 다른 사이트의 글 기록과 같은 스키마 표식. 읽는 쪽은 없으면 1 로 본다.
        "schema": post_store.SCHEMA,
        "site": SITE,
        "category": SITE,
        "board": board,
        "id": str(post.get("no") or ""),
        "title": detail.get("title") or post.get("title") or "",
        "post_url": view_url(board, prefix, post.get("no")),
        "author": {
            "name": detail.get("nick") or post.get("nick") or "",
            "id": detail.get("uid") or post.get("uid") or "",
            "ip": detail.get("ip") or post.get("ip") or "",
        },
        "date": posted.isoformat() if posted else None,
    }
    if want_metrics:
        record["views"] = max(detail.get("views") or 0, post.get("views") or 0)
        record["recommend"] = max(detail.get("recommend") or 0, post.get("recommend") or 0)
        # 비추천 수를 보여 주지 않는 갤러리(마이너 갤러리)는 0 이 아니라 null 로 남긴다.
        record["dislike"] = detail.get("dislike")
    if want_body:
        record["body"] = body
    if want_comments:
        record["comment_total"] = max((comments or {}).get("total") or 0, len(items))
        record["comments"] = items
        # 배제한 댓글이 있을 때만 남긴다. 봇이 댓글을 도배한 글에서 "왜 3개인데 40개로
        # 보였나"를 기록만 보고 알 수 있어야 한다.
        excluded = int((comments or {}).get("excluded") or 0)
        if excluded:
            record["comment_excluded"] = excluded
    record["collected_at"] = datetime.now().isoformat(timespec="seconds")
    path = post_file_path(directory, board, post.get("no"))
    # 같은 번호의 다른 갤러리 기록이 이미 있으면 덮어쓰지 않는다. 새 이름에는 갤러리가
    # 없어서(갤로그처럼 한 폴더에 갤러리 둘을 모으는 경우) 그대로 쓰면 한 글이 사라진다.
    previous = post_store.read(path)
    if previous is not None:
        stored = str(previous.get("board") or "").strip()
        if board and stored and stored != board:
            path = post_store.legacy_path(directory, board, post.get("no"))
    # 반쪽 JSON 을 남기지 않는다(임시 파일 → os.replace).
    return path if post_store.dump(path, record) else None


def _collect_post_text(
    session,
    directory: str,
    post: dict,
    detail: dict,
    result: dict,
    *,
    page_url: str,
    page_html: str,
    board: str,
    prefix: str,
    expect_comments=None,
    want_comments: bool = True,
    want_body: bool = True,
    want_metrics: bool = True,
    exclude_comments=None,
    sleep_request=None,
    cancelled=None,
    retries: int = 2,
    timeout: int = DEFAULT_TIMEOUT,
) -> str | None:
    """게시물 1건의 본문·댓글을 모아 글 단위 기록으로 남긴다.

    `expect_comments` 는 목록 행이 알려준 댓글 수다. 0 이면 댓글 요청을 보내지 않는다 —
    갤러리를 수만 장 훑는 역스캔에서 글마다 요청을 하나 더 붙이면 차단 위험이 그만큼 커진다.
    `None`(모르는 경우: 게시물 단건 수집)이면 언제나 확인한다.

    `exclude_comments` 는 댓글에서 뺄 작성자(닉네임·고정 아이디·IP) 목록이다. 요청 수는
    늘지 않는다 — 받은 댓글에서 거르기만 한다.

    `want_body`·`want_metrics` 는 저장 여부만 정한다. 둘 다 게시물 페이지에서 이미 읽은
    값이라, 꺼도 요청이 줄지 않고 글 기록에서 그 키만 빠진다.
    """
    comments = {"total": 0, "items": [], "excluded": 0, "error": ""}
    if want_comments and (expect_comments is None or _int(expect_comments) > 0):
        comments = fetch_comments(
            session,
            page_url,
            page_html,
            board,
            post.get("no"),
            prefix=prefix,
            timeout=timeout,
            retries=retries,
            sleep_request=sleep_request,
            cancelled=cancelled,
            exclude=exclude_comments,
        )
        if comments["error"]:
            # 댓글 실패는 수집 실패가 아니다. errors 에 넣으면 실행이 실패로 기록되고
            # 다음 실행이 통째로 밀린다(백오프).
            result.setdefault("comment_errors", []).append(
                "게시물 %s: %s" % (post.get("no"), comments["error"])
            )
    has_media = bool(detail.get("attachments") or detail.get("inline"))
    path = write_post_file(
        directory,
        board,
        prefix,
        post,
        detail,
        comments,
        has_media=has_media,
        want_body=want_body,
        want_comments=want_comments,
        want_metrics=want_metrics,
    )
    if path:
        result["posts_written"] = int(result.get("posts_written") or 0) + 1
    result["comments_collected"] = int(result.get("comments_collected") or 0) + len(comments["items"])
    result["comments_excluded"] = int(result.get("comments_excluded") or 0) + int(
        comments.get("excluded") or 0
    )
    return path


def _save_post(
    session,
    directory: str,
    board: str,
    prefix: str,
    post: dict,
    detail: dict,
    result: dict,
    *,
    sleep_request=None,
    cancelled=None,
    on_line=None,
    retries: int = 2,
    timeout: int = DEFAULT_TIMEOUT,
) -> bool:
    """게시물 하나의 이미지를 저장한다. 취소로 중단했으면 True.

    첨부가 여럿인 글에서 하나라도 실패·취소되면 `.metadata` 에 미완료 표식을 남긴다.
    파일명은 이미 받은 첨부만 알려주므로, 표식이 없으면 다음 실행이 이 글을 "이미 받은
    글"로 보고 남은 첨부를 영원히 건너뛴다. 모두 받으면 표식을 지운다.
    """
    media = list(detail.get("attachments") or [])
    if not media:
        media = [{"url": url, "name": ""} for url in detail.get("inline") or []]
    if not media:
        return False

    result["new_posts"] += 1
    incomplete = False
    page_url = view_url(board, prefix, post["no"])
    try:
        present = os.listdir(directory)
    except OSError:
        present = []
    posted = detail.get("posted") or post.get("posted")
    author = detail.get("nick") or post.get("nick")
    title = detail.get("title") or post.get("title")

    for index, item in enumerate(media, 1):
        if cancelled is not None and cancelled():
            mark_incomplete(directory, post["no"])
            return True
        # 파일명은 `{날짜} - {작성자} - dcinside - {번호}-{순번}({제목}).{ext}` 이므로
        # 작성자를 모르는 상태에서도 게시물·순번으로 이미 저장된 파일을 찾을 수 있다.
        marker = "- dcinside - %s-%d(" % (post["no"], index)
        saved = next((name for name in present if marker in name), None)
        if saved:
            if on_line is not None:
                on_line("# " + os.path.join(directory, saved))
            continue
        temp = os.path.join(directory, ".dcinside-%s-%d.part" % (post["no"], index))
        ok, reason, sniffed, remote_name = _download(
            session, item["url"], temp, page_url, retries=retries, timeout=timeout
        )
        if not ok:
            incomplete = True
            result["failed"] += 1
            result["errors"].append(
                {
                    "code": "download",
                    "message": "게시물 %s 파일 %d 실패: %s" % (post["no"], index, reason),
                }
            )
        else:
            # 페이지에서 이름을 못 읽은 이미지(첨부 목록 없는 본문 이미지)는 응답 헤더의
            # 저장 이름을 쓴다. 둘 다 없으면 예전처럼 제목만 남는다.
            original = item.get("name") or remote_name
            extension = sniffed or _extension(original, item["url"])
            filename = build_filename(
                posted, author, post["no"], index, title, extension, original
            )
            dest = os.path.join(directory, filename)
            try:
                os.replace(temp, dest)
            except OSError as exc:
                incomplete = True
                result["failed"] += 1
                result["errors"].append(
                    {
                        "code": "download",
                        "message": "게시물 %s 파일 %d 저장 실패: %s" % (post["no"], index, exc),
                    }
                )
            else:
                present.append(filename)
                result["downloaded"] += 1
                if on_line is not None:
                    on_line(dest)
                # 동영상은 `<video>` 가 `src` 를 비우고 포스터만 주므로, 그 정지 화면을
                # 따로 받아 둔다. 갤러리 타일·라이트박스가 이 파일을 썸네일로 쓴다.
                if item.get("poster") and ("." + extension.lstrip(".").lower()) in utils.VIDEO_EXTENSIONS:
                    _save_poster(
                        session,
                        directory,
                        filename,
                        item["poster"],
                        page_url,
                        retries=1,
                        timeout=timeout,
                    )
        if not _sleep_between(sleep_request, cancelled):
            mark_incomplete(directory, post["no"])
            return True
    # 모두 받았으면 미완료 표식을 지운다(이전 실행이 남긴 표식 포함).
    if incomplete:
        mark_incomplete(directory, post["no"])
    else:
        clear_incomplete(directory, post["no"])
    return False


def _empty_result(board) -> dict:
    return {
        "ok": False,
        "downloaded": 0,
        "failed": 0,
        "scanned": 0,
        "filtered": 0,
        "pages": 0,
        "new_posts": 0,
        "posts_written": 0,
        "comments_collected": 0,
        "comments_excluded": 0,
        "comment_errors": [],
        "errors": [],
        "cancelled": False,
        "board": board,
    }


def describe_command(source, directory: str) -> list[str]:
    """수집 시작 로그에 남길 사람이 읽는 형태의 명령."""
    target = parse_target(source) or {}
    kind = target.get("kind")
    if kind == KIND_GALLOG:
        where = "%s%s" % (target.get("uid") or "?", target.get("path") or "/posting")
        return ["dcinside", "--gallog", where, "-D", directory or "."]
    board = target.get("board") or "?"
    if kind == KIND_SEARCH:
        params = target.get("params") or {}
        condition = "%s=%s" % (
            params.get("s_type") or "search_subject",
            params.get("s_keyword") or "",
        )
        # 말머리로 좁힌 검색은 같은 검색어의 전체 검색과 결과가 다르다. 로그에서 구분되게 적는다.
        head = str(params.get("search_head") or "").strip()
        if head and head != "0":
            condition += " (말머리 %s)" % head
        return ["dcinside", "--board", board, "--search", condition, "-D", directory or "."]
    if kind == KIND_POST:
        return ["dcinside", "--board", board, "--post", str(target.get("no") or "?"), "-D", directory or "."]
    command = ["dcinside", "--board", board]
    filters = collection_filters(source)
    if filters.get("subject") or filters.get("author"):
        # 말머리에 추천 하한이 걸려 있으면 함께 적는다. 로그만 보고 "창작,일반 전부"로
        # 읽으면 왜 글 수가 적은지 알 수 없다.
        floor = filters.get("subject_recommend") or {}
        condition = " ".join(
            part
            for part in (
                "말머리=%s"
                % ",".join(_key_spec_subject(name, floor) for name in filters["subject"])
                if filters.get("subject")
                else "",
                "작성자=%s" % ",".join(filters["author"]) if filters.get("author") else "",
            )
            if part
        )
        command.extend(["--filter", condition])
    excludes = comment_exclusions(source)
    if excludes:
        # 원본 동작이 없는 우리 확장이다. 로그만 보고 "왜 댓글이 이보다 많은데 3개인가"를
        # 알 수 있게 여기 적는다.
        command.extend(["--drop-comments", ",".join(excludes)])
    return command + ["-D", directory or "."]


def collect(
    source,
    directory: str,
    *,
    date_after=None,
    date_filter=None,
    sleep_request=None,
    cookie_path: str | None = None,
    proxy: str | None = None,
    cancelled=None,
    on_line=None,
    retries: int = 2,
    max_pages: int | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    resume_page: int | None = None,
    page_budget: int = 0,
) -> dict:
    """목록(갤러리·갤러리 내 검색·갤로그)을 훑어 새 게시물의 이미지를 받는다(동기).

    `max_pages` 는 안전 상한이다. `None` 이면 날짜 기준이 있을 때 그 기준을 지나는
    페이지까지, 없을 때는 목록 끝까지 훑는다. `0` 이하는 상한 없음으로 보고 목록
    끝까지 간다. 어느 쪽이든 `RUNAWAY_MAX_PAGES` 가 최종 폭주 방지선이다.

    `source` 의 config 에 `filter_subject`·`filter_author` 가 있으면 목록 행을 그
    조건으로 걸러 해당 글만 받는다(갤러리 목록 역스캔 시 과거 글을 찾는 경로).

    `resume_page` 는 지난 실행이 멈춘 페이지다. 갤러리 끝까지 가는 역스캔은 몇십 시간이
    걸려 한 번에 끝나지 않으므로, 실행마다 1페이지(새 글)와 이어받은 깊은 페이지를
    함께 훑고 `next_page` 를 돌려준다. `page_budget` 은 한 실행이 훑을 목록 페이지 수
    상한이다(0 = 제한 없음).
    """
    target = parse_target(source)
    if not target:
        result = _empty_result(None)
        result["errors"].append(
            {
                "code": None,
                "message": "디시인사이드 주소를 읽지 못했습니다(갤러리 ID·검색 조건·갤로그 주소 확인).",
            }
        )
        return result
    if target.get("kind") == KIND_POST:
        # 게시물 단건이 목록 경로로 들어오면 갤러리 전체가 대상이 된다. 단건만 받는다.
        return collect_post(
            source,
            str((source or {}).get("url") or ""),
            directory,
            cookie_path=cookie_path,
            proxy=proxy,
            retries=retries,
            timeout=timeout,
            on_line=on_line,
        )

    kind = target["kind"]
    board = target.get("board")
    result = _empty_result(board)
    result["kind"] = kind
    params = target.get("params") or {}
    if kind == KIND_GALLOG:
        result["gallog"] = target.get("uid")
        result["gallog_path"] = target.get("path")
    elif kind == KIND_SEARCH:
        result["search"] = {
            "type": params.get("s_type") or "",
            "keyword": params.get("s_keyword") or "",
        }

    directory = directory or "."
    utils.ensure_dir(directory)
    session = build_session(cookie_path, proxy)
    cutoff = resolve_cutoff(date_after, date_filter)
    # 날짜 기준을 지난 뒤에도 설정한 만큼 더 본다. 기준이 없으면(전체 수집) 지날 지점이
    # 없으므로 값이 있어도 쓰이지 않는다.
    extra_pages = incremental_extra_pages(source) if cutoff is not None else 0
    extra_seen = 0
    existing = existing_post_ids(directory)
    # 로컬 필터(말머리·작성자). 갤러리 목록을 끝까지 훑어 과거 글을 찾을 때만 쓴다.
    filters = collection_filters(source)
    # 댓글 수집 여부. 끄면 댓글 요청을 보내지 않고 본문만 남긴다(본문은 게시물 페이지에서
    # 이미 읽은 값이라 요청이 늘지 않는다). 본문·지표는 저장 여부만 정한다.
    want_comments = comments_enabled(source)
    want_body = body_enabled(source)
    want_metrics = metrics_enabled(source)
    exclude_comments = comment_exclusions(source)
    # 실행 예산(`page_budget`)이 있는 수집은 갤러리 끝까지 가는 역스캔이다. 검색 소스라도
    # 이때는 검색 목록이 아니라 갤러리 목록을 훑는다(검색은 1페이지에서 끝나고 인덱스도
    # 89건에서 끊긴다 — `walk_target` 참고). 필터가 없으면 갤러리 전체를 받게 되므로
    # 검색 소스는 그대로 검색한다.
    walking = False
    if max(0, int(page_budget or 0)) > 0 and (filters.get("subject") or filters.get("author")):
        walking = True
        result["walk"] = True
        if kind == KIND_SEARCH:
            walk = walk_target(target)
            if walk is not None:
                target = walk
                kind = KIND_GALLERY
                result["kind"] = kind
    if max_pages is None or int(max_pages) <= 0:
        # 상한 없음. 날짜 기준이 있으면 그 기준을 지나는 페이지에서, 없으면 목록이
        # 끝나는 페이지에서 멈춘다. 폭주 방지선만 남긴다.
        limit_pages = RUNAWAY_MAX_PAGES
    else:
        limit_pages = max(1, int(max_pages))
    # 갤로그 검색(`?keyword=`)은 검색 폼의 숨은 토큰을 함께 보내야 결과가 나온다. 없이
    # 보내면 200 + 빈 목록이라 "공개 글 0건"과 구분되지 않으므로, 목록 페이지에서 토큰을
    # 먼저 읽어 검색 요청에 붙인다.
    if kind == KIND_GALLOG and params.get("keyword"):
        plain = dict(target)
        plain["params"] = {name: value for name, value in params.items() if name != "keyword"}
        token = _gallog_service_code(session, target_url(plain, 1), timeout)
        if token:
            target = dict(target)
            params = dict(params, service_code=token)
            target["params"] = params
        else:
            result["errors"].append(
                {
                    "code": "search_token",
                    "message": "갤로그 검색 토큰(service_code)을 얻지 못했습니다(일시 차단·주소 확인).",
                }
            )
            limit_pages = 0
    # 한 페이지 게시물 수는 유형마다 다르다(갤러리 50, 검색·갤로그 20). 이 값을 알아야
    # 마지막 페이지를 판정할 수 있다. 40건 미만이면 끝으로 보던 옛 규칙은 검색·갤로그
    # 1페이지에서 바로 멈춘다.
    expected = int(target.get("page_size") or 0) or GALLERY_PAGE_SIZE
    older_page = False
    last_page = False
    # 검색이 무시됐을 때 마이너 경로로 한 번만 다시 시도한다.
    minor_retried = False
    # 이미 지나온 페이지의 게시물 번호 묶음. 디시가 페이지 파라미터를 무시하고 같은 목록을
    # 다시 주는 경우(검색 결과 끝)를 판정한다. 직전 페이지만 비교하면 A·B·A·B 로 번갈아
    # 오는 경우를 놓쳐 상한까지 헛돌므로 지나온 것을 모두 기억한다.
    seen_pages: set[tuple] = set()
    # 게시물 페이지가 연달아 실패한 횟수. 차단이 시작되면 남은 글을 모두 실패로
    # 채우며 계속 요청하므로, 그 지점에서 멈춘다.
    consecutive_fail = 0
    aborted = False
    # 지난 실행이 어디까지 내려갔는지(역스캔 재개). 이어받을 때도 1페이지는 먼저 본다 —
    # 그사이 올라온 새 글을 놓치지 않으려면 최신 페이지를 매번 확인해야 한다.
    start_page = max(1, int(resume_page or 1))
    head_pages = 0 if start_page <= HEAD_RESCAN_PAGES else HEAD_RESCAN_PAGES
    budget = max(0, int(page_budget or 0))
    reached_end = False
    # 말머리가 없는 갤러리에 말머리 필터를 걸어 둔 경우의 안내. 아래에서 다른 안내
    # (폭주 방지선·페이지 예산)와 겹칠 수 있어 마지막에 합친다.
    subject_note = ""

    page = 1
    while page <= limit_pages:
        if cancelled is not None and cancelled():
            result["cancelled"] = True
            break
        url = target_url(target, page)
        response, failure = _fetch(session, url, timeout=timeout, retries=retries)
        if response is None:
            result["errors"].append(
                {"code": "network", "message": "목록 조회 실패(%s): %s" % (page, failure)}
            )
            break
        if response.status_code == 404:
            result["errors"].append(
                {"code": "not_found", "message": "목록이 없습니다(HTTP 404, %d페이지). 주소를 확인하세요." % page}
            )
            break
        if response.status_code != 200:
            result["errors"].append(
                {
                    "code": "http_%d" % response.status_code,
                    "message": "목록 조회 HTTP %d (%d페이지)" % (response.status_code, page),
                }
            )
            break
        # 로그인이 필요한 갤러리(성인·회원 전용)는 200 + 로그인 페이지로 온다. 목록이
        # 비었다고 조용히 성공 처리하면 그 소스는 영원히 신규 0건인 "정상" 상태가 된다.
        if page == 1 and "login" in (response.url or "").lower():
            result["errors"].append(
                {
                    "code": "login_required",
                    "message": "갤러리에 로그인이 필요합니다(프로파일 쿠키·성인 인증 확인).",
                }
            )
            break

        # 범위를 넘는 페이지를 요청하면 디시는 마지막 페이지로 되돌려 준다. 되돌려 받은
        # 번호가 요청보다 작으면 그 쪽이 목록의 끝이다. 이 신호를 보지 않으면 마지막
        # 쪽을 한 번 더 훑고 나서야(반복 페이지 가드) 끝났다고 판단하게 된다.
        if kind != KIND_GALLOG:
            served = served_page(response.url)
            if served and served < page:
                result["note"] = "목록 마지막 페이지(%d쪽)까지 훑었습니다." % served
                reached_end = True
                break

        page_prefix = board_prefix(response.url) or (target.get("prefix") or "")
        if kind == KIND_GALLOG:
            rows = parse_gallog_page(response.text)
            if rows is None:
                # 목록 표식이 아예 없다. 갤로그는 트래픽이 몰리면 목록 대신 안내
                # 페이지를 200 으로 주기도 하고, 방명록처럼 목록 구조가 다른 탭도 있다.
                result["errors"].append(
                    {
                        "code": "unsupported_page",
                        "message": (
                            "갤로그 목록을 찾지 못했습니다(지원하지 않는 탭·일시 차단·주소 오류). "
                            "작성글은 `/posting`, 댓글 단 글은 `/comment` 주소를 쓰세요."
                        ),
                    }
                )
                break
        else:
            rows = parse_list_page(response.text)
            for post in rows:
                post.setdefault("board", board)
                post.setdefault("prefix", page_prefix)
        if not rows:
            # 200 + 차단·인증 안내는 "목록이 비었다"와 다르다. 그대로 넘기면 그 소스는
            # 영원히 신규 0건인 정상 상태가 된다.
            marker = blocked_marker(response.text)
            if marker:
                result["errors"].append(
                    {
                        "code": "blocked",
                        "message": "디시가 요청을 차단했습니다(%s, %d페이지). 잠시 후 다시 시도하세요."
                        % (marker, page),
                    }
                )
                break
            if page == 1:
                if kind == KIND_SEARCH:
                    result["note"] = "검색 결과가 없습니다(검색 조건 확인)."
                elif kind == KIND_GALLOG:
                    if params.get("keyword"):
                        result["note"] = "갤로그 검색 결과가 없습니다(검색어 확인)."
                    else:
                        result["note"] = (
                            "갤로그에 공개된 게시물이 없습니다"
                            "(비공개·미니갤 글은 작성자만 볼 수 있습니다)."
                        )
                else:
                    result["errors"].append(
                        {
                            "code": "empty_list",
                            "message": "목록에서 게시물을 찾지 못했습니다(갤러리 ID·로그인 상태 확인).",
                        }
                    )
            # 역스캔 중 깊은 페이지가 목록 표식 없이 비어 오면 목록의 끝이 아니라 일시
            # 차단·오류다. 여기서 끝으로 처리하면 수만 쪽짜리 아카이브가 중간에서
            # "완료"로 굳고, 실행기가 `__scan_done` 을 세워 다시는 내려가지 않는다.
            # 진짜 끝은 위의 페이지 되돌림이 알려준다.
            if page > 1 and kind == KIND_GALLERY:
                result["errors"].append(
                    {
                        "code": "empty_page",
                        "message": (
                            "목록 %d쪽이 빈 응답입니다(차단·일시 오류). 다음 실행에서 "
                            "이어받습니다." % page
                        ),
                    }
                )
                break
            # 역스캔이 마지막 페이지를 지나면 빈 목록(오류 없음)이 온다. 그게 목록의 끝이다.
            reached_end = True
            break
        if kind == KIND_SEARCH and len(rows) > expected:
            # 검색 조건이 무시되면 디시는 갤러리 전체 목록(50건)을 그대로 내려준다. 받아
            # 버리면 "검색 소스"가 갤러리 전체를 긁는다(옛 s_type=search_title 이 그랬다).
            #
            # 마이너 갤러리를 메이저 경로(`/board/...`)로 요청해도 같은 일이 일어난다 —
            # 디시가 `/mgallery/` 목록으로 보내면서 검색 조건을 버린다. 모바일 주소는
            # 마이너 여부를 경로에 담지 않으므로(`/board/<갤>`) 한 번은 마이너 경로로
            # 다시 요청한다.
            if not (target.get("prefix") or "") and not minor_retried:
                target = dict(target, prefix="mgallery/")
                minor_retried = True
                continue
            result["errors"].append(
                {
                    "code": "search_ignored",
                    "message": (
                        "디시가 검색 조건을 적용하지 않았습니다. s_type 은 "
                        "search_subject·search_subject_memo·search_memo·search_name·search_comment 중 하나여야 합니다."
                    ),
                }
            )
            break
        # 갤러리 끝까지 가는 역스캔은 행 수로 마지막 페이지를 판정하지 않는다. 공지·광고가
        # 섞인 페이지는 정상인데도 50행보다 적게 파싱되므로(실측 44~50행), 그대로 끝으로
        # 보면 1페이지에서 멈춘다. 실제 끝은 빈 목록과 반복 페이지 가드가 알려준다.
        last_page = len(rows) < expected and not walking
        result["pages"] += 1
        # 공지·고정글은 몇 년 전 날짜를 달고 목록 맨 위에 붙는다. 그대로 두면 증분
        # 수집이 1페이지에서 "컷오프보다 오래된 글을 봤다"고 판단해 멈추고, 전체
        # 수집이면 공지를 게시물로 내려받는다. 판정·수집 양쪽에서 뺀다.
        posts = [post for post in rows if not _is_notice(post)]
        if (
            page == 1
            and filters.get("subject")
            and kind in (KIND_GALLERY, KIND_SEARCH)
            and posts
            and not any(str(post.get("subject") or "").strip() for post in posts)
        ):
            # 말머리가 없는 갤러리. 필터를 그대로 두면 신규 0건이 "정상"으로 보이므로
            # 실행 로그에 남긴다(갤로그 목록에는 말머리 칸 자체가 없어 제외한다).
            subject_note = (
                "이 갤러리 목록에는 말머리가 없습니다. 말머리 필터를 `%s` 로 바꾸거나 비우세요."
                % SUBJECT_NONE
            )
        # 같은 페이지가 다시 오면 더 내려갈 곳이 없다는 뜻이다(검색 결과의 끝).
        page_key = tuple(post["no"] for post in posts)
        if page_key and page_key in seen_pages:
            result["note"] = "목록이 같은 페이지를 반복해 멈췄습니다(마지막 페이지로 보입니다)."
            reached_end = True
            break
        seen_pages.add(page_key)

        older_page = False
        for post in posts:
            result["scanned"] += 1
            posted = post.get("posted")
            if _older_than(posted, cutoff, post.get("date_only")):
                older_page = True
                continue
            if filters and not post_selected(post, filters):
                # 목록 역스캔에서 다른 작성자·다른 말머리 글. 목록은 끝까지 봐야 하므로
                # 페이지 진행에 영향을 주지 않고 이 글만 건너뛴다.
                result["filtered"] += 1
                continue
            if post["no"] in existing:
                continue
            if cancelled is not None and cancelled():
                result["cancelled"] = True
                break

            # 갤로그는 한 목록에 여러 갤러리가 섞이므로 게시물마다 갤러리·경로가 다르다.
            post_board = post.get("board") or board
            post_prefix = post.get("prefix") or page_prefix
            page_url = post.get("post_url") or view_url(post_board, post_prefix, post["no"])
            view, failure = _fetch(
                session, page_url, timeout=timeout, retries=retries, headers={"Referer": url}
            )
            if view is None or view.status_code != 200:
                result["failed"] += 1
                if view is None:
                    result["errors"].append(
                        {"code": "network", "message": "게시물 %s 조회 실패: %s" % (post["no"], failure)}
                    )
                else:
                    result["errors"].append(
                        {
                            "code": "http_%d" % view.status_code,
                            "message": "게시물 %s HTTP %d" % (post["no"], view.status_code),
                        }
                    )
                consecutive_fail += 1
                if consecutive_fail >= MAX_CONSECUTIVE_FAILURES:
                    result["errors"].append(
                        {
                            "code": "repeated_failure",
                            "message": "게시물 조회가 %d회 연달아 실패해 멈췄습니다"
                            "(차단·로그인 상태 확인)." % consecutive_fail,
                        }
                    )
                    aborted = True
                    break
                continue
            marker = blocked_marker(view.text)
            if marker:
                result["failed"] += 1
                result["errors"].append(
                    {
                        "code": "blocked",
                        "message": "게시물 %s 응답이 차단·인증 안내입니다(%s)."
                        % (post["no"], marker),
                    }
                )
                aborted = True
                break
            consecutive_fail = 0
            detail = parse_view_page(view.text)
            _collect_post_text(
                session,
                directory,
                post,
                detail,
                result,
                page_url=page_url,
                page_html=view.text,
                board=post_board,
                prefix=post_prefix,
                expect_comments=post.get("comments"),
                want_comments=want_comments,
                want_body=want_body,
                want_metrics=want_metrics,
                exclude_comments=exclude_comments,
                sleep_request=sleep_request,
                cancelled=cancelled,
                retries=retries,
                timeout=timeout,
            )
            if _save_post(
                session,
                directory,
                post_board,
                post_prefix,
                post,
                detail,
                result,
                sleep_request=sleep_request,
                cancelled=cancelled,
                on_line=on_line,
                retries=retries,
                timeout=timeout,
            ):
                result["cancelled"] = True
                break
            existing.add(post["no"])
            # 게시물 페이지 조회도 사이트 요청이라 이미지 다운로드와 같은 간격을 둔다.
            # 글 50개를 쉬지 않고 훑으면 차단(403·빈 응답)으로 이어진다.
            if not _sleep_between(sleep_request, cancelled):
                result["cancelled"] = True
                break

        if result["cancelled"] or aborted:
            break
        if last_page:
            reached_end = True
            break
        if older_page:
            # 날짜 기준을 지난 페이지. 설정한 페이지 수만큼만 더 보고 멈춘다(0 = 여기서).
            if extra_seen >= extra_pages:
                reached_end = True
                break
            extra_seen += 1
        if budget and result["pages"] >= budget:
            result["budget_exhausted"] = True
            result["next_page"] = page + 1
            break
        # 목록 페이지 요청도 사이트 요청이다. 과거 글을 찾는 역스캔은 목록만 수천 장을
        # 넘기므로, 게시물 요청과 같은 간격(학습된 한도)을 여기에도 둔다.
        if not _sleep_between(sleep_request, cancelled):
            result["cancelled"] = True
            break
        next_page = page + 1
        # 최신 페이지를 다 봤으면 이어받은 깊은 페이지로 건너뛴다.
        if head_pages and page == head_pages and start_page > head_pages:
            next_page = max(next_page, start_page)
        page = next_page

    stopped_early = (
        page > limit_pages
        and not result["cancelled"]
        and not older_page
        and not last_page
        and not result["errors"]
    )
    # `aborted`(차단·연속 실패)는 실행을 접은 것이다. 그 앞에서 몇 건을 받았더라도 그
    # 실행을 성공으로 보고하면 다음 주기가 밀리지 않고, 차단이 이어진 채로 계속 요청한다.
    result["ok"] = (
        not aborted
        and not result["cancelled"]
        and (result["downloaded"] > 0 or not result["errors"])
    )
    result["max_pages"] = limit_pages
    result["cutoff"] = cutoff.isoformat() if cutoff else None
    result["reached_end"] = bool(reached_end)
    # 다음 실행이 이어받을 페이지. 목록 끝까지 갔으면 0(다시 깊이 볼 필요 없음).
    result["next_page"] = 0 if reached_end else int(result.get("next_page") or page)
    if stopped_early:
        result["note"] = (
            "폭주 방지선(%d페이지)까지 훑었습니다. 과거 글은 다음 실행에서 이어서 받습니다."
            % limit_pages
        )
    elif result.get("budget_exhausted") and not result["cancelled"]:
        result["note"] = (
            "이번 실행에서 목록 %d페이지를 훑었습니다(다음 실행은 %d페이지부터 이어집니다)."
            % (result["pages"], result["next_page"])
        )
    if subject_note:
        previous = str(result.get("note") or "").strip()
        result["note"] = (previous + " " + subject_note).strip() if previous else subject_note
    return result



def collect_post(
    source,
    url: str,
    directory: str,
    *,
    cookie_path: str | None = None,
    proxy: str | None = None,
    retries: int = 2,
    timeout: int = DEFAULT_TIMEOUT,
    on_line=None,
) -> dict:
    """게시물 URL 하나만 저장한다(단발 수집·미리보기)."""
    target = parse_target(url)
    if not target or target.get("kind") != KIND_POST:
        target = parse_target(source) or {}
    board = target.get("board") or None
    no = str(target.get("no") or "")
    result = _empty_result(board)
    result["kind"] = KIND_POST
    if not board or not no:
        result["errors"].append(
            {"code": None, "message": "디시인사이드 게시물 URL이 아닙니다(id=·no= 필요)."}
        )
        return result

    directory = directory or "."
    utils.ensure_dir(directory)
    prefix = target.get("prefix") or ""
    page_url = view_url(board, prefix, no)
    session = build_session(cookie_path, proxy)
    view, failure = _fetch(session, page_url, timeout=timeout, retries=retries)
    if view is None:
        result["errors"].append({"code": "network", "message": "게시물 조회 실패: %s" % failure})
        return result
    if view.status_code != 200:
        result["errors"].append({"code": "http_%d" % view.status_code, "message": "게시물 HTTP %d" % view.status_code})
        return result

    detail = parse_view_page(view.text)
    result["scanned"] = 1
    post = {
        "no": no,
        "title": detail["title"],
        "posted": detail["posted"],
        "nick": detail["nick"],
        "uid": detail["uid"],
        "ip": detail["ip"],
        "views": detail["views"],
        "comments": 0,
        "recommend": detail["recommend"],
        "dislike": detail.get("dislike"),
        "type": "",
    }
    # 게시물 단건은 목록 행이 없어 댓글 수를 모른다. 한 건뿐이므로 언제나 확인한다.
    _collect_post_text(
        session,
        directory,
        post,
        detail,
        result,
        page_url=page_url,
        page_html=view.text,
        board=board,
        prefix=prefix,
        expect_comments=None,
        want_comments=comments_enabled(source),
        want_body=body_enabled(source),
        want_metrics=metrics_enabled(source),
        exclude_comments=comment_exclusions(source),
        retries=retries,
        timeout=timeout,
    )
    cancelled_flag = _save_post(
        session,
        directory,
        board,
        prefix,
        post,
        detail,
        result,
        cancelled=None,
        on_line=on_line,
        retries=retries,
        timeout=timeout,
    )
    result["ok"] = bool(result["downloaded"]) and not result["errors"]
    if not result["downloaded"] and not result["errors"]:
        result["errors"].append({"code": None, "message": "게시물에 내려받을 이미지가 없습니다."})
    result["cancelled"] = bool(cancelled_flag)
    return result
