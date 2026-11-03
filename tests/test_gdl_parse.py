"""gallery-dl 출력 파싱: 오류 오탐 방지 테스트.

- `# <path>` 는 gallery-dl 의 "건너뜀" 표시이므로 오류가 아니다.
- HTTP 상태 코드는 숫자 경계로만 매칭한다(파일명/타임스탬프의 429/500 부분문자열 금지).
"""


from core.gdl_executor import parse_output


def messages(stdout: str = "", stderr: str = "") -> list[str]:
    return [item["message"] for item in parse_output(stdout, stderr)["errors"]]


def test_skip_lines_are_not_errors():
    line = (
        r"# D:\LAF\[HVST]\_ theposearchives\deviantart - x\2026-09-02 042915 - "
        r"x - deviantart - 1375836522(Female Cute Close Up).jpg"
    )
    assert messages("", line) == []
    assert messages("", "# plain-skip.jpg") == []


def test_http_status_needs_numeric_boundary():
    assert messages("", "downloaded 1404295.jpg") == []
    assert messages("", "2026-09-02 042915.jpg") == []
    assert messages("", "[downloader.http][warning] '403 Forbidden' for 'https://x/y.jpg'") != []
    assert messages("", "[twitter][error] 429 Too Many Requests") != []


def test_real_errors_are_kept():
    assert messages("", "[twitter][error] AuthRequired: authenticated cookies needed") != []
    assert messages("", "Traceback (most recent call last):") != []
    assert messages("", "[e621][error] HttpError: '451 Unavailable For Legal Reasons'") != []


def test_json_records_and_errors():
    parsed = parse_output('{"url": "u", "error": "boom"}\n', "")
    assert parsed["records"] and parsed["records"][0]["url"] == "u"
    assert parsed["errors"][0]["message"] == "boom"


def test_duplicate_errors_are_deduped():
    line = "[twitter][error] AuthRequired: authenticated cookies needed"
    assert len(messages("", line + "\n" + line)) == 1
