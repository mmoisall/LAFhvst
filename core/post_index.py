"""추천 페이지용 게시물 인덱스 (구축/조회).

수집된 미디어와 gallery-dl 메타데이터(``.metadata/*.json``)를 훑어 게시물 단위
행(``post_index``)을 만들고, 최근글·인기글·드문 업로더 섹션을 계산한다.

- 메타데이터가 있으면 반응 지표(좋아요/리트윗/북마크/조회 등)까지 적재한다.
- 없으면 파일명 ``{date} - {author} - {site} - {post_id}-{n}(...).ext`` 에서
  날짜·작성자·게시물ID를 뽑고 날짜가 없으면 파일 mtime 을 쓴다.
"""

import json
import os
import re
import statistics
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, or_

from . import dcinside, post_store, site_url, utils
from .models import PostIndex, select

MEDIA_EXTENSIONS = set(utils.IMAGE_EXTENSIONS) | {
    ".mp4",
    ".webm",
    ".mkv",
    ".mov",
    ".m4v",
    ".avi",
}

DEFAULT_WEIGHTS = {
    "like": 1.0,
    "retweet": 2.0,
    "bookmark": 2.0,
    "reply": 1.0,
    "quote": 1.0,
    "view": 0.001,
    # 텀블러 `note_count` 는 좋아요+리블로그의 **합계**다. 좋아요 칸에 넣으면 두 번
    # 세는 셈이라 따로 둔다(1.0 이면 "반응 1건"으로 같은 무게).
    "note": 1.0,
}

# 인기 랭킹 종합 점수. 반응수(사이트 내 백분위) 외에
# 상승 속도, 소스 내 순위, 희소성, 장기 공백 후 복귀를 함께 본다.
RANK_WEIGHTS = {
    "reaction": 0.45,
    "rising": 0.20,
    "source_rank": 0.15,
    "rarity": 0.10,
    "return_bonus": 0.10,
}

_ID_KEYS = (
    "tweet_id",
    "id",
    "post_id",
    "illust_id",
    "media_id",
    # inkbunny metadata.json 은 게시물 ID 를 submission_id 로 준다.
    "submission_id",
    "key",
    "shortcode",
)
_TITLE_KEYS = ("content", "description", "title", "caption", "comment", "text")
# 사이트별 제목 키 순서. gallery-dl 은 게시물 제목을 `content` 에 넣는 경우가 많아
# `content` 를 먼저 보지만, 디시인사이드 메타데이터는 `title`(제목)과 `content`(본문)를
# 함께 남긴다. 그대로 두면 목록의 제목 대신 본문이 제목이 된다.
_TITLE_KEYS_BY_SITE = {
    "dcinside": ("title", "content", "description", "caption", "comment", "text"),
}
_TAG_KEYS = ("tags", "tag_list", "tag", "tag_string")
_URL_KEYS = ("post_url", "webpage_url", "url")

# 사이트마다 지표 이름이 다르다. 한 표에 모아 두고 앞 후보가 이긴다.
# - twitter: favorite_count·retweet_count·reply_count·quote_count·bookmark_count·view_count
# - dcinside: score(추천)·views·comments
# - instagram: likes / furaffinity: favorites·views
# - e621: fav_count(즐겨찾기). 투표 `score` 는 dict 라 뒤로 밀었다.
# - bluesky: likeCount·repostCount·replyCount·quoteCount·bookmarkCount (camelCase)
# - pixiv: total_bookmarks·total_view·total_comments
# - mastodon(baraag): favourites_count·reblogs_count·replies_count·quotes_count
# - tumblr: note_count → notes (좋아요+리블로그 합계라 별도 칸)
# - artstation: likes_count·views_count·comments_count
_METRIC_KEYS = {
    "likes": (
        "favorite_count",
        "like_count",
        "likes",
        "likes_count",
        "favorites",
        "fav_count",
        "likeCount",
        "favourites_count",
        "score",
    ),
    "retweets": (
        "retweet_count",
        "reblogs",
        "reblog_count",
        "shares",
        "reposts",
        "repostCount",
        "reblogs_count",
    ),
    "replies": (
        "reply_count",
        "comment_count",
        "comments",
        "replies",
        "replyCount",
        "replies_count",
        "comments_count",
        "total_comments",
    ),
    "quotes": ("quote_count", "quoteCount", "quotes_count"),
    "bookmarks": (
        "bookmark_count",
        "bookmarked_count",
        "bookmarks",
        "bookmarkCount",
        "total_bookmarks",
    ),
    "views": ("view_count", "views", "play_count", "total_view", "views_count"),
    "notes": ("note_count",),
}

_METRIC_ALIASES = {
    "like": ("likes", "like"),
    "likes": ("likes", "like"),
    "retweet": ("retweets", "retweet"),
    "retweets": ("retweets", "retweet"),
    "bookmark": ("bookmarks", "bookmark"),
    "bookmarks": ("bookmarks", "bookmark"),
    "reply": ("replies", "reply"),
    "replies": ("replies", "reply"),
    "quote": ("quotes", "quote"),
    "quotes": ("quotes", "quote"),
    "view": ("views", "view"),
    "views": ("views", "view"),
    "note": ("notes", "note"),
    "notes": ("notes", "note"),
}

_DATE_KEYS = (
    "date",
    "upload_date",
    "created_at",
    "published",
    "published_at",
    "taken_at",
    "post_date",
    "timestamp",
)

_FILENAME_HEAD = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2}[ T]\d{2}:?\d{2}:?\d{2}) - (?P<rest>.+)$"
)
_FILENAME_TAIL = re.compile(r"(?P<post>[^-()/\\]+)-(?P<num>\d+)\((?P<inner>[^)]*)\)$")
# 꼬리 `-{n}(` 없이 끝나는 이름의 게시물 번호. 사이트마다 꼴이 달라 단계별로 본다.
#   `...(67789388_p0)`  괄호 안 번호(제목에 괄호가 있어 꼬리 형식이 깨진 픽시브)
#   `-1359927837(제목)`  제목이 괄호로 온 deviantart
#   `...-3886752502335573399-1`  페이지 접미사
#   `39253740 Lombax girl`  번호 + 제목(퓨라파니티)
#   `... - 6769446`  번호만(e621)
_INNER_ID = re.compile(r"\((\d+)(?:_p\d+)?\)$")
_PAREN_TITLE_ID = re.compile(r"-\s*(\d{3,})\s*\([^)]*\)$")
_PAGE_SUFFIX = re.compile(r"-\d{1,3}$")
_LEADING_ID = re.compile(r"^(\d{3,})(?![0-9])")
_TRAILING_ID = re.compile(r"(?:^|[\s_-])(\d{3,})$")

_URL_TEMPLATES = {
    "twitter": "https://x.com/{author}/status/{post}",
    "pixiv": "https://www.pixiv.net/artworks/{post}",
    "bluesky": "https://bsky.app/profile/{author}",
    # 아래는 과거 재조회 감사(post_audit.verify)가 게시물 단건을 다시 확인할 때 쓴다.
    # 게시물 ID 만으로 열리는 URL 이어야 하므로 author 를 쓰지 않는다.
    "e621": "https://e621.net/posts/{post}",
    "furaffinity": "https://www.furaffinity.net/view/{post}/",
    "danbooru": "https://danbooru.donmai.us/posts/{post}",
    "gelbooru": "https://gelbooru.com/index.php?page=post&s=view&id={post}",
    "sankaku": "https://sankaku.app/post/show/{post}",
    "sankakucomplex": "https://www.sankakucomplex.com/post/show/{post}",
    "rule34.paheal": "https://rule34.paheal.net/post/view/{post}",
    "artstation": "https://www.artstation.com/artwork/{post}",
    "instagram": "https://www.instagram.com/p/{post}/",
    "inkbunny": "https://inkbunny.net/s/{post}",
}


# --------------------------------------------------------------------- helpers
def _pick(info, keys):
    for key in keys:
        if key in info and info[key] is not None:
            return info[key]
    return None


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


