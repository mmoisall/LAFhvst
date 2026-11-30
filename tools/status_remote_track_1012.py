"""STATUS.md 에 이번 턴(원격 QR 페어링 완성도 3건) 기록을 멱등 삽입한다.

운영 에이전트가 동시에 STATUS.md 를 편집하므로, 줄 번호가 아니라 마커로 찾는다.
- '## 점검이력' 섹션 첫 항목으로 점검이력 1건 추가
- '원격 제어(QR 페어링) 트랙' 누적 항목에 이번 턴 3건 추가
이미 기록돼 있으면(마커 '6a007a0' 존재) 아무 것도 하지 않는다.
"""

import pathlib
import sys

MARKER = "6a007a0"
PATH = pathlib.Path("STATUS.md")

LOG_ENTRY = (
    "- 2026-11-30 10:12 — **원격 제어 QR 페어링 완성도 3건** (사용자 지시: STATUS 다음 항목 진행, "
    "속도 0.5배·검증은 1회 묶음). ① **보안 헤더**: 앱이 릴레이 서브패스(`/h/<host_id>/`)로 외부에 "
    "열리므로 모든 응답에 `Referrer-Policy: no-referrer`·`X-Frame-Options: DENY`·"
    "`X-Content-Type-Options: nosniff`, `/api/*` 기본 `Cache-Control: no-store`(썸네일처럼 자체 정책이 "
    "있는 응답은 보존) — 계획 §8 의 미구현 항목이었다. 회귀 테스트 `test_shell_sends_security_headers`, "
    "`test_api_responses_are_not_stored`. ② **오프라인 셸 내비게이션**: `networkFirstShell` 이 실패 시 "
    "무조건 `index.html` 로 폴백해, 설치된 앱을 `pair.html` 로 열면 대시보드가 떠서 등록 안내가 "
    "사라졌다 → 요청 URL → 스코프 루트 → `index.html` 순으로 폴백하고 셸 캐시 `v6→v7`. 신규 "
    "`tests/sw_offline.test.js`(CacheStorage/fetch 스텁, 9검사). ③ **홈 화면 추가(A2HS)**: "
    "\"홈 화면에 추가하면 앱처럼\" 문구만 있고 설치 유도가 없었다 → `frontend/js/install.js` 가 "
    "`beforeinstallprompt` 를 잡아 배너+버튼을 띄우고(클릭 제스처 안에서 `prompt()`), iOS 는 공유시트 "
    "안내, standalone 이면 미노출, '닫기'는 세션 기억. 신규 `tests/install_prompt.test.js`(24검사). "
    "검증(1회 묶음): `pytest tests` **129 passed**, `pytest relay/tests` **44 passed**, node 8종"
    "(pair_paste 41·base_path 9·sse 13·ui 15·pairing_link 14·e2e 54·sw_offline **9 신규**·"
    "install_prompt **24 신규**), 연동 러너 **44/44 exit 0**. 커밋(워크트리 브랜치 "
    "`plan/hvst-remote-control-qr-pairing`): `6a007a0` `7808008` `a0f65b2` `07554f9`. 17363 상주 앱 "
    "코드는 바뀌지 않았다 → 재시작 불필요(다음 14:00 점검 때 반영). 남은 것: QR 패널·설치 배너 "
    "**육안 확인**(브라우저 호스트 없음), Capacitor 래퍼 범위 결정, VPS `relay/` 갱신."
)


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    if MARKER in text:
        print("이미 기록됨 — 건너뜀")
        return 0

    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)

    # 1) '점검이력' 섹션 첫 항목으로 추가
    heading = next((i for i, line in enumerate(lines) if line.startswith("## 점검이력")), None)
    if heading is None:
        print("'## 점검이력' 섹션을 찾지 못했습니다", file=sys.stderr)
        return 1
    insert_at = heading + 1
    while insert_at < len(lines) and not lines[insert_at].strip():
        insert_at += 1
    lines.insert(insert_at, LOG_ENTRY)

    # 2) 원격 트랙 누적 항목에 이번 턴 몫을 덧붙인다
    track = next(
        (i for i, line in enumerate(lines) if line.startswith("- [x] **원격 제어(QR 페어링) 트랙")),
        None,
    )
    if track is not None:
        lines[track] = lines[track] + (
            " (2026-11-30 10:12 추가 3건: 보안 헤더 no-referrer/DENY/nosniff + `/api/*` no-store, "
            "오프라인 탐색이 요청 페이지로 폴백(셸 캐시 `v7`), A2HS 설치 배너 — 커밋 "
            "`6a007a0` `7808008` `a0f65b2`, 테스트 +33검사)"
        )

    PATH.write_text(newline.join(lines), encoding="utf-8")
    print("STATUS.md 갱신 완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
