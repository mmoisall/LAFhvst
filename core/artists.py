"""작가(아티스트) DB 1단계 — 지역 태그·상태 enum·출처/검토/신뢰도, legacy 시트 임포터.

사용자 확정 설계(2026-12-01 정정)를 그대로 코드로 옮긴다.

- **지역 = 태그**: 별도 컬럼을 두지 않고 ``artist_tags``(namespace='region')에 저장한다.
  고정 어휘는 ``REGION_VALUES`` 뿐이고, "미분류"는 값으로 저장하지 않는다 —
  지역 미상은 **태그 없음**이고 조회는 태그 부재로 처리한다(확정되면 태그만 추가).
- **지역 = 계층 + 중복 허용**: 어휘는 ``대륙 ⊃ 국가`` 두 단계(+ 옛 묶음 ``west``)다.
  저장은 **사람이 쓴 값만** 하고, 대륙은 ``region_closure`` 로 파생한다 — 같은 사실을
  두 행으로 저장하지 않으므로 "작가 지역 오류"와 "대륙 태그 누락"이 동시에 생길 수 없다.
  작가 하나에 여러 국가를 붙일 수 있지만(이중 국적), 같은 값은 별칭·대소문자와 무관하게
  하나로 접히고, 국가가 있으면 그 대륙 값과 ``asia-etc`` 자리표시는 지워진다
  (``collapse_region_values``). 대륙만 알면 ``asia``, 아시아인데 국가를 모르면
  ``asia-etc`` 로 구분한다 — ``asia-etc`` 는 저장 시 ``asia`` 를 파생하므로 둘은 서로
  다른 값이면서 부분집합 관계다.
- **source 필수**: 태그의 ``source`` 는 human(사람 확정) / auto(자동 분류 워커 제안) 두 값.
  auto 는 승인 전까지 확정 태그와 구분되고 승인 시 human 으로 전환된다. 쓰기 경로도
  둘로 나뉜다 — 사람은 ``set_region``(이 값들로 교체), 자동은 ``propose_region``
  (기존 값을 지우지 않고 없는 값만 추가). 교체 의미를 자동 분류에 그대로 쓰면 사람이
  확정한 두 번째 국적이 지워지고 같은 값의 행이 auto 로 강등된다.
- **상태 = enum**: 태그가 아니라 ``artists.status`` 단일값(ACTIVE/ENDED/DELETED/RISK).
  상호배타이며 기계가 갱신한다. RISK=수집주기 단축, ENDED·DELETED=수집 중단.
  태그 namespace 로 상태를 넣는 경로는 ``_check_namespace`` 가 막는다.
- **노출 등급 = 태그**: rating(safe/questionable/explicit)도 ``artist_tags``
  (namespace='rating')에만 저장한다. 지역과 같은 원칙으로 등급 전용 컬럼·테이블을
  두지 않는다. 계정별 등급은 수집 근거(post_index)에서 그때그때 계산하고,
  저장은 작가 태그 하나(계정 중 최고 등급)만 한다. 미분류는 **등급 없음**이다.
"""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from datetime import datetime

from sqlalchemy import case, func, select

from . import site_url, utils
from .models import Artist, ArtistAccount, ArtistTag

REGION_NAMESPACE = "region"
#: 대륙 = 지역의 상위 단계. 국가를 알면 대륙은 **파생**하므로 따로 저장하지 않는다.
REGION_CONTINENTS = {
    "asia": "아시아",
    "europe": "유럽",
    "africa": "아프리카",
    "north-america": "북아메리카",
    "south-america": "남아메리카",
    "oceania": "오세아니아",
    "antarctica": "남극",
    "etc": "기타",
}

#: 지역 묶음 — 지리적 부모가 없는 옛 분류(legacy 시트 a.c). 국가·대륙 어디에도 속하지 않는다.
REGION_GROUPS = {"west": "서양"}

#: 국가 = 지역의 하위 단계. ``코드: (한국어 이름, 대륙, 영어 이름)``.
#: ``asia-etc`` 는 "아시아인데 국가를 모른다"는 뜻의 가상 국가다 — 대륙만 아는 ``asia`` 와
#: 구분되게 별도 값으로 두고, 저장할 때 ``asia`` 토큰이 파생된다.
REGION_COUNTRIES = {
    # 아시아
    "kr": ("한국", "asia", "South Korea"),
    "kp": ("북한", "asia", "North Korea"),
    "jp": ("일본", "asia", "Japan"),
    "cn": ("중국", "asia", "China"),
    "tw": ("대만", "asia", "Taiwan"),
    "hk": ("홍콩", "asia", "Hong Kong"),
    "mo": ("마카오", "asia", "Macau"),
    "mn": ("몽골", "asia", "Mongolia"),
    "vn": ("베트남", "asia", "Vietnam"),
    "th": ("태국", "asia", "Thailand"),
    "la": ("라오스", "asia", "Laos"),
    "kh": ("캄보디아", "asia", "Cambodia"),
    "mm": ("미얀마", "asia", "Myanmar"),
    "my": ("말레이시아", "asia", "Malaysia"),
    "sg": ("싱가포르", "asia", "Singapore"),
    "id": ("인도네시아", "asia", "Indonesia"),
    "ph": ("필리핀", "asia", "Philippines"),
    "bn": ("브루나이", "asia", "Brunei"),
    "tl": ("동티모르", "asia", "East Timor"),
    "in": ("인도", "asia", "India"),
    "pk": ("파키스탄", "asia", "Pakistan"),
    "bd": ("방글라데시", "asia", "Bangladesh"),
    "lk": ("스리랑카", "asia", "Sri Lanka"),
    "np": ("네팔", "asia", "Nepal"),
    "bt": ("부탄", "asia", "Bhutan"),
    "mv": ("몰디브", "asia", "Maldives"),
    "af": ("아프가니스탄", "asia", "Afghanistan"),
    "ir": ("이란", "asia", "Iran"),
    "iq": ("이라크", "asia", "Iraq"),
    "sa": ("사우디아라비아", "asia", "Saudi Arabia"),
    "ae": ("아랍에미리트", "asia", "United Arab Emirates"),
    "qa": ("카타르", "asia", "Qatar"),
    "kw": ("쿠웨이트", "asia", "Kuwait"),
    "bh": ("바레인", "asia", "Bahrain"),
    "om": ("오만", "asia", "Oman"),
    "ye": ("예멘", "asia", "Yemen"),
    "jo": ("요르단", "asia", "Jordan"),
    "lb": ("레바논", "asia", "Lebanon"),
    "sy": ("시리아", "asia", "Syria"),
    "il": ("이스라엘", "asia", "Israel"),
    "ps": ("팔레스타인", "asia", "Palestine"),
    "tr": ("튀르키예", "asia", "Turkey"),
    "ge": ("조지아", "asia", "Georgia"),
    "am": ("아르메니아", "asia", "Armenia"),
    "az": ("아제르바이잔", "asia", "Azerbaijan"),
    "kz": ("카자흐스탄", "asia", "Kazakhstan"),
    "uz": ("우즈베키스탄", "asia", "Uzbekistan"),
    "tm": ("투르크메니스탄", "asia", "Turkmenistan"),
    "kg": ("키르기스스탄", "asia", "Kyrgyzstan"),
    "tj": ("타지키스탄", "asia", "Tajikistan"),
    "asia-etc": ("기타아시아", "asia", "Other Asia"),
    # 아시아 속령
    "cc": ("코코스제도", "asia", "Cocos (Keeling) Islands"),
    "cx": ("크리스마스섬", "asia", "Christmas Island"),
    "io": ("영국령인도양지역", "asia", "British Indian Ocean Territory"),
    # 유럽
    "ru": ("러시아", "europe", "Russia"),
    "gb": ("영국", "europe", "United Kingdom"),
    "ie": ("아일랜드", "europe", "Ireland"),
    "fr": ("프랑스", "europe", "France"),
    "de": ("독일", "europe", "Germany"),
    "it": ("이탈리아", "europe", "Italy"),
    "es": ("스페인", "europe", "Spain"),
    "pt": ("포르투갈", "europe", "Portugal"),
    "nl": ("네덜란드", "europe", "Netherlands"),
    "be": ("벨기에", "europe", "Belgium"),
    "lu": ("룩셈부르크", "europe", "Luxembourg"),
    "ch": ("스위스", "europe", "Switzerland"),
    "at": ("오스트리아", "europe", "Austria"),
    "li": ("리히텐슈타인", "europe", "Liechtenstein"),
    "mc": ("모나코", "europe", "Monaco"),
    "ad": ("안도라", "europe", "Andorra"),
    "sm": ("산마리노", "europe", "San Marino"),
    "va": ("바티칸", "europe", "Vatican City"),
    "mt": ("몰타", "europe", "Malta"),
    "dk": ("덴마크", "europe", "Denmark"),
    "no": ("노르웨이", "europe", "Norway"),
    "se": ("스웨덴", "europe", "Sweden"),
    "fi": ("핀란드", "europe", "Finland"),
    "is": ("아이슬란드", "europe", "Iceland"),
    "ee": ("에스토니아", "europe", "Estonia"),
    "lv": ("라트비아", "europe", "Latvia"),
    "lt": ("리투아니아", "europe", "Lithuania"),
    "pl": ("폴란드", "europe", "Poland"),
    "cz": ("체코", "europe", "Czechia"),
    "sk": ("슬로바키아", "europe", "Slovakia"),
    "hu": ("헝가리", "europe", "Hungary"),
    "ro": ("루마니아", "europe", "Romania"),
    "bg": ("불가리아", "europe", "Bulgaria"),
    "gr": ("그리스", "europe", "Greece"),
    "hr": ("크로아티아", "europe", "Croatia"),
    "si": ("슬로베니아", "europe", "Slovenia"),
    "rs": ("세르비아", "europe", "Serbia"),
    "ba": ("보스니아헤르체고비나", "europe", "Bosnia and Herzegovina"),
    "me": ("몬테네그로", "europe", "Montenegro"),
    "mk": ("북마케도니아", "europe", "North Macedonia"),
    "al": ("알바니아", "europe", "Albania"),
    "ua": ("우크라이나", "europe", "Ukraine"),
    "by": ("벨라루스", "europe", "Belarus"),
    "md": ("몰도바", "europe", "Moldova"),
    "cy": ("키프로스", "europe", "Cyprus"),
    # 유럽 속령·소국
    "ax": ("올란드제도", "europe", "Åland Islands"),
    "fo": ("페로제도", "europe", "Faroe Islands"),
    "gg": ("건지", "europe", "Guernsey"),
    "gi": ("지브롤터", "europe", "Gibraltar"),
    "im": ("맨섬", "europe", "Isle of Man"),
    "je": ("저지", "europe", "Jersey"),
    "sj": ("스발바르얀마옌", "europe", "Svalbard and Jan Mayen"),
    "xk": ("코소보", "europe", "Kosovo"),
    # 아프리카
    "eg": ("이집트", "africa", "Egypt"),
    "ly": ("리비아", "africa", "Libya"),
    "tn": ("튀니지", "africa", "Tunisia"),
    "dz": ("알제리", "africa", "Algeria"),
    "ma": ("모로코", "africa", "Morocco"),
    "sd": ("수단", "africa", "Sudan"),
    "ss": ("남수단", "africa", "South Sudan"),
    "et": ("에티오피아", "africa", "Ethiopia"),
    "er": ("에리트레아", "africa", "Eritrea"),
    "dj": ("지부티", "africa", "Djibouti"),
    "so": ("소말리아", "africa", "Somalia"),
    "ke": ("케냐", "africa", "Kenya"),
    "ug": ("우간다", "africa", "Uganda"),
    "tz": ("탄자니아", "africa", "Tanzania"),
    "rw": ("르완다", "africa", "Rwanda"),
    "bi": ("부룬디", "africa", "Burundi"),
    "cd": ("콩고민주공화국", "africa", "Democratic Republic of the Congo"),
    "cg": ("콩고", "africa", "Congo"),
    "cf": ("중앙아프리카공화국", "africa", "Central African Republic"),
    "cm": ("카메룬", "africa", "Cameroon"),
    "td": ("차드", "africa", "Chad"),
    "ne": ("니제르", "africa", "Niger"),
    "ng": ("나이지리아", "africa", "Nigeria"),
    "bj": ("베냉", "africa", "Benin"),
    "tg": ("토고", "africa", "Togo"),
    "gh": ("가나", "africa", "Ghana"),
    "ci": ("코트디부아르", "africa", "Ivory Coast"),
    "lr": ("라이베리아", "africa", "Liberia"),
    "sl": ("시에라리온", "africa", "Sierra Leone"),
    "gn": ("기니", "africa", "Guinea"),
    "gw": ("기니비사우", "africa", "Guinea-Bissau"),
    "sn": ("세네갈", "africa", "Senegal"),
    "gm": ("감비아", "africa", "Gambia"),
    "ml": ("말리", "africa", "Mali"),
    "mr": ("모리타니", "africa", "Mauritania"),
    "bf": ("부르키나파소", "africa", "Burkina Faso"),
    "cv": ("카보베르데", "africa", "Cape Verde"),
    "st": ("상투메프린시페", "africa", "Sao Tome and Principe"),
    "gq": ("적도기니", "africa", "Equatorial Guinea"),
    "ga": ("가봉", "africa", "Gabon"),
    "ao": ("앙골라", "africa", "Angola"),
    "zm": ("잠비아", "africa", "Zambia"),
    "mw": ("말라위", "africa", "Malawi"),
    "mz": ("모잠비크", "africa", "Mozambique"),
    "zw": ("짐바브웨", "africa", "Zimbabwe"),
    "bw": ("보츠와나", "africa", "Botswana"),
    "na": ("나미비아", "africa", "Namibia"),
    "za": ("남아프리카공화국", "africa", "South Africa"),
    "ls": ("레소토", "africa", "Lesotho"),
    "sz": ("에스와티니", "africa", "Eswatini"),
    "mg": ("마다가스카르", "africa", "Madagascar"),
    "mu": ("모리셔스", "africa", "Mauritius"),
    "sc": ("세이셸", "africa", "Seychelles"),
    "km": ("코모로", "africa", "Comoros"),
    # 아프리카 속령
    "eh": ("서사하라", "africa", "Western Sahara"),
    "re": ("레위니옹", "africa", "Réunion"),
    "sh": ("세인트헬레나", "africa", "Saint Helena"),
    "yt": ("마요트", "africa", "Mayotte"),
    # 북아메리카(중앙아메리카·카리브 포함)
    "us": ("미국", "north-america", "United States"),
    "ca": ("캐나다", "north-america", "Canada"),
    "mx": ("멕시코", "north-america", "Mexico"),
    "gt": ("과테말라", "north-america", "Guatemala"),
    "bz": ("벨리즈", "north-america", "Belize"),
    "sv": ("엘살바도르", "north-america", "El Salvador"),
    "hn": ("온두라스", "north-america", "Honduras"),
    "ni": ("니카라과", "north-america", "Nicaragua"),
    "cr": ("코스타리카", "north-america", "Costa Rica"),
    "pa": ("파나마", "north-america", "Panama"),
    "cu": ("쿠바", "north-america", "Cuba"),
    "jm": ("자메이카", "north-america", "Jamaica"),
    "ht": ("아이티", "north-america", "Haiti"),
    "do": ("도미니카공화국", "north-america", "Dominican Republic"),
    "pr": ("푸에르토리코", "north-america", "Puerto Rico"),
    "bs": ("바하마", "north-america", "Bahamas"),
    "bb": ("바베이도스", "north-america", "Barbados"),
    "tt": ("트리니다드토바고", "north-america", "Trinidad and Tobago"),
    "gd": ("그레나다", "north-america", "Grenada"),
    "lc": ("세인트루시아", "north-america", "Saint Lucia"),
    "vc": ("세인트빈센트그레나딘", "north-america", "Saint Vincent and the Grenadines"),
    "dm": ("도미니카", "north-america", "Dominica"),
    "ag": ("앤티가바부다", "north-america", "Antigua and Barbuda"),
    "kn": ("세인트키츠네비스", "north-america", "Saint Kitts and Nevis"),
    # 카리브·북대서양 속령
    "ai": ("앵귈라", "north-america", "Anguilla"),
    "aw": ("아루바", "north-america", "Aruba"),
    "bl": ("생바르텔레미", "north-america", "Saint Barthélemy"),
    "bm": ("버뮤다", "north-america", "Bermuda"),
    "bq": ("카리브네덜란드", "north-america", "Caribbean Netherlands"),
    "cw": ("퀴라소", "north-america", "Curaçao"),
    "gl": ("그린란드", "north-america", "Greenland"),
    "gp": ("과들루프", "north-america", "Guadeloupe"),
    "ky": ("케이맨제도", "north-america", "Cayman Islands"),
    "mf": ("생마르탱", "north-america", "Saint Martin"),
    "mq": ("마르티니크", "north-america", "Martinique"),
    "ms": ("몬트세라트", "north-america", "Montserrat"),
    "sx": ("신트마르턴", "north-america", "Sint Maarten"),
    "tc": ("터크스케이커스제도", "north-america", "Turks and Caicos Islands"),
    "vg": ("영국령버진아일랜드", "north-america", "British Virgin Islands"),
    "vi": ("미국령버진아일랜드", "north-america", "US Virgin Islands"),
    "pm": ("생피에르미클롱", "north-america", "Saint Pierre and Miquelon"),
    # 남아메리카
    "br": ("브라질", "south-america", "Brazil"),
    "ar": ("아르헨티나", "south-america", "Argentina"),
    "cl": ("칠레", "south-america", "Chile"),
    "pe": ("페루", "south-america", "Peru"),
    "co": ("콜롬비아", "south-america", "Colombia"),
    "ve": ("베네수엘라", "south-america", "Venezuela"),
    "ec": ("에콰도르", "south-america", "Ecuador"),
    "bo": ("볼리비아", "south-america", "Bolivia"),
    "py": ("파라과이", "south-america", "Paraguay"),
    "uy": ("우루과이", "south-america", "Uruguay"),
    "gy": ("가이아나", "south-america", "Guyana"),
    "sr": ("수리남", "south-america", "Suriname"),
    "fk": ("포클랜드제도", "south-america", "Falkland Islands"),
    "gf": ("프랑스령기아나", "south-america", "French Guiana"),
    "gs": ("사우스조지아사우스샌드위치제도", "south-america", "South Georgia and the South Sandwich Islands"),
    # 남극권 무인 영토 — 남극 대륙 자체는 ``antarctica`` 값이 담당한다.
    "bv": ("부베섬", "antarctica", "Bouvet Island"),
    "hm": ("허드맥도날드제도", "antarctica", "Heard Island and McDonald Islands"),
    "tf": ("프랑스령남부지역", "antarctica", "French Southern Territories"),
    # 오세아니아
    "au": ("오스트레일리아", "oceania", "Australia"),
    "nz": ("뉴질랜드", "oceania", "New Zealand"),
    "pg": ("파푸아뉴기니", "oceania", "Papua New Guinea"),
    "fj": ("피지", "oceania", "Fiji"),
    "sb": ("솔로몬제도", "oceania", "Solomon Islands"),
    "vu": ("바누아투", "oceania", "Vanuatu"),
    "ws": ("사모아", "oceania", "Samoa"),
    "to": ("통가", "oceania", "Tonga"),
    "ki": ("키리바시", "oceania", "Kiribati"),
    "tv": ("투발루", "oceania", "Tuvalu"),
    "nr": ("나우루", "oceania", "Nauru"),
    "pw": ("팔라우", "oceania", "Palau"),
    "fm": ("미크로네시아", "oceania", "Micronesia"),
    "mh": ("마셜제도", "oceania", "Marshall Islands"),
    # 오세아니아 속령
    "as": ("아메리칸사모아", "oceania", "American Samoa"),
    "gu": ("괌", "oceania", "Guam"),
    "mp": ("북마리아나제도", "oceania", "Northern Mariana Islands"),
    "nc": ("누벨칼레도니아", "oceania", "New Caledonia"),
    "nf": ("노퍽섬", "oceania", "Norfolk Island"),
    "nu": ("니우에", "oceania", "Niue"),
    "pf": ("프랑스령폴리네시아", "oceania", "French Polynesia"),
    "pn": ("핏케언제도", "oceania", "Pitcairn Islands"),
    "tk": ("토켈라우", "oceania", "Tokelau"),
    "wf": ("왈리스퓌튀나", "oceania", "Wallis and Futuna"),
    "ck": ("쿡제도", "oceania", "Cook Islands"),
    "um": ("미국령외소도서", "oceania", "United States Minor Outlying Islands"),
}