# 지표가 딕셔너리로 오는 칸에서 개수를 꺼내는 키 순서.
_COUNT_DICT_KEYS = ("total", "count", "up", "score", "value")


def _as_metric(value):
    """지표 값 → int. 딕셔너리 칸을 풀어 쓴다.

    e621 메타데이터의 ``score`` 는 ``{"up": 80, "down": -1, "total": 79}`` 다. 그대로
    ``int()`` 하면 실패해 그 게시물의 좋아요가 0 으로 남았다.

    목록은 개수 지표가 아니므로 None 을 돌려 **다음 후보 키로 넘어가게** 한다
    (furaffinity 의 ``comments`` 는 댓글 딕셔너리 목록이고, 길이를 쓰면 의미가 달라진다).
    """
    if isinstance(value, dict):
        for key in _COUNT_DICT_KEYS:
            if key in value:
                resolved = _as_int(value.get(key))
                if resolved is not None:
                    return resolved
        return None
    if isinstance(value, (list, tuple, set)):
        return None
    if isinstance(value, bool):
        return None
    return _as_int(value)


def metrics_from_info(info):
    """gallery-dl 메타데이터 → ``(지표 dict, 지표가 하나라도 있는지)``.

    색인과 백필(``tools/backfill_engagement.py``)이 같은 규칙을 쓰도록 한 곳에 둔다.
    """
    counts = {field: 0 for field in _METRIC_KEYS}
    found = False
    if not isinstance(info, dict):
        return counts, found
    for field, keys in _METRIC_KEYS.items():
        for key in keys:
            if key not in info:
                continue
            value = _as_metric(info.get(key))
            if value is None:
                continue
            counts[field] = value
            found = True
            break
    return counts, found


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _parse_dt(raw):
    """gallery-dl info 의 날짜 필드를 **로컬 naive** datetime 으로.

    타임존이 붙은 값(`...Z`, `+00:00`)을 naive 로 그대로 읽으면 로컬(KST +9)과 9시간
    어긋난다. mtime 폴백은 로컬이므로, 색인 안의 날짜를 한 기준(로컬)으로 맞춘다.
    """
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
        if value > 1e11:
            value = value / 1000.0
        try:
            return datetime.fromtimestamp(value)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return _parse_dt(int(text))
    try:
        aware = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        aware = None
    if aware is not None and aware.tzinfo is not None:
        return aware.astimezone().replace(tzinfo=None)
    normalized = text.replace("Z", "").replace("T", " ").split("+")[0].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue
    return utils.parse_datetime(text)


def _info_datetime(info):
    for key in _DATE_KEYS:
        parsed = _parse_dt(info.get(key))
        if parsed is not None:
            return parsed
    return None


def _tags_of(info):
    raw = _pick(info, _TAG_KEYS)
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = list(raw.keys())
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,\s]+", raw) if part]
    if isinstance(raw, (list, tuple)):
        return [_as_text(item) for item in raw if _as_text(item)]
    return []


def _is_url(value) -> bool:
    return bool(re.match(r"^https?://", _as_text(value), re.IGNORECASE))


def _clean_uploader_name(raw, fallback=""):
    """uploader_name 이 URL 형태일 때 핸들/마지막 경로 세그먼트로 정규화한다."""
    text = _as_text(raw)
    fb = _as_text(fallback)
    if not text:
        return _clean_uploader_name(fb) if fb else ""
    if _is_url(text):
        if fb and not _is_url(fb):
            return fb
        _, extracted = site_url.url_to_site_key(text)
        if extracted:
            return extracted
        stripped = text.split("?", 1)[0].split("#", 1)[0].rstrip("/")
        if "/" in stripped:
            tail = stripped.rsplit("/", 1)[-1].strip()
            if tail:
                return tail
    return text


def _uploader_of(info, source):
    name = ""
    key = ""
    for field in ("user", "author", "uploader", "username", "artist", "creator"):
        value = info.get(field)
        if isinstance(value, dict):
            name = _as_text(value.get("name") or value.get("nick") or value.get("username"))
            key = _as_text(value.get("id") or value.get("key"))
        elif value:
            name = _as_text(value)
        if name or key:
            break
    src_key = _clean_uploader_name(source.get("key"))
    src_name = _clean_uploader_name(source.get("name"), src_key)
    clean_key = _clean_uploader_name(key) or src_key
    clean_name = _clean_uploader_name(name, clean_key) or src_name
    return clean_key, clean_name


def parse_filename(name):
    """``{date} - {author} - {site} - {post_id}-{n}(...).ext`` 에서 정보를 뽑는다."""
    stem = os.path.splitext(name)[0]
    head = _FILENAME_HEAD.match(stem)
    if not head:
        return {}
    posted = None
    raw_date = head.group("date").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H%M%S"):
        try:
            posted = datetime.strptime(raw_date, fmt)
            break
        except ValueError:
            continue
    rest = head.group("rest")
    tail = _FILENAME_TAIL.search(rest)
    if not tail:
        return {"posted_at": posted, "author": rest.strip()}
    prefix = rest[: tail.start()].rstrip(" -")
    author, _, site = prefix.rpartition(" - ")
    post = tail.group("post").strip()
    # 구형 HVST 포맷은 `{제목}-{n}({post_id}_p{page})` 라 제목이 post 자리에 온다.
    # 괄호 안이 `숫자`/`숫자_p숫자` 이고 post 가 순수 숫자가 아니면(즉 앱 포맷의 ID 가 아니면)
    # 그 숫자가 실제 게시물 ID 다.
    inner = tail.group("inner").strip()
    legacy_id = re.fullmatch(r"(\d+)(?:_p\d+)?", inner)
    if legacy_id and not re.fullmatch(r"\d+", post):
        post = legacy_id.group(1)
    return {
        "posted_at": posted,
        "author": author.strip(),
        "site": site.strip(),
        "post_id": post,
    }


def record_keys(name) -> list[str]:
    """미디어 파일명 → 글 기록을 찾을 번호 후보(우선순위 순).

    gallery-dl 은 사이트마다 파일명 꼴이 다르고, ``parse_filename`` 이 번호를 못 뽑는 이름이
    흔하다(꼬리 ``-{n}(`` 형식이 없는 인스타그램·텀블러·e621, 제목에 괄호가 있는 픽시브).
    미디어별 JSON 을 글 기록으로 합친 뒤로는 이 후보가 없으면 그 글의 지표·주소를 잃으므로,
    이름 구조에서 뽑을 수 있는 번호를 차례로 모은다. 실제로 쓰이는 것은 폴더에 그 번호의
    기록이 있을 때뿐이다(호출측이 조회 결과로 거른다).
    """
    text = str(name or "")
    stem = os.path.splitext(text)[0]
    keys: list[str] = []

    def add(value):
        value = _as_text(value)
        if len(value) >= 3 and value not in keys:
            keys.append(value)

    # 확장자를 뗀 이름을 parse_filename 에 넘기면 안 된다 — `.bsky.social` 처럼 이름 안의
    # 점에서 다시 잘린다(splitext 는 마지막 점을 확장자로 본다).
    add(parse_filename(text).get("post_id"))
    inner = _INNER_ID.search(stem)
    if inner:
        add(inner.group(1))
    paren = _PAREN_TITLE_ID.search(stem)
    if paren:
        add(paren.group(1))
    tail = stem.rpartition(" - ")[2]
    add(_PAGE_SUFFIX.sub("", tail))
    leading = _LEADING_ID.match(tail)
    if leading:
        add(leading.group(1))
    trailing = _TRAILING_ID.search(stem)
    if trailing:
        add(trailing.group(1))
    # 구조를 뜯은 후보를 먼저 본다. 남는 것은 꼬리 전체라 제목·공백이 섞여 있다.
    add(tail)
    return keys


def _load_info(path):
    if not path or not os.path.isfile(path):
        return None
    for encoding in ("utf-8", "utf-8-sig"):
        try:
            with open(path, "r", encoding=encoding) as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else None
        except Exception:
            continue
    return None


