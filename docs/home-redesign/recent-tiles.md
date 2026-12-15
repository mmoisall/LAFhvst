# 최근 수집 — 데이터 정합성 수정 + 타일 확대 뷰 기획

작성 기준: 작업 트리 `M frontend/js/home.js` 상태(홈 B안 구현 후), DB `lafhvst.db` 실측.

---

## 1. 요약

1. **"최근 수집이 실제 최신이 아니다"는 지적은 사실이다.** 원인은 UI 가 아니라 색인 데이터다.
   파일명 파싱 실패 → 게시일을 **파일 mtime** 으로 대체 → 오래된 그림이 오늘 날짜로 최상단에 올라온다.
2. 같은 게시물이 **여러 행으로 쪼개져** 타일을 잡아먹는다(한 작품이 최대 178행).
3. 확대 뷰는 **새로 만들 것이 거의 없다.** `#imageLightbox` 와 `?full=1` 원본 서빙이 이미 있고,
   홈 타일에서 호출되지 않을 뿐이다. 없는 것은 **다중 미디어(p1·p2…) 넘김** 하나다.

---

## 2. 진단 (실측 근거)

측정 시점 DB: `post_index` **115,051행** (filename 107,119 / metadata 7,932).

| 증상 | 수치 | 쿼리 기준 |
|---|---|---|
| 게시일이 오늘/미래로 오염 | **20,597행** `posted_at > '2026-01-01'` | 최근 수집 상단을 영구히 점유 |
| mtime 대체 흔적 | **44,136행** — `post_id` 에 박힌 연도보다 `posted_at` 연도가 2년 이상 뒤 | mtime 이 게시일 자리에 들어간 행 |
| 신원 불량(파싱 실패) | **58,041행** — `post_id` 에 공백·확장자·`" - "` 포함 | 파싱 실패 → 파일명이 곧 post_id |
| 확장자까지 post_id | **48,505행** | `...95751811_p0).png` |
| 한 작품 다중 행 | 최대 **178행** (黒狐 pixiv `森の気運を感じて`) | `post_id` 접두 그룹 |
| 현재 상위 18타일 편중 | BChalk **12** + 망푸 Mangpu **6** = **2소스** | `/api/home/recent` 실제 반환 |
| 정상 데이터만 쓸 때 상위 18 | twitter 15 / pixiv 2 / bluesky 1 | `origin='metadata'` 만 |

### 원인 사슬

1. `core/post_index.py:90-92` `_FILENAME_HEAD`
   ```python
   r"^(?P<date>\d{4}-\d{2}-\d{2}[ T]\d{2}:?\d{2}:?\d{2}) - (?P<rest>.+)$"
   ```
   시각을 `\d{2}:?\d{2}:?\d{2}` (6자리) 로 강제한다. 실제 파일명은
   `2022-01-22 20558 - Manpu15 - Pixiv-95751811(95751811_p0).png` — 시각이 **5자리**(`20558`, 초 앞자리 0 소실).
   → 정규식 불일치 → `parse_filename` 이 `{}` 반환.

2. `core/post_index.py:414-418` — 날짜를 못 구하면 **파일 mtime** 을 게시일로 쓴다.
   ```python
   if posted is None:
       posted = datetime.fromtimestamp(os.path.getmtime(path))
   ```
   오늘 복사된 2022년 작품이 `2026-12-13 11:42` 로 기록된다. 컬럼 이름은 `posted_at` 이다.

3. `core/post_index.py:420-421` — post_id 도 못 구하면 **파일명 전체**를 쓴다.
   ```python
   if not post_id:
       post_id = os.path.splitext(name)[0]
   ```
   `(site, post_id)` 유니크 제약이 무력화되어 p0·p1·p2 가 각각 별개 게시물이 된다.
   한 작품이 6행(구 3행 + 신 3행)으로 갈라진 사례 확인: `95751811` 계열 6행.

4. `server.py:2575-2611` `/api/home/recent` 는 `posted_at DESC` 정렬만 한다.
   데이터가 오염돼 있으니 정렬은 정직하게 동작하고, 결과만 틀린다.

