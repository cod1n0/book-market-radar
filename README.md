# Book Market Radar (IT 도서 3사 판매지수 대시보드)

교보문고 · YES24 · 알라딘 컴퓨터/IT 분야 베스트셀러 및 판매지수를 매일 자동 수집하고, 클라이언트 사이드 AES-256-GCM 복호화 대시보드로 제공하는 정적 웹 프로젝트입니다.

## 구성

- `scripts/crawl_bookstores.py`: YES24(`001001003`), 교보문고(`saleCmdtClstCode=33`), 알라딘(`CID=351`) IT Top 300 수집기. **일간**은 실행 전날 하루치 목록(YES24 IT 모바일 일별 베스트 `saleDts`, 교보 온라인 일간 `period=001&ymw=전날`, 알라딘 어제 베스트 `DailyBest`)이고, 스냅샷 날짜는 실행일이 아니라 그 판매일입니다. **주간**은 서점의 주간 목록을 월~일 기준으로 맞춘 것입니다. YES24 주별 베스트(전주 월~일, `weekNo`)와 알라딘 주간 베스트(월~일, 1일이 든 주가 1주, `Year/Month/Week`)는 달력 주를 쓰고, 교보 주간(`period=002`)은 `ymw` 전날까지 7일이라 `ymw`=그다음 월요일로 같은 주를 뽑습니다. **월간**은 끝난 달의 월간 목록(YES24 월별 베스트, 교보 월간 `period=003&ymw=YYYYMM`, 알라딘 월간 베스트 `MonthlyBest&Year&Month`)입니다. YES24 월별은 당월이 계속 누적되므로 끝난 달만 받습니다. 판매일이 월말 + 5일이 되기 전에 받은 달은 잠정(`final: false`)으로 표시하고, 그 뒤(예: 11월분은 12/06 실행) 확정 목록으로 다시 받습니다. YES24는 과거 연도도 받도록 목록 조각(`BestSellerContents`)을 쓰고 표시된 연·월·일·주로 검증합니다. 서점은 지난 주·달 목록에도 오늘 판매지수를 찍으므로, 기간이 끝나고 주간 8일·월간 10일 넘게 지나 받은 목록은 판매지수를 비우고 순위만 씁니다(`_drop_stale_sales`). 도서 상세의 추이는 보고 있는 단위(일별·주별·월별)를 따르며, 주별·월별 추이는 `latest["period_trends"]`에 담깁니다. 서점이 요청한 날·주·월을 아직 내지 않았으면(다른 기간을 돌려주면) 빈 목록으로 처리합니다. 컴퓨터 수험서(YES24 `001001015025`, 교보 `3328`, 알라딘 `CID=35777`)와 국내도서 종합 베스트(YES24 `001`, 교보 분야 코드 없음, 알라딘 `CID=0`)도 IT와 같은 방식(일간·주간·월간 Top 300)으로 따로 수집해 `history["exam"]`, `history["overall"]`에 쌓습니다. YES24는 3단계 아래 분야의 일별 목록이 없어(상위 분야 목록을 돌려줌) 수험서 일간에는 YES24가 빠집니다. 대시보드의 두 번째 분야는 종합(`latest["overall"]`)이고, 수험서는 기록(`history["exam"]`)에만 쌓으며 최신 번들에는 넣지 않습니다. 교보 IT 목록에 섞인 수험서는 IT 통합 순위에서 빼고, 교보 점수는 수험서를 제외한 순위로 계산
- `scripts/build_dataset.py`: 3사 도서 매칭(ISBN13 우선 + 정규화 도서명/출판사), 통합 랭킹 점수(서점별 순위 점수 × 가중치 `STORE_WEIGHTS`: 교보·YES24 1.0, 알라딘 0.7. 종합은 `CATEGORY_STORE_WEIGHTS`로 세 서점 모두 1.0), 일별·주별·월별 기간 집계(주별은 서점 주간 목록 스냅샷 `history["weeks"]`, 월별은 서점 월간 목록 스냅샷 `history["months"]`. 랭킹·급상승·신규진입·세부 주제별 시장 현황·출판사별 점유율·기간별 추이), 주제 태깅, Watchlist 매칭, 최근 365일 일별 히스토리 + 장기 주별/월별 요약 보존
- `scripts/crypto_utils.py`: PBKDF2-HMAC-SHA256(200,000회) + AES-256-GCM 암호화/복호화 (암호화 전에 gzip 압축, 봉투에 `"z": "gzip"` 표시)
- `scripts/run_pipeline.py`: 크롤링 → 집계 → 암호화 번들. 매 실행마다 전날 일간 목록을 받고, 끝난 최신 주(월~일)의 주간 목록이 히스토리에 없거나 빠진 서점이 있으면 받으며, 비어 있는 이전 주는 `--backfill-weeks`(기본 8)주까지 채움. 월간도 같은 방식으로 끝난 최신 달과 `--backfill-months`(기본 6)개월을 채움. 수동 실행(workflow_dispatch)에서 `backfill_weeks`·`backfill_months`로 소급 범위를 늘릴 수 있음(교보 주간은 약 1년 전까지만 제공). 주간 목록을 매일 모으던 예전 히스토리(`sources` 없음)는 한 번 비우고 새로 쌓음. 크롤링 → 집계 → 암호화 번들(`docs/data/latest.enc.json`, `docs/data/history.enc.json`) 생성 엔트리포인트. 기존 히스토리를 복호화하지 못하면 크롤링 전에 실패하고 아무것도 덮어쓰지 않음. `latest.enc.json`은 기간별 중복 도서 정보를 `catalog`로 분리한 압축 형식으로 저장
- `config/watchlist.json`: 자사·관심 출판사/도서/ISBN 추적 규칙
- `docs/`: GitHub Pages 정적 대시보드 (Web Crypto API 클라이언트 복호화)
- `.github/workflows/daily-crawl.yml`: 매일 06:43 KST(`43 21 * * *` UTC) 자동 수집 및 갱신

## 보안 원칙

- 평문 도서 데이터, CSV, 비밀번호는 절대 저장소에 커밋하지 않습니다.
- 비밀번호는 GitHub Actions Secret(`DASHBOARD_PASSWORD`)에만 저장합니다.
- 비밀번호 변경 절차 (기존 데이터는 이전 비밀번호로 암호화되어 있으므로 재암호화가 필요합니다)
  1. `DASHBOARD_PASSWORD` Secret을 새 비밀번호로 바꾸고, 이전 비밀번호를 임시 Secret `OLD_DASHBOARD_PASSWORD`로 추가합니다.
  2. Actions에서 **Re-encrypt bundles with new password** 워크플로우를 수동 실행합니다.
  3. 성공하면 `OLD_DASHBOARD_PASSWORD` Secret을 삭제합니다.
  - 재암호화 없이 수집 워크플로우를 돌리면 히스토리를 지키기 위해 크롤링 전에 실패합니다.

## 로컬 테스트

```bash
python -m unittest discover -s tests -v
```
