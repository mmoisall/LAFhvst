"""사이트·키 <-> URL 상호 변환.

기존 hvst 프로젝트(hvstURL.py)의 url_templates/site_pattern 로직을 이식·확장.
사이트 이름은 gallery-dl 카테고리와 정렬한다. (표준 라이브러리만 사용)
"""

import re
from urllib.parse import urlparse

URL_TEMPLATES: dict[str, list[str]] = {
    "twitter": [
        "https://x.com/i/user/{key}",
        "https://twitter.com/i/user/{key}",
        "https://x.com/{key}",
        "https://twitter.com/{key}",
    ],
    "pixiv": ["https://www.pixiv.net/users/{key}"],
    "tumblr": ["https://www.tumblr.com/{key}"],
    "deviantart": ["https://www.deviantart.com/{key}"],
    "bluesky": ["https://bsky.app/profile/{key}"],
    "baraag": ["https://baraag.net/@{key}"],
    "instagram": ["https://www.instagram.com/{key}/"],
    "naver": ["https://blog.naver.com/{key}"],
    "naverwebtoon": [
        "https://comic.naver.com/webtoon/list?titleId={key}",
        "https://comic.naver.com/bestChallenge/list?titleId={key}",
    ],
    "artstation": ["https://www.artstation.com/{key}"],
    "furaffinity": ["https://www.furaffinity.net/user/{key}/"],
    "inkbunny": [
        "https://inkbunny.net/{key}",
        "https://inkbunny.net/gallery/{key}",
        "https://inkbunny.net/scraps/{key}",
    ],
    "e621": ["https://e621.net/posts?tags={key}"],
    "gelbooru": ["https://gelbooru.com/index.php?page=post&s=list&tags={key}"],
    "danbooru": ["https://danbooru.donmai.us/posts?tags={key}"],
    "rule34": ["https://rule34.xxx/index.php?page=post&s=list&tags={key}"],
    "rule34.paheal": ["https://rule34.paheal.net/post/list/{key}"],
    "sankaku": ["https://chan.sankakucomplex.com/?tags={key}"],
    "fanbox": ["https://www.pixiv.net/fanbox/creator/{key}"],
    "nijie": ["https://nijie.info/members.php?id={key}"],
    # kemono 계열 아카이브의 정식 도메인은 pawchive.pw 다(kemono.cr 의 파일 서버가
    # 닫히고 이주). 개별 소스가 아직 kemono.cr URL 을 들고 있을 수 있으므로 두 템플릿을
    # 모두 두고, 새 URL 생성에 쓰이는 첫 항목만 pawchive 로 둔다.
    "kemono": [
        "https://pawchive.pw/{key}",
        "https://kemono.cr/{key}",
    ],
    # 디시인사이드는 갤러리 ID가 키다. 마이너 갤러리는 `/mgallery/board/lists/`지만
    # `/board/lists/`로 요청해도 디시가 리다이렉트하므로 짧은 쪽을 정식 URL로 둔다.
    # 검색·갤로그 주소는 키로 표현되지 않으므로 소스에 붙여넣은 URL을 그대로 쓴다.
    "dcinside": ["https://gall.dcinside.com/board/lists/?id={key}"],
}

SITE_PATTERNS: dict[str, list[str]] = {
    "twitter": ["x.com", "twitter.com"],
    "pixiv": ["pixiv.net"],
    "tumblr": ["tumblr.com"],
    "deviantart": ["deviantart.com"],
    "bluesky": ["bsky.app"],
    "baraag": ["baraag.net"],
    "instagram": ["instagram.com"],
    "naverwebtoon": ["comic.naver.com"],
    "naver": ["blog.naver"],
    "artstation": ["artstation.com"],
    "furaffinity": ["furaffinity.net"],
    "inkbunny": ["inkbunny.net"],
    "e621": ["e621.net", "e926.net"],
    "gelbooru": ["gelbooru.com"],
    "danbooru": ["danbooru.donmai.us"],
    "rule34.paheal": ["rule34.paheal.net"],
    "rule34": ["rule34.xxx"],
    "sankaku": ["chan.sankakucomplex.com"],
    "fanbox": ["fanbox.cc"],
    "nijie": ["nijie.info"],
    "kemono": ["pawchive.pw", "pawchive.st", "kemono.cr", "kemono.su", "kemono.party"],
    "dcinside": ["gall.dcinside.com", "gallog.dcinside.com", "m.dcinside.com"],
}