def _is_twitter_handle(value) -> bool:
    """X 핸들 형식인지(1~15자, 영문·숫자·밑줄, 숫자만으로는 안 된다)."""
    text = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", text):
        return False
    return not text.isdigit()


def _post_url(site, author, post_id):
    raw_author = _as_text(author)
    clean_author = _clean_uploader_name(raw_author)
    clean_post = _clean_uploader_name(post_id) if _is_url(post_id) else _as_text(post_id)
    site_key = (site or "").lower()
    # X 링크는 핸들로만 게시물 URL 이 열린다. 표시명(`하루`, `afiwks 🔞`)이나 내부
    # 숫자 id 를 핸들 자리에 넣으면 감사 단건 확인이 열 수 없는 URL 이 남는다
    # (`/i/web/status` 폴백은 프로필 없이 열린다). 숫자만으로 된 핸들은 없다.
    if site_key == "twitter" and not _is_twitter_handle(clean_author):
        if not clean_post:
            return None
        return "https://x.com/i/web/status/%s" % clean_post
    template = _URL_TEMPLATES.get(site_key)
    if not template:
        return raw_author if _is_url(raw_author) else None
    try:
        return template.format(author=clean_author or "_", post=clean_post or "")
    except Exception:
        return None


def post_url(site, author, post_id):
    """게시물 상세 URL. 과거 재조회 감사(post_audit)의 verify 단계가 쓴다."""
    return _post_url(site, author, post_id)


def url_author(site, source_key, uploader_name="", uploader_key=""):
    """게시물 URL 에 넣을 작성자 값.

    X 는 핸들로만 게시물 URL 이 열린다. 표시명(`하루`, `afiwks 🔞`)을 핸들 자리에
    넣으면 감사 단건 확인이 열 수 없는 URL 이 남아 의심 건이 영원히 확정되지 않는다.
    소스 키의 핸들을 먼저 쓰고, 없으면 내부 숫자 id(`/i/web/status` 폴백)를 쓴다.
    """
    if (site or "").strip().lower() == "twitter":
        handle, user_id = site_url.split_twitter_key(source_key or "")
        return handle or user_id or uploader_key or uploader_name
    return uploader_name or uploader_key


def _clean_post_url(url, site=None, author=None, post_id=None):
    text = _as_text(url)
    if not text:
        return _post_url(site, author, post_id)
    bad_twitter = re.search(
        r"^https?://(?:www\.)?(?:twitter|x)\.com/\d+/status/(\d+)",
        text,
        re.IGNORECASE,
    )
    if bad_twitter:
        return "https://x.com/i/web/status/%s" % bad_twitter.group(1)
    nested = re.search(r"^https?://[^/]+/.+?(https?://.+)$", text, re.IGNORECASE)
    if nested:
        inner = nested.group(1)
        return _post_url(site, inner, post_id) or inner
    return text


def _engagement(counts, weights):
    total = 0.0
    if not counts or not weights:
        return total
    for field, weight in weights.items():
        val = 0
        for alias in _METRIC_ALIASES.get(field, (field,)):
            if alias in counts and counts[alias] is not None:
                val = counts[alias]
                break
        total += float(val or 0) * float(weight or 0)
    return total


def _row_engagement(row, weights):
    return _engagement(
        {field: getattr(row, field, 0) or 0 for field in _METRIC_KEYS}, weights
    )


def engagement_getter(weights):
    """행 → 반응 점수 접근자. 한 요청 안에서 같은 행을 다시 계산하지 않는다.

    백분위·정렬·직렬화가 각각 같은 행의 점수를 구해, 창 하나에 1천 행이면 계산이
    1만 번을 넘었다. 접근자를 섹션들이 공유하면 행당 한 번으로 끝난다.
    """
    values = {}

    def get(row):
        value = values.get(row.id)
        if value is None:
            value = _row_engagement(row, weights)
            values[row.id] = value
        return value

    return get


def _record_info(record) -> dict | None:
    """글 기록(`.metadata/posts`) → 색인이 읽는 메타 형태.

    디시 기록과 gallery-dl 사이트 기록이 같은 폴더에 섞여 있다. 둘 다 원본 필드를 그대로
    두고, 색인이 기대하는 이름 몇 개만 맞춰 준다 — gallery-dl 키(`likes`·`views`·`tags`·
    `sensitive`·`rating`)는 `metrics_from_info` 가 이미 읽고, 디시는 `recommend`·
    `comment_total` 이라는 이름을 쓴다.
    """
    if not isinstance(record, dict):
        return None
    info = dict(record)
    info["category"] = record.get("site") or record.get("category") or "dcinside"
    if info.get("score") is None and record.get("recommend") is not None:
        info["score"] = record["recommend"]
    # 디시 기록은 댓글 목록(`comments`)과 총수(`comment_total`)를 함께 갖는다. 색인이
    # 세는 값은 총수이므로 목록보다 우선한다(목록은 0건일 때 빈 배열로도 온다).
    if record.get("comment_total") is not None:
        info["comments"] = record["comment_total"]
    author = record.get("author")
    if isinstance(author, dict) and not info.get("user"):
        info["user"] = author
    return info


def _post_from_media(path, rel, name, info, source):
    site = (source.get("site") or "").strip().lower()
    uploader_key = _clean_uploader_name(source.get("key"))
    uploader_name = _clean_uploader_name(source.get("name"), uploader_key)
    post_id = ""
    posted = None
    title = None
    tags = []
    post_url = None
    sensitive = False
    counts = {field: 0 for field in _METRIC_KEYS}
    has_engagement = False
    origin = "filename"

    if isinstance(info, dict):
        origin = "metadata"
        site = _as_text(info.get("category") or info.get("site") or site).lower()
        post_id = _as_text(_pick(info, _ID_KEYS))
        posted = _info_datetime(info)
        title = _as_text(_pick(info, _TITLE_KEYS_BY_SITE.get(site, _TITLE_KEYS))) or None
        tags = _tags_of(info)
        sensitive = bool(info.get("sensitive"))
        info_key, info_name = _uploader_of(info, source)
        uploader_key = info_key or uploader_key
        uploader_name = info_name or uploader_name
        post_url = _as_text(_pick(info, _URL_KEYS)) or None
        counts, has_engagement = metrics_from_info(info)

    if not post_id or not posted:
        parsed = parse_filename(name)
        if not post_id:
            post_id = _as_text(parsed.get("post_id"))
        if posted is None:
            posted = parsed.get("posted_at")
        if not uploader_name:
            uploader_name = _clean_uploader_name(parsed.get("author")) or uploader_name
        if not site:
            site = _as_text(parsed.get("site")).lower() or site
        if parsed.get("author") and not uploader_key:
            uploader_key = _clean_uploader_name(parsed["author"])

    # 수집 시각(파일 mtime). posted_at 의 대체값이 아니라 **실제로 내려받은 시각**이라
    # 따로 남긴다. "방금 수집한 순" 정렬이 게시일로는 불가능한 이유이기도 하다.
    try:
        collected = datetime.fromtimestamp(os.path.getmtime(path))
    except OSError:
        collected = None

    if posted is None:
        posted = collected

    if not post_id:
        post_id = os.path.splitext(name)[0]

    post_url = _clean_post_url(
        post_url,
        site,
        url_author(site, (source or {}).get("key"), uploader_name, uploader_key),
        post_id,
    )

    # 태그로 등급을 알 수 있으면 색인 시점에 채운다(부루 rating:*·R-18·nsfw 등).
    # 근거가 없으면 None 으로 두고, API 확인값은 _apply 가 덮지 않고 보존한다.
    # e621·danbooru 처럼 등급이 태그가 아니라 별도 필드(``rating: "e"``)인 사이트는
    # 그 선언값을 먼저 믿는다 — 태그만 보면 성인 사이트 게시물이 전부 미상이 된다.
    from .artists import infer_post_rating, normalize_rating

    rating = infer_post_rating(tags)
    if rating is None and isinstance(info, dict):
        try:
            rating = normalize_rating(info.get("rating"))
        except ValueError:
            rating = None

    return {
        "site": site or "unknown",
        "uploader_key": uploader_key or uploader_name or "",
        "uploader_name": uploader_name or uploader_key or "",
        "post_id": post_id,
        "post_url": post_url,
        "posted_at": posted,
        "collected_at": collected,
        "title": title,
        "media_count": 1,
        "tags": tags,
        "counts": counts,
        "has_engagement": has_engagement,
        "sensitive": sensitive,
        "rating": rating,
        "media_rel": rel,
        # 한 게시물의 모든 미디어(다중 이미지). 색인은 media_rel(첫 파일)만 저장하지만
        # 감사(post_audit)는 소실 게시물의 파일을 전부 [RESCUED] 로 옮겨야 한다.
        "media_rels": [rel],
        "origin": origin,
    }