#: 지역 태그 고정 어휘(순서 = 표시 순서). "미분류"는 저장하지 않는다.
REGION_VALUES = tuple(REGION_COUNTRIES) + tuple(REGION_CONTINENTS) + tuple(REGION_GROUPS)

#: 값 → 한국어 표시 이름. 태그 칩 라벨·집계 화면에서 쓴다.
REGION_LABELS = {value: row[0] for value, row in REGION_COUNTRIES.items()}
REGION_LABELS.update(REGION_CONTINENTS)
REGION_LABELS.update(REGION_GROUPS)

UNCLASSIFIED_LABEL = "미분류"

#: 상태 = single-value enum. 태그가 아니다.
ARTIST_STATUSES = ("ACTIVE", "ENDED", "DELETED", "RISK")
COLLECTING_STATUSES = ("ACTIVE", "RISK")
STOPPED_STATUSES = ("ENDED", "DELETED")
STATUS_REASONS = {
    "ACTIVE": "정상 수집",
    "RISK": "삭제 위험 감지 — 수집주기 단축",
    "ENDED": "종료·휴면 — 수집 중단",
    "DELETED": "계정 소실 — 수집 중단",
}

TAG_SOURCES = ("human", "auto")
REVIEW_STATUSES = ("pending", "approved", "rejected")
#: 상태·검토 상태를 태그로 우회 저장하지 못하게 막는 예약 namespace.
RESERVED_TAG_NAMESPACES = ("status", "review", "review_status", "state")

#: 표기 → 고정 어휘. 국가표(코드/한국어 이름/영어 이름)에서 자동으로 만들고,
#: 표에 없는 옛 표기·줄임말만 아래에 손으로 적는다. 값이 없는 표기(미분류)는 태그를 만들지 않는다.
LEGACY_REGION_ALIASES = {
    "korea": "kr",
    "republic of korea": "kr",
    "한국계": "kr",
    "korean": "kr",
    "조선": "kp",
    "일본계": "jp",
    "japanese": "jp",
    "중국계": "cn",
    "chinese": "cn",
    "타이완": "tw",
    "hongkong": "hk",
    "타이": "th",
    "thai": "th",
    "viet": "vn",
    "usa": "us",
    "u.s.a": "us",
    "u.s.": "us",
    "america": "us",
    "미합중국": "us",
    "uk": "gb",
    "england": "gb",
    "britain": "gb",
    "great britain": "gb",
    "holland": "nl",
    "uae": "ae",
    "czech": "cz",
    "czech republic": "cz",
    "türkiye": "tr",
    "turkey": "tr",
    "남아공": "za",
    "동남아": "asia-etc",
    "동남아시아": "asia-etc",
    "southeast asia": "asia-etc",
    "asia-etc.": "asia-etc",
    "기타 아시아": "asia-etc",
    "구미": "west",
    "western": "west",
    "occident": "west",
    "기타지역": "etc",
    "other": "etc",
    "": None,
    "-": None,
    "?": None,
    "unknown": None,
    UNCLASSIFIED_LABEL: None,
    "미상": None,
}


def _region_alias_key(text) -> str:
    """별칭 조회 키 — NFKC·소문자·공백/밑줄 정리(``North_America`` == ``north america``)."""
    normalized = unicodedata.normalize("NFKC", str(text or "")).strip().lower()
    return normalized.replace("_", "-")


def _build_region_aliases() -> dict:
    """국가표 + 대륙/묶음 + 옛 표기 → 고정 어휘 한 장의 표."""
    aliases: dict[str, str | None] = {}
    for value, (korean, _continent, english) in REGION_COUNTRIES.items():
        for alias in (value, korean, english):
            aliases.setdefault(_region_alias_key(alias), value)
    for table in (REGION_CONTINENTS, REGION_GROUPS):
        for value, korean in table.items():
            for alias in (value, korean):
                aliases.setdefault(_region_alias_key(alias), value)
    for alias, value in LEGACY_REGION_ALIASES.items():
        aliases[_region_alias_key(alias)] = value
    return aliases


REGION_ALIASES = _build_region_aliases()

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
_KANA_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
_WS_RE = re.compile(r"[\s_\u00b7]+")


def _now() -> datetime:
    """로컬 naive 시각. 앱의 다른 타임스탬프와 같은 규칙(로컬 벽시계)을 쓴다."""
    return datetime.now()


def dedupe_key(name) -> str:
    """동일인 판별 키. NFKC → 소문자 → 공백·구분기호 통일."""
    text = unicodedata.normalize("NFKC", str(name or "")).strip().lower()
    text = _WS_RE.sub(" ", text)
    return text.strip(" .-|")


def normalize_region(value) -> str | None:
    """지역 표기를 고정 어휘(코드·대륙 슬러그)로 정규화한다. 미분류/빈 값은 **None**(태그 없음).

    어휘에 없는 값은 ``ValueError`` — 조용히 "기타"로 뭉개면 원본 분류가 사라진다.
    """
    text = str(value or "").strip()
    if not text:
        return None
    key = _region_alias_key(text)
    if key in REGION_ALIASES:
        return REGION_ALIASES[key]
    if key in REGION_VALUES:
        return key
    raise ValueError("허용되지 않은 지역 태그입니다: %r" % (value,))


def _region_value(value) -> str | None:
    """표기 → 고정 값(코드·대륙 슬러그). 어휘 밖이면 None — 예외를 던지지 않는다."""
    key = _region_alias_key(value)
    if not key:
        return None
    if key in REGION_VALUES:
        return key
    return REGION_ALIASES.get(key)


def region_level(value) -> str | None:
    """지역 값의 단계 — country / continent / group. 어휘 밖이면 None."""
    key = _region_value(value)
    if key in REGION_COUNTRIES:
        return "country"
    if key in REGION_CONTINENTS:
        return "continent"
    if key in REGION_GROUPS:
        return "group"
    return None


def region_continent(value) -> str | None:
    """지역 값의 대륙 — 국가면 소속 대륙, 대륙이면 자기 자신, 묶음이면 None."""
    key = _region_value(value)
    if key in REGION_COUNTRIES:
        return REGION_COUNTRIES[key][1]
    if key in REGION_CONTINENTS:
        return key
    return None


