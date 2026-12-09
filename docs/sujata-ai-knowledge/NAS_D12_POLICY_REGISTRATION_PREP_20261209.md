# D12 대표 결정 NAS 등록 준비 (2026-12-09)

사용자 지시: "D12 등록 준비" (집, NAS 미연결 상태에서 준비만 함)

## 1. 등록할 내용 (이미 준비됨)

- 질문: D12 "레드 → 브라운 간격 '당일 또는 다음날'"
- 대표 결정(2026-10-25): "레드 후 브라운은 당일에도 되고 다음날에도 된다. 레드 2시간, 브라운 2시간은 각 단계 사용 시간."
- 준비 파일: `api/review_reply_knowledge_sources/prepared_policy_decisions_v1.json` (request_id `owner-d12-20261025-human-supplement-v1`, decision `HUMAN_SUPPLEMENT`, products `HENNA`)
- 적용 예상: 연결 답글 63건 중 APPLIES 33 · EXCEPTION 29 · 제품 범위 밖 1
- 제외 범위(대표 결정 원문): 다른 간격 승인 아님, 과거 D12 표시 문장 전체 승인 아님, 작성 주체 미확인 답글을 사람 답글로 확정하지 않음

## 2. 로컬 모의 등록 결과 (트랜잭션 후 rollback, 저장 0건)

- 준비 답안 검증 통과: `prepared_check` 이상 없음, `validate_policy_submission` 통과, 등록 후 상태 `REGISTERED`
- D12에 연결된 지식 51묶음 중 관리자 승인으로 바로 저장 가능해지는 것: 4묶음
- 나머지가 계속 막히는 주된 이유:
  - `CLAIM_APPROVAL_CONFLICTS_POLICY` / `OUTSIDE_POLICY_SCOPE` 18묶음: D12 결정이 **색상 결과와 묶인 답글을 예외(D12_EXCEPTION_COLOR)로 뺐기 때문**
  - 승인 문장 범위 초과 13묶음(모의 문장 기준, 관리자가 쓴 문장에 따라 달라짐), 조건 불명확 8묶음 등
- 사용자가 보낸 '진한갈색' 묶음(답글 228건, `au1:9a4e2581292662523c431003`)은 등록 후에도 막힌다.
  - "진한갈색으로 염색되길 원하시면…" 처럼 간격을 색상 결과 조건에 묶은 문장이라 대표 결정의 예외(`D12_EXCEPTION_COLOR`)에 해당한다.
  - 즉 대표 결정이 의도적으로 제외한 범위다. 이 묶음을 승인하려면 대표님이 "진한 갈색을 원하면 레드 후 브라운(당일·다음날)"이라는 색상 조건까지 새로 결정해야 한다(새 정책 결정, D06·D07과 같은 색상 결과 문제).

## 3. NAS 등록 절차 (사내망 연결 후, 운영 DB 쓰기라 승인 필요)

1. NAS DB 백업 (`analytics-nas-db`, pg_dump -Fc) — 경로를 기록한다.
2. K1 정책 저장 테이블 확인: `review_reply_knowledge_policy_decision` 존재 여부. 없으면 `api/k1_policy_decision_migration.py`로 생성(별도 승인, 만들기만 하고 바꾸거나 지우지 않음).
3. NAS 정책 쓰기 스위치: `docker/env.knowledge.approval.local`(NAS에만 있음)에 `REVIEW_KNOWLEDGE_POLICY_WRITE_ENABLED=1` 추가 → api 컨테이너 재생성. 등록 후 다시 0으로 돌릴지 결정.
4. 등록: `GET /reviews/reply-knowledge/policy-questions/D12/prepared-decision`(ops_admin 이상, 미리보기·검증만)으로 적용 수가 위 1절과 같은지 확인 → 받은 `payload` 그대로 `POST /reviews/reply-knowledge/policy-decisions`.
   - 현재 웹 화면에는 이 등록 버튼이 없다. 등록 버튼(미리보기 → 등록)을 화면에 붙이거나, 관리자 로그인 토큰으로 API를 한 번 호출해야 한다. 화면 버튼 쪽을 권장.
5. 확인: 같은 GET이 `registered: true`를 돌려준다. 검토함에서 D12 연결 지식의 상태 변화를 확인한다.

## 4. 판단이 필요한 점

- D12 등록만으로는 사용자가 기대한 '진한갈색' 묶음이 풀리지 않는다(2절). 등록 효과는 직접적으로 4묶음 수준.
- 색상 결과와 묶인 간격·비율 안내(D06·D07·D12 예외)를 승인하려면 대표님의 새 색상 결과 결정이 필요하다.