def iter_source_posts(directory, source):
    """소스 디렉터리를 한 번 훑어 게시물 dict 목록을 만든다(게시물 단위 병합)."""
    if not directory or not os.path.isdir(directory):
        return []
    # 글 기록은 이름만 훑어 두고(파일 열기 0회), 필요한 글만 그때 연다. 같은 글의 두 번째
    # 페이지부터는 메모이즈된 값을 쓰므로 다페이지 글에서도 파일 열기는 글당 1회다.
    record_for = post_store.lookup(directory)
    posts = {}
    for root, dirs, files in os.walk(directory):
        dirs[:] = [name for name in dirs if name not in utils.EXCLUDED_DIRNAMES]
        for name in files:
            lowered = name.lower()
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
                continue
            if os.path.splitext(lowered)[1] not in MEDIA_EXTENSIONS:
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, directory)
            info = _load_info(utils._find_info_path(directory, path))
            if info is None:
                # 미디어별 JSON 이 없으면 글 기록에서 지표·주소를 얻는다.
                for key in record_keys(name):
                    info = _record_info(record_for(key))
                    if info is not None:
                        break
            if info is None:
                # 글 번호와 파일명이 어긋나는 글(인스타그램 캐러셀처럼 파일마다 번호가
                # 다른 경우)은 기록으로 이어 붙일 수 없다. 합칠 때 옮겨 둔 원본이 있으면
                # 그것으로 채운다 — 실패한 파일에서만 확인하므로 비용은 무시할 수 있다.
                info = _load_info(post_store.moved_info_path(directory, name))
            entry = _post_from_media(path, rel, name, info, source)
            key = entry["post_id"]
            existing = posts.get(key)
            if existing is not None:
                existing["media_count"] += 1
                existing["media_rels"].append(rel)
                if not existing.get("media_rel"):
                    existing["media_rel"] = rel
                # 수집 시각은 게시물의 **첫 파일**이 기준이다. 같은 게시물을 나중에 다시
                # 받아도 "수집한 순"에서 자리를 옮기지 않게 최소값을 남긴다.
                if entry["collected_at"] and (
                    existing["collected_at"] is None
                    or entry["collected_at"] < existing["collected_at"]
                ):
                    existing["collected_at"] = entry["collected_at"]
                if existing["origin"] != "metadata" and entry["origin"] == "metadata":
                    posts[key] = entry
                    entry["media_count"] = existing["media_count"]
                    entry["media_rels"] = existing["media_rels"]
                    if existing["collected_at"] and (
                        entry["collected_at"] is None
                        or existing["collected_at"] < entry["collected_at"]
                    ):
                        entry["collected_at"] = existing["collected_at"]
                continue
            posts[key] = entry
    return list(posts.values())


# 게시물 미디어 묶음(넘겨보기) 캐시. 클릭 한 번이 디렉터리 전체 파일명을 파싱하므로
# 짧게 재사용한다. 상한을 넘으면 통째로 비운다 — 다시 만드는 비용이 크지 않다.
_MEDIA_GROUP_CACHE: dict[tuple, tuple[float, dict, dict]] = {}
_MEDIA_GROUP_LOCK = threading.Lock()
_MEDIA_GROUP_TTL = 30.0
_MEDIA_GROUP_LIMIT = 48


def _media_stem(name):
    """파일명 → ``(접두어, 번호)``.

    ``{날짜} - {작성자} - {사이트} - {제목}-{n}({...})`` 에서 ``-{n}(`` 앞까지가 접두어다.
    같은 접두어를 가진 파일은 gallery-dl 이 한 게시물로 내려받은 형제 파일이다
    (픽시브 다중 페이지처럼 파일마다 해시가 달라도 접두어는 같다).
    """
    stem = os.path.splitext(str(name or ""))[0]
    tail = _FILENAME_TAIL.search(stem)
    if not tail:
        return stem, 0
    return stem[: tail.start()], int(tail.group("num"))


def media_rels_of_post(directory, post_id, representative=None, *, include_video=False):
    """게시물 하나의 미디어 rel 목록(넘겨보기용).

    색인은 대표 파일(``media_rel``) 하나만 DB 에 남기므로 형제는 조회 시점에 파일명에서
    다시 묶는다.

    - 파일명에서 뽑은 게시물 ID 가 일치하는 파일을 우선 쓴다(트윗처럼 같은 시각·작성자에
      게시물이 여럿인 경우에도 섞이지 않는다).
    - 하나도 없으면 대표 파일과 같은 접두어를 가진 파일로 묶는다(픽시브 레거시 포맷은
      게시물 ID 가 괄호 안에만 있어 파일명 파싱이 제목을 ID 로 준다).
    - 번호(``-{n}``)가 같은 파일은 같은 미디어를 두 이름으로 다시 받은 것이라 하나만 남긴다.
    - 파일이 하나도 안 잡히면(감사로 ``[RESCUED]`` 이동) 대표 파일만 돌려준다.
    - ``include_video`` 는 글 뷰어 전용이다. 갤러리 넘겨보기는 이미지로만 그리므로 기본값에서는
      동영상을 빼 둔다(라이트박스가 재생할 수 없는 파일을 받게 되기 때문).

    반환 순서는 게시물 안의 번호 순이다.
    """
    if not directory or not os.path.isdir(directory):
        return [representative] if representative else []
    groups = _media_group_cache(directory, include_video=include_video)
    if groups is None:
        return [representative] if representative else []
    by_id, by_prefix = groups
    wanted = str(post_id or "")
    picked = list(by_id.get(wanted) or []) if wanted else []
    if not picked and representative:
        picked = list(by_prefix.get(_media_stem(os.path.basename(representative))[0]) or [])
    if not picked:
        return [representative] if representative else []
    picked.sort(key=lambda item: (item["num"], item["name"]))
    seen = set()
    unique = []
    for member in picked:
        if member["num"] in seen:
            continue
        seen.add(member["num"])
        unique.append(member)
    return unique


def _media_group_cache(directory, *, include_video=False):
    """디렉터리의 파일을 게시물 ID·접두어로 묶어 둔다(짧은 TTL 캐시).

    한 번의 클릭이 디렉터리 전체 파일명을 파싱하므로, 같은 폴더에서 여러 장을 넘겨볼 때
    다시 파싱하지 않도록 묶음 자체를 캐시한다. 스캔은 ``utils.list_image_files``·
    ``utils.list_media_files`` 의 TTL 캐시(10초)를 그대로 쓰므로 새 파일은 그 주기로 반영된다.
    두 목록은 필터가 달라 캐시도 따로 둔다(이미지 전용 / 이미지+동영상).
    """
    key = (directory, bool(include_video))
    now = time.time()
    with _MEDIA_GROUP_LOCK:
        cached = _MEDIA_GROUP_CACHE.get(key)
    if cached and (now - cached[0]) < _MEDIA_GROUP_TTL:
        return cached[1], cached[2]
    by_id: dict[str, list[dict]] = {}
    by_prefix: dict[str, list[dict]] = {}
    scan = utils.list_media_files if include_video else utils.list_image_files
    for entry in scan(directory):
        name = entry["name"]
        prefix, num = _media_stem(name)
        member = {
            "rel": os.path.relpath(entry["path"], directory),
            "name": name,
            "num": num,
        }
        by_prefix.setdefault(prefix, []).append(member)
        parsed_post = str(parse_filename(name).get("post_id") or "")
        if parsed_post:
            by_id.setdefault(parsed_post, []).append(member)
    with _MEDIA_GROUP_LOCK:
        if len(_MEDIA_GROUP_CACHE) >= _MEDIA_GROUP_LIMIT:
            _MEDIA_GROUP_CACHE.clear()
        _MEDIA_GROUP_CACHE[key] = (now, by_id, by_prefix)
    return by_id, by_prefix