SITE_HOME_URLS: dict[str, str] = {
    "twitter": "https://x.com",
    "pixiv": "https://www.pixiv.net",
    "tumblr": "https://www.tumblr.com",
    "deviantart": "https://www.deviantart.com",
    "bluesky": "https://bsky.app",
    "baraag": "https://baraag.net",
    "instagram": "https://www.instagram.com",
    "naver": "https://blog.naver.com",
    "naverwebtoon": "https://comic.naver.com",
    "artstation": "https://www.artstation.com",
    "furaffinity": "https://www.furaffinity.net",
    "inkbunny": "https://inkbunny.net",
    "e621": "https://e621.net",
    "gelbooru": "https://gelbooru.com",
    "danbooru": "https://danbooru.donmai.us",
    "rule34": "https://rule34.xxx",
    "rule34.paheal": "https://rule34.paheal.net",
    "sankaku": "https://chan.sankakucomplex.com",
    "fanbox": "https://www.fanbox.cc",
    "nijie": "https://nijie.info",
    "kemono": "https://pawchive.pw",
    "dcinside": "https://gall.dcinside.com",
}

SITE_ALIASES: dict[str, str] = {
    "x": "twitter",
    "x.com": "twitter",
    "twitter.com": "twitter",
    "bsky": "bluesky",
    "bsky.app": "bluesky",
    "kemono.cr": "kemono",
    "kemono.su": "kemono",
    "kemono.party": "kemono",
    "pawchive": "kemono",
    "pawchive.pw": "kemono",
    "pawchive.st": "kemono",
    "r34": "rule34",
    "rule34.xxx": "rule34",
    "dcinside.com": "dcinside",
    "gall.dcinside.com": "dcinside",
    "gallog.dcinside.com": "dcinside",
}

# 앱의 site 값과 gallery-dl 추출기 카테고리가 다른 경우의 대응.
# kemono 소스는 pawchive.pw 로 수집되므로 실제 추출기는 `pawchive` 다. 아직 kemono.cr
# URL 을 쓰는 소스(discord 서버)는 `kemono` 추출기가 처리하므로 둘 다 돌려준다.
# `extractor.<카테고리>.*` 옵션(프록시/자격증명)은 이 이름으로 걸어야 적용된다.
GDL_CATEGORIES: dict[str, list[str]] = {
    "kemono": ["pawchive", "kemono"],
}

# 디시인사이드 갤로그 키 접두. 갤로그는 갤러리 ID 대신 사용자 ID가 식별자다.
DCI_GALLOG_PREFIX = "gallog/"

supported_sites = list(URL_TEMPLATES.keys())


def _dcinside_key(url) -> str | None:
    """디시 주소 → 키.

    갤러리·검색·게시물 주소는 갤러리 ID(`id=` 또는 모바일 경로)가 키다. 갤로그는
    갤러리 하나가 대상이 아니므로 사용자 ID를 `gallog/<uid>` 로 적는다.
    """
    text = (url or "").strip()
    if not text:
        return None
    parsed = urlparse(text if "//" in text else "https://" + text)
    host = (parsed.netloc or "").lower()
    segments = [part for part in (parsed.path or "").split("/") if part]
    if host.startswith("gallog."):
        return DCI_GALLOG_PREFIX + segments[0] if segments else None
    if host.startswith("m.") and len(segments) >= 2 and segments[0] in (
        "board",
        "mini",
        "mgallery",
        "person",
    ):
        return segments[1]
    match = re.search(r"[?&]id=([A-Za-z0-9_]+)", text)
    return match.group(1) if match else None


def normalize_site(site) -> str:
    name = (site or "").strip().lower()
    return SITE_ALIASES.get(name, name)


def gdl_categories(site) -> list[str]:
    """앱 site → gallery-dl 추출기 카테고리 이름 목록."""
    name = normalize_site(site)
    if not name:
        return []
    return list(GDL_CATEGORIES.get(name, [name]))


def site_home_url(site) -> str | None:
    site = normalize_site(site)
    if not site:
        return None
    if site in SITE_HOME_URLS:
        return SITE_HOME_URLS[site]
    patterns = SITE_PATTERNS.get(site)
    if patterns:
        return "https://" + patterns[0].split("/")[0]
    return None


TW_HANDLE_ID_RE = re.compile(
    r"^@?(?P<handle>[A-Za-z0-9_]{1,15})\s*\(\s*(?P<id>\d{1,25})\s*\)$"
)