def region_label(value) -> str:
    """지역 값 → 한국어 표시 이름. 어휘 밖 값은 원문 그대로."""
    key = _region_value(value)
    if key in REGION_LABELS:
        return REGION_LABELS[key]
    return str(value or "").strip()


def region_ancestors(value) -> tuple[str, ...]:
    """지역 값의 상위 단계(파생 대상). 대륙이면 비어 있다."""
    key = _region_value(value)
    continent = region_continent(key)
    if not continent or continent == key:
        return ()
    return (continent,)


def region_closure(values) -> list[str]:
    """지역 값 목록 → 값 + 파생 대륙. 저장은 값만 하고 노출·검색에서 이 함수를 쓴다."""
    closed: list[str] = []
    for value in values or ():
        try:
            normalized = normalize_region(value)
        except ValueError:
            continue
        if normalized and normalized not in closed:
            closed.append(normalized)
    closed = collapse_region_values(closed)
    for value in list(closed):
        for parent in region_ancestors(value):
            if parent not in closed:
                closed.append(parent)
    return closed


def collapse_region_values(values) -> list[str]:
    """지역 값 목록에서 **같은 사실을 두 번 말하는 값**을 지운다(순서 유지).

    중복 허용 규칙은 세 줄이다.

    1. 같은 값은 별칭·대소문자와 무관하게 하나만 남는다(``kr`` == ``한국`` == ``Korea``).
    2. 상위 단계(대륙)는 하위 단계(국가)가 있으면 지운다 — 대륙은 저장하지 않고
       ``region_closure`` 로 파생하므로, 함께 남기면 같은 사실이 값 두 개가 된다.
    3. 자리표시 ``asia-etc`` 는 같은 대륙의 **실제 국가**가 있으면 지운다. ``asia-etc`` 는
       "아시아인데 국가를 모른다"는 뜻이라, 국가를 아는 순간 값이 아니라 모순이다.

    국가 여럿(이중 국적)은 그대로 둔다. 어휘 밖 값도 지우지 않는다 — 모르는 값을
    임의로 버리면 원본 분류가 사라진다.
    """
    normalized: list[str] = []
    for value in values or ():
        key = _region_value(value)
        if key is None:
            key = str(value or "").strip().lower()
        if not key or key in normalized:
            continue
        normalized.append(key)

    countries = [value for value in normalized if value in REGION_COUNTRIES]
    covered = {REGION_COUNTRIES[value][1] for value in countries}
    known_asia = any(
        value != "asia-etc" and REGION_COUNTRIES[value][1] == "asia" for value in countries
    )
    collapsed: list[str] = []
    for value in normalized:
        if value in REGION_COUNTRIES:
            if value == "asia-etc" and known_asia:
                continue
            collapsed.append(value)
        elif value in REGION_CONTINENTS:
            if value in covered:
                continue
            if value == "etc" and len(normalized) > 1:
                continue
            collapsed.append(value)
        elif value in REGION_GROUPS:
            # 옛 묶음(서양)은 국가·대륙 값이 하나라도 있으면 상위 단계와 겹친다.
            if countries or any(item in REGION_CONTINENTS for item in normalized):
                continue
            collapsed.append(value)
        else:
            collapsed.append(value)
    return collapsed


def _check_namespace(namespace) -> str:
    name = str(namespace or REGION_NAMESPACE).strip().lower()
    if name in RESERVED_TAG_NAMESPACES:
        raise ValueError(
            "상태·검토 상태는 태그가 아니라 artists.status / review_status 필드입니다: %r"
            % (namespace,)
        )
    return name


def ensure_artist(
    session,
    name,
    *,
    source: str = "human",
    review_status: str = "approved",
    confidence: float = 1.0,
    note: str | None = None,
) -> Artist:
    """dedupe_key 로 작가를 찾고 없으면 만든다(커밋하지 않는다)."""
    display = str(name or "").strip()
    key = dedupe_key(display)
    if not key:
        raise ValueError("작가 이름이 비어 있습니다")
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    if review_status not in REVIEW_STATUSES:
        raise ValueError("review_status 값이 잘못되었습니다: %r" % (review_status,))
    existing = (
        session.execute(select(Artist).where(Artist.dedupe_key == key)).scalars().first()
    )
    if existing is not None:
        return existing
    artist = Artist(
        name=display,
        dedupe_key=key,
        status="ACTIVE",
        confidence=max(0.0, min(1.0, float(confidence))),
        source=source,
        review_status=review_status,
        note=note,
    )
    session.add(artist)
    session.flush()
    return artist


def get_artist(session, name) -> Artist | None:
    return (
        session.execute(
            select(Artist).where(Artist.dedupe_key == dedupe_key(name))
        )
        .scalars()
        .first()
    )


def set_status(
    session, artist: Artist, status, *, reason: str | None = None, commit: bool = False
) -> Artist:
    """상태는 단일값·상호배타. 값이 바뀔 때만 변경 시각과 근거를 남긴다."""
    value = str(status or "").strip().upper()
    if value not in ARTIST_STATUSES:
        raise ValueError("허용되지 않은 상태입니다: %r" % (status,))
    if artist.status != value:
        artist.status = value
        artist.status_changed_at = _now()
        artist.status_reason = (reason or STATUS_REASONS[value])[:1000]
        artist.updated_at = _now()
    elif reason and not artist.status_reason:
        artist.status_reason = reason[:1000]
    if commit:
        session.commit()
    return artist


def status_allows_collection(status) -> bool:
    """RISK 는 수집 지속(주기 단축), ENDED·DELETED 는 수집 중단."""
    return str(status or "").strip().upper() in COLLECTING_STATUSES


def _region_tags(session, artist: Artist, *, source: str | None = None) -> list[ArtistTag]:
    query = select(ArtistTag).where(
        ArtistTag.artist_id == artist.id, ArtistTag.namespace == REGION_NAMESPACE
    )
    if source:
        query = query.where(ArtistTag.source == source)
    return list(session.execute(query.order_by(ArtistTag.id)).scalars().all())


def _region_input(value) -> list[str]:
    """지역 입력(문자열 또는 목록) → 정규화된 값 목록. 별칭·중복·모순 조합은 접힌다."""
    if value is None:
        return []
    if isinstance(value, str):
        raw = [value]
    else:
        try:
            raw = list(value)
        except TypeError:
            raw = [value]
    values: list[str] = []
    for item in raw:
        normalized = normalize_region(item)
        if normalized and normalized not in values:
            values.append(normalized)
    return collapse_region_values(values)


def set_region(
    session,
    artist: Artist,
    region,
    *,
    source: str = "human",
    confidence: float = 1.0,
    commit: bool = False,
) -> ArtistTag | None:
    """작가 지역을 **이 값들로 교체**한다. 미분류(빈 값)는 태그를 남기지 않는다.

    문자열 하나 또는 목록을 받는다 — 이중 국적처럼 국가가 둘이면 목록으로 준다.
    대륙은 저장하지 않는다(``region_closure`` 가 파생). 돌려주는 값은 첫 값의 태그다.

    auto(자동 분류 제안)는 사람이 확정한 지역 태그가 이미 있으면 아무 것도 하지
    않는다 — 승인 전 제안이 확정 값을 덮어쓰면 검토 대기열이 무의미해진다.
    """
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    values = _region_input(region)
    if not values:
        if region is None or isinstance(region, str):
            # 미분류 표기("미분류"·"-"·빈 값)는 아무 것도 하지 않는다 — 해제는 clear_region.
            return None
        clear_region(session, artist, commit=commit)
        return None
    if source == "auto" and _region_tags(session, artist, source="human"):
        return None
    for existing in _region_tags(session, artist):
        if existing.value not in values:
            session.delete(existing)
    tags: list[ArtistTag] = []
    for value in values:
        tag = (
            session.execute(
                select(ArtistTag).where(
                    ArtistTag.artist_id == artist.id,
                    ArtistTag.namespace == REGION_NAMESPACE,
                    ArtistTag.value == value,
                )
            )
            .scalars()
            .first()
        )
        if tag is not None:
            tag.source = source
            tag.confidence = max(0.0, min(1.0, float(confidence)))
            tag.updated_at = _now()
        else:
            tag = ArtistTag(
                artist_id=artist.id,
                namespace=REGION_NAMESPACE,
                value=value,
                source=source,
                confidence=max(0.0, min(1.0, float(confidence))),
            )
            session.add(tag)
        tags.append(tag)
    session.flush()
    sync_region_tags(session, artist)
    if commit:
        session.commit()
    return tags[0] if tags else None


def propose_region(
    session,
    artist: Artist,
    region,
    *,
    confidence: float = 0.5,
    commit: bool = False,
) -> list[ArtistTag]:
    """자동 분류 **제안** — 기존 값을 지우지 않고 없는 값만 ``source='auto'`` 로 더한다.

    ``set_region`` 은 "이 값들로 교체"라서 자동 분류에 그대로 쓸 수 없다. 교체 의미로
    두 번째 국적을 넣으면 사람이 확정한 첫 값이 삭제되고, 같은 값이 이미 사람 확정으로
    있으면 그 행이 auto 로 강등된다. 제안은 붙이기만 하므로 확정 값은 그대로 남는다.

    붙이기 전에 **기존 값과 합쳐** ``collapse_region_values`` 를 통과시킨다 — 그래야
    확정된 국가의 파생 대륙(``region:kr`` → ``region:asia``)이나 자리표시가 제안으로
    굳지 않는다. 같은 값을 다시 제안하면 아무 것도 만들지 않는다(멱등).

    소스 태그 미러는 승인 뒤 ``sync_region_tags`` 가 맡는다 — 승인 전 제안이 탐색기
    태그 칸에 새지 않는다. 돌려주는 값은 새로 만든 태그 목록(없으면 빈 목록).
    """
    values = _region_input(region)
    if not values:
        return []
    current = [tag.value for tag in _region_tags(session, artist)]
    added: list[ArtistTag] = []
    for value in collapse_region_values(current + values):
        if value in current:
            continue
        tag = ArtistTag(
            artist_id=artist.id,
            namespace=REGION_NAMESPACE,
            value=value,
            source="auto",
            confidence=max(0.0, min(1.0, float(confidence))),
        )
        session.add(tag)
        added.append(tag)
    if not added:
        return []
    session.flush()
    if commit:
        session.commit()
    return added


def clear_region(session, artist: Artist, *, commit: bool = False) -> int:
    """지역 태그 전부 제거 → 미분류로 되돌린다. 지운 개수를 돌려준다."""
    tags = _region_tags(session, artist)
    for tag in tags:
        session.delete(tag)
    session.flush()
    sync_region_tags(session, artist, drop_existing=True)
    if commit:
        session.commit()
    return len(tags)


def approve_tag(session, tag: ArtistTag, *, commit: bool = False) -> ArtistTag:
    """자동 분류 제안을 사람 확정으로 전환한다(검토 대기열 승인)."""
    tag.source = "human"
    tag.confidence = 1.0
    tag.updated_at = _now()
    if commit:
        session.commit()
    return tag


def pending_tags(session, *, namespace: str = REGION_NAMESPACE) -> list[ArtistTag]:
    """승인 대기 중인 자동 분류 제안."""
    return list(
        session.execute(
            select(ArtistTag)
            .where(
                ArtistTag.namespace == _check_namespace(namespace),
                ArtistTag.source == "auto",
            )
            .order_by(ArtistTag.id)
        )
        .scalars()
        .all()
    )


def reject_tag(session, tag: ArtistTag, *, commit: bool = False) -> None:
    """제안 반려 = 행 삭제(승인 전 제안은 확정 태그가 아니므로 흔적을 남기지 않는다)."""
    session.delete(tag)
    if commit:
        session.commit()


def approve_region_proposal(session, tag: ArtistTag, *, commit: bool = False) -> str:
    """검토 대기열의 지역 제안 하나를 승인한다 — 판정 결과를 문자열로 돌려준다.

    ``"approved"`` 승인: 행을 사람 확정으로 올리고 소스 태그 미러까지 맞췄다.

    ``"implied"`` 승인하지 않음: 그 사이 다른 확정 값이 생겨 이 값이 상위 단계
    (파생 대륙·자리표시)로 붕괴한다. 승인하면 ``region:asia`` 같은 파생 값이 확정
    값으로 굳어 "대륙은 저장하지 않는다" 규칙이 깨진다. 행은 지우지 않고 남겨
    호출자가 반려로 정리하게 둔다.

    ``"confirmed"`` 승인 대상 아님: 이미 사람 확정인 행이다.

    승인 직후 ``sync_region_tags`` 를 부르는 이유는 미러가 승인 시점에만 따라오게
    하기 위해서다 — 제안 단계에서 미러를 쓰면 확정 전 값이 탐색기 태그 칸에 샌다.
    """
    if tag.source != "auto":
        return "confirmed"
    artist = session.get(Artist, int(tag.artist_id))
    if artist is None:
        raise ValueError("제안의 작가를 찾을 수 없습니다: %r" % (tag.artist_id,))
    current = artist_regions(session, artist)
    if tag.value not in collapse_region_values(current + [tag.value]):
        return "implied"
    approve_tag(session, tag)
    session.flush()
    sync_region_tags(session, artist)
    if commit:
        session.commit()
    return "approved"