def _apply(row, post):
    row.site = post["site"]
    row.uploader_key = post["uploader_key"]
    row.uploader_name = post["uploader_name"]
    row.post_url = post["post_url"]
    row.posted_at = post["posted_at"]
    row.collected_at = post.get("collected_at")
    row.title = post["title"]
    row.media_count = post["media_count"]
    row.tags = json.dumps(post["tags"], ensure_ascii=False)
    for field, value in post["counts"].items():
        setattr(row, field, value)
    row.has_engagement = post["has_engagement"]
    # 파일 재색인은 API 로 확인한 등급·민감 표시를 지우지 않는다.
    row.sensitive = bool(row.sensitive or post["sensitive"])
    row.rating = row.rating or post.get("rating")
    row.media_rel = post["media_rel"]
    row.origin = post["origin"]


# ------------------------------------------------------------------- indexing
# 디렉터리 지문 캐시. 키가 (소스 id, 경로)라 이름·경로를 바꾼 소스는 자동으로 빗나간다.
_FINGERPRINTS: dict[tuple, tuple] = {}
_FINGERPRINT_LOCK = threading.Lock()


def scan_source(source) -> list[dict]:
    """소스 디렉터리를 훑어 게시물 dict 목록을 만든다(파일 I/O, DB 불필요).

    색인 호출자는 이 스캔을 **세션 밖**에서 수행해야 한다. 스캔이 세션 안에서 돌면
    큰 라이브러리에서 커넥션을 수 분간 쥐어 풀을 고갈시킨다.

    스캔한 시점의 디렉터리 지문을 기억해 둔다 — 다음 호출이 바뀐 게 없으면 이 스캔을
    통째로 건너뛴다(`should_scan`).
    """
    directory = source.get("download_directory")
    posts = iter_source_posts(directory, source)
    _remember_fingerprint(source, directory_fingerprint(directory))
    return posts


def directory_fingerprint(directory) -> tuple | None:
    """디렉터리의 지문 ``(파일 수, 최신 mtime_ns, 총 크기)``. 못 보면 None.

    파일을 열지 않고 stat 만 한다(스캔 비용의 약 1/5). 셋 중 하나라도 바뀌면 다시
    훑어야 한다는 뜻이고, 셋 다 같으면 글·지표·수집 시각이 그대로다. 새 파일, 삭제,
    내용 갱신(크기 또는 mtime 변화)이 모두 여기에 걸린다.
    """
    if not directory or not os.path.isdir(directory):
        return None
    count = 0
    total = 0
    latest = 0
    for root, dirs, files in os.walk(directory):
        dirs[:] = [name for name in dirs if name not in utils.EXCLUDED_DIRNAMES]
        for name in files:
            try:
                stat = os.stat(os.path.join(root, name))
            except OSError:
                continue
            count += 1
            total += stat.st_size
            if stat.st_mtime_ns > latest:
                latest = stat.st_mtime_ns
    return (count, latest, total)


def _fingerprint_key(source):
    return (
        source.get("id"),
        os.path.normcase(str(source.get("download_directory") or "")),
    )


def should_scan(source, force: bool = False) -> bool:
    """이 소스를 다시 훑어야 하는가.

    지문은 프로세스 안에서만 기억한다(DB 스키마를 늘리지 않으려는 선택). 앱을 다시
    띄우면 각 소스를 한 번은 전부 훑는다 — 그 뒤로는 바뀐 게 없으면 건너뛴다.
    """
    if force:
        return True
    fingerprint = directory_fingerprint(source.get("download_directory"))
    if fingerprint is None:
        # 디렉터리를 못 봤다. 지금까지처럼 스캔해서(0건) "못 봤다" 상태를 남긴다.
        return True
    with _FINGERPRINT_LOCK:
        return _FINGERPRINTS.get(_fingerprint_key(source)) != fingerprint


def _remember_fingerprint(source, fingerprint) -> None:
    if fingerprint is None:
        return
    with _FINGERPRINT_LOCK:
        _FINGERPRINTS[_fingerprint_key(source)] = fingerprint


def refresh_source(session, source, prune=True, posts=None, force: bool = False):
    """소스 하나를 (재)색인한다. source 는 ``models.source_to_dict`` 결과.

    ``posts`` 를 주면 디렉터리 스캔을 생략한다(``scan_source`` 결과 재사용).
    바뀐 게 없으면(지문 동일) DB 쓰기까지 통째로 건너뛴다 — 결과가 같기 때문이다.
    """
    source_id = source.get("id")
    directory = source.get("download_directory")
    if posts is None:
        if not force and not should_scan(source):
            return {
                "source_id": source_id,
                "name": source.get("name"),
                "directory": directory,
                "found": None,
                "created": 0,
                "updated": 0,
                "skipped": 0,
                "removed": 0,
                "prune_skipped": None,
                "unchanged": True,
            }
        posts = scan_source(source)
    # 디렉터리가 없으면 "게시물이 0개"가 아니라 "아직 못 봤다"이다. 드라이브 문자 변경·
    # 폴더 이름 변경·일시적 경로 불일치로 색인이 통째로 지워지면 안 되므로 prune 을 건너뛴다.
    directory_missing = not directory or not os.path.isdir(directory)
    if directory_missing:
        prune = False

    def _key(post):
        site = post["site"]
        post_id = post["post_id"]
        if site == "unknown":
            post_id = "%s:%s" % (source_id, post_id)
        return site, post_id

    keys = {_key(post) for post in posts}
    # 이 소스가 가진 행 전부 = prune(정리) 대상
    owned: dict = {}
    for row in (
        session.execute(select(PostIndex).where(PostIndex.source_id == source_id))
        .scalars()
        .all()
    ):
        owned[(row.site, row.post_id)] = row
    # (site, post_id) 는 전역 UNIQUE 제약이라, 다른 소스가 이미 가진 행도 함께 찾아야
    # INSERT 충돌이 나지 않는다. 갱신은 자기 소스 행(or 신규)만 한다.
    existing = dict(owned)
    if keys:
        rows = (
            session.execute(
                select(PostIndex)
                .where(PostIndex.site.in_({key[0] for key in keys}))
                .where(PostIndex.post_id.in_({key[1] for key in keys}))
            )
            .scalars()
            .all()
        )
        for row in rows:
            key = (row.site, row.post_id)
            if key in keys:
                existing.setdefault(key, row)

    created = updated = skipped = 0
    seen = set()
    for post in posts:
        site = post["site"]
        post_id = post["post_id"]
        if site == "unknown":
            post_id = "%s:%s" % (source_id, post_id)
        key = (site, post_id)
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = PostIndex(source_id=source_id, site=site, post_id=post_id)
            session.add(row)
            existing[key] = row
            created += 1
        elif row.source_id != source_id:
            # 같은 게시물을 이미 다른 소스가 색인했다 → 출처/media_rel 이 어긋나지 않게 그대로 둔다
            skipped += 1
            continue
        else:
            updated += 1
        _apply(row, post)
    removed = 0
    if prune:
        for key, row in owned.items():
            if key not in seen:
                session.delete(row)
                removed += 1
    session.commit()
    return {
        "source_id": source_id,
        "name": source.get("name"),
        "directory": directory,
        "found": len(posts),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "removed": removed,
        # 디렉터리를 못 봐서 정리를 건너뛴 경우 호출측이 경고를 남길 수 있게 알린다.
        "prune_skipped": "directory_missing" if directory_missing else None,
    }


