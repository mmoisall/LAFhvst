# 글 기록(`.metadata/posts`) 형식

한 게시물의 메타데이터를 **파일 하나**로 남기는 규약. 디시는 처음부터 이렇게 썼고,
gallery-dl 사이트는 미디어 파일마다 생기는 JSON 을 수집 뒤에 합쳐 여기로 모은다.

## 경로와 이름

| 이름 | 쓰는 쪽 | 읽는 쪽 |
|---|---|---|
| `.metadata/posts/<site>-<번호>.json` | 모든 사이트(디시 포함) | 우선 |
| `.metadata/posts/<갤러리>-<번호>.json` | 디시의 옛 이름(마이그레이션 전 588개) | 폴백 |

디시는 한때 `<갤러리>-<번호>.json` 을 썼고, 지금은 다른 사이트와 같은
`<site>-<번호>.json` 으로 쓴다. 읽기는 두 이름을 다 본다(`post_store.find_path`,
`post_store.paths` — 번호만 보므로 이름이 달라도 찾는다). 옛 이름을 새 이름으로 옮기는
일은 `tools/migrate_downloads.py` 가 한 번에 한다.

이름에서 갤러리가 사라졌으므로 **갤러리는 기록 안의 `board` 로 확인한다**. 갤로그처럼
한 폴더에 갤러리 둘을 모으면 같은 번호가 겹칠 수 있고, 그때 다른 갤러리의 기록을 이 글의
것으로 쓰면 지표·주소가 엉뚱하게 붙는다.

- 읽기: `dcinside.post_file_find` 가 후보(새 이름 → 옛 이름)를 열어 `board` 가 같은 것을
  고른다. 기록이 깨져 읽을 수 없으면 "있다"로 본다(예전 동작).
- 쓰기: 같은 번호의 다른 갤러리 기록이 이미 있으면 옛 이름(`<갤러리>-<번호>.json`)으로
  쓴다. 그래서 두 글이 서로를 덮지 않는다.

## 색인이 읽는 순서

`post_index.iter_source_posts` 는 미디어 파일마다:

1. `.metadata/<파일명>.json` (gallery-dl 산출물, 있으면 최우선)
2. `.metadata/posts/*` 의 글 기록 (`post_store.lookup` — 같은 글의 두 번째 장부터는 메모이즈된 값)
3. `.metadata/_media_json/<파일명>.json` (합치면서 옮겨 둔 원본. **1·2 가 모두 실패했을 때만**)
4. 파일명 (`{날짜} - {작성자} - {사이트} - {번호}-{순번}(...)`)

기록을 찾는 일은 `os.listdir` 한 번 + `os.path.isfile` 0~1회다. 글마다 파일을 여는
비용은 다페이지 글에서도 1회다.

### 파일명 → 기록 번호

사이트마다 파일명 꼴이 달라 `parse_filename` 이 번호를 못 뽑는 이름이 흔하다. 그런 이름은
`post_index.record_keys` 가 구조에서 번호를 차례로 모아 조회한다(3자 미만은 버린다).

| 파일명 꼴 | 번호 | 사이트 예 |
|---|---|---|
| `... - 3kkgjjejzgz2f-1(bafkrei).jpg` | `3kkgjjejzgz2f` | bluesky |
| `... - 3860591769310699781-1.jpg` | `3860591769310699781` | instagram |
| `... - 36275697530-1.jpg` | `36275697530` | tumblr |
| `... - 39253740 Lombax girl.jpg` | `39253740` | furaffinity |
| `... - 6769446.jpg` | `6769446` | e621 |
| `... - 森の気運 (ウェンティ)-0(128629782_p0).png` | `128629782` | pixiv(제목에 괄호) |
| `... - 1359927837(제목).jpg` | `1359927837` | deviantart(JSON 에는 UUID `deviationid` 만 있다) |

이 후보가 없으면 미디어 JSON 을 합친 뒤 그 글의 지표·주소를 통째로 잃는다(합친 라이브러리
실측: 24개 소스 784행 — `post_index.record_keys` 를 넣기 전). 번호가 아니라 **파일**로만
이어지는 글(인스타그램 캐러셀처럼 파일마다 번호가 다른 경우)은 3번 폴백이 맡는다.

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

## 형식 마이그레이션(전체)

폴더·기록·메타데이터의 옛 형식을 한 번에 정리하려면 `tools/migrate_downloads.py` 를 쓴다.

```
.venv\Scripts\python.exe tools\migrate_downloads.py                          # 보고만
.venv\Scripts\python.exe tools\migrate_downloads.py --apply                  # ①② 적용
.venv\Scripts\python.exe tools\migrate_downloads.py --apply --merge-orphans   # ③ 까지
```

| 축 | 하는 일 |
|---|---|
| ① 미디어별 JSON | `consolidate_media_json` 를 소스마다 실행(원본은 `_media_json/` 으로 이동) |
| ② 기록 이름 | `<갤러리>-<번호>.json` → `<site>-<번호>.json` (같은 이름이 있으면 건너뛴다) |
| ③ 고아 폴더 | 분류만 한다. `--merge-orphans` 면 `legacy`(그 소스의 옛 폴더)만 병합 |

- 고아 분류: `legacy`(소스의 옛 폴더)·`unclaimed`(소스 없는 수집 폴더)·`user`·`cache`(점
  폴더)·`quarantine`(`[RESCUED]`)·`mirror`(`_alt`/`_cmb` 대체경로 사본). 병합은 `legacy` 이고
  파일이 있으며 정규 폴더가 있을 때만 한다 — `mirror` 를 합치면 사본이 중복으로 지워진다.
- `--apply` 는 `backups/migrate-<시각>.json` 에 무엇을 어디로 옮겼는지 남긴다.
- 재실행은 0건(멱등). 되돌리기는 명세서의 `renames`·`merged` 를 보고 되돌린다.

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