def artist_regions(session, artist: Artist, *, source: str = "human") -> list[str]:
    """작가가 확정한 지역 값 목록(대륙 파생 없음). 태그가 없으면 빈 목록(미분류)."""
    return [tag.value for tag in _region_tags(session, artist, source=source)]


def region_values(session, artist: Artist, *, source: str = "human") -> list[str]:
    return artist_regions(session, artist, source=source)


def artist_region(session, artist: Artist, *, source: str = "human") -> str | None:
    """작가의 첫 지역 값(대표값). 태그가 없으면 None(미분류)."""
    values = artist_regions(session, artist, source=source)
    return values[0] if values else None


def region_tag_names(session, artist: Artist) -> list[str]:
    """작가 지역 → 소스 태그 이름 목록(대륙 파생 포함). 미분류면 빈 목록."""
    values = region_closure(artist_regions(session, artist))
    return [name for name in map(region_tag_name, values) if name]


def unclassified_artists(session, *, limit: int | None = None) -> list[Artist]:
    """지역 미상 = 지역 태그 부재(사람 확정 기준). '미분류' 태그로 판정하지 않는다."""
    confirmed = select(ArtistTag.artist_id).where(
        ArtistTag.namespace == REGION_NAMESPACE, ArtistTag.source == "human"
    )
    query = select(Artist).where(Artist.id.notin_(confirmed)).order_by(Artist.id)
    if limit:
        query = query.limit(int(limit))
    return list(session.execute(query).scalars().all())


def region_counts(session) -> dict[str, int]:
    """작가가 확정한 지역 값 분포(대륙 파생 없음). 국가와 대륙 값이 함께 세어지므로,
    대륙별 집계가 필요하면 값마다 ``region_closure`` 로 상위 단계를 더해 접는다."""
    rows = session.execute(
        select(ArtistTag.value, func.count())
        .where(ArtistTag.namespace == REGION_NAMESPACE, ArtistTag.source == "human")
        .group_by(ArtistTag.value)
        .order_by(ArtistTag.value)
    ).all()
    return {value: int(count) for value, count in rows}


# --- 노출 등급(rating) ------------------------------------------------------
# 지역과 같은 원칙: 미분류는 값이 아니라 **태그 없음**이다. 등급 전용 컬럼이나
# 테이블을 두지 않고 artist_tags(namespace='rating') 하나에만 저장한다.
# - 등급은 상호배타(safe ⊂ questionable ⊂ explicit 순서)라 작가당 1개만 유지한다.
# - 계정별 등급은 저장하지 않는다. 수집 근거(post_index)에서 계산해 그때그때 쓰고,
#   저장은 작가 태그(계정 중 최고 등급) 하나로 남긴다.
RATING_NAMESPACE = "rating"
#: 등급 고정 어휘(강도 순). "미분류"는 저장하지 않는다.
RATING_VALUES = ("safe", "questionable", "explicit")
RATING_LABELS = {"safe": "S", "questionable": "Q", "explicit": "E"}
_RATING_RANK = {"safe": 1, "questionable": 2, "explicit": 3}

RATING_ALIASES = {
    "safe": "safe",
    "s": "safe",
    "g": "safe",
    "general": "safe",
    "all": "safe",
    "일반": "safe",
    "전체": "safe",
    "전체이용가": "safe",
    "questionable": "questionable",
    "q": "questionable",
    "선정적": "questionable",
    "선정": "questionable",
    "후방주의": "questionable",
    "suggestive": "questionable",
    "ecchi": "questionable",
    "에치": "questionable",
    "explicit": "explicit",
    "e": "explicit",
    "19": "explicit",
    "19금": "explicit",
    "19+": "explicit",
    "r18": "explicit",
    "r-18": "explicit",
    "nsfw": "explicit",
    "성인": "explicit",
    "성인물": "explicit",
    "야한": "explicit",
    "야짤": "explicit",
    "adult": "explicit",
    "hentai": "explicit",
    "": None,
    "-": None,
    "?": None,
    "unknown": None,
    "미상": None,
    UNCLASSIFIED_LABEL: None,
}

#: 사이트 자체가 성인물 전용이거나 등급이 섞인 곳의 기본 추정값.
SITE_RATING_DEFAULTS = {
    "e621": "explicit",
    "rule34": "explicit",
    "rule34.paheal": "explicit",
    "baraag": "explicit",
    "inkbunny": "explicit",
    "the-collection": "explicit",
    "gelbooru": "questionable",
    "danbooru": "questionable",
    "sankaku": "questionable",
}

#: 게시물 색인의 민감 표시(sensitive)를 믿을 수 있는 사이트.
#: 이 사이트들은 수집된 게시물에 표시가 채워지므로 "게시물이 있는데 민감 0건"을
#: safe 근거로 쓸 수 있다. 픽시브처럼 표시가 비어 있는 사이트는 태그 근거만 쓰고,
#: 표본이 없으면 미분류로 남긴다(모르는 것을 safe 로 단정하지 않는다).
SENSITIVE_FLAG_SITES = frozenset(
    {
        "twitter",
        "x",
        "baraag",
        "bluesky",
        "instagram",
        "tumblr",
        "furaffinity",
        "deviantart",
        "naver",
        "naverwebtoon",
    }
)

_EXPLICIT_HINTS = (
    "🔞",
    "19금",
    "19+",
    "r-18",
    "r18",
    "nsfw",
    "성인",
    "adult",
    "hentai",
    "야짤",
)
_QUESTIONABLE_HINTS = ("선정", "후방", "suggestive", "ecchi", "에치")

#: 색인된 게시물 태그에서 성인 등급을 뜻하는 표기(픽시브 R-18, 부루 계열 nsfw 등).
_ADULT_TAG_HINTS = (
    "r-18",
    "r18",
    "r-18g",
    "18+",
    "19금",
    "nsfw",
    "explicit",
    "adult",
    "성인",
    "야짤",
)

#: 사이트가 게시물 태그로 직접 선언하는 등급(부루 계열 ``rating:*``).
_POST_RATING_TAGS = {
    "rating:explicit": "explicit",
    "rating:e": "explicit",
    "rating:questionable": "questionable",
    "rating:q": "questionable",
    "rating:safe": "safe",
    "rating:s": "safe",
    "rating:general": "safe",
    "rating:g": "safe",
}


def normalize_rating(value) -> str | None:
    """등급 표기를 고정 어휘로 정규화한다. 미분류/빈 값은 **None**(태그 없음)."""
    text = str(value or "").strip()
    if not text:
        return None
    key = text.lower()
    if key in RATING_ALIASES:
        return RATING_ALIASES[key]
    raise ValueError("허용되지 않은 등급입니다: %r" % (value,))


def rating_rank(value) -> int:
    """노출 강도 비교용 순위(safe 1 < questionable 2 < explicit 3, 미분류 0)."""
    return _RATING_RANK.get(normalize_rating(value) or "", 0)


def rating_label(value) -> str:
    """UI 표기용 한 글자 등급(E/Q/S). 미분류는 빈 문자열."""
    return RATING_LABELS.get(normalize_rating(value) or "", "")


#: 작가 등급을 소스 태그로 남길 때 쓰는 이름 접두사(``rating:explicit``).
RATING_TAG_PREFIX = utils.RATING_TAG_PREFIX


def rating_tag_name(value) -> str | None:
    """등급 값 → 소스 태그 이름(``rating:explicit``). 미분류는 None."""
    normalized = normalize_rating(value)
    return RATING_TAG_PREFIX + normalized if normalized else None


def rating_tag_names(session, artist: Artist) -> list[str]:
    """작가 등급 → 소스 태그 이름 목록(등급은 단일값이라 0~1개)."""
    name = rating_tag_name(artist_rating(session, artist))
    return [name] if name else []


def canonical_rating_token(token) -> str | None:
    """``rating:값[.ih|.iih]`` 토큰을 고정 표기로 되돌린다 — 등급이 아니면 None.

    사용자가 태그 칸에 직접 넣은 ``rating:Q``·``rating:EXPLICIT`` 같은 표기를
    저장 전에 ``rating:questionable``·``rating:explicit`` 로 맞춘다.
    """
    text = str(token or "").strip()
    if not utils.is_rating_tag(text):
        return None
    parsed = utils.parse_tag(text)
    try:
        value = normalize_rating(parsed["name"][len(RATING_TAG_PREFIX) :])
    except ValueError:
        return None
    if value is None:
        return None
    suffix = "" if parsed["scope"] == "self" else "." + parsed["scope"]
    return RATING_TAG_PREFIX + value + suffix


#: 작가 지역을 소스 태그로 남길 때 쓰는 이름 접두사(``region:kr``).
REGION_TAG_PREFIX = utils.REGION_TAG_PREFIX


def region_tag_name(value) -> str | None:
    """지역 값 → 소스 태그 이름(``region:kr``). 미분류는 None."""
    normalized = normalize_region(value)
    return REGION_TAG_PREFIX + normalized if normalized else None


def canonical_region_token(token) -> str | None:
    """``region:값[.ih|.iih]`` 토큰을 고정 표기로 되돌린다 — 지역이 아니면 None.

    사용자가 태그 칸에 직접 넣은 ``region:한국``·``region:Japan`` 같은 표기를 저장 전에
    ``region:kr``·``region:jp`` 로 맞춘다. 어휘에 없는 값은 None 을 돌려주고,
    호출자가 원 표기를 그대로 보존한다.
    """
    text = str(token or "").strip()
    if not utils.is_region_tag(text):
        return None
    parsed = utils.parse_tag(text)
    try:
        value = normalize_region(parsed["name"][len(REGION_TAG_PREFIX) :])
    except ValueError:
        return None
    if value is None:
        return None
    suffix = "" if parsed["scope"] == "self" else "." + parsed["scope"]
    return REGION_TAG_PREFIX + value + suffix


def _expand_region_tokens(tokens) -> list[str]:
    """지역 토큰 목록을 **값 기준으로 접고** 파생 대륙 토큰을 덧붙인다(상속 접미사 유지).

    ``region:kr`` → ``region:kr,region:asia``. 국가가 여럿이면 대륙은 한 번만 남고,
    순서는 국가 먼저·대륙 나중이다(``region_closure`` 와 같은 순서). 같은 값의 다른
    표기(``region:한국``·``REGION:Korea``)는 하나로 접히고, 자리표시
    (``region:asia-etc``)는 같은 대륙의 국가가 있으면 지워진다 — 판정 규칙은
    ``collapse_region_values`` 한 곳에만 둔다.
    """
    parsed: list[tuple[str, str, str]] = []  # (정규화 값, 상속 범위, 원문 토큰)
    for token in tokens or ():
        text = str(token or "").strip()
        if not text:
            continue
        if not utils.is_region_tag(text):
            parsed.append((text, "self", text))
            continue
        tag = utils.parse_tag(text)
        raw_value = tag["name"][len(REGION_TAG_PREFIX) :]
        value = _region_value(raw_value) or raw_value.strip().lower()
        parsed.append((value, tag["scope"], text))

    values = collapse_region_values([value for value, _scope, _token in parsed])
    first: dict[str, tuple[str, str]] = {}
    for value, scope, token in parsed:
        first.setdefault(value, (scope, token))

    expanded: list[str] = []
    for value in values:
        scope, token = first.get(value, ("self", REGION_TAG_PREFIX + value))
        if token not in expanded:
            expanded.append(token)
    for value in values:
        scope, _token = first.get(value, ("self", ""))
        suffix = "" if scope == "self" else "." + scope
        for parent in region_ancestors(value):
            derived = REGION_TAG_PREFIX + parent + suffix
            if derived not in expanded:
                expanded.append(derived)
    return expanded


#: 분류 태그 규칙 — 접두사 → (표기 정규화, 작가 값 → 태그 이름들).
_CLASSIFICATION_TAGS = (
    (RATING_TAG_PREFIX, canonical_rating_token, rating_tag_names),
    (REGION_TAG_PREFIX, canonical_region_token, region_tag_names),
)

#: 접두사별 허용 개수. None = 제한 없음 — 지역은 계층 파생으로 정합성을 유지한다.
CLASSIFICATION_CARDINALITY = {RATING_TAG_PREFIX: 1, REGION_TAG_PREFIX: None}


def _canonical_tokens(raw, prefix, canonical) -> list[str]:
    """한 접두사의 토큰을 고정 표기로 모으고 같은 값을 하나로 접는다(어휘 밖은 원문 보존)."""
    tokens: list[str] = []
    seen: set[str] = set()
    for token in utils.split_tags(raw):
        if utils.tag_prefix(token) != prefix:
            continue
        canonicalized = canonical(token) or token.strip()
        key = utils.tag_key(canonicalized)
        if not key or key in seen:
            continue
        seen.add(key)
        tokens.append(canonicalized)
    return tokens


def _as_names(value) -> list[str]:
    """``names`` 값(문자열·목록·None) → 태그 이름 목록."""
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value if item]


