# 글 기록(`.metadata/posts`) 형식

한 게시물의 메타데이터를 **파일 하나**로 남기는 규약. 디시는 처음부터 이렇게 썼고,
gallery-dl 사이트는 미디어 파일마다 생기는 JSON 을 수집 뒤에 합쳐 여기로 모은다.

## 경로와 이름

| 이름 | 쓰는 쪽 | 읽는 쪽 |
|---|---|---|
| `.metadata/posts/<site>-<번호>.json` | 신규 (모든 사이트) | 우선 |
| `.metadata/posts/<갤러리>-<번호>.json` | 디시(기존 588개 유지) | 폴백 |

디시 기록의 이름을 바꾸지 않는 이유: 감사 격리(`[RESCUED]`)와 뷰어가 그 rel 경로를
참조한다. 이름을 통일하려면 읽기 폴백을 둔 채로 별도 단계에서 옮긴다.

## 색인이 읽는 순서

`post_index.iter_source_posts` 는 미디어 파일마다:

1. `.metadata/<파일명>.json` (gallery-dl 산출물, 있으면 최우선)
2. `.metadata/posts/*` 의 글 기록 (`post_store.lookup` — 같은 글의 두 번째 장부터는 메모이즈된 값)
3. 파일명 (`{날짜} - {작성자} - {사이트} - {번호}-{순번}(...)`)

기록을 찾는 일은 `os.listdir` 한 번 + `os.path.isfile` 0~1회다. 글마다 파일을 여는
비용은 다페이지 글에서도 1회다.

## 스키마 v2

| 키 | 내용 |
|---|---|
| `schema` | `2` |
| `site` / `category` | 사이트 이름. 둘 다 쓰는 이유는 기존 디시 리더가 `category` 를 보기 때문 |
| `id` | 게시물 번호 |
| `title`, `date`, `post_url`, `author` | 제목·게시 시각·원문 주소·작성자 |
| `files` | `[{num, url}]` — 페이지별 원본 URL(병합 때만) |
| `media_count` | 글의 미디어 수 |
| `metrics_at` | 지표 스냅샷 시각(병합 때만) |
| 지표 | gallery-dl 원본 키 그대로(`likes`·`views`·`tags`·`rating`·`sensitive`), 디시는 `recommend`·`dislike`·`views`·`comment_total` |
| `body` / `comments` | 디시만. 소스 설정 `collect_body`·`collect_comments` 로 끌 수 있다 |

지표 키를 사이트 원본 그대로 두는 이유: `metrics_from_info` 가 이미 사이트별 키를 알고
있다. 중간에 이름을 바꾸면 읽는 쪽 두 곳(색인·뷰어)이 같이 깨진다.

쓰기는 `post_store.dump` 로 임시 파일 → `os.replace` (원자적). 반쪽 JSON 이 남지 않는다.

## 병합 도구

```
.venv\Scripts\python.exe tools\consolidate_media_json.py --source-id 233          # 미리보기
.venv\Scripts\python.exe tools\consolidate_media_json.py --source-id 233 --apply
```

- 기본은 미리보기. `--apply` 는 원본 페이지 JSON 을 `.metadata/_media_json/` 으로 **옮긴다**(삭제 아님).
- 이미 있는 기록은 `--refresh` 없이는 덮어쓰지 않는다(손으로 고친 값 보호).
- 디시 미디어 JSON 은 대상이 아니다 — `tools/prune_media_metadata.py` 담당.
- 되돌리기: `_media_json/` 의 파일을 `.metadata/` 로 되돌리고, 새로 만든
  `posts/<site>-<번호>.json` 을 지운다. 색인은 다음 스캔에 다시 읽는다.

## 증분 스캔

`post_index.should_scan` 은 디렉터리 지문 `(파일 수, 최신 mtime_ns, 총 크기)` 을 비교해
바뀐 게 없으면 스캔도 DB 쓰기도 건너뛴다. 지문은 프로세스 안에서만 기억하므로 앱을 다시
띄우면 소스마다 한 번은 전부 훑는다(DB 스키마를 늘리지 않으려는 선택).
`/api/recommendations/refresh` 에 `{"force": true}` 를 보내면 무시한다.

실측(디스크): 픽시브 黒狐 21,067파일 기준 스캔 0.92초 vs 지문 확인 0.07초.

## 한계

- 갤로그처럼 여러 갤러리를 한 폴더에 모으면 `<번호>` 가 겹칠 수 있다. 그때는 나중에 읽은
  파일이 이긴다(색인의 원래 한계).
- `--refresh` 는 원본 페이지 JSON 이 아직 `.metadata/` 에 있을 때만 다시 합칠 수 있다.
  이미 옮긴 뒤에 다시 만들려면 `_media_json/` 을 복원한다.
- `.metadata/info.json`(디렉터리 공통, 208개)은 글 기록이 아니다. 건드리지 않는다.
