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

## 6. 제외 3개 판매처의 이유 (대표 확인 2026-12-10)

- 대표 확인: "로아글로벌주식회사, R) 기타 미용실, 24(연동x)는 현재 수동 매출 내용이기 때문에 토글에서 불러올 필요가 없다."
- 즉 이 3곳은 ERP에서 수동으로 매출을 잡고 있으므로, 토글 자료까지 보내면 같은 매출이 두 번 잡힌다. 그래서 `/erp/v1` 응답에서 빼고, `channel-sales-check`에서는 `erp_excluded`(판매처별 `excluded_malls`)로 금액만 보여 준다.
- ERP2-dev `sourceDedup.ts`의 "로아글로벌·미용실 = 물류 출고" 규칙에는 이 API가 자료를 보내지 않는다. 필요하면 ERP 쪽 별도 결정.

## 7. 표시 기준 한눈에 보기 (ERP 담당자용)

| 항목 | 토글 행 값 | 뜻 |
|---|---|---|
| `source` / `parent_channel` | `togle_dispatch` / `togle` | 토글 발송내역에서 온 다른 쇼핑몰 판매 |
| `date_basis` | `order_date` | 주문일 기준 하루 묶음 |
| `amount_basis` | `togle_product_payment_amount` | 토글 "상품결제금액" 합계. 수수료·할인 정산 전, 이후 취소·반품 미반영 |
| `refund_*` / `refund_basis` | 비어 있음(null) / `NOT_COLLECTED` | 환불·취소는 수집하지 않음. 0원이 아니라 "모름" |
| `completeness_status` | `REFUND_NOT_COLLECTED` | 수집 완료 근거가 없으므로 `COMPLETE`로 표시하지 않음 |
| `usage_level` / `erp_auto_post_eligible` | `ANALYSIS_ONLY` / `false` | 자동 전표 확정 대상 아님. ERP가 확정 조건을 붙여야 함 |
| `not_eligible_reasons` | `REFUND_NOT_COLLECTED` (미분류면 `CHANNEL_NOT_CONFIRMED`, `CHANNEL_GROUP_UNCLASSIFIED` 추가) | 자동 전표가 안 되는 이유 |
| `classification_status` / `channel_group` | 대응표에 있는 쇼핑몰: `CONFIRMED` / 코드와 같음. 없는 쇼핑몰: `OTHER_CODE` / `UNCLASSIFIED` | 대응표에 없는 쇼핑몰은 `TG_OTHER`로 보내고 `channel_raw_value`·`mall_name`에 원래 이름 |
| `item_key_basis` | `togle_sent_mall_product_option` | `external_item_key` = 토글 수집 키(쇼핑몰분류·쇼핑몰·상품번호·옵션 등) |

## 8. 추가 검증 (2026-12-10, 별도 세션)

- 시험 보강: 토글 행의 `refund_basis`·`refund_quantity`·`item_key_basis`·`usage_level`·`not_eligible_reasons`, 미분류 행의 원래 이름·사유, 코드표 한글 이름(예: `TG_GMARKET` → "토글 지마켓")과 토글 코드 12개 확인을 추가. `test_sales_channel_split` 33개 OK(8회 반복 모두 통과).
- 시험 실행 주의: `ANALYTICS_TESTING=1`을 켜고 돌려야 한다. 끄면 지식 화면 미리 계산 스레드(`review_reply_knowledge_simple_review.py`의 `_warm_inbox`·`_warm_blocked`)가 시험용 메모리 DB를 동시에 써서 가끔 25~26건이 `KeyError`로 실패한다(이번 변경과 무관, 별도 수정 필요).
  - 예: `docker run --rm --network none -e ANALYTICS_TESTING=1 -v D:\dev\ERP2-analytics\api:/app -w /app --entrypoint python <api 이미지> -m unittest test_sales_channel_split`
- 로컬 API 확인(읽기 전용): 표준 로컬 API(`analytics_20261210_005719`)와, 작업 폴더 코드로 띄운 임시 ERP 전용 API(DB 읽기 전용 접속, 확인 후 삭제) 둘 다 같은 결과.

| 기간 | 전체 행 | 토글 행 | 토글 금액 | 대조 `sent` | 제외 3곳 | 대조 상태 | 제외 판매처 섞임 |
|---|---|---|---|---|---|---|---|
| 11-01~11-30 | 1,927 | 348 | 16,723,490 | 16,723,490 | 38,040,181 | 30일 모두 MATCH | 0 |
| 12-01~12-08 | 361 | 57 | 3,269,555 | 3,269,555 | 13,134,651 | 8일 모두 MATCH | 0 |