def split_twitter_key(key) -> tuple[str | None, str | None]:
    """Return (handle, numeric_id) for Twitter's three accepted key forms.

    numeric:       1234567890
    handle:        gamou131 / @gamou131
    handle(id):    gamou131(1234567890) / gamou131 (1234567890)
    """
    text = (key or "").strip()
    if text.startswith("@"):
        text = text[1:].strip()
    match = TW_HANDLE_ID_RE.match(text)
    if match:
        return match.group("handle"), match.group("id")
    if text.isdigit():
        return None, text
    return (text or None), None


def make_twitter_key(handle, user_id) -> str:
    if handle and user_id:
        return "%s(%s)" % (handle, user_id)
    return handle or (str(user_id) if user_id else "")


def make_url(site, key) -> str | None:
    site = normalize_site(site)
    key = (key or "").strip()
    if not site:
        return None
    if not key:
        return site_home_url(site)
    if site == "dcinside" and key.startswith(DCI_GALLOG_PREFIX):
        uid = key[len(DCI_GALLOG_PREFIX) :].strip()
        if uid:
            return "https://gallog.dcinside.com/{uid}/posting".format(uid=uid)
    templates = URL_TEMPLATES.get(site)
    if not templates:
        return site_home_url(site)
    if site == "twitter":
        handle, user_id = split_twitter_key(key)
        # Hyperlinks use the handle whenever it is known. The numeric-only key is
        # an internal id and falls back to X's app route, not x.com/<id>.
        if handle:
            return "https://x.com/{handle}".format(handle=handle)
        if user_id:
            return "https://x.com/i/user/{key}".format(key=user_id)
    if site == "bluesky":
        if key.startswith("did:") or "." in key:
            return "https://bsky.app/profile/{key}".format(key=key)
        if len(key) == 24 and re.fullmatch(r"[a-z0-9]+", key):
            return "https://bsky.app/profile/did:plc:{key}".format(key=key)
        return "https://bsky.app/profile/{key}.bsky.social".format(key=key)
    return templates[0].format(key=key)


def _extract_key(site: str, url: str) -> str | None:
    if site == "dcinside":
        return _dcinside_key(url)
    for template in URL_TEMPLATES.get(site, []):
        pattern = re.escape(template)
        pattern = pattern.replace(r"\{any\}", r"[^/]+")
        if site == "kemono":
            pattern = pattern.replace(r"\{key\}", r"(?P<key>.+)")
        elif site == "inkbunny":
            # 사용자 URL은 inkbunny.net/<user>. gallery/scraps 서브 경로는 전용
            # 템플릿이 처리하므로 여기서 키로 읽지 않는다.
            pattern = pattern.replace(
                r"\{key\}", r"(?P<key>(?!(?:gallery|scraps)/)[^/?#]+)"
            )
        else:
            pattern = pattern.replace(r"\{key\}", r"(?P<key>[^/?#]+)")
        match = re.search(pattern, url)
        if match:
            return match.group("key")
    return None


def url_to_site_key(url) -> tuple[str | None, str | None]:
    text = (url or "").strip()
    if not text:
        return None, None
    # 1) 템플릿 정밀 매칭 (사이트 + 키)
    for site in URL_TEMPLATES:
        key = _extract_key(site, text)
        if key:
            return site, key
    # 2) X/Twitter의 내부 숫자 user_id URL (intent/user?user_id=...)
    #    템플릿은 i/user/<id>를 처리하지만 intent 링크는 쿼리라 별도로 읽는다.
    match = re.search(r"(?:x|twitter)\.com/intent/user\?[^#]*\buser_id=(\d+)", text, re.IGNORECASE)
    if match:
        return "twitter", match.group(1)
    # 3) 도메인 폴백 (사이트만)
    low = text.lower()
    best: tuple[str, str] | None = None
    for site, patterns in SITE_PATTERNS.items():
        for pattern in patterns:
            if pattern in low and (best is None or len(pattern) > len(best[1])):
                best = (site, pattern)
    if best:
        return best[0], None
    return None, None


def resolve(url) -> dict:
    site, key = url_to_site_key(url)
    return {"site": site, "key": key}


def build(site, key) -> dict:
    return {"url": make_url(site, key)}


def normalize_twitter_key(key) -> str:
    """Preserve numeric/handle forms; combine when both parts are present."""
    handle, user_id = split_twitter_key(key)
    if handle and user_id:
        return make_twitter_key(handle, user_id)
    return (key or "").strip().lstrip("@")