def refresh_sources(sources, prune=True, session_factory=None, force: bool = False) -> dict:
    """여러 소스를 (재)색인한다. 스캔은 세션 밖, 쓰기만 소스별 짧은 세션에서 한다.

    전체 재색인(수백 소스)이 세션 하나를 오래 쥐면 커넥션 풀이 마르므로,
    소스마다 세션을 열고 닫는다. 바뀐 게 없는 소스는 스캔도 DB 쓰기도 건너뛴다.
    """
    if session_factory is None:
        from .database import get_session

        session_factory = get_session
    results = []
    for source in sources:
        if not force and not should_scan(source):
            results.append(
                {
                    "source_id": source.get("id"),
                    "name": source.get("name"),
                    "directory": source.get("download_directory"),
                    "found": None,
                    "created": 0,
                    "updated": 0,
                    "skipped": 0,
                    "removed": 0,
                    "prune_skipped": None,
                    "unchanged": True,
                }
            )
            continue
        posts = scan_source(source)
        session = session_factory()
        try:
            results.append(refresh_source(session, source, prune=prune, posts=posts))
        finally:
            session.close()
    return {
        "sources": len(results),
        "unchanged": sum(1 for item in results if item.get("unchanged")),
        "created": sum(item["created"] for item in results),
        "updated": sum(item["updated"] for item in results),
        "removed": sum(item["removed"] for item in results),
        "details": results,
    }


# -------------------------------------------------------------------- queries
def window_rows(session, days=30, site=None, include_sensitive=False, query=None):
    """기간 창의 색인 행. `recommendations` 는 섹션마다 같은 창을 다시 스캔하지 않고
    이 함수로 한 번만 읽어 각 섹션에 넘긴다(예전에는 5~6회 전체 스캔)."""
    return _window_rows(session, days, site, include_sensitive, query)


def explicit_only_sites():
    """사이트 자체가 성인물 전용인 곳. 등급 미상 행의 보수적 기본값으로만 쓴다.

    근거는 ``artists.SITE_RATING_DEFAULTS`` 하나다 — 같은 목록을 두 곳에 적으면 등급
    판정(작가 집계)과 목록 필터가 서로 다른 사이트를 성인으로 보게 된다.
    """
    from .artists import SITE_RATING_DEFAULTS

    return tuple(site for site, value in SITE_RATING_DEFAULTS.items() if value == "explicit")


def visible_clause(include_sensitive=False):
    """추천 목록에 실을 수 있는 행 조건(민감 포함이 꺼져 있을 때).

    성인 표시(``sensitive``)만 보면 부루 계열처럼 등급만 있고 표시가 없는 행(pixiv R-18
    등)이 그대로 남는다. 등급(``rating``)은 태그·사이트 선언값에서 읽고, 모르는 행은
    숨기지 않는다 — 다만 성인 전용 사이트(e621·inkbunny 등)의 미상 행은 성인으로 본다.
    """
    if include_sensitive:
        return None
    return and_(
        PostIndex.sensitive.is_(False),
        or_(
            and_(PostIndex.rating.is_(None), PostIndex.site.notin_(explicit_only_sites())),
            PostIndex.rating == "safe",
            PostIndex.rating == "questionable",
        ),
    )


def _window_rows(session, days, site=None, include_sensitive=False, query=None):
    statement = select(PostIndex)
    if days and days > 0:
        start = datetime.now() - timedelta(days=int(days))
        statement = statement.where(PostIndex.posted_at.is_not(None)).where(
            PostIndex.posted_at >= start
        )
    if site:
        statement = statement.where(PostIndex.site == site)
    clause = visible_clause(include_sensitive)
    if clause is not None:
        statement = statement.where(clause)
    rows = list(session.execute(statement).scalars().all())
    if query:
        needle = query.strip().lower()
        rows = [
            row
            for row in rows
            if needle in (row.uploader_name or "").lower()
            or needle in (row.uploader_key or "").lower()
            or needle in (row.title or "").lower()
            or needle in (row.post_id or "").lower()
            or needle in (row.site or "").lower()
            or needle in (row.tags or "").lower()
        ]
    return rows


def weights_from_settings(settings):
    """설정에서 반응 지표 가중치를 읽는다(없으면 기본값)."""
    weights = dict(DEFAULT_WEIGHTS)
    mapping = {
        "like": "recommendWeightLike",
        "retweet": "recommendWeightRetweet",
        "bookmark": "recommendWeightBookmark",
        "reply": "recommendWeightReply",
        "quote": "recommendWeightQuote",
        "view": "recommendWeightView",
        "note": "recommendWeightNote",
    }
    for field, key in mapping.items():
        value = (settings or {}).get(key)
        if value is None:
            continue
        try:
            weights[field] = float(value)
        except (TypeError, ValueError):
            continue
    return weights


def _normalized_scores(rows, weights, engagement=None):
    """(site, 기간) 내 engagement 백분위 점수(0..1)."""
    engagement = engagement or engagement_getter(weights)
    grouped = {}
    for row in rows:
        grouped.setdefault(row.site or "", []).append(row)
    scores = {}
    for items in grouped.values():
        values = {item.id: engagement(item) for item in items}
        ranks = {value: index for index, value in enumerate(sorted(set(values.values())))}
        span = len(ranks) - 1
        for item_id, value in values.items():
            scores[item_id] = (ranks[value] / span) if span else 1.0
    return scores


def source_meta_map(session):
    """source_id -> {'folder_name': str} 매핑을 조회한다(실패 시 빈 dict)."""
    if session is None:
        return {}
    try:
        from .models import Folder, Source

        folders = {
            row.id: (row.name or "", row.parent_id)
            for row in session.execute(select(Folder)).scalars().all()
        }
    except Exception:
        folders = {}

    def _folder_path(folder_id):
        parts = []
        seen = set()
        cur = folder_id
        while cur and cur in folders and cur not in seen:
            seen.add(cur)
            name, parent_id = folders[cur]
            if name:
                parts.append(name)
            cur = parent_id
        return "/".join(reversed(parts))

    result = {}
    try:
        from .models import Source

        for src in session.execute(select(Source)).scalars().all():
            result[src.id] = {
                "folder_name": _folder_path(src.folder_id) if src.folder_id else "",
            }
    except Exception:
        pass
    return result


def _row_to_dict(row, score=None, engagement=None, folder_name=None, rank_score=None, ranking=None):
    clean_key = _clean_uploader_name(row.uploader_key, row.uploader_name)
    clean_name = _clean_uploader_name(row.uploader_name, clean_key)
    clean_url = _clean_post_url(
        row.post_url, row.site, clean_name or clean_key, row.post_id
    )
    return {
        "id": row.id,
        "source_id": row.source_id,
        "site": row.site,
        "uploader": clean_key or clean_name,
        "uploader_name": clean_name or clean_key,
        "post_id": row.post_id,
        "url": clean_url,
        "posted_at": row.posted_at.isoformat() if row.posted_at else None,
        "indexed_at": row.indexed_at.isoformat() if getattr(row, "indexed_at", None) else None,
        "folder_name": folder_name or "",
        "title": row.title,
        "media_count": row.media_count or 0,
        "tags": json.loads(row.tags or "[]"),
        "likes": row.likes or 0,
        "retweets": row.retweets or 0,
        "replies": row.replies or 0,
        "quotes": row.quotes or 0,
        "bookmarks": row.bookmarks or 0,
        "views": row.views or 0,
        "notes": row.notes or 0,
        "engagement": round(float(engagement or 0.0), 2),
        "has_engagement": bool(row.has_engagement),
        "sensitive": bool(row.sensitive),
        "origin": row.origin,
        "score": round(score, 4) if score is not None else None,
        "rank_score": round(rank_score, 4) if rank_score is not None else None,
        "ranking": ranking or {},
        "thumbnail": "/api/posts/%d/thumbnail" % row.id,
    }


def _sort_recent(rows):
    return sorted(
        rows,
        key=lambda row: (row.posted_at is not None, row.posted_at or datetime.min),
        reverse=True,
    )


