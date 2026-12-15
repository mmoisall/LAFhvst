"""core.pixiv_auth 단위 테스트 — PKCE 파생 · 코드 추출 · config 저장 · 토큰 교환 오류 경로.

네트워크/Playwright 없이 검증한다(urlopen 은 몽키패치).
"""

import base64
import hashlib
import json
import re
import urllib.parse

from core import gdl_executor, pixiv_auth


def test_code_verifier_is_random_urlsafe():
    first = pixiv_auth._code_verifier()
    second = pixiv_auth._code_verifier()
    assert first != second
    assert len(first) >= 60
    assert re.fullmatch(r"[A-Za-z0-9_-]+", first)


def test_code_challenge_known_vector():
    # RFC 7636 부록 B 의 공식 예시 벡터
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pixiv_auth._code_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_code_challenge_no_padding():
    challenge = pixiv_auth._code_challenge("verifier")
    assert "=" not in challenge
    digest = base64.urlsafe_b64decode(challenge + "==")
    assert digest == hashlib.sha256(b"verifier").digest()


def test_login_url_contains_pkce_params():
    verifier = pixiv_auth._code_verifier()
    url = pixiv_auth.login_url(verifier)
    parts = urllib.parse.urlsplit(url)
    assert parts.netloc == "app-api.pixiv.net"
    assert parts.path == "/web/v1/login"
    query = urllib.parse.parse_qs(parts.query)
    assert query["client"] == ["pixiv-android"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == [pixiv_auth._code_challenge(verifier)]


def test_extract_code_requires_callback_and_code():
    callback = "https://app-api.pixiv.net/web/v1/users/auth/pixiv/callback?code=abc"
    assert pixiv_auth._extract_code(callback) == "abc"
    # 콜백이 아니거나 code 없으면 None
    assert pixiv_auth._extract_code("https://example.com/?code=abc") is None
    assert pixiv_auth._extract_code("https://app-api.pixiv.net/web/v1/users/auth/pixiv/callback") is None
    assert pixiv_auth._extract_code("") is None
    assert pixiv_auth._extract_code(None) is None
    assert pixiv_auth._extract_code("no-code-here?state=x") is None


def test_extract_code_takes_first_value():
    url = "https://app-api.pixiv.net/web/v1/users/auth/pixiv/callback?code=first&code=second"
    assert pixiv_auth._extract_code(url) == "first"


def test_save_refresh_token_creates_config(tmp_path, monkeypatch):
    path = tmp_path / "gallery-dl.conf"
    monkeypatch.setattr(gdl_executor, "app_config_path", lambda: str(path))

    saved = pixiv_auth.save_refresh_token("tok-1")

    assert saved == str(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["extractor"]["pixiv"]["refresh-token"] == "tok-1"
    assert path.read_text(encoding="utf-8").endswith("\n")


def test_save_refresh_token_preserves_existing_keys(tmp_path, monkeypatch):
    path = tmp_path / "gallery-dl.conf"
    path.write_text(
        json.dumps({"extractor": {"twitter": {"cookies": "x"}}, "downloader": {"rate": 1}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gdl_executor, "app_config_path", lambda: str(path))

    pixiv_auth.save_refresh_token("tok-2")

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["extractor"]["pixiv"]["refresh-token"] == "tok-2"
    assert data["extractor"]["twitter"]["cookies"] == "x"
    assert data["downloader"]["rate"] == 1


def test_save_refresh_token_repairs_malformed_config(tmp_path, monkeypatch):
    path = tmp_path / "gallery-dl.conf"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(gdl_executor, "app_config_path", lambda: str(path))

    pixiv_auth.save_refresh_token("tok-3")

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["extractor"]["pixiv"]["refresh-token"] == "tok-3"


def test_save_refresh_token_replaces_non_dict_sections(tmp_path, monkeypatch):
    path = tmp_path / "gallery-dl.conf"
    path.write_text(json.dumps({"extractor": "oops", "other": 1}), encoding="utf-8")
    monkeypatch.setattr(gdl_executor, "app_config_path", lambda: str(path))

    pixiv_auth.save_refresh_token("tok-4")

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["extractor"]["pixiv"]["refresh-token"] == "tok-4"
    assert data["other"] == 1

    # extractor 는 dict 인데 pixiv 가 dict 가 아닌 경우
    path.write_text(json.dumps({"extractor": {"pixiv": "oops"}}), encoding="utf-8")
    pixiv_auth.save_refresh_token("tok-5")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["extractor"]["pixiv"]["refresh-token"] == "tok-5"


def _fake_urlopen(monkeypatch, payload):
    class FakeResponse:
        def __init__(self, body):
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    captured = {}

    def urlopen(request, timeout=None):
        captured["data"] = urllib.parse.parse_qs(request.data.decode("utf-8"))
        captured["headers"] = request.headers
        return FakeResponse(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return captured


def test_exchange_code_success(monkeypatch):
    captured = _fake_urlopen(
        monkeypatch, {"refresh_token": "rt-value", "user": {"name": "artist"}}
    )
    result = pixiv_auth.exchange_code("auth-code", "verifier")
    assert result == {"refresh_token": "rt-value", "user": "artist"}
    form = captured["data"]
    assert form["code"] == ["auth-code"]
    assert form["code_verifier"] == ["verifier"]
    assert form["grant_type"] == ["authorization_code"]
    assert form["client_id"] == [pixiv_auth.CLIENT_ID]
    assert form["redirect_uri"] == [pixiv_auth.REDIRECT_URI]


def test_exchange_code_error_payload(monkeypatch):
    _fake_urlopen(monkeypatch, {"error": "invalid_grant"})
    try:
        pixiv_auth.exchange_code("code", "verifier")
        raise AssertionError("RuntimeError 가 발생해야 한다")
    except RuntimeError as exc:
        assert "invalid_grant" in str(exc)


def test_exchange_code_missing_token(monkeypatch):
    _fake_urlopen(monkeypatch, {"user": {"name": "x"}})
    try:
        pixiv_auth.exchange_code("code", "verifier")
        raise AssertionError("RuntimeError 가 발생해야 한다")
    except RuntimeError as exc:
        assert "refresh_token" in str(exc)


def test_exchange_code_non_dict_payload(monkeypatch):
    _fake_urlopen(monkeypatch, ["not", "a", "dict"])
    try:
        pixiv_auth.exchange_code("code", "verifier")
        raise AssertionError("RuntimeError 가 발생해야 한다")
    except RuntimeError:
        pass