- 두 기간 모두 `TG_OTHER` 행은 없었다(대응표에 없는 쇼핑몰 판매 없음).

## 9. 카페24 '한국어 쇼핑몰' → 수자타홈페이지 묶음 (대표 결정 2026-12-10)

- 대표 지시: "카페24 '한국어 쇼핑몰'도 수자타홈페이지로 묶도록 ... ERP2-dev에 연결되는 API에 적용해줘."
- 근거 데이터(로컬 DB 읽기 전용): 토글 일일 쇼핑몰 금액 표의 2026-10월 "카페24" 4,710,140원 = 발송내역 '한국어 쇼핑몰' 2,055,300 + '카페24' 2,654,840. 쇼핑몰분류도 둘 다 `카페24`. '한국어 쇼핑몰'은 API 연동 첫 열흘(10-18~10-27)의 카페24 기본 쇼핑몰 이름이다.
- 3절의 "한국어 쇼핑몰 → `TG_OTHER`" 예시는 이 결정으로 바뀐다(아래가 현재 기준).
- 규칙: 쇼핑몰분류가 `카페24`이고 쇼핑몰이 '한국어 쇼핑몰'이면 `TG_CAFE24`(`CONFIRMED`). 다른 분류의 같은 이름은 그대로 `TG_OTHER`.
- 응답: 원래 이름은 `mall_name`·`channel_raw_value`에 남기고, 토글 행에 `seller_name` 추가(`TG_CAFE24` → "수자타홈페이지", 그 밖은 쇼핑몰 이름). `TG_CAFE24` 코드 이름은 "토글 수자타홈페이지(카페24)". `channel-codes`에 '한국어 쇼핑몰'(분류 `카페24`) → `TG_CAFE24` 행 추가.
- 로컬 모의 조회(10-15~11-14): `TG_CAFE24` = 카페24 173행 10,254,760 + 한국어 쇼핑몰 44행 2,055,300, `TG_OTHER` 0행.
- 24(연동x)는 그대로 ERP 제외(수기 매출). 연동 전 자사몰 매출은 ERP 수기 전표 쪽이다.
- Analytics 화면(채널별 매출 현황)은 바꾸지 않았다. 화면은 쇼핑몰 이름 그대로 나누므로 '카페24' 카드에는 '한국어 쇼핑몰'이 들어가지 않는다(10-18~10-31 기준 카페24 4,203,740 / 한국어 쇼핑몰 2,055,300 별도 카드). 2026-11-27~12-10 화면의 카페24 4,141,000원은 '카페24' 이름만의 값이며, 이 기간에는 '한국어 쇼핑몰' 판매가 없어 합쳐도 같다.
- 시험: `test_sales_channel_split` 33개 OK(커밋 소스 기준). 매출 관련 107개 중 기존 실패 6건 외 새 실패 없음.

### 9-1. 화면(채널별 매출 현황)도 합침 (대표 지시 2026-12-10 "화면도 합치기")

- 위 9절 마지막 줄("화면은 바꾸지 않았다")은 이 절로 바뀐다.
- `main.py` `_sales_integrated_exact_mall_key`: 쇼핑몰분류 '카페24' + '한국어 쇼핑몰' → 판매처 키 `togle:카페24|카페24`(카드 이름 '카페24'). 화면 카드·SKU 상세·일일 통계 보완이 모두 이 함수 하나를 쓴다.
- 부수 효과(이중 계산 해소): 전에는 10-18~10-24처럼 '카페24' SKU가 없는 날에 토글 일일 통계(한국어 쇼핑몰 포함 금액)로 카페24 카드를 채우면서 한국어 쇼핑몰 카드도 따로 더해, 그 몫이 두 번 잡혔다.
- 로컬 DB 대조(2026-10-01~10-31): 전 카페24 4,203,740 + 한국어 쇼핑몰 2,055,300 = 6,259,040 → 후 카페24 4,710,140(토글 일일 통계 10월 '카페24'와 같음). 전체 합계 1,548,900 감소. 11-27~12-10 카페24 4,141,000 변동 없음.
- 시험: `test_sales_integrated_dashboard` 2개 PASS(새 시험: 카드 합침, 일일 통계 대체, 다른 분류의 같은 이름은 분리 유지).