def section_recent(
    session, days=30, limit=24, site=None, include_sensitive=False, query=None, weights=None,
    rows=None, meta_map=None, engagement=None,
):
    weights = weights or DEFAULT_WEIGHTS
    meta_map = source_meta_map(session) if meta_map is None else meta_map
    engagement = engagement or engagement_getter(weights)
    rows = _sort_recent(
        window_rows(session, days, site, include_sensitive, query) if rows is None else rows
    )
    return [
        _row_to_dict(
            row,
            engagement=engagement(row),
            folder_name=(meta_map.get(row.source_id) or {}).get("folder_name"),
        )
        for row in rows[:limit]
    ]


def section_fresh_drops(
    session, days=30, limit=6, site=None, include_sensitive=False, query=None, weights=None,
    rows=None, meta_map=None, engagement=None,
):
    """내 소스 새 글: 소스별 최신 수집 게시물을 중복 없이 우선 추출한다."""
    weights = weights or DEFAULT_WEIGHTS
    meta_map = source_meta_map(session) if meta_map is None else meta_map
    engagement = engagement or engagement_getter(weights)
    rows = _sort_recent(
        window_rows(session, days, site, include_sensitive, query) if rows is None else rows
    )
    scores = _normalized_scores(
        [r for r in rows if r.has_engagement], weights, engagement=engagement
    )
    picked = []
    seen_sources = set()
    overflow = []
    for row in rows:
        src_key = row.source_id or (row.site, row.uploader_key or row.uploader_name)
        if src_key not in seen_sources:
            seen_sources.add(src_key)
            picked.append(row)
        else:
            overflow.append(row)
        if len(picked) >= limit:
            break
    if len(picked) < limit:
        picked.extend(overflow[: limit - len(picked)])
    return [
        _row_to_dict(
            row,
            score=scores.get(row.id) if row.has_engagement else None,
            engagement=engagement(row),
            folder_name=(meta_map.get(row.source_id) or {}).get("folder_name"),
        )
        for row in picked[:limit]
    ]


def _percentile_groups(rows, key_fn, value_fn):
    grouped = {}
    for row in rows:
        grouped.setdefault(key_fn(row), []).append(row)
    result = {}
    for items in grouped.values():
        values = {item.id: value_fn(item) for item in items}
        ranks = {value: index for index, value in enumerate(sorted(set(values.values())))}
        span = len(ranks) - 1
        for item_id, value in values.items():
            result[item_id] = (ranks[value] / span) if span else 1.0
    return result


def _previous_post_rows(session, rows, site=None, include_sensitive=False, query=None):
    """`rows` 에 등장하는 업로더들의 게시물 시각만 (id, site, uploader, posted_at) 로 읽는다.

    `return_bonus`(같은 업로더의 직전 게시물과의 공백)를 계산하려면 창 **밖**의 게시물도
    필요하다. 예전에는 전체 색인(6.5만행)을 ORM 엔티티로 hydrate 했다(1.2초, 요청의 70%).
    필요한 업로더로 SQL 에서 좁히면 같은 의미를 유지하면서 수십 배 싸다.
    """
    keys = {row.uploader_key or "" for row in rows}
    names = {row.uploader_name or "" for row in rows}
    sites = {row.site or "" for row in rows}
    columns = (
        PostIndex.id,
        PostIndex.site,
        PostIndex.uploader_key,
        PostIndex.uploader_name,
        PostIndex.posted_at,
    )
    statement = select(*columns)
    if site:
        statement = statement.where(PostIndex.site == site)
    clause = visible_clause(include_sensitive)
    if clause is not None:
        statement = statement.where(clause)
    # SQLite 바인딩 상한(999)을 넘지 않게, 업로더가 너무 많으면 필터를 포기한다.
    if len(keys) + len(names) + len(sites) <= 900:
        if "" in sites:
            statement = statement.where(
                or_(PostIndex.site.in_(sites), PostIndex.site.is_(None))
            )
        else:
            statement = statement.where(PostIndex.site.in_(sites))
        statement = statement.where(
            or_(
                PostIndex.uploader_key.in_(keys),
                PostIndex.uploader_name.in_(names),
            )
        )
    return session.execute(statement).all()


def _popular_breakdown(
    session, rows, weights, site=None, include_sensitive=False, query=None, engagement=None,
):
    """인기 게시물의 종합 랭킹 구성요소.

    - reaction: 사이트 내 반응(engagement) 백분위
    - rising: 게시 후 경과 시간 대비 반응 속도(engagement/hour) 백분위
    - source_rank: 같은 소스 안에서의 반응 백분위
    - rarity: 같은 업로더가 기간 내 올린 게시물 수가 적을수록 높음
    - return_bonus: 같은 업로더의 직전 게시물과 30일 이상 공백이면 1.0
    """
    if not rows:
        return {}
    engagement = engagement or engagement_getter(weights)
    reaction = _normalized_scores(rows, weights, engagement=engagement)
    now = datetime.now()

    def _age_hours(row):
        if not row.posted_at:
            return 24.0
        return max(1.0, (now - row.posted_at).total_seconds() / 3600.0)

    rising = _percentile_groups(
        rows,
        lambda row: row.site or "",
        lambda row: engagement(row) / _age_hours(row),
    )
    source_rank = _percentile_groups(
        rows,
        lambda row: row.source_id if row.source_id is not None else ((row.site or ""), row.uploader_key or ""),
        engagement,
    )

    uploader_counts = {}
    for row in rows:
        key = (row.site or "", row.uploader_key or row.uploader_name or "")
        uploader_counts[key] = uploader_counts.get(key, 0) + 1
    max_count = max(uploader_counts.values(), default=1)

    all_rows = _previous_post_rows(session, rows, site, include_sensitive, query)
    dates = {}
    for row in all_rows:
        key = (row.site or "", row.uploader_key or row.uploader_name or "")
        if row.posted_at:
            dates.setdefault(key, []).append((row.posted_at, row.id))
    for values in dates.values():
        values.sort()
    previous = {}
    for key, values in dates.items():
        for index, (posted, row_id) in enumerate(values):
            previous[row_id] = values[index - 1][0] if index else None

    result = {}
    for row in rows:
        key = (row.site or "", row.uploader_key or row.uploader_name or "")
        count = uploader_counts.get(key, 1)
        rarity = 1.0 - ((count - 1) / max(1, max_count - 1))
        prev = previous.get(row.id)
        gap_days = ((row.posted_at - prev).total_seconds() / 86400.0) if (prev and row.posted_at) else 0.0
        return_bonus = min(1.0, max(0.0, gap_days / 30.0))
        parts = {
            "reaction": round(reaction.get(row.id, 0.0), 4),
            "rising": round(rising.get(row.id, 0.0), 4),
            "source_rank": round(source_rank.get(row.id, 0.0), 4),
            "rarity": round(rarity, 4),
            "return_bonus": round(return_bonus, 4),
        }
        total = sum(parts[key_name] * weight for key_name, weight in RANK_WEIGHTS.items())
        parts["total"] = round(total, 4)
        result[row.id] = parts
    return result


def section_popular(
    session, days=30, limit=24, min_engagement=0, site=None,
    include_sensitive=False, query=None, weights=None, window=None,
    meta_map=None, engagement=None,
):
    weights = weights or DEFAULT_WEIGHTS
    meta_map = source_meta_map(session) if meta_map is None else meta_map
    engagement = engagement or engagement_getter(weights)
    source_rows = window_rows(session, days, site, include_sensitive, query) if window is None else window
    rows = [row for row in source_rows if row.has_engagement]
    rows = [row for row in rows if engagement(row) >= float(min_engagement or 0)]
    scores = _normalized_scores(rows, weights, engagement=engagement)
    breakdown = _popular_breakdown(
        session, rows, weights, site=site, include_sensitive=include_sensitive, query=query,
        engagement=engagement,
    )
    rows.sort(
        key=lambda row: (
            (breakdown.get(row.id) or {}).get("total", 0.0),
            scores.get(row.id, 0.0),
            engagement(row),
        ),
        reverse=True,
    )
    return [
        _row_to_dict(
            row,
            scores.get(row.id, 0.0),
            engagement(row),
            folder_name=(meta_map.get(row.source_id) or {}).get("folder_name"),
            rank_score=(breakdown.get(row.id) or {}).get("total"),
            ranking=breakdown.get(row.id),
        )
        for row in rows[:limit]
    ]


