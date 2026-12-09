# 수자타 AI 지식사전 — UI 수정·관리자 승인 간소화 인계 (2026-12-09, Claude Code)

Cursor 대화(`45c5996f`, 11-19 ~ 12-01)와 작업 폴더를 읽기 전용으로 분석해 정리한 인계 문서다.
코드·DB·NAS는 바꾸지 않았다. 이어서 진행할 때 이 문서부터 읽는다.

## 1. 한 줄 요약

- **UI 간소화("목록에서 바로 승인")는 격리 미리보기에서 구현·Owner 검토까지 끝났고, 공식 코드(`canonical/main`)·로컬 운영·NAS에는 반영되지 않았다.**
- 11-28 00:26 Owner가 "기존 지식 사전 개선 작업 중단 → 수자타 AI 전체 재설계(V2)"를 결정하면서 UI 작업이 멈췄다.
- 재설계는 별도 파일럿(V2 → V3 → V3.2)으로 이어져 12-02 16:56 "B01 독립 평가 불합격(심각한 안전 오류 2건) → E017·E025 특별 검수"에서 멈춰 있다.

## 2. 흐름 (시간순)

| 날짜 | 단계 | 결과 |
|---|---|---|
| 11-19 | 지식 사전 메뉴 전체 분석 | 승인 저장 스위치 꺼짐, 후보마다 체크 6개 이상 → 관리자가 승인하기 어려운 구조 확인 |
| 11-21~22 | Block 1~5 (격리 Shadow) | 주제 묶음 판단 -15%, "지식 아님" 분류로 원문 검토 -80%(409→81), 고위험 오분류 192건 발견. E 충돌 검사 수정(근거 연결 시 충돌 검사 건너뛰던 문제) |
| 11-22 | Block 6 화면 개선 코드 | 정보 표시만 개선(체크·절차 그대로) |
| 11-23 | Owner A안: 체험형 미리보기 | 미리보기 DB 생성 후 다른 작업으로 중단 |
| 11-27 20:20~23:40 | 격리 미리보기 재개(7188 기존 / 7288 개선) | Block6+E 적용 → 기계 제품 대조·같은 사실 1회 클릭 → **목록 줄에서 바로 승인** → Owner 검토 반영 |
| 11-28 00:26 | Owner: 전체 아키텍처 재설계 | 기존 지식 사전 개선 중단. V2 설계서에서 기존 5,943 승인 단위·승인 화면은 "보존하되 사용 안 함" |
| 11-28~12-02 | SUJATA AI V2/V3 파일럿 | V3.1 통합 수정 PASS, GPT-6.2 교차 검증, 독립 평가 200단위 중 B01 불합격 |

## 3. UI 간소화 — 완성된 것 (격리 미리보기)

위치: `D:\dev\_investigation_runs\sujata_km_preview_20261127\new` (자체 git, 미커밋 변경 없음)

| 커밋 | 내용 |
|---|---|
| `a22a79f5` | 기준: 공식 코드 `5151b96` |
| `85e27264` | Block 6 화면 + E 충돌 검사 |
| `f152c284` | 기계 제품 대조, 같은 사실 1회 클릭 재사용, 미리보기 전용 인증 |
| `54d971a9` | 목록 줄에서 바로 승인 |
| `07f1ea0c` | Owner 검토 반영: "모두 확인" 일괄 체크 제거, 기계 검증 결과만 표시(사람 체크와 분리 저장), 엄격한 재사용 조건, 목록 제목 "자동 검증 통과 · 관리자 승인 대기", 정답표 검사 도구 |

변경 파일 12개(+2,108 / -104):
- API: `review_reply_knowledge_simple_review.py`, `review_reply_knowledge_claim_approval.py`, `review_reply_knowledge_conflict_check.py`(신규, E), `review_reply_knowledge_gold_check.py`(신규), 시험 2개
- Web: `knowledge/KnowledgeWorkflowView.tsx`·`.test.tsx`, `knowledgeApi.ts`, `knowledge.css`
- **미리보기 전용(운영 반영 금지)**: `web/src/modules/auth/AuthProvider.tsx`, `web/src/modules/auth/previewAuthClient.ts` — 시험 로그인과 빨간 "격리 미리보기" 띠

