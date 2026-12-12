"""모달 접근성 계약.

모달은 `.hidden` 클래스로만 감춰지고 화면 낭독기에는 그대로 노출된다. 컨테이너에
`role="dialog"`·`aria-modal="true"`·`aria-labelledby`(실재하는 제목 id)가 없으면
스크린 리더 사용자는 대화상자가 열렸다는 것도, 무엇에 대한 것인지도 알 수 없다.

`index.html` 에 모달을 새로 추가할 때 같은 실수가 반복되지 않도록 문서 전체를 검사한다.
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX = os.path.join(ROOT, "frontend", "index.html")


def _read() -> str:
    with open(INDEX, encoding="utf-8") as handle:
        return handle.read()


def _modal_tags(html: str):
    """`class` 에 `modal` 이 단독 토큰으로 들어간 요소의 여는 태그만 고른다."""
    for match in re.finditer(r"<div\b[^>]*>", html):
        tag = match.group(0)
        classes = re.search(r'class="([^"]*)"', tag)
        if not classes:
            continue
        tokens = classes.group(1).split()
        if "modal" in tokens:
            yield tag


def test_every_modal_is_a_labelled_dialog():
    html = _read()
    tags = list(_modal_tags(html))
    assert tags, "index.html 에서 모달을 찾지 못했습니다"
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    for tag in tags:
        assert 'role="dialog"' in tag, tag
        assert 'aria-modal="true"' in tag, tag
        label = re.search(r'aria-labelledby="([^"]+)"', tag)
        assert label is not None, tag
        assert label.group(1) in ids, "aria-labelledby 가 없는 id 를 가리킵니다: " + tag
