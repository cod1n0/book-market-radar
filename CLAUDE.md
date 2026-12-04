# Book Market Radar

YES24·교보·알라딘 IT 도서 Top 300을 매일 GitHub Actions로 수집해 암호화하고, `docs/`를 GitHub Pages로 제공한다. 상세 설명은 `README.md`.

## 읽기 범위
- `docs/data/*.enc.json`은 암호문이다. 읽거나 `grep`하지 않는다.
- 큰 파일(`docs/app.js`, `scripts/build_dataset.py`, `tests/test_aggregation.py`)은 함수명을 `grep`한 뒤 필요한 구간만 읽는다.

## 파일 지도
- `scripts/crawl_bookstores.py`: 서점별 `crawl_yes24` / `crawl_kyobo` / `crawl_aladin`(`day=` 일간, `week_start=` 월~일 주간, `month=` 끝난 달 월간), 전날 일간 `crawl_all`, 주간 `crawl_week`, 월간 `crawl_month`(끝난 달, `latest_finished_month`. 판매일이 월말 + 5일 전이면 `final=False` 잠정으로 저장하고 확정될 때까지 다시 받음, `is_month_final`). `date_kst`는 판매일(실행 전날). 주차 계산은 `latest_complete_week_start`·`aladin_week_params`, 서점이 다른 기간을 돌려주면 `PeriodUnavailable`. 분야는 `it` / `exam`(컴퓨터 수험서) / `overall`(국내도서 종합). YES24는 수험서 일간 목록이 없음(`YES24_NO_DAILY`)
- `scripts/build_dataset.py`: `TOPIC_RULES`(주제 태깅), `compute_composite_score`·`STORE_WEIGHTS`·`store_weights`(통합 점수, 서점별 가중치. 종합은 알라딘도 1.0), `is_exam_book`·`prepare_category_stores`(IT / 컴퓨터 수험서 분야 분리, 교보 수험서 제외 순위. 공식을 바꾸면 `SCORE_VERSION`을 올려 기록을 재계산), `merge_books`(도서 매칭), `_build_period_aggregation`·`_build_all_periods`(일·주·월 집계. 주별·월별은 `build_week_snapshot`·`build_month_snapshot`으로 만든 `history["weeks"]`·`history["months"]`, 수험서·종합도 서점 주간·월간 목록), `drop_pre_daily_list_history`(예전 주간 목록 히스토리 1회 초기화), `_drop_stale_sales`(늦게 받은 주·월 목록의 판매지수 제거), `_build_period_trends`(도서 상세 주별·월별 추이 `period_trends`), `build_datasets`(최종 페이로드), `compact_latest_payload`(저장용 압축 형식)
- `scripts/crypto_utils.py`: gzip + PBKDF2 + AES-256-GCM. 브라우저 쪽 복호화는 `docs/app.js`의 `decryptEnvelope`
- `scripts/run_pipeline.py`: 수집 → 집계 → 암호화 진입점. 수험서·종합은 IT와 같은 방식으로 `history["exam"]`, `history["overall"]`에 따로 저장. 최신 번들에는 종합만 `latest["overall"]`로 넣고(`LATEST_CATEGORIES`) 수험서는 기록에만 쌓음. 대시보드는 IT / 종합 전환(`categoryData`), 종합에서는 IT 주제 태그·필터를 숨김
- `scripts/rekey.py`, `.github/workflows/rekey.yml`: 비밀번호 변경 후 재암호화(절차는 `README.md`)
- `docs/app.js`: 대시보드. 탭별 `render*Tab`, 이벤트는 `bindEvents`
- `config/watchlist.json`: 자사·관심 도서 규칙

## 테스트
```bash
.venv/Scripts/python -m unittest discover -s tests
```

## 주의
- 평문 도서 데이터, CSV, 비밀번호를 커밋하거나 로그에 남기지 않는다.
- `run_pipeline.py`를 기본 `--data-dir`로 실행하면 번들을 덮어쓴다. 로컬 시험은 `--data-dir`을 임시 폴더로 지정한다. 기존 히스토리를 복호화하지 못하면 종료 코드 3으로 중단한다(새로 시작하도록 되돌리지 않는다).
- 페이로드 필드를 바꾸면 `build_dataset.py`, `docs/app.js`, 테스트를 함께 고친다.
- `docs/app.js`나 `docs/styles.css`를 고치면 `docs/index.html`의 `?v=YYYYMMDD-N` 두 곳을 올린다.
