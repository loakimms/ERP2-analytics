# NAS 승인 저장 준비 계획 (2026-12-09)

지식 검토함의 "승인"을 NAS 운영 DB에 실제로 저장하기 위한 준비 계획이다. 이 문서 작성 시점에는 코드·NAS·DB를 바꾸지 않았다(읽기 전용 확인만).

## 1. NAS 현재 상태 (읽기 전용 확인, 2026-12-09 16시대)

| 항목 | 상태 |
|---|---|
| 승인 기록 표 `review_reply_knowledge_claim_approval` | **이미 있음**, 0행. 수정·삭제·비우기 방지 트리거 2개, 인덱스 5개 정상 |
| 사용 법 근거 표(K2) `review_reply_knowledge_source_applicability` | 41행 |
| DB 계정 | `analytics` 1개(관리자 권한). 승인 전용 계정 없음 |
| API 환경 | `REQUIRE_FIREBASE_AUTH=1`, 테스트 모드 꺼짐, `ANALYTICS_ENVIRONMENT` 없음, 승인 저장 스위치 없음 |
| compose | `docker/analytics.nas.master.yml`(저장소 파일과 같아야 배포됨). 비밀값은 NAS 전용 env 파일(`env.firebase.admin.local` 방식)로만 둔다 |

## 2. 저장이 허용되는 조건 (코드에 이미 있음, 바꾸지 않음)

`review_reply_knowledge_claim_approval.write_target`: 아래가 모두 맞아야 NAS 운영 DB에 쓴다.

1. `ANALYTICS_ENVIRONMENT=NAS_OPERATIONAL`
2. 운영 승인 ID `REVIEW_KNOWLEDGE_CLAIM_APPROVAL_OPERATIONAL_APPROVAL_ID` (이 작업 승인 기록 ID)
3. Firebase 인증 강제·테스트 모드 꺼짐 (이미 충족)
4. DB 정체성 `REVIEW_KNOWLEDGE_CLAIM_APPROVAL_TARGET_DB_ID` = sha256(클러스터 식별자:DB 이름) — 로컬 DB와 URL이 같아도 NAS만 통과
5. 승인 전용 DB 계정 `REVIEW_KNOWLEDGE_CLAIM_APPROVAL_DB_URL`: 관리자 아님, 승인 표 SELECT·INSERT만(수정·삭제 불가), K2 표 SELECT
6. K2 기준값 `REVIEW_KNOWLEDGE_K2_REFERENCE_SHA256` = NAS K2 41행 지문
7. 저장 스위치 `REVIEW_KNOWLEDGE_CLAIM_APPROVAL_WRITE_ENABLED=1`

## 3. 중요한 제약: 지금 규칙으로 목록에서 저장 가능한 지식

로컬 실데이터로 기존 저장 경로의 사전 검증을 돌린 결과(읽기 전용):

| 검토함 탭 | 전체 | 기존 규칙으로 바로 저장 가능 | 상세 검토 필요 |
|---|---|---|---|
| 충돌 확인 필요 | 242 | 0 | 242 |
| 주의 표현 | 1,802 | 0 | 1,802 (그중 565건은 공식 근거·소유자 결정이 있어야 승인 가능) |
| 승인 대기 | 3,024 | 1,343 | 1,681 |
| 지식 아님 | 875 | (승인 대상 아님) | - |

- 기존 승인 계약은 지식마다 관리자가 "확인 항목"(위험 표현 확인, 전문 내용 확인)을 체크해야 저장된다. 저장 가능한 1,343건도 거의 모두 확인 항목이 있다.
- 목록 승인으로 저장하려면 "관리자가 목록에서 승인 = 그 지식의 확인 항목을 모두 확인함"으로 기록하는 방식이 필요하다(계약 변경, 사용자 결정 필요).
- 상세 검토 필요 건은 기존 상세 검토 화면에서 처리한다(목록 승인 버튼은 "상세 검토 필요"로 안내).

## 4. 단계

### 사용자 결정 (2026-12-09)

- 목록 승인 = 그 지식의 확인 항목(위험 표현·전문 내용)을 관리자가 모두 확인한 것으로 기록 (승인 기록 note에 "목록 승인" 표시, 요청 ID `inbox:` 접두어)

### A. 코드 (되돌리기 쉬움) — 2026-12-09 구현 완료

1. `/inbox/approve`를 기존 저장 경로에 연결: 지식마다 서버가 승인 내용을 만들고 같은 사전 검증·같은 표·같은 전용 계정으로 저장. 검증을 통과하지 못한 지식은 저장하지 않고 이유를 돌려준다. 요청 ID는 지식·버전·관리자 기준으로 고정해 두 번 눌러도 한 번만 저장.
2. 검토함 행에 "목록 승인 가능 / 상세 검토 필요" 표시, 승인 결과(저장 n건·상세 검토 필요 m건) 표시.
3. compose에 위 환경 변수 추가. 기본값은 모두 꺼짐·빈 값 → 값이 없으면 지금과 똑같이 저장 안 됨.
4. 배포 스크립트: NAS에 `docker/env.knowledge.approval.local`이 있으면 `--env-file`로 함께 읽음(로컬에서 올리지 않음, Firebase env와 같은 방식).
5. 시험 → 표준 재빌드·로컬 승격(로컬은 계속 저장 거부) → 커밋·푸시.

### B. NAS 운영 작업 (별도 승인 필요: 운영 DB·운영 서비스 변경)

1. NAS DB 백업(pg_dump, 목차 확인).
2. 승인 전용 계정 생성: `rrk_claim_writer`(로그인 가능, 관리자 아님). 승인 표 `SELECT, INSERT`, K2 표 `SELECT`만 부여. 비밀번호는 NAS에서 생성해 NAS 전용 env 파일에만 저장(화면·로그·저장소에 남기지 않음).
3. NAS에서 DB 정체성·K2 지문 계산 → NAS 전용 env 파일 작성(권한 600).
4. canonical/main 반영 → 표준 NAS 배포(`-VerifyOnly` 먼저).
5. 확인: `GET simple-review/inbox`의 `save.available=true`, 전용 계정 권한 검사 통과, 승인 표 0행 그대로. 시험 승인은 넣지 않음(기록은 지울 수 없음).
6. 사용자가 NAS 화면에서 첫 승인.

되돌리기: 저장 스위치를 0으로 바꾸고 API 재생성하면 즉시 저장 중단. 이미 저장된 승인 기록은 설계상 지울 수 없음(취소는 새 기록으로만).