def _rewrite_classification_tags(raw, names, *, keep_existing: bool = False) -> str:
    """태그 문자열에서 분류 태그(등급·지역)를 정리한다.

    ``names`` 는 ``{접두사: 남길 태그 이름들}``. 키가 있는 접두사만 관리 대상이다 —
    값이 비어 있으면 ``keep_existing`` 일 때 사용자가 직접 넣은 토큰을 고정 표기로
    남기고, 아니면 지운다. ``names`` 에 없는 접두사는 표기만 맞춰 보존한다
    (등급을 지워도 지역이 살아남는 이유).

    중복 규칙: 같은 값은 별칭·대소문자와 무관하게 하나로 접고(``region:한국`` ==
    ``region:kr``), 지역은 대륙을 **파생**해 덧붙이며, 개수 제한은 등급에만 있다.
    """
    rules = {prefix: canonical for prefix, canonical, _names_of in _CLASSIFICATION_TAGS}
    kept: list[str] = [
        token for token in utils.split_tags(raw) if utils.tag_prefix(token) is None
    ]
    for prefix, _canonical, _names_of in _CLASSIFICATION_TAGS:
        manual = _canonical_tokens(raw, prefix, rules[prefix])
        if prefix in names:
            chosen = _as_names(names[prefix]) or (manual if keep_existing else [])
        else:
            chosen = manual
        if prefix == REGION_TAG_PREFIX:
            chosen = _expand_region_tokens(chosen)
        limit = CLASSIFICATION_CARDINALITY.get(prefix)
        if limit is not None:
            chosen = chosen[:limit]
        kept.extend(chosen)
    return utils.join_tag_tokens(kept)


def _rewrite_rating_tag(raw, name, *, keep_existing: bool = False) -> str:
    """등급 토큰만 정리한다 — 지역 토큰은 그대로 보존한다."""
    return _rewrite_classification_tags(
        raw, {RATING_TAG_PREFIX: name}, keep_existing=keep_existing
    )


def _rewrite_region_tag(raw, name, *, keep_existing: bool = False) -> str:
    """지역 토큰만 정리한다 — 등급 토큰은 그대로 보존한다."""
    return _rewrite_classification_tags(
        raw, {REGION_TAG_PREFIX: name}, keep_existing=keep_existing
    )


def strongest_rating(values) -> str | None:
    """계정 등급들 중 최고 등급(작가 단위 집계). 전부 미분류이면 None."""
    best = None
    for value in values or ():
        try:
            normalized = normalize_rating(value)
        except ValueError:
            continue
        if normalized and rating_rank(normalized) > rating_rank(best):
            best = normalized
    return best


def _parse_tags(raw) -> list | None:
    """게시물 태그 값(JSON 배열 문자열 등)을 리스트로. 표본이 없으면 None."""
    if not raw:
        return None
    tags = raw
    if isinstance(tags, str):
        if tags.strip() in ("", "[]"):
            return None
        try:
            tags = json.loads(tags)
        except (TypeError, ValueError):
            return None
    if not isinstance(tags, (list, tuple)) or not tags:
        return None
    return list(tags)


def _post_stats(posts) -> dict:
    """게시물 표본 집계(total/sensitive/tagged/adult/등급)를 정수로 정규화한다."""
    stats = {
        "total": 0,
        "sensitive": 0,
        "tagged": 0,
        "adult": 0,
        "rated": 0,
        "explicit": 0,
        "questionable": 0,
    }
    if not posts:
        return stats
    for key in stats:
        try:
            stats[key] = int(posts.get(key) or 0)
        except (AttributeError, TypeError, ValueError):
            stats[key] = 0
    return stats


def infer_post_rating(tags) -> str | None:
    """게시물 태그 하나에서 등급을 읽는다(선언 등급 > 성인 태그 > 선정 태그).

    민감 표시(sensitive)는 여기서 쓰지 않는다 — 게시물 등급으로 굳혀버리면 계정
    집계의 민감 비율 규칙(``detect_rating``)이 먼저 가로채 무력해진다.
    근거가 없으면 None(미분류)을 돌려주고, 모르는 것을 safe 로 단정하지 않는다.
    """
    values = [str(tag).strip().lower() for tag in (tags or ()) if str(tag).strip()]
    if not values:
        return None
    for tag in values:
        declared = _POST_RATING_TAGS.get(tag)
        if declared:
            return declared
    if any(hint in tag for tag in values for hint in _ADULT_TAG_HINTS):
        return "explicit"
    if any(hint in tag for tag in values for hint in _QUESTIONABLE_HINTS):
        return "questionable"
    return None


def detect_rating(
    *, site=None, text=None, sensitive_ratio=None, adult_tag_ratio=None, posts=None
) -> tuple:
    """계정 하나의 노출 등급 추정 → ``(rating, confidence, reasons)``.

    근거가 하나도 없으면 ``(None, 0.0, [])`` — 미분류로 남기고 사람 검토에 맡긴다.
    판정 순서: 이름 표기 → 게시물 단위 사이트 등급 → 민감 표시 비율 →
    게시물 성인 태그(R-18) 비율 → 게시물 표본 없음(성인 표시 0) → 사이트 기본값.

    ``text`` 에는 이름·태그처럼 사람이 고칠 수 있는 자유 문장이 들어온다. 메모는
    넣지 않는다 — 메모는 읽는 사람을 위한 칸이고, 판정 근거로 쓰면 문장 한 마디가
    등급을 바꾼다.
    """
    haystack = str(text or "").lower()
    if haystack:
        if any(hint in haystack for hint in _EXPLICIT_HINTS):
            return "explicit", 0.9, ["이름에 19금 표기"]
        if any(hint in haystack for hint in _QUESTIONABLE_HINTS):
            return "questionable", 0.7, ["이름에 선정 표기"]
    stats = _post_stats(posts)
    if stats["rated"]:
        # 사이트가 게시물마다 매긴 등급(픽시브 xRestrict 등)은 추측이 아니라 원본 값이다.
        explicit_ratio = stats["explicit"] / float(stats["rated"])
        reason = "게시물 등급 표본 %d건 중 19금 %d건" % (stats["rated"], stats["explicit"])
        if stats["explicit"] and explicit_ratio >= 0.3:
            return "explicit", 0.85, [reason]
        if stats["explicit"] or stats["questionable"]:
            return "questionable", 0.7, [reason]
        return "safe", 0.6, ["게시물 등급 표본 %d건 모두 일반" % stats["rated"]]
    ratio = None
    if sensitive_ratio is not None:
        try:
            ratio = float(sensitive_ratio)
        except (TypeError, ValueError):
            ratio = None
    if ratio is not None and ratio > 0:
        reason = "게시물 민감 표시 %.0f%%" % (min(ratio, 1.0) * 100)
        if ratio >= 0.5:
            return "explicit", 0.8, [reason]
        return "questionable", 0.6, [reason]
    tag_ratio = None
    if adult_tag_ratio is not None:
        try:
            tag_ratio = float(adult_tag_ratio)
        except (TypeError, ValueError):
            tag_ratio = None
    if tag_ratio is not None and tag_ratio > 0:
        reason = "게시물 성인 태그 %.0f%%" % (min(tag_ratio, 1.0) * 100)
        if tag_ratio >= 0.3:
            return "explicit", 0.75, [reason]
        return "questionable", 0.55, [reason]
    site_name = site_url.normalize_site(site)
    if stats["total"] and not stats["sensitive"]:
        # 표본이 있는데 성인 표시가 하나도 없다 → safe. 단, 민감 표시가 채워지는
        # 사이트이거나 태그 표본이 확인된 경우만 근거로 인정한다.
        if site_name in SENSITIVE_FLAG_SITES or stats["tagged"]:
            return "safe", 0.5, ["게시물 %d건에 성인 표시 없음" % stats["total"]]
    default = SITE_RATING_DEFAULTS.get(site_name)
    if default:
        return default, 0.4, ["사이트 기본값(%s)" % (site_name,)]
    return None, 0.0, []


def _rating_tags(session, artist: Artist, *, source: str | None = None) -> list[ArtistTag]:
    query = select(ArtistTag).where(
        ArtistTag.artist_id == artist.id, ArtistTag.namespace == RATING_NAMESPACE
    )
    if source:
        query = query.where(ArtistTag.source == source)
    return list(session.execute(query.order_by(ArtistTag.id)).scalars().all())


def set_rating(
    session,
    artist: Artist,
    rating,
    *,
    source: str = "human",
    confidence: float = 1.0,
    commit: bool = False,
) -> ArtistTag | None:
    """작가 등급 태그를 **하나만** 남기도록 교체한다.

    지역 태그와 같은 보호 규칙: auto(자동 집계)는 사람이 확정한 등급을 덮지 않는다.
    미분류(None)는 기존 확정 등급을 지우지 않는다 — 지우려면 ``clear_rating``.
    """
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    value = normalize_rating(rating)
    if value is None:
        return None
    if source == "auto" and _rating_tags(session, artist, source="human"):
        return None
    for tag in _rating_tags(session, artist):
        if tag.value != value:
            session.delete(tag)
    tag = (
        session.execute(
            select(ArtistTag).where(
                ArtistTag.artist_id == artist.id,
                ArtistTag.namespace == RATING_NAMESPACE,
                ArtistTag.value == value,
            )
        )
        .scalars()
        .first()
    )
    if tag is not None:
        tag.source = source
        tag.confidence = max(0.0, min(1.0, float(confidence)))
        tag.updated_at = _now()
    else:
        tag = ArtistTag(
            artist_id=artist.id,
            namespace=RATING_NAMESPACE,
            value=value,
            source=source,
            confidence=max(0.0, min(1.0, float(confidence))),
        )
        session.add(tag)
    session.flush()
    sync_rating_tags(session, artist)
    if commit:
        session.commit()
    return tag


def clear_rating(session, artist: Artist, *, commit: bool = False) -> int:
    """등급 태그 전부 제거 → 미분류로 되돌린다. 지운 개수를 돌려준다."""
    tags = _rating_tags(session, artist)
    for tag in tags:
        session.delete(tag)
    session.flush()
    sync_rating_tags(session, artist, drop_existing=True)
    if commit:
        session.commit()
    return len(tags)


def rating_values(session, artist: Artist, *, source: str = "human") -> list[str]:
    return [tag.value for tag in _rating_tags(session, artist, source=source)]


def artist_rating(session, artist: Artist, *, source: str | None = None) -> str | None:
    """작가의 확정 등급(없으면 None). 태그가 여러 개면 최고 등급."""
    return strongest_rating(tag.value for tag in _rating_tags(session, artist, source=source))


def rating_counts(session) -> dict[str, int]:
    rows = session.execute(
        select(ArtistTag.value, func.count())
        .where(ArtistTag.namespace == RATING_NAMESPACE, ArtistTag.source == "human")
        .group_by(ArtistTag.value)
        .order_by(ArtistTag.value)
    ).all()
    return {value: int(count) for value, count in rows}


def _source_rating(session, source, ratios, tag_ratios, evidence) -> tuple:
    """소스 하나의 등급 추정 → (rating, confidence, reasons). 저장하지 않는다."""
    site = site_url.normalize_site(getattr(source, "site", None))
    # 복사해 둔 rating:* 태그는 판정 입력에서 뺀다 — 자기 등급을 근거로 다시 확인하는
    # 되먹임을 만들지 않기 위해서다.
    own_tags = [
        token
        for token in utils.split_tags(getattr(source, "tag_list", ""))
        if not utils.is_rating_tag(token)
    ]
    text = " ".join(
        str(part or "")
        for part in (
            getattr(source, "name", ""),
            # 메모는 넣지 않는다. 사람이 적어 두는 자유 문장이고, 여기 들어오면
            # 메모에 쓴 한 단어가 그 소스·작가의 등급을 뒤집는다(수집 지시를 메모에
            # 적으면 등급 근거가 되던 자리). 근거는 이름·태그·게시물 표본뿐이다.
            ", ".join(own_tags),
        )
    )
    return detect_rating(
        site=site,
        text=text,
        sensitive_ratio=ratios.get(source.id),
        adult_tag_ratio=tag_ratios.get(source.id),
        posts=evidence.get(source.id),
    )


def source_ratings(session) -> tuple[dict[int, tuple], dict[tuple[str, str], tuple]]:
    """모든 소스의 등급 추정을 (소스 id 색인, (site, key) 색인)으로 돌려준다.

    등급은 저장하지 않는다 — 조회·집계 시점에 근거에서 계산한다. 색인을 한 번만
    만들어 작가 집계와 탐색기 표시가 같은 근거를 쓰게 한다.
    """
    from .models import Source

    ratios = _sensitive_ratios(session)
    tag_ratios = _adult_tag_ratios(session)
    evidence = _post_evidence(session)
    by_id: dict[int, tuple] = {}
    by_account: dict[tuple[str, str], tuple] = {}
    for source in session.execute(select(Source).order_by(Source.id)).scalars().all():
        result = _source_rating(session, source, ratios, tag_ratios, evidence)
        by_id[int(source.id)] = result
        site = site_url.normalize_site(getattr(source, "site", None))
        key = str(getattr(source, "key", None) or "").strip()
        if site and key:
            by_account[(site, key)] = result
    return by_id, by_account


def _artist_account_ratings(session, artist: Artist, by_account=None) -> list:
    """작가 계정들의 등급 추정 목록(미분류는 None)."""
    if by_account is None:
        _by_id, by_account = source_ratings(session)
    values = []
    for account in _artist_accounts(session, artist):
        site = site_url.normalize_site(account.site)
        key = str(account.account_key or "").strip()
        result = by_account.get((site, key))
        values.append(result[0] if result else None)
    return values


def _artist_accounts(session, artist: Artist) -> list[ArtistAccount]:
    """계정 목록은 관계 대신 질의로 읽는다(새로 add 한 행이 컬렉션에 안 보일 수 있다)."""
    return list(
        session.execute(
            select(ArtistAccount)
            .where(ArtistAccount.artist_id == artist.id)
            .order_by(ArtistAccount.id)
        )
        .scalars()
        .all()
    )


