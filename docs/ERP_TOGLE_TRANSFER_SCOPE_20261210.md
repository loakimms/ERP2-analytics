# ERP 조회 API 전송 범위: 토글 판매처 추가 (2026-12-10)

- 근거: 대표 결정 2026-12-10 ("이 범위로 진행")
- 바뀐 파일: `api/sales_channel_split.py`, `api/test_sales_channel_split.py`
- DB 표 변경: 없음. 조회할 때 기존 표 `naver_commerce_product_sales_daily`(source=`togle_dispatch`)를 읽어 붙인다. 쓰기 없음.

## 1. 대표 결정: 집계 범위와 전송 범위는 다르다

| 원천 | Analytics DB 집계(판매처별 매출) | ERP2-dev 전송(`/erp/v1`) |
|---|---|---|
| 스마트스토어 API (일반·N배송) | 포함 | 포함 |
| 쿠팡 판매자센터 엑셀 (일반·로켓그로스) | 포함 | 포함 |
| 토글: 스마트스토어, 스마트스토어 N배송, 쿠팡, 쿠팡 로켓그로스 | 제외(직접 수집과 중복) | 제외 |
| 토글: 로아글로벌 주식회사, R)기타 미용실, 24(연동x) | 포함 | **제외** |
| 토글: 그 밖의 쇼핑몰 | 포함 | **포함** |

Analytics 화면 집계와 기존 상수 `INTEGRATED_ERP_EXCLUDED_MALL_NAMES`(main.py, 화면용)는 바꾸지 않았다.
ERP 전송 제외 목록은 `sales_channel_split.ERP_EXCLUDED_TOGLE_MALL_NAMES`에 따로 둔다.

## 2. 이전에 빠져 있던 이유

2026-11-20 ERP 작업 지시문(W3)은 모든 쇼핑몰 전송을 요구했지만, 2026-11-23 지시로 작업이 쿠팡·스마트스토어 채널 분리로 좁혀졌다.
그 결과 ERP API(커밋 `1b29273`)는 직접 수집 두 원천만 담는 `sales_channel_sku_daily`만 읽었고, 토글 판매처는 전송되지 않았다.

## 3. 응답 변경 (기존 행은 그대로)

- `channel-sku-sales`: `source=togle_dispatch`, `parent_channel=togle` 행 추가. 같은 날짜 안에서는 기존 직접 수집 행 다음에 온다.
  - `channel_code`: R_11번가 `TG_R_11ST`, 11번가 `TG_11ST`, R_G마켓 `TG_R_GMARKET`, 지마켓 `TG_GMARKET`, R_옥션 `TG_R_AUCTION`, 옥션 `TG_AUCTION`, 카카오쇼핑 `TG_KAKAO`, 카페24 `TG_CAFE24`, 토스쇼핑 `TG_TOSS`, 화해쇼핑 `TG_HWAHAE`, 유튜브쇼핑 `TG_YOUTUBE`. 코드가 정해지지 않은 쇼핑몰(예: 한국어 쇼핑몰, 함께12)은 `TG_OTHER`(`OTHER_CODE`, 미분류)로 보내고 `channel_raw_value`·`mall_name`에 원래 이름을 둔다.
  - `amount_basis=togle_product_payment_amount`(토글 상품결제금액, 주문일 기준), `refund_basis=NOT_COLLECTED`, `completeness_status=REFUND_NOT_COLLECTED`, `erp_auto_post_eligible=false`.
  - 토글 행에만 `mall_name`(쇼핑몰), `mall_group`(쇼핑몰분류) 추가.
  - 응답에 `erp_excluded_mall_names` 추가. `parent_channel`에 `togle`, `source`에 `togle_dispatch` 필터 허용.
- `channel-sales-check`: 날짜별 토글 대조 행 추가. `parent_total = sent + erp_excluded + direct_duplicate`, 제외 판매처별 금액(`excluded_malls`)과 코드별 전송 금액(`channels`).
- `channel-codes`: 토글 코드 12개와 `erp_excluded_mall_names` 추가.

## 4. 검증

- `test_sales_channel_split` 33개 OK(새 시험 4개: 범위·필드, 필터·페이지, 대조·코드, 제외 판정).
- 매출 관련 시험 16개 모듈 107개: 실패 6건은 변경 전(103개)에도 같은 6건(기존 실패, 이번 변경과 무관).
- 로컬 DB 읽기 전용 모의 조회:

| 기간 | 전체 행 | 토글 전송 | 토글 제외(3개 판매처) | 대조 |
|---|---|---|---|---|
| 2026-11-01~11-30 | 1,927 | 348행 16,723,490원 | 38,040,181원 | MATCH |
| 2026-12-01~12-08 | 361 | 57행 3,269,555원 | 13,134,651원 | MATCH |

11월 토글 전송 상위: 카페24 13,072,120 / R_11번가 908,050 / R_G마켓 781,360 / 토스쇼핑 744,540 / 지마켓 550,220 / 카카오쇼핑 486,000.

## 5. ERP2-dev 쪽에서 알아야 할 것

- 새 원천 `togle_dispatch`를 수신 대상(`ANALYTICS_ANALYSIS_ONLY_SOURCES` 등)과 금액 기준 확인 규칙(`analyticsConfirmGate.ts`)에 추가해야 한다.
- ERP2-dev `sourceDedup.ts`는 로아글로벌·미용실 행을 "물류 출고"로 나누는 규칙이 있으나, 이 API는 그 행을 보내지 않는다(대표 결정). 물류 출고 자료가 필요하면 별도 결정이 필요하다.
- 판매처 정책(`TG_*` → ERP 거래처)과 `TG_OTHER` 처리는 ERP 관리자가 확정한다.