**교차 확인**: 상위 18타일이 BChalk/망푸 두 사람인데, 같은 기간 metadata 정상 행은
twitter 가 15건이다. 사용자가 기대한 화면은 후자다.

---

## 3. 수정안

### F1. 파일명 시각 파싱 (필수, 작음)

`_FILENAME_HEAD` 를 시각 자릿수 4~6 으로 완화하고, 파싱은 **앞 2자리=시, 다음 2자리=분, 나머지=초**로 읽는다.

```
(?P<date>\d{4}-\d{2}-\d{2}[ T]\d{2}:?\d{2}(?::?\d{1,2})?) - (?P<rest>.+)$
```

- `20558` → 20:55:08 (원본과 일치) / `205508` → 20:55:08 / `20:55:08` → 20:55:08
- 초가 없으면 00. 실패 시 기존처럼 다음 단계로.
- 대체 포맷 순서: `%H:%M:%S` → `%H%M%S` → `%H%M` → `%H:%M`, 그리고 위 자릿수 규칙.
- 회귀 위험: 기존에 성공하던 `%Y-%m-%d %H:%M:%S` / `%H%M%S` 는 그대로 성공해야 한다. 단위 테스트로 고정.

### F2. 게시일 미상은 **NULL** 로 둔다 (핵심)

mtime 을 `posted_at` 에 넣는 것을 중단한다. 대신:

- 새 컬럼 `PostIndex.file_at: DateTime | None` — 미디어 파일 mtime. 항상 채운다.
- `posted_at` 은 출처(metadata → 파일명)로 확인된 값만. 모르면 `NULL`.
- `_apply()` 에서 `row.posted_at = post["posted_at"]` (None 허용).
- `server.py` 홈 엔드포인트가 `estimated` 플래그를 내려준다:
  `posted_at is None` → `"추정"` 배지, 정렬은 `posted_at DESC NULLS LAST`.
- 인덱스: `ix_post_index_file_at` 추가, 기존 `ix_post_index_posted_at` 유지.

영향 범위(반드시 함께 볼 것):

- `post_index.py:918-920` 추천 가중치 — `posted_at` 이 None 이면 이미 기본값으로 떨어진다. 확인 후 기본값 유지.
- `post_audit.py:73` 날짜 경계 허용오차 — 백필 후 재감사에서 **1회성 변동**이 발생한다. 감사 결과를 백필 직후 한 번 다시 만들어 두어야 오탐이 안 쌓인다.
- `post_index.py:643-644, 1169-1173` 기간 필터 — NULL 행이 빠진다. 통계(추이)에서는 `file_at` 폴백을 쓸지 결정 필요(§6-2).

### F3. 신원 정규화 + 중복 병합 (필수)

- 파일명 꼬리에서 진짜 post_id 추출. 이미 `_FILENAME_TAIL` 의 `legacy_id` 규칙이 `(95751811_p0)` → `95751811` 을 처리한다. 파싱 실패 시에만 동작하도록 조건이 걸려 있어 F1 만 고치면 대부분 자동 해결된다.
- 남는 잔여물(확장자 포함 post_id 48,505행)은 백필로 정리.
- 머지 규칙: `(site, 정규화 post_id)` 가 같으면 1행으로. `media_count` 합산, `media_rel` 은 p0 우선.

### F4. 홈 엔드포인트 편중 완화

`/api/home/recent` 에 소스·업로더당 상한(기본 2~3칸)을 둔다. 18칸을 2명이 먹는 현상을 막는다.
`uploader_key` 단위 상한이 `source_id` 단위보다 체감이 좋다(한 소스가 여러 작가를 담는 경우가 많다).
SQL 은 `limit * 4` 로 넉넉히 읽고 파이썬에서 상한을 적용한다(현재 코드의 `limit * 2` 패턴 유지).

### F5. 백필 (일회성)

`tools/backfill_*.py` 관례(`backfill_post_ratings.py` 와 동일: 기본 dry-run, `--apply` 로 반영)를 따른다.