def refresh_artist_rating(
    session, artist: Artist, *, by_account=None, commit: bool = False
) -> str | None:
    """계정 근거 중 최고 등급을 작가 등급(auto)으로 올린다. 근거 없으면 그대로 둔다."""
    best = strongest_rating(_artist_account_ratings(session, artist, by_account))
    if best is None:
        # 근거가 없다고 소스 태그에 손으로 넣은 등급까지 걷어내지는 않는다(drop_existing=False).
        sync_rating_tags(session, artist)
        return artist_rating(session, artist)
    set_rating(session, artist, best, source="auto", confidence=0.8)
    if commit:
        session.commit()
    return best


def _source_display_name(source) -> str:
    """소스 표시 이름. 이름이 URL 이거나 쓸 수 없는 표기('.', '-')면 계정 키를 쓴다.

    작가 이름으로 URL·구분기호만 있는 값을 쓰면 ``dedupe_key`` 가 비어 작가를 만들 수 없다.
    """
    name = str(getattr(source, "name", "") or "").strip()
    if name and "://" not in name and dedupe_key(name):
        return name
    for candidate in (
        getattr(source, "directory_key", None),
        getattr(source, "key", None),
    ):
        text = str(candidate or "").strip()
        if text:
            return text
    return name


def _sensitive_ratios(session) -> dict[int, float]:
    """소스별 민감 게시물 비율(색인된 게시물이 없으면 항목 자체가 없다)."""
    from .models import PostIndex

    rows = session.execute(
        select(
            PostIndex.source_id,
            func.count(),
            # Boolean 컬럼을 그대로 sum 하면 결과 타입이 Boolean 으로 강제되어
            # True=1 로 접힌다(4/5 → 1/5). case 로 정수 합계를 만든다.
            func.sum(case((PostIndex.sensitive.is_(True), 1), else_=0)),
        )
        .where(PostIndex.source_id.isnot(None))
        .group_by(PostIndex.source_id)
    ).all()
    ratios = {}
    for source_id, total, sensitive in rows:
        if not total:
            continue
        count = int(sensitive or 0)
        if count:
            ratios[int(source_id)] = count / float(total)
    return ratios


def _adult_tag_ratios(session) -> dict[int, float]:
    """소스별 성인 태그(R-18 등) 게시물 비율. 태그가 없는 소스는 항목이 없다."""
    return {
        source_id: stats["adult"] / float(stats["tagged"])
        for source_id, stats in _post_evidence(session).items()
        if stats["adult"] and stats["tagged"]
    }


def _post_evidence(session) -> dict[int, dict]:
    """소스별 게시물 표본 집계 — 총건수·민감 표시·태그 표본·성인 태그·사이트 등급."""
    from .models import PostIndex

    rows = session.execute(
        select(PostIndex.source_id, PostIndex.sensitive, PostIndex.tags, PostIndex.rating).where(
            PostIndex.source_id.isnot(None)
        )
    ).all()
    stats: dict[int, dict] = {}
    for source_id, sensitive, raw, rating in rows:
        entry = stats.setdefault(
            int(source_id),
            {
                "total": 0,
                "sensitive": 0,
                "tagged": 0,
                "adult": 0,
                "rated": 0,
                "explicit": 0,
                "questionable": 0,
            },
        )
        entry["total"] += 1
        if sensitive:
            entry["sensitive"] += 1
        try:
            rated = normalize_rating(rating)
        except ValueError:
            rated = None
        if rated:
            entry["rated"] += 1
            if rated == "explicit":
                entry["explicit"] += 1
            elif rated == "questionable":
                entry["questionable"] += 1
        tags = _parse_tags(raw)
        if tags is None:
            continue
        entry["tagged"] += 1
        if any(
            hint in str(tag).lower() for tag in tags for hint in _ADULT_TAG_HINTS
        ):
            entry["adult"] += 1
    return stats


def import_source_ratings(session, *, dry_run: bool = False, commit: bool = True) -> dict:
    """현재 수집 소스(sources)를 작가·계정으로 옮기고 노출 등급을 판정한다.

    - 작가 그룹핑: 표시 이름의 ``dedupe_key`` 가 같으면 같은 작가로 묶는다
      (같은 이름의 트위터·픽시브 계정 = 한 사람). 기계 생성이므로 source='auto',
      review_status='pending' 으로 남겨 검토 대상임을 표시한다.
    - 등급은 저장하지 않는다. 소스 근거에서 계산하고, 계정 중 최고 등급만 작가 태그
      (namespace='rating', source='auto')로 올린다(사람이 확정한 등급은 덮지 않는다).
    - 지역은 **제안만** 만든다(``propose_region``). 근거는 이름 표기(가나/한글)뿐이고,
      확정 값은 지우지 않고 없는 값만 source='auto' 로 더한다. 승인 전에는 소스 태그에
      나가지 않는다. 수집 폴더는 지역 근거가 아니다 — 폴더는 한곳에 모으고 분류는
      태그가 맡는다.
    - ``dry_run`` 이면 아무 것도 남기지 않고 롤백한다.
    """
    from .models import Source

    by_id, by_account = source_ratings(session)
    report = {
        "sources": 0,
        "accounts": 0,
        "artists": 0,
        "artists_created": 0,
        "ratings": {"explicit": 0, "questionable": 0, "safe": 0},
        "unrated": 0,
        "explicit_accounts": [],
        "questionable_accounts": [],
        "safe_accounts": [],
        "unrated_accounts": [],
        "artist_ratings": {},
        "region_proposals": {},
    }
    touched: dict[int, Artist] = {}
    for source in session.execute(select(Source).order_by(Source.id)).scalars().all():
        report["sources"] += 1
        display = _source_display_name(source)
        if not display:
            continue
        existed = get_artist(session, display) is not None
        artist = ensure_artist(
            session, display, source="auto", review_status="pending", confidence=0.6
        )
        if not existed:
            report["artists_created"] += 1
            touched[artist.id] = artist
        elif artist.id not in touched:
            touched[artist.id] = artist
        site = site_url.normalize_site(getattr(source, "site", None))
        key = str(getattr(source, "key", None) or "").strip()
        account = None
        if site and key:
            account = add_account(
                session,
                artist,
                site,
                key,
                url=getattr(source, "url", None),
                display_name=display,
                source="auto",
                confidence=0.6,
            )
        if account is None:
            continue
        report["accounts"] += 1
        rating, confidence, reasons = by_id.get(int(source.id)) or (None, 0.0, [])
        label = {
            "site": site,
            "key": key,
            "name": display,
            "source_id": source.id,
            "rating": rating,
            "confidence": round(confidence, 2),
            "reasons": reasons,
        }
        if rating == "explicit":
            report["ratings"]["explicit"] += 1
            report["explicit_accounts"].append(label)
        elif rating == "questionable":
            report["ratings"]["questionable"] += 1
            report["questionable_accounts"].append(label)
        elif rating == "safe":
            report["ratings"]["safe"] += 1
            report["safe_accounts"].append(label)
        else:
            report["unrated"] += 1
            report["unrated_accounts"].append(label)

    session.flush()
    for artist in touched.values():
        best = strongest_rating(_artist_account_ratings(session, artist, by_account))
        if best is not None:
            set_rating(session, artist, best, source="auto", confidence=0.8)
            report["artist_ratings"][best] = report["artist_ratings"].get(best, 0) + 1
        guess = detect_region_guess(artist.name)
        if guess and propose_region(session, artist, guess, confidence=0.4):
            report["region_proposals"][guess] = (
                report["region_proposals"].get(guess, 0) + 1
            )
    report["artists"] = len(touched)
    if not dry_run:
        # 임포트는 등급의 전체 재계산 지점이므로 소스 태그도 한 번 통째로 맞춘다.
        sync_rating_tags(session)

    if dry_run:
        session.rollback()
    elif commit:
        session.commit()
    return report


def add_account(
    session,
    artist: Artist,
    site,
    account_key,
    *,
    url: str | None = None,
    display_name: str | None = None,
    source: str = "human",
    confidence: float = 1.0,
) -> ArtistAccount | None:
    """계정 연결. 다른 작가가 이미 가진 계정은 자동으로 뺏지 않는다(None)."""
    site_name = site_url.normalize_site(site)
    key = str(account_key or "").strip()
    if not key:
        return None
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    existing = (
        session.execute(
            select(ArtistAccount).where(
                ArtistAccount.site == site_name, ArtistAccount.account_key == key
            )
        )
        .scalars()
        .first()
    )
    if existing is not None:
        if existing.artist_id != artist.id:
            return None
        if url and not existing.url:
            existing.url = url
        existing.updated_at = _now()
        session.flush()
        return existing
    row = ArtistAccount(
        artist_id=artist.id,
        site=site_name,
        account_key=key,
        url=url or site_url.make_url(site_name, key),
        display_name=display_name,
        source=source,
        confidence=max(0.0, min(1.0, float(confidence))),
    )
    session.add(row)
    session.flush()
    return row


def set_source_rating(session, source_id, rating, *, commit: bool = True) -> str | None:
    """수집 소스 하나의 노출 등급을 **사람이 확정**한다.

    자동 판정이 근거를 못 찾은 계정을 검토 후 손으로 채우는 경로다. 저장 위치는
    작가 등급 태그(source='human') 하나뿐이고, 이후 자동 집계가 덮지 않는다.
    """
    from .models import Source

    source_row = session.get(Source, int(source_id))
    if source_row is None:
        return None
    display = _source_display_name(source_row)
    if not display:
        return None
    artist = get_artist(session, display) or ensure_artist(session, display)
    site = site_url.normalize_site(getattr(source_row, "site", None))
    key = str(getattr(source_row, "key", None) or "").strip()
    value = normalize_rating(rating)
    if value is None:
        return None
    if site and key:
        add_account(
            session,
            artist,
            site,
            key,
            url=getattr(source_row, "url", None),
            display_name=display,
            source="human",
            confidence=1.0,
        )
    set_rating(session, artist, value, source="human", confidence=1.0)
    session.flush()
    if commit:
        session.commit()
    return value


def clear_source_rating(session, source_id, *, commit: bool = True) -> bool:
    """사람이 확정한 소스 등급을 지워 미분류로 되돌린다."""
    from .models import Source

    source_row = session.get(Source, int(source_id))
    if source_row is None:
        return False
    display = _source_display_name(source_row)
    artist = get_artist(session, display) if display else None
    session.flush()
    if artist is not None:
        # 사람 확정 태그를 지운 뒤, 남은 근거로 자동 집계를 다시 올린다.
        for tag in _rating_tags(session, artist, source="human"):
            session.delete(tag)
        session.flush()
        # 지운 등급은 소스 태그에서도 걷어낸다. 자동 집계가 값을 찾으면 그 값이 다시 붙는다.
        sync_rating_tags(session, artist, drop_existing=True)
        refresh_artist_rating(session, artist)
    else:
        # 작가를 못 찾는 소스는 그 소스의 등급 토큰만 걷어낸다.
        source_row.tag_list = _rewrite_rating_tag(source_row.tag_list, None)
    session.flush()
    if commit:
        session.commit()
    return True


def account_rating_map(session) -> dict[tuple[str, str], str]:
    """(site, account_key) → 등급. 등급이 없는 계정은 키가 없다(일괄 조회).

    계정 등급은 저장하지 않으므로 수집 근거에서 계산한다. 사람이 확정한 작가 등급
    태그가 있으면 그 값이 그 작가의 계정 전체에 우선한다(수동 확정 = 작가 단위).
    """
    _by_id, by_account = source_ratings(session)
    human = {
        int(row.artist_id): row.value
        for row in session.execute(
            select(ArtistTag).where(
                ArtistTag.namespace == RATING_NAMESPACE, ArtistTag.source == "human"
            )
        )
        .scalars()
        .all()
    }
    ratings: dict[tuple[str, str], str] = {}
    for site, key, artist_id in session.execute(
        select(ArtistAccount.site, ArtistAccount.account_key, ArtistAccount.artist_id)
    ).all():
        site_name = str(site or "")
        key_name = str(key or "")
        result = by_account.get((site_name, key_name))
        value = human.get(int(artist_id)) if artist_id is not None else None
        value = value or (result[0] if result else None)
        if value:
            ratings[(site_name, key_name)] = value
    return ratings


def _key_variants(site, key) -> set[str]:
    """같은 계정을 가리키는 키 표기들 — X 는 ``handle(id)``·``id``·``handle`` 이 섞여 있다."""
    text = str(key or "").strip()
    if not text:
        return set()
    variants = {text.lower()}
    if site_url.normalize_site(site) == "twitter":
        handle, user_id = site_url.split_twitter_key(text)
        if user_id:
            variants.add(user_id)
        if handle:
            variants.add(handle.lower())
    return variants


def _account_pairs(session, artist: Artist, accounts=None) -> set[tuple[str, str]]:
    """작가 계정의 (site, 키 표기) 조합 — 표기가 달라도 같은 계정이면 만난다.

    ``accounts`` 를 주면 다시 조회하지 않는다(작가를 여러 명 볼 때 N+1 을 만들지 않으려는 것).
    """
    if accounts is None:
        accounts = _artist_accounts(session, artist)
    pairs: set[tuple[str, str]] = set()
    for account in accounts:
        site = site_url.normalize_site(account.site)
        pairs.update(
            (site, variant) for variant in _key_variants(site, account.account_key)
        )
    return pairs


