# Book Market Radar (IT 도서 3사 판매지수 대시보드)

교보문고 · YES24 · 알라딘 컴퓨터/IT 분야 베스트셀러 및 판매지수를 매일 자동 수집하고, 클라이언트 사이드 AES-256-GCM 복호화 대시보드로 제공하는 정적 웹 프로젝트입니다.

## 구성

- `scripts/crawl_bookstores.py`: YES24(`001001003`), 교보문고(`saleCmdtClstCode=33`), 알라딘(`CID=351`) IT Top 300 수집기. 컴퓨터 수험서는 별도 분야로 서점별 Top 100을 따로 수집(YES24 `001001015025`, 교보 `3328`, 알라딘 `CID=35777` 판매량순). 교보 IT 목록에 섞인 수험서는 IT 통합 순위에서 빼고, 교보 점수는 수험서를 제외한 순위로 계산
- `scripts/build_dataset.py`: 3사 도서 매칭(ISBN13 우선 + 정규화 도서명/출판사), 통합 랭킹 점수(서점별 순위 점수 × 가중치 `STORE_WEIGHTS`: 교보·YES24 1.0, 알라딘 0.7), 일별·주별·월별 기간 집계(랭킹·급상승·신규진입·세부 주제별 시장 현황·출판사별 점유율·기간별 추이), 주제 태깅, Watchlist 매칭, 최근 365일 일별 히스토리 + 장기 주별/월별 요약 보존
- `scripts/crypto_utils.py`: PBKDF2-HMAC-SHA256(200,000회) + AES-256-GCM 암호화/복호화 (암호화 전에 gzip 압축, 봉투에 `"z": "gzip"` 표시)
- `scripts/run_pipeline.py`: 크롤링 → 집계 → 암호화 번들(`docs/data/latest.enc.json`, `docs/data/history.enc.json`) 생성 엔트리포인트. 기존 히스토리를 복호화하지 못하면 크롤링 전에 실패하고 아무것도 덮어쓰지 않음. `latest.enc.json`은 기간별 중복 도서 정보를 `catalog`로 분리한 압축 형식으로 저장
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