```
.venv\Scripts\python.exe tools\backfill_post_times.py            # 기본 dry-run
.venv\Scripts\python.exe tools\backfill_post_times.py --apply    # 실제 DB 반영
```
- 대상: `origin='filename'` **107,119행** (전체 재색인 아님 — 파일 재방문 없이 DB 값만으로 재계산 가능한 범위부터).
- 1단계: DB 만으로 재파싱(post_id 문자열에 날짜·작품ID가 남아 있으므로 가능). 실패분은 `posted_at = NULL`, `file_at` 은 유지.
- 2단계(선택): 실제 파일 재스캔으로 metadata 를 다시 읽어 `origin='metadata'` 로 승격.
- 되돌리기: 백업 `lafhvst.db.bak-<ts>` 를 뜨고 시작. 115k행 UPDATE 는 수 초.

---

## 4. 확대 뷰 기획

### 4.1 이미 있는 것 (재사용)

| 자산 | 위치 | 상태 |
|---|---|---|
| 라이트박스 마크업 | `frontend/index.html:1517-1519` `#imageLightbox` | 있음 |
| 열기/닫기/바인딩 | `frontend/js/db.js:984-1059` (`openLightbox`, `closeLightbox`, `bindThumbInteractions`) | 있음 |
| 원본 서빙 | `server.py:5911-5940` `/api/posts/{row_id}/thumbnail?full=1` | 있음 |
| 원격 토큰 우회 | `openLightbox` 안 `API.requestBlob(path)` → objectURL | 있음 |
| 클릭 위임 | document capture, 셀렉터 `.db-thumb-img`, `preventDefault`+`stopPropagation` | 있음 |
| 부팅 시 등록 | `frontend/js/app.js:1077` `initModule("DBExplorer","init")` — **지연 아님** | 홈에서도 핸들러 살아 있음 |

→ 홈 타일 `<img>` 에 위임 셀렉터가 잡히는 표식만 주면 **오늘 당장 확대가 동작한다.**
다만 `.db-thumb-img` 는 DB 탭 어휘라 홈에서 쓰면 결합이 생긴다. 아래 4.3 에서 분리한다.

### 4.2 없는 것 (신규)

1. **다중 미디어 넘김.** `post_index` 는 `media_rel`(첫 파일)만 저장한다. `media_rels` 는 색인 중에만 존재하고 버려진다. p1·p2 를 보려면:
   - (a) `/api/posts/{id}/media?n=1` 신설 + 소스 디렉터리에서 같은 접두 파일을 찾아 응답 (파일 스캔 필요, 소스당 캐시)
   - (b) `PostIndex` 에 `media_count` 는 이미 있으므로 `n` 을 받아 정렬된 n번째 파일을 찾는 방식 — (a) 와 동일 구현
   - (c) `media_rels` JSON 컬럼 저장 — 스키마 변경 + 재색인 필요
   권장: (a). 스키마 변경 없이 서빙 계층에서 해결.
2. **18타일 순회.** 현재 `openLightbox(path)` 는 단일 이미지만 안다. 확대 뷰에 목록 개념이 없다.
3. **캡션.** 사이트·업로더·게시시각을 보여줄 자리 없음(`<img>` 만 있음).
4. **원격 전체화면 스와이프/키보드.** ESC 만 있음.

### 4.3 구조 제안

라이트박스를 `db.js` 에서 떼어 `frontend/js/lightbox.js` 로 옮기고 공용으로 노출한다.

```js
window.Lightbox = {
  open: function (items, index, options) {},  // items: [{path, full, site, uploader, posted_at, post_url, source_id, media_count}]
  close: function () {}
};
```

- `db.js` 는 자기 썸네일에서 `Lightbox.open([self], 0)` 만 호출 (기존 동작 유지).
- `home.js` `renderRecent` 는 18타일 배열을 그대로 넘긴다 → ←/→ 순회가 공짜로 생긴다.
- 원격 토큰 처리는 `Lightbox` 내부에서 `API.mediaNeedsAuth()` 분기 (현재 `openLightbox` 로직 그대로 이관).
- 버전 핀: `index.html` 에 `js/lightbox.js?v=1` 추가, `tests/test_media_auth.py:83-85` 핀에 등록.

### 4.4 상호작용