def section_rare_uploaders(
    session, days=30, limit=12, rare_max_posts=3, rare_min_gap_hours=168,
    site=None, include_sensitive=False, query=None, weights=None, rows=None,
    meta_map=None, engagement=None,
):
    weights = weights or DEFAULT_WEIGHTS
    meta_map = source_meta_map(session) if meta_map is None else meta_map
    engagement = engagement or engagement_getter(weights)
    rows = window_rows(session, days, site, include_sensitive, query) if rows is None else rows
    grouped = {}
    for row in rows:
        clean_key = _clean_uploader_name(row.uploader_key, row.uploader_name) or "?"
        key = (row.site or "", clean_key)
        grouped.setdefault(key, []).append(row)

    uploaders = []
    for (item_site, uploader), items in grouped.items():
        dates = sorted(item.posted_at for item in items if item.posted_at)
        gaps = [
            (later - earlier).total_seconds() / 3600.0
            for earlier, later in zip(dates, dates[1:])
        ]
        gap_median = statistics.median(gaps) if gaps else None
        posts_in_range = len(items)
        is_rare = posts_in_range <= int(rare_max_posts or 0) or (
            gap_median is not None and gap_median >= float(rare_min_gap_hours or 0)
        )
        best = max(items, key=engagement)
        recent_items = _sort_recent(items)[:3]
        clean_names = [
            _clean_uploader_name(row.uploader_name, row.uploader_key)
            for row in items
            if row.uploader_name
        ]
        display_name = max(clean_names, default=uploader) if clean_names else uploader
        src_meta = meta_map.get(best.source_id) or {}
        uploaders.append(
            {
                "site": item_site,
                "uploader": uploader,
                "name": display_name,
                "source_id": best.source_id,
                "folder_name": src_meta.get("folder_name") or "",
                "posts_in_range": posts_in_range,
                "gap_median_hours": round(gap_median, 1) if gap_median is not None else None,
                "is_rare": is_rare,
                "thumbnail": "/api/posts/%d/thumbnail" % best.id,
                "best": _row_to_dict(
                    best,
                    engagement=engagement(best),
                    folder_name=src_meta.get("folder_name"),
                ),
                "recent_thumbs": ["/api/posts/%d/thumbnail" % row.id for row in recent_items],
                "recent_posts": [
                    _row_to_dict(
                        row,
                        engagement=engagement(row),
                        folder_name=(meta_map.get(row.source_id) or {}).get("folder_name"),
                    )
                    for row in recent_items
                ],
            }
        )

    # 희소도: 게시 수가 적을수록 + 중앙 간격이 길수록 높다.
    max_posts = max((item["posts_in_range"] for item in uploaders), default=1) or 1
    gaps = [item["gap_median_hours"] for item in uploaders if item["gap_median_hours"]]
    max_gap = max(gaps, default=1.0) or 1.0
    for item in uploaders:
        count_part = 1.0 - (item["posts_in_range"] / max_posts)
        gap_part = (item["gap_median_hours"] or 0.0) / max_gap
        item["rarity"] = round((count_part + gap_part) / 2.0, 4)
    uploaders.sort(key=lambda item: (item["rarity"], item["posts_in_range"] * -1), reverse=True)
    rare_only = [item for item in uploaders if item["is_rare"]]
    target = rare_only if rare_only else uploaders
    return target[:limit]


def section_collections(
    session, days=30, group_limit=8, posts_per_group=10, site=None,
    include_sensitive=False, query=None, weights=None, rows=None,
    meta_map=None, engagement=None,
):
    """폴더·태그(테마)별 묶음. 각 묶음은 최신/반응 순 게시물을 가진다."""
    weights = weights or DEFAULT_WEIGHTS
    meta_map = source_meta_map(session) if meta_map is None else meta_map
    engagement = engagement or engagement_getter(weights)
    rows = window_rows(session, days, site, include_sensitive, query) if rows is None else rows
    # 행을 먼저 묶고, 각 묶음의 상위 N개만 dict 로 만든다. 예전에는 6만여 행을 전부
    # `_row_to_dict`(json.loads + URL 정규화)로 변환한 뒤 묶어서 1초 이상 걸렸다.
    folders = {}
    themes = {}
    for row in rows:
        folder_name = (meta_map.get(row.source_id) or {}).get("folder_name") or ""
        if folder_name:
            folders.setdefault(folder_name, []).append(row)
        for tag in json.loads(row.tags or "[]"):
            clean = _as_text(tag).lstrip("#")
            if clean:
                themes.setdefault(clean, []).append(row)

    def _pack(kind, mapping, minimum):
        groups = []
        for title, items in mapping.items():
            unique = {}
            for row in items:
                unique[row.id] = row
            values = list(unique.values())
            values.sort(
                key=lambda row: (
                    engagement(row),
                    row.posted_at or datetime.min,
                ),
                reverse=True,
            )
            if len(values) < minimum:
                continue
            groups.append({
                "kind": kind,
                "title": title,
                "count": len(values),
                "posts": [
                    _row_to_dict(
                        row,
                        engagement=engagement(row),
                        folder_name=(meta_map.get(row.source_id) or {}).get("folder_name"),
                    )
                    for row in values[:posts_per_group]
                ],
            })
        groups.sort(key=lambda group: (group["count"], group["title"]), reverse=True)
        return groups[:group_limit]

    folder_groups = _pack("folder", folders, 1)
    theme_groups = _pack("theme", themes, 2)
    if not theme_groups:
        theme_groups = _pack("theme", themes, 1)
    return {"folders": folder_groups, "themes": theme_groups}


def stats(session, days=30):
    """색인 통계.

    예전에는 `select(PostIndex)` 로 6만여 행을 전부 hydrate 해 개수·출처 수·최근 시각을
    파이썬에서 셌다(1.5초, 66k행). 지금은 전부 SQL 집계다.
    """
    total = session.execute(select(func.count()).select_from(PostIndex)).scalar_one()
    indexed_sources = session.execute(
        select(func.count(func.distinct(PostIndex.source_id)))
    ).scalar_one()
    last = session.execute(select(func.max(PostIndex.indexed_at))).scalar_one()

    # 요약 KPI 는 목록과 같은 기준을 쓴다 — explicit 등급을 빼는 필터를 여기만 건너뛰면
    # "전체 n건"과 실제 카드 수가 어긋난다.
    window = select(
        func.count(),
        func.sum(case((PostIndex.has_engagement.is_(True), 1), else_=0)),
    ).where(visible_clause())
    by_site = select(PostIndex.site, func.count()).where(visible_clause())
    if days and days > 0:
        start = datetime.now() - timedelta(days=int(days))
        window = window.where(PostIndex.posted_at.is_not(None)).where(
            PostIndex.posted_at >= start
        )
        by_site = by_site.where(PostIndex.posted_at.is_not(None)).where(
            PostIndex.posted_at >= start
        )
    window_posts, window_engagement = session.execute(window).one()
    sites = {
        (site or "?"): int(count)
        for site, count in session.execute(by_site.group_by(PostIndex.site)).all()
    }
    return {
        "indexed_posts": int(total or 0),
        "window_posts": int(window_posts or 0),
        "window_with_engagement": int(window_engagement or 0),
        "indexed_sources": int(indexed_sources or 0),
        "sites": dict(sorted(sites.items(), key=lambda kv: kv[1], reverse=True)),
        "last_indexed_at": last.isoformat() if last else None,
    }


def site_options(session):
    rows = session.execute(select(PostIndex.site).distinct()).scalars().all()
    return sorted({(value or "").strip() for value in rows if (value or "").strip()})