11-27 당시 검증: 서버 시험 1,714개 신규 실패 0, 지식 화면 시험 73개·typecheck 통과, 위험·충돌 지식의 잘못된 간편 승인 0건(5,943건 전수).

### 3.1 공식 코드 적용 가능성 (2026-12-09 확인)

- 위 12개 파일은 `5151b96` 이후 `canonical/main`(`5909f5a`)에서 한 번도 바뀌지 않았다.
- 인증 2개를 뺀 패치로 `git apply --check` 통과(충돌 0).
- `ERP2-analytics-agent-km-shadow`의 미커밋 E 충돌 검사(11-21)는 미리보기 `review_reply_knowledge_conflict_check.py`와 같은 파일이다(이미 포함됨).

## 4. 아직 안 된 것·막혀 있는 조건

| 항목 | 상태 |
|---|---|
| 공식 코드·로컬·NAS 반영 | 안 됨 |
| 실제 클릭 감소 효과 | 작음. 승인 대기 1,588건 평균 체크 6.86 → 6.19개(제품 체크 1,077건 자동화) |
| "간편 승인 가능" 지식 | Owner 기준 엄격 적용 시 **0건** (전부 상담 답글 근거, 1,558건은 비교할 공식 값 없음, 1,359건 제한 승인) |
| 정답표 229행 | **0행 작성**. Owner 조건: 정답표로 오류 0건 확인 전에는 기계 판정을 운영 승인에 쓰지 않음 |
| 승인 저장 스위치 `REVIEW_KNOWLEDGE_CLAIM_APPROVAL_WRITE_ENABLED` | 기본 OFF. `docker/analytics.master.yml`에 전달 항목조차 없음 → 화면을 반영해도 승인이 저장되지 않음(Owner D-6 결정대로 OFF) |
| 미리보기 실행 환경 | 컨테이너 5개는 12-06 Block I-2에서 삭제됨(Registry 예외 기록). DB 볼륨 `sujata-preview-dbdata`만 남음 |

## 5. 재설계(V2/V3) 파일럿 현재 위치

위치: `D:\dev\_investigation_runs\sujata_v2_pilot` (자체 git, 미커밋 없음, 최신 `a4880b9` 12-02 16:56)

- 평가 버전 `V3.2@53b3ef417627`, 누적 API 비용 84,538.4원, 추가 유료 API 금지.
- B01(24단위) 불합격 기록 → 다음: E017·E025 특별 검수 자료 제출 후 Owner Review → 승인 시 B02~B08.
- Phase 2 후보: `docs/phase2_backlog.md`. 결정 기록: `docs/owner_decisions.md`.

## 6. 이어서 진행할 때 선택지

1. **UI 간소화를 공식 코드에 반영(권장 후보)**: 인증 2개 제외 패치 적용 → 시험 → 표준 재빌드·로컬 승격 → 사용자가 로컬 화면 확인 → NAS 배포 별도 승인.
   - 11-28 "기존 지식 사전 개선 중단" 결정을 바꾸는 것이므로 Owner 확인이 먼저 필요하다.
   - 승인 저장 스위치가 OFF이면 화면만 바뀌고 저장은 안 된다. 스위치 ON은 운영 정책 변경(승인 필요).
2. **격리 미리보기 다시 띄우기**: 운영과 분리해 7188/7288로 다시 비교. 컨테이너가 삭제돼 다시 만들어야 하고 DB 복사본(약 4GB) 준비가 필요하다.
3. **재설계 파일럿 계속**: E017·E025 특별 검수 → B02~B08.

## 7. 근거 위치

- Cursor 대화 원본: `%USERPROFILE%\.cursor\projects\d-dev-ERP2-analytics\agent-transcripts\45c5996f-429f-47d3-821e-727900ca98a4\` (사용자 메시지 3812 현황 분석, 3963 목록 승인 요청, 3989 Owner Review, 4009 재설계 결정, 5300 일시 중단)
- Registry: `governance/RESOURCE_REGISTRY.json` → `"block": "Sujata AI knowledge dictionary"` (`SEPARATE_BLOCK_PROTECTED`)
- V2 설계서: `D:\dev\_investigation_runs\sujata_v2_phase0_20261128\SUJATA_AI_V2_PHASE0_설계서.md`