| 입력 | 동작 |
|---|---|
| 타일 썸네일 클릭/탭 | 확대 뷰 열기 (현재: 소스 모달) |
| 타일 하단 메타(사이트·시각) 클릭 | 소스 모달 — 정보 접근 경로 유지 |
| 확대 뷰 배경 클릭 / ESC | 닫기 |
| ← → / 좌우 스와이프 | 18타일 순회 |
| 확대 뷰 안 `[원문]` | `post_url` 새 탭 |
| 확대 뷰 안 `[소스]` | 소스 모달 |
| 다중 미디어 `2/5` 배지 | 해당 게시물 내 p1…pN 넘김(4.2-(a) 구현 후) |

뒤로가기(안드로이드/브라우저) 로 닫히게 하려면 `history.pushState` 사용 여부를 정해야 한다.
`urlsync.js` 가 해시를 쓰고 있으므로 충돌 위험 — **1차에서는 ESC/배경 클릭만**, 뒤로가기는 2차.

### 4.5 상태·접근성

- 열기 전 `aria-modal="true"`, `role="dialog"` 는 이미 있음(`index.html:1517`). `aria-live` 로 `n/18` 안내.
- 포커스: 열 때 닫기 버튼으로, 닫을 때 원래 타일로 복귀.
- 로딩: blob 왕복이 있으므로 스피너 필요. 현재는 빈 `<img>` → 흰 프레임.
- 실패: `requestBlob` 실패 시 `img.src = path` 폴백 (현재 로직 유지).
- 프리로드: 현재 인덱스 ±1 만 미리 받는다(원격 20장 동시 요청은 서버가 단일 프로세스라 첫 페인트를 막는다).
- 모바일: `max-height: 92vh` 유지, 세이프에어리어 패딩. CSS 는 `style.css:3642-3659` 확장.

### 4.6 검증 계획

- 단위: `parse_filename` 회귀 6케이스(`20558`, `205508`, `20:55:08`, 날짜만, 꼬리 없음, 확장자 포함 post_id).
- 단위: `/api/home/recent` 가 오염 행을 상단에 올리지 않는지 — 고정 픽스처 3행(mtime 오염·정상·NULL).
- UI: 홈 390×844 / 1280×900 — 타일 클릭 → 라이트박스, ESC 복귀, ←/→ 이동, 콘솔 에러 0, 가로 오버플로 0.
- 원격: 기기 토큰 상태에서 `?full=1` blob 로딩 확인(현재 썸네일과 동일 경로).
- 기존 `tests/test_pwa.py` 13건 + 전체 스위트 유지.

---

## 5. 버전 핀 (수정 시 함께)

| 파일 | 현재 | 다음 |
|---|---|---|
| `frontend/index.html` style.css | `v=108` | `v=109` |
| `frontend/index.html` home.js | `v=93` | `v=94` |
| `frontend/js/lightbox.js` | — | `v=1` 신규 |
| `frontend/sw.js` `SHELL_CACHE` | `lafhvst-shell-v75` | `v76` |
| `tests/test_media_auth.py:83-85` | api 97 / db 113 / home 93 / modals 88 / app 92 / nav 87 / console 2 | 변경분 반영 |

---

## 6. 열린 결정 (구현 전 확정 필요)

1. **타일 클릭 동작** — (권장) 썸네일=확대 / 메타=소스 모달. 대안: 지금처럼 타일 전체=소스 모달 + 확대 아이콘 별도.
2. **게시일 미상 행 처리** — (권장) 목록 유지 + "추정" 배지 + 뒤로 밀기. 대안: 최근 수집에서 제외, 대안2: `file_at` 을 게시일처럼 표시.
3. **다중 미디어 넘김 시점** — 1차 포함(엔드포인트 신설 + 폴더 스캔 캐시) vs 2차. 1차면 `media_count` 배지가 약속이 된다.
4. **백필 범위** — DB 재파싱만(빠름, 107k행) vs 파일 재스캔까지(느림, metadata 7,932행 → 수만 행 승격 기대).
5. **추이 카드** — NULL 게시일 행을 `file_at` 으로 집계할지(그래프는 채워지지만 "게시일 기준"이라는 라벨이 거짓이 됨).