def _accounts_by_artist(session, artist_ids=None) -> dict[int, list[ArtistAccount]]:
    """작가 id → 계정 목록. 작가 수와 무관하게 쿼리 한 번으로 읽는다.

    ``artist_ids`` 가 None 이면 전체 계정을 읽는다. 관계 컬렉션 대신 질의를 쓰는 이유는
    ``_artist_accounts`` 와 같다(새로 add 한 행이 컬렉션에 안 보일 수 있다).
    """
    query = select(ArtistAccount).order_by(ArtistAccount.artist_id, ArtistAccount.id)
    if artist_ids is not None:
        ids = [int(value) for value in artist_ids if value is not None]
        if not ids:
            return {}
        query = query.where(ArtistAccount.artist_id.in_(ids))
    grouped: dict[int, list[ArtistAccount]] = {}
    for account in session.execute(query).scalars().all():
        if account.artist_id is None:
            continue
        grouped.setdefault(int(account.artist_id), []).append(account)
    return grouped


def _source_artist_map(session, targets):
    """작가 목록 → (계정 표기 색인, 표시 이름 색인). 계정 표기가 우선이다.

    계정은 작가마다 다시 묻지 않고 한 번에 읽어 묶는다 — 작가 1,000명이면 1,000쿼리였고,
    소스 목록(SSE 틱마다 돈다)이 그 비용을 매번 냈다.
    """
    by_pair: dict[tuple[str, str], Artist] = {}
    by_key: dict[str, Artist] = {}
    grouped = _accounts_by_artist(session, [getattr(artist, "id", None) for artist in targets])
    for artist in targets:
        for pair in _account_pairs(session, artist, grouped.get(artist.id, ())):
            by_pair.setdefault(pair, artist)
        by_key.setdefault(artist.dedupe_key, artist)
    return by_pair, by_key


def _match_artist(source, by_pair, by_key) -> Artist | None:
    """소스에 대응하는 작가 — 계정 표기가 겹치면 그 작가, 없으면 표시 이름으로 찾는다."""
    site = site_url.normalize_site(getattr(source, "site", None))
    for variant in _key_variants(site, getattr(source, "key", None)):
        artist = by_pair.get((site, variant))
        if artist is not None:
            return artist
    display = _source_display_name(source)
    return by_key.get(dedupe_key(display)) if display else None


def _sync_classification_tags(
    session,
    artist: Artist | None,
    *,
    prefix: str,
    names_of,
    commit: bool = False,
    drop_existing: bool = False,
) -> int:
    """작가 단위 분류 값(등급·지역)을 소스 태그로 반영한다 — 바뀐 소스 개수를 돌려준다."""
    from .models import Source

    targets = (
        [artist]
        if artist is not None
        else list(session.execute(select(Artist)).scalars().all())
    )
    sources = list(session.execute(select(Source)).scalars().all())
    by_pair, by_key = _source_artist_map(session, targets)
    # 작가 하나의 값은 한 번만 계산한다 — 소스마다 다시 조회하지 않는다.
    name_cache: dict[int, list[str]] = {}
    name_by_source: dict[int, list[str]] = {}
    for source in sources:
        matched = _match_artist(source, by_pair, by_key)
        if matched is None:
            continue
        if id(matched) not in name_cache:
            name_cache[id(matched)] = names_of(session, matched)
        name_by_source[id(source)] = name_cache[id(matched)]
    changed = 0
    # drop_existing 은 이 작가의 소스에만 적용한다(다른 작가의 소스 태그는 건드리지 않는다).
    scope = sources if not drop_existing else [s for s in sources if id(s) in name_by_source]
    for source in scope:
        raw = _rewrite_classification_tags(
            source.tag_list,
            {prefix: name_by_source.get(id(source))},
            keep_existing=not drop_existing,
        )
        if raw != (source.tag_list or ""):
            source.tag_list = raw
            changed += 1
    session.flush()
    if commit:
        session.commit()
    return changed


def sync_rating_tags(
    session, artist: Artist | None = None, *, commit: bool = False, drop_existing: bool = False
) -> int:
    """작가 등급을 소스 행의 태그(``tag_list``)로 반영한다 — 바뀐 소스 개수를 돌려준다.

    등급의 저장 위치는 그대로 작가 태그(``artist_tags``)다. 소스 태그에는 같은 값을
    ``rating:explicit`` 같은 한 토큰으로 복사해 둔다 — 탐색기 태그 칸, 검색, 편집 창이
    모두 ``sources.tag_list`` 한 경로를 쓰게 하려는 것이다. 등급이 바뀌면 이전 토큰은 지운다.

    작가 등급이 미분류일 때 ``drop_existing`` 이 False(기본)면 소스에 직접 입력된 등급
    토큰을 지우지 않는다 — 태그 칸에 손으로 넣은 값을 자동 집계가 덮지 않게 한다.
    """
    return _sync_classification_tags(
        session,
        artist,
        prefix=RATING_TAG_PREFIX,
        names_of=rating_tag_names,
        commit=commit,
        drop_existing=drop_existing,
    )


def sync_region_tags(
    session, artist: Artist | None = None, *, commit: bool = False, drop_existing: bool = False
) -> int:
    """작가 지역을 소스 행의 태그(``tag_list``)로 반영한다 — 바뀐 소스 개수를 돌려준다.

    등급과 같은 원칙: 저장 위치는 작가 태그(``artist_tags``)이고 소스 태그에는
    ``region:kr`` 과 파생 대륙 ``region:asia`` 로 복사한다. 작가 지역이 미분류일 때
    ``drop_existing`` 이 False(기본)면 태그 칸에 직접 입력한 지역 토큰을 지우지 않는다.
    """
    return _sync_classification_tags(
        session,
        artist,
        prefix=REGION_TAG_PREFIX,
        names_of=region_tag_names,
        commit=commit,
        drop_existing=drop_existing,
    )


def _artist_for_source(session, source) -> Artist | None:
    """소스에 대응하는 작가 — 계정 표기가 겹치면 그 작가, 없으면 표시 이름으로 찾는다."""
    site = site_url.normalize_site(getattr(source, "site", None))
    variants = _key_variants(site, getattr(source, "key", None))
    if variants:
        for account in session.execute(select(ArtistAccount)).scalars().all():
            if site_url.normalize_site(account.site) != site:
                continue
            if variants & _key_variants(site, account.account_key):
                return session.get(Artist, int(account.artist_id))
    display = _source_display_name(source)
    return get_artist(session, display) if display else None


def normalize_tag_list(raw) -> str:
    """태그 값을 저장 형식으로 만든다 — 쉼표·중복·분류 태그 표기를 한 번에 정리한다.

    작가와 무관하게 쓰는 경로(폴더 태그)도 같은 규칙을 지나게 하려고 둔다.
    손으로 넣은 등급·지역 토큰은 지우지 않고 고정 표기로만 맞춘다.
    """
    return _rewrite_classification_tags(raw, {}, keep_existing=True)


def sync_source_tags(session, source) -> bool:
    """소스 태그를 정규화하고 작가 등급·지역 토큰을 반영한다 — 바뀌었으면 True.

    작가·계정을 못 찾으면 손으로 넣은 분류 토큰을 고정 표기로 맞추기만 한다.
    """
    artist = _artist_for_source(session, source)
    names: dict[str, list[str]] = {}
    if artist is not None:
        site = site_url.normalize_site(getattr(source, "site", None))
        pairs = _account_pairs(session, artist)
        variants = _key_variants(site, getattr(source, "key", None))
        if any((site, variant) in pairs for variant in variants):
            names[RATING_TAG_PREFIX] = rating_tag_names(session, artist)
            names[REGION_TAG_PREFIX] = region_tag_names(session, artist)
    raw = _rewrite_classification_tags(source.tag_list, names, keep_existing=True)
    if raw == (source.tag_list or ""):
        return False
    source.tag_list = raw
    session.flush()
    return True


def _adopted_values(raw, prefix, canonical) -> list[str]:
    """소스 태그에서 **직접 넣은** 분류 값만 뽑는다 — 상속 표기(.ih/.iih)는 뺀다.

    상속 표기는 부모 폴더에서 물려받은 표시지 이 소스의 값이 아니다. 그대로 읽으면
    자식 소스 하나를 저장할 때마다 부모의 지역이 그 작가 값으로 굳는다.
    """
    values: list[str] = []
    for token in utils.split_tags(raw):
        canonicalized = canonical(token)
        if canonicalized is None:
            continue
        if utils.parse_tag(canonicalized)["scope"] != "self":
            continue
        value = canonicalized[len(prefix) :]
        if value not in values:
            values.append(value)
    return values


def adopt_source_tags(session, source, *, commit: bool = False) -> dict:
    """소스 태그 칸에 직접 넣은 등급·지역을 작가 값으로 **되돌린다**(미러의 역방향).

    ``sync_source_tags`` 는 저장할 때마다 작가 값을 소스 태그에 덮어쓴다. 역방향이
    없으면 편집 창에서 ``region:jp`` 로 고쳐도 저장 순간 ``region:kr`` 로 되돌아가
    사용자에게는 입력이 씹히는 것처럼 보인다(작가를 못 찾는 소스는 그대로 남는다).

    이 함수는 **부르는 쪽이 명시할 때만** 돈다. 소스 저장 경로 전체에 걸면 "작가 값이
    소스 태그를 이긴다"는 기존 계약이 깨지고, 프로그램이 만든 소스(동기화·이관)까지
    남의 작가 값을 바꾼다.

    토큰이 **없을 때는 아무것도 지우지 않는다** — 태그 칸을 비웠다는 사실만으로 작가
    값을 지우면 그 작가의 다른 소스에서까지 값이 같이 사라진다. 해제는 ``clear_region``
    ·``clear_rating`` 으로만 한다.
    """
    result: dict = {"artist": None, "region": [], "rating": None, "changed": False}
    artist = _artist_for_source(session, source)
    if artist is None:
        return result
    result["artist"] = artist.name
    raw = getattr(source, "tag_list", None)
    regions = _adopted_values(raw, REGION_TAG_PREFIX, canonical_region_token)
    if regions:
        values = collapse_region_values(regions)
        if set(values) != set(artist_regions(session, artist)):
            set_region(session, artist, values, source="human")
            result["region"] = values
            result["changed"] = True
    rating = strongest_rating(
        _adopted_values(raw, RATING_TAG_PREFIX, canonical_rating_token)
    )
    if rating is not None and rating != artist_rating(session, artist, source="human"):
        set_rating(session, artist, rating, source="human")
        result["rating"] = rating
        result["changed"] = True
    if commit:
        session.commit()
    return result


# --- 태그 화면(GET /api/artists) -------------------------------------------
def source_counts(session) -> dict[int, int]:
    """작가 id → 그 작가로 매칭되는 소스 개수.

    ``sources`` 에 artist_id 컬럼이 없으므로 계정 표기·표시 이름으로 맞춘다
    (``_sync_classification_tags`` 와 같은 규칙). 화면과 미러가 서로 다른 소속을
    보여 주면 안 된다.
    """
    from .models import Source

    targets = list(session.execute(select(Artist)).scalars().all())
    by_pair, by_key = _source_artist_map(session, targets)
    counts: dict[int, int] = {}
    for source in session.execute(select(Source)).scalars().all():
        matched = _match_artist(source, by_pair, by_key)
        if matched is not None:
            counts[int(matched.id)] = counts.get(int(matched.id), 0) + 1
    return counts


def region_vocabulary() -> list[dict]:
    """지역 선택 목록 — 국가 → 대륙 → 묶음 순서(``REGION_VALUES`` 순서 그대로)."""
    return [
        {
            "value": value,
            "label": region_label(value),
            "level": region_level(value),
            "continent": region_continent(value),
        }
        for value in REGION_VALUES
    ]


def tag_board(session) -> dict:
    """작가 태그 화면 한 장분 — 목록·어휘·집계·검토 대기열.

    지역·등급은 ``artist_tags`` 만 읽는다(소스 태그는 미러라 함께 세면 두 번 센다).
    검토 대기열은 지역 제안만 내보낸다. 등급의 ``source='auto'`` 행은 집계로 붙은
    확정값이라 검토 대상이 아니다 — 큐에 넣으면 160건이 쌓여 아무도 보지 않는다.
    """
    from .models import ArtistAccount

    rows = list(session.execute(select(Artist).order_by(Artist.id)).scalars().all())
    regions: dict[int, list[str]] = {}
    ratings: dict[int, str] = {}
    for tag in session.execute(select(ArtistTag)).scalars().all():
        if tag.source != "human":
            continue
        if tag.namespace == REGION_NAMESPACE:
            regions.setdefault(int(tag.artist_id), []).append(tag.value)
        elif tag.namespace == RATING_NAMESPACE:
            ratings[int(tag.artist_id)] = tag.value
    account_counts = {
        int(artist_id): int(count)
        for artist_id, count in session.execute(
            select(ArtistAccount.artist_id, func.count()).group_by(ArtistAccount.artist_id)
        ).all()
    }
    source_count = source_counts(session)
    pending = list(pending_tags(session))
    pending_by_artist: dict[int, list[dict]] = {}
    for tag in pending:
        pending_by_artist.setdefault(int(tag.artist_id), []).append(
            {"tag_id": tag.id, "value": tag.value, "label": region_label(tag.value)}
        )
    items = []
    for artist in rows:
        values = regions.get(int(artist.id), [])
        items.append(
            {
                "id": artist.id,
                "name": artist.name,
                "status": artist.status,
                "region": values,
                "region_labels": [region_label(value) for value in values],
                "rating": ratings.get(int(artist.id)),
                "source_count": source_count.get(int(artist.id), 0),
                "account_count": account_counts.get(int(artist.id), 0),
                "pending": pending_by_artist.get(int(artist.id), []),
            }
        )
    names = {int(artist.id): artist.name for artist in rows}
    return {
        "items": items,
        "regions": region_vocabulary(),
        "ratings": list(RATING_VALUES),
        "counts": {
            "artists": len(items),
            "unclassified": sum(1 for item in items if not item["region"]),
            "regions": region_counts(session),
            "ratings": rating_counts(session),
        },
        "pending": [
            {
                "tag_id": tag.id,
                "artist_id": tag.artist_id,
                "artist": names.get(int(tag.artist_id), ""),
                "value": tag.value,
                "label": region_label(tag.value),
                "confidence": tag.confidence,
            }
            for tag in pending
        ],
    }


def artist_tag_row(session, artist) -> dict:
    """작가 하나의 지역·등급 — 화면 한 행 갱신용(집계는 목록을 다시 받아 맞춘다)."""
    values = artist_regions(session, artist)
    return {
        "id": artist.id,
        "name": artist.name,
        "region": values,
        "region_labels": [region_label(value) for value in values],
        "rating": artist_rating(session, artist, source="human"),
    }


def set_region_for(session, artist_id, values) -> Artist | None:
    """작가 id 로 지역 교체 — 빈 목록은 해제(미분류)다. 작가가 없으면 None."""
    artist = session.get(Artist, int(artist_id))
    if artist is None:
        return None
    if _region_input(values):
        set_region(session, artist, values, commit=True)
    else:
        clear_region(session, artist, commit=True)
    return artist


def set_rating_for(session, artist_id, value) -> Artist | None:
    """작가 id 로 등급 교체 — 미분류 표기는 해제다. 작가가 없으면 None.

    어휘 밖 값은 ``normalize_rating`` 이 ``ValueError`` 로 거절한다(호출자가 400).
    """
    artist = session.get(Artist, int(artist_id))
    if artist is None:
        return None
    if normalize_rating(value) is None:
        clear_rating(session, artist, commit=True)
    else:
        set_rating(session, artist, value, commit=True)
    return artist


def resolve_pending(session, tag_id, *, approve: bool) -> str | None:
    """검토 대기열 한 건 처리 — 지역 제안만 다룬다.

    승인 결과는 ``approve_region_proposal`` 의 판정 문자열 그대로다
    (approved / implied / confirmed). 반려는 행 삭제라 ``"rejected"``.
    """
    tag = session.get(ArtistTag, int(tag_id))
    if tag is None or tag.namespace != REGION_NAMESPACE or tag.source != "auto":
        return None
    if not approve:
        reject_tag(session, tag, commit=True)
        return "rejected"
    return approve_region_proposal(session, tag, commit=True)


# --- legacy_artist_sheet.csv 임포터 -----------------------------------------
# 매핑(사용자 확정): a.a→kr+ACTIVE, a.b→asia-etc+ACTIVE(일본계 판별 시 jp,
# 상충 신호면 태그 없음), a.c→west+ACTIVE, aa(ECT)→지역 없음+ACTIVE,
# f.*→지역 기존값 유지+ENDED, '!' 표시→RISK(지역 유지).
LEGACY_CATEGORY_RULES = {
    "a.a": {"region": "kr", "status": "ACTIVE"},
    "a.b": {"region": "asia-etc", "status": "ACTIVE", "refine_asia": True},
    "a.c": {"region": "west", "status": "ACTIVE"},
    "aa": {"region": None, "status": "ACTIVE"},
    "f": {"region": None, "status": "ENDED", "keep_region": True},
}

_CATEGORY_RE = re.compile(r"^(a\.[abc]|aa|ect|f(\.\d+)*)$")
_COLUMN_HINTS = {
    "category": ("category", "분류", "구분", "group", "class", "cat", "유형"),
    "name": ("name", "작가", "작가명", "이름", "artist", "작성자"),
    "accounts": ("account", "accounts", "계정", "링크", "url", "link", "sns", "주소"),
    "region": ("region", "지역", "국가"),
    "note": ("note", "memo", "비고", "메모", "remark"),
    "marker": ("marker", "flag", "표시", "상태"),
}
_ACCOUNT_SPLIT_RE = re.compile(r"[\s,;|]+")
_SITE_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9._-]{0,30})\s*[:=]\s*(\S+)$")


def parse_category(text) -> str:
    """legacy 분류 코드 → 규칙 키(a.a / a.b / a.c / aa / f). 모르면 빈 문자열."""
    raw = str(text or "").strip().lower().replace(" ", "")
    if not raw:
        return ""
    if raw.startswith("f"):
        return "f"
    if raw.startswith("aa") or raw.startswith("ect"):
        return "aa"
    return raw if raw in ("a.a", "a.b", "a.c") else ""


def _region_name_signals(name) -> tuple[bool, bool]:
    """이름 표기의 (일본 신호, 한국 신호)."""
    text = str(name or "")
    japanese = bool(_KANA_RE.search(text)) or "日本" in text or "japan" in text.lower()
    korean = bool(_HANGUL_RE.search(text)) or "한국" in text
    return japanese, korean


def detect_asia_region(name, accounts=()) -> str | None:
    """a.b(기타아시아) 행의 일본계 재분류.

    근거: 계정명 가나 문자, 이름의 日本 표기, pixiv/nijie 계정(픽시브 숫자 ID).
    일본 신호와 한국 신호가 **동시에** 보이면 상충이므로 태그를 만들지 않는다.
    """
    japanese, korean = _region_name_signals(name)
    sites = {row[0] for row in accounts or () if row}
    japanese = japanese or bool({"pixiv", "nijie", "fanbox"} & sites)
    if japanese and korean:
        return None
    return "jp" if japanese else "asia-etc"


def detect_region_guess(name) -> str | None:
    """이름 표기만으로 얻는 지역 후보(자동 분류 **제안**용). 근거가 없으면 None.

    플랫폼은 국적 근거가 아니므로 쓰지 않는다 — ``detect_asia_region`` 은 기타아시아 행을
    좁히는 용도라 pixiv 계정을 일본 신호로 쓰지만, 전 세계 어휘에서 같은 규칙을 쓰면
    pixiv 를 쓰는 비일본 작가까지 전부 '일본' 제안으로 쌓인다. 국가를 모르면 제안하지
    않는다(``asia-etc`` 같은 자리표시를 추측으로 만들지 않는다).
    """
    japanese, korean = _region_name_signals(name)
    if japanese and korean:
        return None
    if korean:
        return "kr"
    if japanese:
        return "jp"
    return None


def _last_path_segment(url: str) -> str:
    text = str(url or "").split("#")[0].split("?")[0].rstrip("/")
    tail = text.split("/")[-1] if "/" in text else ""
    return tail.strip()


def parse_account_token(token) -> tuple[str, str, str | None] | None:
    """계정 표기 1건 → (site, account_key, url). 알 수 없으면 site=''."""
    raw = str(token or "").strip().strip(",;|")
    if not raw:
        return None
    if "://" in raw or re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/|$)", raw):
        url = raw if "://" in raw else "https://" + raw
        site, key = site_url.url_to_site_key(url)
        if site and key:
            return site, key, url
        if site:
            return site, _last_path_segment(url), url
        return "", _last_path_segment(url) or raw, url
    match = _SITE_KEY_RE.match(raw)
    if match:
        site = site_url.normalize_site(match.group(1))
        key = match.group(2).strip().lstrip("@")
        return site, key, site_url.make_url(site, key)
    if raw.startswith("@"):
        key = raw[1:].strip()
        return "twitter", key, site_url.make_url("twitter", key)
    if raw.isdigit():
        return "pixiv", raw, site_url.make_url("pixiv", raw)
    return "", raw, None


def split_accounts(cell) -> list[tuple[str, str, str | None]]:
    """계정 셀(공백·쉼표·세미콜론·슬래시 구분) → 파싱된 계정 목록."""
    rows = []
    for token in _ACCOUNT_SPLIT_RE.split(str(cell or "")):
        parsed = parse_account_token(token)
        if parsed and parsed[1]:
            rows.append(parsed)
    return rows


def _norm_cell(value) -> str:
    return str(value or "").strip()


def _detect_columns(header, sample) -> dict[str, int]:
    """헤더(한/영)로 열을 찾고, 분류 열이 없으면 첫 데이터 행 값으로 추정한다."""
    lower = [_norm_cell(cell).lower() for cell in header]
    columns: dict[str, int] = {}
    for role, hints in _COLUMN_HINTS.items():
        for index, text in enumerate(lower):
            if not text or index in columns.values():
                continue
            if any(hint in text for hint in hints):
                columns[role] = index
                break
    if "category" not in columns:
        for index, cell in enumerate(sample or []):
            if index in columns.values():
                continue
            if _CATEGORY_RE.match(_norm_cell(cell).lower().replace(" ", "")):
                columns["category"] = index
                break
    if "name" not in columns:
        # 분류 코드가 있는 열만 알 때: 분류가 아닌 첫 텍스트 셀을 이름으로 본다.
        for index, cell in enumerate(sample or []):
            text = _norm_cell(cell)
            if not text or index in columns.values():
                continue
            if _CATEGORY_RE.match(text.lower().replace(" ", "")):
                continue
            columns["name"] = index
            break
    return columns


def _row_marker(cells, columns) -> bool:
    index = columns.get("marker")
    if index is not None and index < len(cells) and "!" in cells[index]:
        return True
    return any("!" in cell for cell in cells)


def _read_rows(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        return [[_norm_cell(cell) for cell in row] for row in csv.reader(handle, dialect)]


def import_legacy_sheet(session, path, *, dry_run: bool = False) -> dict:
    """legacy_artist_sheet.csv → artists / artist_accounts / artist_tags.

    반환값은 사람이 검토할 요약: 처리 행 수, 지역·상태 분포, 애매/미상 목록.
    ``dry_run`` 이면 아무 것도 남기지 않고 롤백한다.
    """
    rows = _read_rows(path)
    if not rows:
        raise ValueError("빈 CSV 입니다: %s" % (path,))
    header, data = rows[0], [row for row in rows[1:] if any(row)]
    sample = data[0] if data else []
    columns = _detect_columns(header, sample)
    if "name" not in columns:
        raise ValueError(
            "작가 이름 열을 찾지 못했습니다. header=%r" % (header,)
        )

    report = {
        "rows": 0,
        "imported": 0,
        "skipped": 0,
        "created": 0,
        "matched": 0,
        "accounts": 0,
        "regions": {},
        "statuses": {},
        "ambiguous": [],
        "unknown_region": [],
        "unknown_category": [],
        "account_conflicts": [],
        "errors": [],
    }

    def cell(cells, role) -> str:
        index = columns.get(role)
        if index is None or index >= len(cells):
            return ""
        return cells[index]

    for line_no, cells in enumerate(data, start=2):
        name = cell(cells, "name")
        if not name:
            report["skipped"] += 1
            continue
        report["rows"] += 1
        category = parse_category(cell(cells, "category"))
        rule = LEGACY_CATEGORY_RULES.get(category)
        if rule is None:
            report["unknown_category"].append({"line": line_no, "name": name})
            rule = {"region": None, "status": "ACTIVE"}
        accounts = split_accounts(cell(cells, "accounts"))
        try:
            existed = get_artist(session, name) is not None
            artist = ensure_artist(session, name)
            report["matched" if existed else "created"] += 1
            for site, key, url in accounts:
                account = add_account(
                    session, artist, site, key, url=url, display_name=name
                )
                if account is None:
                    report["account_conflicts"].append(
                        {"line": line_no, "name": name, "site": site, "key": key}
                    )
                else:
                    report["accounts"] += 1
            region = rule.get("region")
            if rule.get("refine_asia"):
                region = detect_asia_region(name, accounts)
                if region is None:
                    report["ambiguous"].append({"line": line_no, "name": name})
            elif rule.get("keep_region"):
                sheet_region = cell(cells, "region")
                if sheet_region:
                    try:
                        region = normalize_region(sheet_region)
                    except ValueError:
                        report["unknown_region"].append(
                            {"line": line_no, "name": name, "value": sheet_region}
                        )
                        region = None
            if region:
                set_region(session, artist, region, source="human", confidence=1.0)
                report["regions"][region] = report["regions"].get(region, 0) + 1
            status = "RISK" if _row_marker(cells, columns) else rule["status"]
            reason = (
                "legacy sheet '!' 표시"
                if status == "RISK"
                else "legacy sheet %s" % (category or "분류 미상",)
            )
            set_status(session, artist, status, reason=reason)
            report["statuses"][status] = report["statuses"].get(status, 0) + 1
            report["imported"] += 1
        except ValueError as exc:  # 잘못된 지역/상태 표기 1건이 전체를 막지 않게
            report["errors"].append({"line": line_no, "name": name, "error": str(exc)})

    if dry_run:
        session.rollback()
    else:
        session.commit()
    return report
