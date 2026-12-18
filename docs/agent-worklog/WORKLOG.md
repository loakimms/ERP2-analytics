# 에이전트 작업 로그 (Cursor · Claude Code 공용)

규칙: `.cursor/rules/agent-worklog.mdc` — 작업 시작 전 최신 5개 항목을 읽고, 작업 종료 시 맨 위에 항목을 추가한다.
기존 항목은 지우거나 고치지 않는다. 300줄을 넘으면 오래된 달을 `archive/YYYY-MM.md`로 옮긴다.

<!-- 새 항목은 이 줄 아래에 추가 -->
## 2026-12-18 15:50 · Claude Code · NAS 배포 analytics_20261218_153604 + AI 보류 72건 재검증
- 사용자 승인: "NAS 배포·재검증 진행". NAS 진행 중 작업 없음(직전 재검증 22bba31c 완료 기록만)
- NAS DB 백업 `backups/analytics_nas_db_pre_153604_deploy_20261218_153742.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main → 2b11c4e. VerifyOnly PASS(150721 → 153604 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261218_153604__20261218_154303.json`. FULL MATCH(CODE 3ab02d22)
- 재검증(작업 6b9ef6f062988643, NAS api 컨테이너에서 단계 함수 직접 실행): 72건 → 통과 17건, 보류 55건. 자동 승인·게시 없음
  - 오늘 누적: 처음 보류 155건 → 통과 100건, 보류 55건
  - 규칙 검사만으로 보류 23건 → 11건. 안전·효능 코드는 0건. 남은 11건은 감정 오판·비교 표현·성분 단정·구매 권유·재구매 과강조 각 1~4건
  - 모델 보류 44건: 옵션명·속성만 있는 리뷰에 사용 경험을 지어낸 답글(OFF_TOPIC 27), 가이드 밖 사용법 동조(USAGE_CONFLICT 8) 등. 답글 재생성 또는 수동 수정 대상

## 2026-12-18 15:40 · Claude Code · 게시 검사 오판 추가 수정(가려짐·염려·완화·알레르기 이력) (로컬 완료, NAS 대기)
- 사용자 요청: "이어서 고쳐줘". 재검증 뒤에도 안전·효능 규칙으로 남은 14건 원인 분석
- 고친 판정(`review_reply_publish_gate.py`, `review_reply_generation_v3.py`):
  - "새치가 잘 가려집니다/가려졌습니다"는 가림(가려움 아님), "따가울까 가려울까 하는 염려가 사라져서"는 걱정, "가려움증에 도움·나아졌어요"는 완화, "트러블이 잘 나는 편은 아닌", "유분이 많은 제품은 …"은 다른 제품 이야기, 오타 "디른데품" 인식
  - 알레르기 체질 고객이 이미 써 보고 만족을 말하면 UNDECIDED가 아님. 단 반응이 실제로 있었던 표현(나타나·고생·피부과·진물·"있기는 한데 어쩔 수 없") 또는 증상 단어를 체질로 읽은 경우는 그대로 보류
  - 고객 말 재진술 인식: "느껴주셔서·나눠주셔서·남겨주셔서·하셨다고", 띄어쓰기 차이("두피건강"/"두피 건강")
- NAS 영향(읽기 전용, 리뷰 12,642건·초안 5,751건): 반응 판정 29건이 느슨한 쪽으로만 바뀜, 필수 안전 차단 24건 해제. 처음 비교에서 실제 반응 리뷰 5건이 풀리는 것을 발견해 조건을 좁히고 회귀 테스트로 고정("이번엔 자극있어서 가려웠고…", "가렵다 사라지고있어요", "알러지가 일주일뒤에 나타나…" 등)
- 남은 14건 중 12건 해제 예상. 5114785841("따가움은 샴푸하면 완화")은 실제 따가움이라 보류 유지, 5110141758은 감정 오판 규칙으로 별도 보류
- 커밋 `1eb6dfe`, 로컬 `analytics_20261218_153604` 승격. 레지스트리 current 153604 / previous 150721
- 테스트: publish_gate 23, generation_v3 192, safety_gate 10 통과, drafts 기존 백필 오류 3건 그대로
- 남은 일: NAS 배포 승인 후 다시 AI 재검증

## 2026-12-18 15:45 · Claude Code · NAS 배포 analytics_20261218_150721 + AI 보류 155건 재검증
- 사용자 승인: "NAS 배포·재검증 진행". NAS 진행 중 작업 없음 확인(14:50 게시 18건 완료 기록만 있음)
- NAS DB 백업 `backups/analytics_nas_db_pre_150721_deploy_20261218_151634.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main → 51768c4. VerifyOnly PASS(143932 → 150721 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261218_150721__20261218_152241.json`. FULL MATCH(CODE 4bcafc95)
- 재검증: NAS api 컨테이너 안에서 `ai_recheck` 단계 함수를 직접 실행(작업 22bba31c57b5874e). 화면 API는 로그인 토큰이 필요해 401로 실행되지 않았음(변경 없음)
  - 대상 155건(분석 시점 142건 + 이후 새 보류 13건) → 통과 83건, 보류 72건. 자동 승인·게시는 하지 않음(재검증은 판정 기록만 추가)
  - 남은 보류 72건: 옵션명·속성만 있는 리뷰에 경험을 지어낸 답글 등 모델 보류 약 49건, 규칙 검사 보류 23건
  - 규칙 보류 중 아직 오판으로 보이는 것: "알러지가 심한 편인데 이거 쓰니까 알러지가 없어요", "알레르기 체질인 나에게는 만족", "디른데품은 머리가려웠어요" 등 SAFETY_GUIDANCE_MISSING 약 9건(게시 검사가 UNDECIDED로 봄)

## 2026-12-18 15:10 · Claude Code · AI 검증 보류 142건 판단 기준 수정·자동 게시 시 리뷰관리 화면 자동 열기 (로컬 완료, NAS 대기)
- 사용자 요청: AI 보류/불가 142건 재분석·재분류, 잘못된 판단 기준 수정, 자동 게시 때 CDP에서 리뷰관리 화면 열기
- 분석(NAS 읽기 전용): 142건 모두 HOLD. 모델은 통과인데 규칙 검사만으로 보류 101건, 모델 보류 41건. 규칙 코드: SAFETY_GUIDANCE_MISSING 49, POLICY_REPURCHASE_OVEREMPHASIS 36, UNVERIFIED_EFFICACY 14 등
- 고친 기준:
  - `rule_gate_hold`: SAFETY_GUIDANCE_MISSING·UNVERIFIED_EFFICACY는 최종 게시 검사(`review_reply_publish_gate.assess`)가 문맥상 통과시키면 보류하지 않음
  - 재구매 과강조: 고객이 직접 말한 장기 사용("10년동안", "두달에 한번씩", "이제품만", "정기 배송" 등) 인식 추가, 그 뒤의 감사·다짐 문장("보답하겠습니다")은 판매자 권유로 세지 않음. "앞으로도 꾸준히 이용 부탁드립니다"는 압박으로 새로 잡음
  - 게시 검사: "염색약 알러지가 심한데 천연헤나…", "알레르기"(기) 표기를 타사 염색약 이력으로 인식. NAS 리뷰 12,642건 중 18건 판정이 느슨한 쪽으로만 바뀜
  - AI 검수 지침: "덜 가렵다" 같은 비교 완화, 졸림·냄새 같은 사용감, 고객의 선택 이유를 되받는 문장은 보류 사유가 아님을 추가
- 모의 결과(142건, 규칙 부분만): 규칙만으로 보류된 101건 중 79건 통과 예상, 22건 보류 유지. 모델 보류 41건은 재검증해야 결과를 알 수 있음
- 자동 게시: 시작 전 준비 점검에서 리뷰관리 탭이 없으면 새 탭으로 열고 그 탭을 남겨 둠. 로그인 화면이면 `seller_center_login_required`
- 커밋 `dcc5bb2`, 로컬 `analytics_20261218_150721` 승격. 레지스트리 current 150721 / previous 143932
- 테스트: generation_v3 192, publish_gate 21, safety_gate 10, drafts 107(기존 백필 오류 3건 그대로) 통과
- 남은 일: NAS 배포 승인 후 142건 AI 재검증(`ai_recheck`)으로 재분류


## 2026-12-18 14:48 · Claude Code · NAS 배포 analytics_20261218_143932 (판매자센터 준비 점검 사유 표시)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업·최근 1시간 게시 없음 확인(14:35 거절 기록만 있음)
- NAS DB 백업 `backups/analytics_nas_db_pre_143932_deploy_20261218_144123.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main 55cff80 → 1904e3e. VerifyOnly PASS(142639 → 143932 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261218_143932__20261218_144708.json`. FULL MATCH(CODE 8083d1ac)
- 오늘 18건 게시는 사용자가 실행

## 2026-12-18 14:42 · Claude Code · 게시 시작 거절 사유 "RuntimeError" → 실제 사유 표시 (로컬 완료, NAS 대기)
- 사용자 화면: 14:35 게시 시작 → "판매자센터 리뷰 관리 화면을 사용할 수 없습니다. (사유: RuntimeError)"
- 원인: 당시 .28 Chrome에 리뷰 관리 탭 없이 커머스 로그인 탭만 있었음(seller_review_page_not_open). `_review_reply_seller_center_ready`가 Playwright 작업 스레드가 감싼 RuntimeError의 메시지를 버리고 클래스 이름만 반환
- 이후 .28 로그인 완료 확인: 로그인 탭이 리뷰 관리 화면으로 바뀜, NAS 기준 준비 점검 ready=True(읽기 전용)
- 수정: 알려진 사유 코드(seller_review_page_not_open 등) 또는 메시지를 사유로 남김. 리뷰 탭 없이 커머스/네이버 로그인 탭만 있으면 `seller_center_login_required` → "판매자센터 로그인이 필요합니다" 안내
- 시험 generation_v3 189건 OK(1회 전체 통과, 공유 테스트 DB로 병렬 AI 검증 테스트가 가끔 21≠20), drafts 기존 3건 실패 그대로. 커밋 e108ea4(푸시). 로컬 analytics_20261218_143932 VERIFY PASS

## 2026-12-18 14:35 · Claude Code · NAS 배포 analytics_20261218_142639 (시작 거절 기록·'그냥 염색약' 비교 검수)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업 없음 확인
- NAS DB 백업 `backups/analytics_nas_db_pre_142639_deploy_20261218_142804.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main d7edecd → 55cff80. VerifyOnly PASS(174206 → 142639 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261218_142639__20261218_143338.json`. FULL MATCH(CODE e02fbeae)
- 오늘 18건 게시 가능 판정 확인(읽기 전용). 게시는 사용자가 .28 로그인·리뷰 관리 화면 연 뒤 실행

## 2026-12-18 14:28 · Claude Code · 오늘 18건 미게시 분석 + 시작 거절 기록·'그냥 염색약' 비교 검수 보완 (로컬 완료, NAS 대기)
- 분석(읽기 전용): 06:13 수집 20건 → 일일 자동화 초안 18건, 자동 승인 14건(AI PASS), 관리자 확인 4건(사용자가 14:04~14:05 수동 승인). 일일 자동화 설정 `auto_post=false`라 자동 게시 없음(자동 게시를 켜도 그 실행에서 자동 승인된 건만 대상). 14:06 게시 시작 요청은 작업 기록 없이 거절(사유 미저장). 당시 .28 Chrome의 리뷰 관리 탭이 응답 없음 상태, 커머스 로그인 탭도 열려 있었음
- 점검 중 부수 효과: NAS 기준 준비 상태 점검(`_review_reply_bulk_stage_cdp_preflight`)이 .28의 응답 없는 리뷰 관리 탭 1개를 닫음(시작 때마다 하는 정리 동작)
- 18건 중 5130155136 "그냥 염색 약은 두피가 따끔거리는데 요건 좋아요"는 안전 검사가 현재 반응으로 오판
- 수정: (1) `review_reply_publish_gate` "그냥/보통 염색약은·쓰면·하면" 주제는 다른 제품(`_PLAIN_DYE_TOPIC_RE`). "그냥 염색했는데 따끔", "그냥 염색약처럼 따가워요"는 그대로 막힘 (2) `/reviews/reply-bulk-stage/start`가 CDP 연결 실패·리뷰 관리 화면 미준비로 거절하면 FAILED 작업 기록을 남김(`_record_review_reply_bulk_stage_refusal`)
- NAS 리뷰 12,642건 판정 비교: 1건(5130155136)만 바뀜
- 시험 publish_gate 20건·generation_v3 188건 OK, drafts 기존 3건 실패 그대로. 커밋 5f5891a(푸시). 로컬 analytics_20261218_142639 VERIFY PASS
- 남은 일: NAS 배포(승인 필요), .28 로그인·리뷰 관리 화면 열기 후 게시 실행(사용자), 자동 게시 설정은 대표 판단

## 2026-12-17 17:50 · Claude Code · NAS 배포 analytics_20261217_174206 (타사 염색약 알레르기 검수 수정)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업 없음 확인
- NAS DB 백업 `backups/analytics_nas_db_pre_174206_deploy_20261217_174403.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main a000f6d → d7edecd. VerifyOnly PASS(172847 → 174206 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261217_174206__20261217_174926.json`. FULL MATCH(CODE 48aaa067)
- NAS에서 리뷰 5129639152 게시 가능 판정 확인(읽기 전용). 실제 게시는 사용자 몫

## 2026-12-17 17:43 · Claude Code · 안전 검사: 타사 염색약 알레르기 → 헤나 사용 리뷰는 반응 체질 보류에서 제외 (로컬 완료, NAS 대기)
- 사용자 지적: 리뷰 5129639152 "염새약에 알러지 있어서 천연 헤나염색하는데 만족"은 타사 일반 염색약 알레르기이지 우리 제품 반응이 아님
- 원인: `review_reply_publish_gate` 가 "알러지 있어서"를 반응 체질(DISPOSITION)로, 장기 사용 표현이 없어 UNDECIDED로 보고 사용 중단·문의 안내를 필수로 요구
- 수정: 헤나·수자타·천연으로 지칭되지 않은 염색약(오타 "염새약" 포함)에 대한 알레르기·민감 + 그 때문에 헤나·천연 염색·수자타로 왔다는 문장 → 다른 제품 반응(`_allergy_to_other_dye`). 답글이 "천연이라 안전" 같은 단정을 하면 여전히 막힘
- 그대로 막히는 예(테스트): "염색약에 알러지 있는데 써봤어요", "수자타 염색약에 알러지 있어서…", "알러지 체질이라… 처음 써봐요", "이 염색약 쓰고 알러지 올라왔어요"
- NAS 리뷰 12,624건 판정 비교(읽기 전용): 5건만 바뀜, 모두 "일반 염색약 알레르기 → 수자타/천연 헤나 사용" 리뷰(4897555388, 4953587613, 4968753795, 5122812420, 5129639152)
- 시험 publish_gate 19건·generation_v3 188건 OK. 커밋 2ee1a3b(푸시). 로컬 analytics_20261217_174206 VERIFY PASS

## 2026-12-17 17:37 · Claude Code · NAS 배포 analytics_20261217_172847 (일괄 게시 건너뜀 사유 표시)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업 없음 확인
- NAS DB 백업 `backups/analytics_nas_db_pre_172847_deploy_20261217_173041.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main 1fa5e70 → a000f6d. VerifyOnly PASS(140007 → 172847 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261217_172847__20261217_173610.json`. FULL MATCH(CODE 76192e5e). NAS API에 건너뜀 사유 코드 반영 확인
- 남은 일: 리뷰 5129639152 답글에 "이상 시 사용 중단·문의" 문장 추가·재승인은 사용자 몫

## 2026-12-17 17:30 · Claude Code · 승인 1건 미게시 원인 확인 + 건너뜀 사유 표시 (로컬 완료, NAS 대기)
- NAS 일괄 게시 결과: 오늘 1,238건 실제 게시(분당 약 9건, 모두 저장 답글 = 초안 본문). 게시 완료 누계 1,840
- 사용자 보고 "승인완료 1건은 자동 게시해도 안 됨": 리뷰 5129639152(12-16, 4점, "염색약에 알러지 있어서 천연 헤나염색하는데 만족"). 필수 안전 검사 `SAFETY_GUIDANCE_MISSING`(사유 `reaction_prone_customer_without_established_use`)로 게시 대상에서 빠짐 → 작업은 "완료, 건너뜀 1"만 표시되고 이유가 안 보였음
- 초안에 패치 테스트 안내는 있으나 "이상 시 사용 중단·문의" 안내가 없음. 해당 문장을 넣으면 검사 통과 확인(로컬 판정). NAS 초안 본문은 바꾸지 않음(사용자가 화면에서 수정·재승인)
- 수정(`api/main.py`): 일괄 게시가 건너뛴 이유를 작업 결과 문구에 "게시하지 않은 건: 필수 안전 검사 미통과(답글 본문을 고친 뒤 다시 승인하세요) 1건" 형태로 표시(`_review_reply_submit_skip_reason`)
- 시험 `test_review_reply_generation_v3` 188건 OK(새 테스트 1건). 커밋 a3b7922(푸시). 로컬 analytics_20261217_172847 VERIFY PASS

## 2026-12-17 14:55 · Claude Code · NAS 답글 자동 게시 1건 실제 확인 (새 리뷰 화면)
- 사용자가 NAS에서 1건 자동 게시: 리뷰 5129910731(12-17, 5점)
- 판매자센터 API: hasComment=true, 답글 작성 14:49:32(KST), 상태 NORMAL. NAS: published_at 14:49:34, naver_review_reply_raw 148자 저장. 게시 완료 602 → 603. 상세 창 닫힘
- 판매자센터 등록 → NAS 기록 1.8초 → API 재조회(6초 뒤)가 아니라 등록 확인 팝업/알림을 바로 인식해 성공 처리된 것으로 판단(어떤 문구였는지는 저장되지 않음)
- 남은 일: 나머지 승인 건 일괄 게시는 사용자 판단. 답글 본문 보강(backfill)·판매자센터 재확인(seller_recheck)은 예전 화면 코드라 새 화면 동작 미확인

## 2026-12-17 14:14 · Claude Code · NAS 배포 analytics_20261217_140007 (답글 자동 게시 새 리뷰 화면 대응)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업 없음 확인
- NAS DB 백업 `backups/analytics_nas_db_pre_140007_deploy_20261217_140309.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main e4d54aa → 1fa5e70. VerifyOnly PASS(133832 → 140007 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261217_140007__20261217_141322.json`. FULL MATCH(CODE 453a89af). NAS API에 새 화면 검색 코드 반영 확인
- 남은 일: 사용자가 NAS에서 1건 게시해 등록 확인 단계 확인

## 2026-12-17 14:02 · Claude Code · 답글 자동 게시: 판매자센터 새(React) 리뷰 화면 대응 (로컬 완료, NAS 대기)
- 원인: 리뷰 관리 화면이 `/contents/review/search` React 화면으로 바뀌어 `form[name="vm.searchForm"]`(Angular)가 없음 → 리뷰 번호 검색·행 열기가 매번 실패(NAS 13:49 작업 22건 실패 후 사용자 중지). 판매자센터 검색 API(`/api/v3/contents/reviews/search`)는 그대로 동작
- 새 화면 구조(이 PC Chrome에서 확인): 상세검색 콤보(기본 리뷰글번호)+textarea, 폼 밖 "검색" 버튼, ag-grid 행의 `col-id`(id, hasComment, reviewContent 링크), 상세 창 `.mst-modal-content`("리뷰 상세보기", 판매자답글 textarea, "0 / 1000", "답글 등록"/"닫기"; 답글 있으면 "답글 수정/삭제"). 리뷰 번호 검색은 날짜 범위와 무관
- 수정(`api/main.py`): 새 화면 검색(`SELLER_CENTER_NEW_LAYOUT_SEARCH_JS`, 없으면 기존 Angular 경로), 행을 `col-id="id"`로 찾고 `hasComment=Y`면 기존 답글 처리, 상세 창은 보이는 "리뷰상세보기" 창 우선, 등록 확인은 사전 확인창·토스트 인식 + 팝업 미감지 시 판매자센터 API 재조회로 판정(`_await_review_reply_submit_result`, 총 30초 유지)
- 실제 화면 시험(이 PC Chrome, 등록 버튼 미클릭): 미게시 리뷰 5129910731 → 답글여부 확인·검색·상세 열기 2.5초·입력/글자 수 반영·지우고 닫기 OK
- 주의(내 시험 실수): 시험 스크립트가 이미 답글이 있는 리뷰 4778640876·5091848748의 답글 칸에 시험 문구를 넣었다 지움(수정·등록 버튼 미클릭). 판매자센터 API의 답글 작성 시각과 본문(626자·129자)이 그대로임을 확인. 실제 게시 흐름은 답글 여부를 먼저 확인해 입력하지 않음
- 참고: 4778640876은 DB에서 승인·미게시지만 판매자센터엔 답글이 이미 있음(게시 시 기존 답글 동기화로 처리됨)
- 시험: `test_review_reply_generation_v3` 187건 OK(2회), 확인 대기시간 테스트는 분할 구조에 맞게 수정(기존 단언 주석 보존). `test_review_reply_drafts` 기존 3건 실패만(정상 실행 시). 테스트 DB 동시 사용으로 가끔 무더기 일시 오류
- 커밋 5359f66(푸시). 로컬 analytics_20261217_140007(변경 3개, VERIFY PASS)
- 남은 일: 실제 등록 후 확인 팝업 모양은 미확인 → NAS 배포 후 사용자가 1건만 게시해 확인. 리뷰 답글 본문 보강(backfill)·판매자센터 재확인(seller_recheck)도 예전 화면 코드(`vm.searchForm`, `SELLER_CENTER_DETAIL_OPEN_JS`)를 써서 새 화면에서 동작 여부 미확인

## 2026-12-17 13:46 · Claude Code · NAS 배포 analytics_20261217_133832 (자동 게시: 리뷰 화면 없으면 시작 안 함·첫 실패에서 중단)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업 없음 확인
- NAS DB 백업 `backups/analytics_nas_db_pre_133832_deploy_20261217_133959.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main 309cba2 → e4d54aa. VerifyOnly PASS(131625 → 133832 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261217_133832__20261217_134527.json`. FULL MATCH(CODE f8442f18)
- 남은 일: .28 PC 수집용 Chrome 판매자센터 로그인(사용자) 후 자동 게시 재실행

## 2026-12-17 13:40 · Claude Code · 일괄 자동 게시: 리뷰 화면 없으면 시작 안 함·첫 실패에서 중단 (로컬 완료, NAS 대기)
- 사용자 지시: "네, 고쳐줘"(리뷰 화면 없을 때 첫 건에서 멈추고 안내)
- `api/main.py`: 게시 시작 시 기존 `_review_reply_seller_center_ready()`로 리뷰 관리 화면을 한 번 확인, 없으면 작업을 만들지 않고 FAILED 안내("수집용 Chrome에서 판매자센터에 로그인하고 리뷰 관리 화면을 연 뒤 다시 실행"). 실행 중 `seller_review_page_not_open`·호스트 Chrome 없음 계열 실패가 나면 남은 건은 시도하지 않고 중단(처리 건수·남은 건수 안내). 초안 상태는 그대로
- 시험: 새 시험 2건 포함 `test_review_reply_generation_v3` 185건 OK(2회). `test_review_reply_drafts` 기존 3건 실패는 배포 코드와 동일. 같은 테스트 DB를 동시에 쓰는 실행이 있어 가끔 무더기 일시 오류가 남(재실행 시 정상)
- 커밋 f30efd9(푸시). 로컬 analytics_20261217_133832(변경 3개, VERIFY PASS). 로컬 실제 게시 시험은 하지 않음(이 PC Chrome에 리뷰 화면이 열려 있어 실제 게시될 수 있음)
- 남은 일: NAS 배포(승인 필요). .28 PC 판매자센터 로그인(사용자)

## 2026-12-17 13:35 · Claude Code · NAS 자동 게시 재실행 실패(리뷰 화면 없음·로그인 만료) 조사
- NAS 게시 작업 2건(13:04, 13:27) 모두 1237건 실패: `503: seller_review_page_not_open`. 게시 경로는 Chrome에 이미 열린 리뷰 관리 탭만 쓰는데(`_require_existing_seller_review_page`), .28 Chrome의 탭이 모두 닫혀 있었음. 초안은 approved 그대로(상태 변화 없음)
- 작업 종료 후 .28 Chrome에 리뷰 관리 화면을 열었더니 네이버 커머스 로그인 화면으로 이동(로그인 만료). 로그인은 사용자가 .28 PC에서 직접 해야 함
- 개선 후보(미적용): 리뷰 화면이 없으면 작업을 첫 건에서 멈추고 안내, 또는 자동으로 리뷰 화면을 열기

## 2026-12-17 13:26 · Claude Code · NAS 배포 analytics_20261217_131625 (CDP 연결 전 멈춘 탭 정리)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업 없음 확인
- NAS DB 백업 `backups/analytics_nas_db_pre_131625_deploy_20261217_131809.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main f8bce89 → 309cba2. VerifyOnly PASS(090101 → 131625 FORWARD) 후 배포, 기록 `releases/_nas_deploys/analytics_20261217_131625__20261217_132454.json`. FULL MATCH(CODE e50aefb8). NAS API 컨테이너에 `_cdp_close_unresponsive_pages` 반영 확인
- 이제 NAS 자동 게시·CDP 작업은 연결 직전에 응답 없는 탭을 닫고 연결함. 자동 게시 재실행은 사용자가 화면에서 진행(외부 게시)

## 2026-12-17 13:20 · Claude Code · NAS 승인 답글 자동 게시 CDP 연결 실패 원인·보완 (로컬 완료, NAS 대기)
- 증상: NAS 리뷰 관리 "승인 답글 자동 게시" → `cdp_playwright_connect_failed:TimeoutError; url=http://192.168.0.28:9223`
- 원인: 192.168.0.28 PC 수집용 Chrome의 스마트스토어 리뷰 탭 1개가 응답 없음(경고창 없음, 활성화 명령에도 무응답). Playwright `connect_over_cdp`는 모든 탭이 응답할 때까지 기다리므로 시간 초과. HTTP·웹소켓 연결 자체는 정상. 에이전트 리뷰 스크립트에는 동기 무한 반복 없음(원인 탭이 멈춘 이유는 미확인)
- 조치: 멈춘 탭을 닫으려 했으나 이미 탭이 모두 닫혀 있었음(사용자 쪽). 이후 연결 0.15초 OK
- 보완(`api/main.py`): `_cdp_close_unresponsive_pages()` 추가. Playwright 연결 직전(`_ensure_pw_context`, 게시 전 사전 검사)에 탭마다 `Runtime.evaluate`·`Page.enable`로 응답을 확인하고 둘 다 무응답인 탭만 닫음. 경고창이 뜬 탭은 남김. 사전 검사 결과에 `closed_unresponsive_pages` 추가
- 시험: 새 시험 2건 포함 `test_review_reply_generation_v3` 183건 OK. 리뷰·CDP 관련 모듈의 나머지 실패는 배포 이미지 코드에서도 동일(기존 실패)
- 커밋 50cda2a(푸시). 로컬 analytics_20261217_131625(DryRun 변경 2개, VERIFY PASS 승격). 에이전트 변경 없음
- 남은 일: NAS 배포(승인 필요). 지금은 탭이 정리돼 있어 NAS에서 자동 게시를 다시 실행하면 연결됨

## 2026-12-17 09:15 · Claude Code · NAS 배포 analytics_20261217_090101 (Host Agent 판매자센터 화면 변경 대응)
- 사용자 승인: "NAS 배포 진행". NAS 진행 중 작업 없음 확인
- NAS DB 백업 `backups/analytics_nas_db_pre_090101_deploy_20261217_090542.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main 7df42ef → f8bce89. VerifyOnly PASS 후 배포, 기록 `releases/_nas_deploys/analytics_20261217_090101__20261217_091153.json`. FULL MATCH(CODE 77fed7aa)
- 이제 NAS 서버가 새 Agent(2026.12.17-seller-center-layout/20261217-0930)의 방문 경로·매출·자동 게시 작업을 허용
- NAS 빠진 날짜 재수집(방문 경로 12-16, 리뷰 12-16~17): NAS API는 로그인 토큰이 필요하고, 서버 안에서 직접 실행하는 방식은 도구 권한에서 막혀 미실행. 수집 설정 화면에서 수동 실행하거나 다음 일정(리뷰 05:30, 방문 경로 07:30, 미완료 재시도)에서 채워짐
- 추가(사용자 명령 허용 후): NAS 서버 안에서 수동 수집 등록(이 PC Agent 버전 정보 전달, 실제 작업 수령은 서버가 다시 확인). 방문 경로 12-16 SUCCESS 26행, 리뷰 12-16~17 SUCCESS 26행

## 2026-12-17 09:20 · Claude Code · Host Agent 2026.12.17-seller-center-layout (리뷰·방문 경로 수집 복구, 로컬)
- 수정(`tools/host-agent.ps1`): 방문 경로는 iframe이 없으면 본문에서 "방문 리포트"와 날짜 입력칸을 찾음. 리뷰는 내용 없는 iframe을 후보에서 제외. 기존 조건은 주석으로 보존
- 새 탭에서 수정된 수집 스크립트 전체 실행: 리뷰(날짜 선택→검색→엑셀 다운로드), 방문 경로(직접선택→건수/경로→조회→엑셀만들기→다운로드) 모두 성공. 시험 파일은 scratchpad로 옮김
- 릴리스: 버전 2026.12.17-seller-center-layout / 20261217-0930. 서버 허용표(`COLLECTOR_AGENT_RELEASE_CAPABILITIES`), `hostAgentRelease.ts`, 설치본 재포함. 메뉴 동기화 시험의 "더 최신 Agent" 값 20261218-0100으로 갱신
- 시험: tsc OK, 메뉴 동기화 화면 13/13. 기존 실패(배포 이미지에서도 동일): `hostAgentRelease.test` 목록 1건, `test_menu_sync_visit_path_compat` 2건, `test_togle_no_data_recheck` 1건
- 커밋 bfb5e4b(푸시). 로컬 analytics_20261217_090101. 이 PC 에이전트 표준 업데이트 완료(20261208-1500 → 20261217-0930)
- 로컬 재수집: 방문 경로 12-16 SUCCESS 26행, 리뷰 12-16~17 SUCCESS 25행
- 남은 일: NAS 서버는 새 에이전트 버전을 모름 → NAS에서 방문 경로·쿠팡/토글 매출·리뷰 자동 게시가 "지원하지 않는 Agent"로 건너뜀. NAS 배포 필요(승인 대기)

## 2026-12-17 09:10 · Claude Code · 자동 수집 실패 원인 조사(리뷰 수집·방문 경로, 읽기 전용)
- 실패 항목: NAS `reviews_collect`(12-17 05:30부터 `review_page_not_ready`), `store_visit_path`(12-17 07:30부터 `visit_page_not_ready`). 로컬은 `store_visit_path`만 같은 오류로 실패(로컬 `reviews_collect`는 12-08 이후 실행 기록 없음). 나머지 22개 일정은 성공
- 원인: 12-16~12-17 사이 네이버 판매자센터 화면 구조 변경. `#/review/search` → `/contents/review/search`, 방문 리포트는 액자(iframe) 없이 본문에 직접 표시(본문에 date-picker-input 4개)
  - 방문 경로: `getDoc()`가 `iframe#mg-iframe` 등에서만 내용을 찾고, 액자가 없으면 실패 처리(`doc === document` 조건)
  - 리뷰: 새 화면에 내용 없는 같은 주소의 빈 액자가 생김. `resolveReviewDocument()` 점수에서 액자 가산점(+800)으로 빈 액자(1800)가 본문(1600)을 이겨, 빈 텍스트로 준비 안 됨 판정. 새 탭에서 확인 단계만 실행해 재현(body_sample 빈 값)
- 수정은 하지 않음(PC 수집 에이전트 `tools/host-agent.ps1` 수정·에이전트 릴리스 필요, 사용자 판단 대기)

## 2026-12-11 17:10 · Claude Code · NAS 배포 analytics_20261211_135511 (일괄 AI 검증 병렬 처리)
- 사용자 승인: "NAS 배포 진행". 진행 중인 일괄 작업 없음 확인(재검증 04:43 UTC 종료)
- NAS DB 백업 `backups/analytics_nas_db_pre_135511_deploy_20261211_141420.dump`(105/105 표). 가이드 40b0332b 그대로
- canonical/main 7b275db → 7df42ef. VerifyOnly PASS 후 배포, 기록 `releases/_nas_deploys/analytics_20261211_135511__20261211_170932.json`
- 로컬·NAS 비교 FULL MATCH(CODE 32a6ebe5, POLICY 40b0332b, IMAGE 층 일치)

## 2026-12-11 15:20 · Claude Code · NAS 11-23 쿠팡 Wing 최신값·스마트스토어 판매처 분리 반영 완료 — ERP 확인 MATCH
- 사용자 허용("이번만 허용하고 재시도") 뒤 NAS API 컨테이너에서 실행. 백업: `backups/analytics_nas_db_pre_1123_channel_split_20261211_145218.dump`(15:00 항목)
- 쿠팡: `scripts/coupang_wing_upload_one_day.py --apply` → APPLIED. 기존 합계 17행 2,146,510 → 43행(26행은 0 옵션) 주문 71·수량 73·2,172,510, 분리 43행, 업로드 기록 1건(sha 104abdc0…, 두 표 같은 sha)
- 스마트스토어: `channel_split_backfill.py smartstore --apply`(승인 표시 OWNER_20261211_1123) → PASS. 상세 20건 저장, 분리 7행(SS_TODAY 10건, SS_ARRIVAL_GUARANTEE 10건), 기존 합계 해시 전후 같음
- 전후 비교: 11-22·11-24 기존 합계·분리 행 수·합계·행 해시 모두 같음. 바뀐 것은 11-23 행과 업로드 기록뿐
- ERP `/erp/v1/channel-sales-check` 11-22~24: 9개 모두 MATCH. 11-23 commerce 532,000 / coupang 2,172,510 / togle 453,200
- 제안(범위 밖): 호스트 에이전트가 Wing 원본 파일을 보관하지 않아 원본 재확인이 어려움 → 업로드 파일 보관 기능 검토

## 2026-12-11 15:00 · Claude Code · 11-23 쿠팡 Wing 최신값 반영 준비 — 백업 완료, 운영 DB 쓰기 명령이 도구 권한에서 거부되어 중단
- Owner 결정: 11-23 쿠팡은 Wing 최신값(Owner 화면 캡처: 주문 71, 판매량 73, 매출 2,172,510)으로 기존 합계와 판매처 분리를 같은 파일로 갱신. 스마트스토어 11-23도 함께
- 백업: NAS `/volume1/projects/ERP2-Dev/ERP2-analytics/backups/analytics_nas_db_pre_1123_channel_split_20261211_145218.dump` (pg_dump -Fc, 445,802,544 bytes, sha256 앞 16자 d7489e7c5e5f860f, TABLE DATA 105개, 대상 4개 표 포함 확인)
- 전 상태(11-22~24 합계·해시): 작업 PC 임시 폴더에 저장. 11-23 쿠팡 기존 17행 2,146,510 / sha 0e1ccc2a…, 11-22·11-24 분리 행 해시 a50cb0cf…·3b58af42…(쿠팡), 459de6f3…·026d1998…(스마트스토어)
- 추가: `scripts/coupang_wing_upload_one_day.py` — 업로드 화면(`POST /sales/import/coupang-wing`)과 같은 `apply_coupang_upload`로 하루치 기존 합계·분리 행·업로드 기록을 한 트랜잭션에 씀. 점검 모드 결과 43행, 주문 71, 수량 73, 금액 2,172,510, 환불 196,000(캡처와 일치)
- `--apply` 실행이 Claude Code 도구 권한 검사(auto mode)에서 거부됨 → 우회하지 않고 중단. 운영 DB 변경 없음. 스마트스토어 `--apply`도 실행 안 함
- 남은 실행(NAS API 컨테이너, 파일 /tmp/wing_1123_reexport.xlsx 이미 복사됨): ① `python /tmp/coupang_wing_upload_one_day.py --file /tmp/wing_1123_reexport.xlsx --name "SELLER_INSIGHTS_VENDOR_ITEM_METRICS_(0).xlsx" --date 2026-11-23 --apply` ② `CHANNEL_SPLIT_BACKFILL_APPROVAL_ID=OWNER_20261211_1123 python channel_split_backfill.py smartstore --expect-host analytics-db --date-from 2026-11-23 --date-to 2026-11-23 --apply` ③ channel-sales-check 11-22~24 확인

## 2026-12-11 14:30 · Claude Code · 11-23 쿠팡 Wing 재다운로드 점검 — 옵션 1개 수치 달라 보류 (NAS 운영 DB 변경 없음)
- Owner 결정: 쿠팡 11-23은 "Wing에서 다시 받기". Owner가 14:13에 받은 파일(sha 104abdc0…, 43행)을 NAS API 컨테이너에서 점검
- 점검 도구: `scripts/channel_split_reexport_one_day.py` 추가(기본은 점검만, `--apply` 때 `sales_channel_split.backfill_coupang_reexport_rows`로 저장. 기존 집계 표는 쓰지 않음)
- 결과 CHECK_HOLD: 0이 아닌 옵션 17개는 같은 집합이고 16개는 다섯 지표가 같음. 옵션 1개(끝자리 0871, 로켓그로스)만 주문·수량 25→26, 금액 650,000→676,000(+26,000). 파일 합계 2,172,510 vs 기존 2,146,510. 나머지 26행은 모두 0인 옵션
- 해석: 11-23 수집 뒤 Wing 쪽 값이 1건 늘어남. 재다운로드 관문(옵션 지표 전부 일치)을 통과하지 못해 저장 안 함. 백업도 받지 않음. 스마트스토어 11-23도 실행 안 함(ERP가 날짜 전체를 보류하므로 함께 처리)
- 판매방식은 파일·기존 정확 일치 행 모두 옵션마다 하나로 같음(로켓그로스·판매자배송)
- 남은 선택(Owner): ① 기존 합계 2,146,510 유지 + 판매방식만 이 파일에서 가져와 분류(11-17·20·21과 같은 NAS 값 보존 방식, 코드 허용 날짜 추가·재배포 필요) ② Wing 최신값 2,172,510으로 11-23 기존 합계를 다시 올림(업로드 경로, 코드 변경 없음, ERP 금액이 바뀜)

## 2026-12-11 14:40 · Claude Code · 11-23 판매처 분리 재계산 조사 — 쿠팡 원본 파일 없음으로 운영 DB 변경 전 중단 (NAS 읽기 전용)
- 요청(ERP 세션): NAS `sales_channel_sku_daily` 2026-11-23 commerce_orders·coupang_wing 행을 만들어 `/erp/v1/channel-sales-check` 11-23을 MATCH로
- 원인 확인: 11-23 쿠팡 업로드(2026-11-23 22:01 UTC, 파일 `SELLER_INSIGHTS_VENDOR_ITEM_METRICS_(0) (9).xlsx`, sha 0e1ccc2a…)는 판매처 분리 스키마 적용 전이라 기존 집계만 저장. 소급 경로는 11-01~22 고정(`channel_split_wing_package.EXPECTED` 387일, `channel_split_coupang_reconcile.ALLOWED` 11-16~22), 매일 경로는 11-24부터 → 11-23 누락
- NAS 현황(읽기): 기존 집계 11-23 commerce 5행 20건 532,000 / coupang 17행 2,146,510. 분리 행 0, 주문 상세 0(원본 20건). 11-22·11-24는 분리 행이 기존 집계와 합계 일치
- 스마트스토어: `channel_split_backfill.py smartstore --date-from 2026-11-23 --date-to 2026-11-23` 모의 실행 DRY_RUN_READY(상세 조회 20건, 1회 호출). 실행 시 `CHANNEL_SPLIT_BACKFILL_APPROVAL_ID` 필요
- 쿠팡: (9).xlsx가 PC(C:\Users·D:\ 전체)·NAS(/volume1, 스냅샷, 387일·7일 패키지) 어디에도 없음(호스트 에이전트는 다운로드 폴더에서 바로 올리고 보관하지 않음). 정확 일치 경로 불가
  - 참고: 11-23 쿠팡 17개 옵션은 모두 기존 EXACT_SOURCE_MATCH 행에서 판매방식이 하나로 확정됨(로켓그로스 13, 판매자배송 4). 11-22와 같은 NAS_SNAPSHOT_OPTION_CLASSIFIED 방식이면 계산 가능하나 코드상 11-22만 허용이라 Owner 결정과 코드 변경·재배포 필요
- 운영 DB 변경 없음, 백업 안 받음(변경 전 중단). 선택지: ① Wing에서 11-23 파일 재다운로드 → 재다운로드 경로(REEXPORT_METRICS_MATCH, 옵션 지표 일치 검사) ② Owner 결정으로 11-23 스냅샷 분류 허용(코드 변경·재배포). 둘 다 스마트스토어와 함께 실행

## 2026-12-11 14:00 · Claude Code · 일괄 AI 검증·재검증 병렬 처리(로컬)
- 증상(NAS): "AI 보류/불가 재검증"이 시작 후 약 2분 46초 동안 0건으로 보이고 이후에도 느림
- 측정(NAS, 저장 없음): 대상 고르기 4초, AI 검증 8건 묶음당 11~45초(대부분 검증 모델 응답 대기), DB·규칙 검사 1초 미만. 묶음을 하나씩 차례로 보내는 것이 병목. 첫 묶음 2분 46초는 기록이 없어 원인 미확정(응답 지연 또는 120초 제한 후 재요청 추정)
- 수정: ai_review·ai_recheck 단계 묶음을 `REVIEW_REPLY_AI_REVIEW_WORKERS`(기본 4)개 스레드에서 동시에 처리(스레드마다 별도 DB 세션), 첫 묶음 전 진행 문구 표시. 중지 요청 시 시작 전 묶음은 취소
- 시험: 병렬 시험 추가, 답글 관련 699 중 696 OK(기존 CDP 3건)
- 커밋 e1bbbeb(푸시). 로컬 analytics_20261211_135511. NAS 미반영

## 2026-12-11 13:10 · Claude Code · NAS 승인 완료·미게시 답글 초안 AI 재검증 (사용자 승인 "AI 재검증 진행")
- 대상: 2026-09-01~12-11 리뷰 중 답글 없고 최신 초안이 approved·미게시인 670건(10~11월 생성, 지식 사전 정리 전 승인)
- 방법: NAS api 컨테이너에서 일회성 스크립트(`/tmp/reverify_approved.py`, 기존 함수 `check_reply_quality`·`_review_reply_ai_review_many`·`_record_review_reply_ai_review`·`_apply_review_reply_draft_status_change` 사용) 실행. 현재 가이드 40b0332b 기준
- 결과: 642건 PASS → 승인 유지. 28건 → generated(검토대기)로 되돌림(규칙 검사 5, AI HOLD 23). 다시 승인하면 원상 복구 가능
- 보류 사유: 리뷰에 없는 사용 경험 지어냄(OFF_TOPIC) 15, 가이드에 없는 사용법(호호바 오일 얼굴 사용) 4, 근거 없는 제품 사실 3, 비교 2, 졸림 등 반응에 안전 안내 누락 2, 기타 5
- 게시는 하지 않음. 매일 자동 게시는 그날 새로 만든 초안만 게시하므로 이 642건은 자동 게시되지 않음

## 2026-12-11 12:40 · Claude Code · NAS 배포 analytics_20261211_105826 (일괄 초안 속도·스킵 수 + 메뉴 동기화 3건)
- 사용자 지시: 메뉴 동기화 수정이 끝나면 일괄 초안 수정과 함께 진행. 메뉴 동기화 커밋 c578fef·c79035d, 남은 미커밋 코드 없음 확인
- NAS 일괄 초안 생성이 11:52에 멈춘 것을 확인한 뒤 진행
- NAS DB 백업 `backups/analytics_nas_db_pre_105826_deploy_20261211_115632.dump`(105/105 표). 가이드는 40b0332b 그대로(교체 없음)
- canonical/main 13e8175 → 7b275db. VerifyOnly PASS 후 배포, 기록 `releases/_nas_deploys/analytics_20261211_105826__20261211_123256.json`
- 로컬·NAS 비교 FULL MATCH(CODE e9065d8e, POLICY 40b0332b, IMAGE 층 일치)
- NAS 확인(저장 없이 rollback): 일괄 생성 1회 요청(corpus 1회 읽기 + 초안 2건) 20.5초. 11-11~12-10 범위는 이미 거의 모든 리뷰에 초안이 있음(기존 초안 스킵 692)
- 매일 자동 초안·자동 승인·자동 게시 설정은 그대로(켜짐)

## 2026-12-11 11:15 · Claude Code · 메뉴 동기화 재실행(로컬 105826, 사용자 로그인 후)
- 1차: 9개 메뉴, 최근 7일(12-05~12-11) → completed, 남은 차이 0. 구매키워드 12-09(검색어/경로 8, 검색어/채널상품 15) 로컬 반영
- 비교 중 발견: 검색어/채널상품에 NAS에만 있는 CDP 수집분 479행(10-30~12-01, 33일). 2차: 판매/구매 데이터만 10-30~12-11(2구간) → 479행 추가, 정책 충돌 18건(받는 쪽 기존 묶음 유지, 남은 차이 0)
- 결과: 로컬·NAS 9,729 / 15,538행 일치. 로컬 수집 화면 구매 키워드·광고 성과(API) '완료 (NAS 동기화)'
- 키워드 월검색량은 '추가 수집 필요' 그대로: 값은 같고 updated_at만 다름. 아침 동기화로 내 상품 추적 날짜 데이터가 이미 같아 이번 실행에 내 상품 추적 묶음이 가지 않았다. 다음에 순위 데이터 차이가 생기는 동기화(보통 다음 날)부터 갱신된다

## 2026-12-11 11:10 · Claude Code · 메뉴 동기화에서 세 메뉴(구매키워드·광고 성과(API)·키워드 월검색량)가 빠져 보이던 문제 수정 (로컬)
- 원인(오늘 09:48 동기화, 기간 12-10~12-11): 세 메뉴는 동기화 대상이었고 실패한 것도 아니었다. 로컬 수집 카드에 '추가 수집 필요'가 남아 빠진 것처럼 보였다
  - 구매키워드: 데이터가 이틀 전(D-2)까지만 나오는데 시작일이 12-10이라 12-09(NAS 23행)를 비교하지 않음 → 실제 누락
  - 광고 성과(API): 12-10 데이터는 같음. 검색어 API 0건 정상 확인 기록이 NAS 수집 기록에만 있어 로컬은 12-10을 누락으로 판정 → 거짓 누락
  - 키워드 월검색량: 값은 같음(815행 해시 일치). 판정은 updated_at이 오늘인가인데, 동기화가 기존 행을 갱신하지 않음 → 거짓 누락
- 수정: ① 메뉴 동기화(빠른 비교 동기화)에 구매키워드(sales_purchase)가 있으면 시작일을 D-2까지 자동으로 넓히고 단계 안내에 표시(이어받기는 제외) ② 로컬 접속 화면에서만, 누락 날짜가 모두 오늘 메뉴 동기화 범위 안이면 '추가 수집 필요'로 보지 않음(NAS 판정은 그대로) ③ 로컬(ANALYTICS_RUNTIME_ROLE≠nas)이 받을 때만 tracked_product_manual_keyword의 월검색량·is_active·updated_at을 보낸 쪽이 더 새로울 때 갱신, 수신 기록 매핑 keyword_volumes_daily 추가. NAS는 계속 없는 행만 넣음
- 시험: 새 API 시험 4 OK, test_menu_sync_api 19·nas_operational_protection 3·summary 13·collection_groups 8 OK. visit_path_compat 2건 실패는 수정 전 코드에서도 같음(sales_channel 표 관련, 이번 변경과 무관). 오프라인 컨테이너 시험은 가끔 시작 단계 KeyError로 전부 실패해 다시 돌려 확인. 화면 vitest settings 100 OK, tsc OK
- 커밋 c578fef. 후보 analytics_20261211_105809(기준 105553 + 10파일, UNEXPECTED 0) → 로컬 analytics_20261211_105826 승격, 증거 3종 일치
- 남은 일: 메뉴 동기화 재실행(로그인 필요해 하지 못함), NAS 배포 안 함. 재실행해야 로컬에 12-09 구매키워드와 월검색량 갱신이 들어옴

## 2026-12-11 11:00 · Claude Code · 리뷰 관리 초안 일괄 생성 느림·대량 스킵 원인과 수정(로컬)
- 증상(NAS): 리뷰 관리 화면 일괄 초안 생성이 1건당 약 10~22초, 진행 메시지의 스킵 수가 계속 커짐
- 느린 원인: `/reviews/reply-drafts/generate-batch`가 지식 corpus를 미리 읽지 않아, 초안 1건마다 corpus 전체를 다시 만듦(캐시 키에 초안 수가 들어 있어 매번 무효). NAS 측정 1건 22초 중 corpus 재구성 약 19초, OpenAI 호출 약 2.7초
- 스킵 원인: 화면이 30건씩 요청을 반복하는데 매 요청이 기간 처음부터 다시 훑으므로, 같은 스킵을 요청마다 다시 더했고 방금 만든 초안도 스킵으로 셈. 실제 스킵 대상(11-11~12-10): 승인됐지만 게시 안 된 초안 238건, 11-13~11-22에 만든 생성 상태 초안 약 63건(+오늘 만든 것)
- 수정: 일괄 생성은 요청당 corpus를 한 번만 읽음(매일 자동 초안과 같은 방식), 화면 스킵 수는 마지막 응답 기준으로 이번 실행에서 만든 초안을 빼고 표시
- 시험: test_review_reply_drafts 107 중 104 OK(기존 CDP 3건), 리뷰 화면 vitest 89 OK, tsc OK
- 커밋 3f2857b(푸시). 로컬 analytics_20261211_105553. NAS 미반영

## 2026-12-11 10:40 · Claude Code · NAS 리뷰 답글 자동 진행(자동 승인·자동 게시) 사전 점검 (읽기 전용)
- NAS 설정: review_reply_daily_draft enabled=t, schedule_enabled=t 06:40, auto_approve=true, auto_post=true (사용자가 12-11 09:45에 저장)
- 스케줄러는 정확한 시각에만 실행(놓친 시각 재실행 없음). 다음 실행은 12-12 05:30 리뷰 수집 성공 직후(after_collect) 또는 06:40
- 대상: 최근 3일 리뷰 중 답글·초안 없는 것만(1회 최대 200). 11-23 이전 미답변·기존 초안 337건·시험 초안 10건은 자동 승인·게시 대상 아님
- 자동 승인: 4~5점·민감 아님·규칙 검사 PASS·검증 AI PASS만. 자동 게시는 그 실행에서 새로 승인된 초안만, PC 에이전트(2026.12.08-menu-sync-l3, review_reply_auto_post_cdp 지원)가 판매자센터 Chrome(9223)으로 게시 후 재조회 확인
- 저장 없는 모의 실행(생성·규칙·검증 AI 후 rollback, NAS DB 변경 없음): 내일 예상 대상 28건 → 게시 25, 검증 AI HOLD 1(리콜 리뷰, HV19), 3점 관리자 검토 2. 게시 예정 25건 답글 내용은 모두 지식 사전 사실(배합·순서·2시간·마요네즈 농도·젖은 머리·식물성 원료 100%) 범위
- 주의: 에이전트 경유 자동 게시는 실제 운영에서 아직 한 번도 게시하지 않음(마지막 자동 게시 10-26, 서버 CDP 방식 94건). 이 PC가 켜져 있어야 수집·게시가 진행됨

## 2026-12-10 17:58 · Claude Code · NAS 배포 analytics_20261210_173303 (대표 답글 규칙 HV19~HV21)
- 사용자 승인: "NAS 배포 진행"
- NAS DB 백업 `backups/analytics_nas_db_pre_173303_deploy_20261210_173824.dump`(105/105 표)
- NAS 가이드 a39c6f2e → 40b0332b 교체(옛 파일 `policy/official_usage_guide_v2.20261210_a39c6f2e.json` 보존)
- canonical/main 9c1f3ad → 13e8175. VerifyOnly PASS 후 배포, 기록 `releases/_nas_deploys/analytics_20261210_173303__20261210_175303.json`
- 로컬·NAS 비교 FULL MATCH(CODE ef70f2ff, POLICY 40b0332b, IMAGE 층 일치)
- 시험 초안 10번(naver_review:5124707979) NAS에서 다시 생성: 리콜 언급 없이 "불편을 드려 죄송합니다"로 작성, 코드 검사 차단·경고 없음. 상태 generated(승인·게시 안 함)
- 매일 자동 초안 생성(schedule_enabled=f), 자동 승인·게시는 그대로 꺼져 있음

## 2026-12-10 17:35 · Claude Code · 대표 답글 규칙 OPC-20261210-REPLY-RULES 반영과 로컬 재빌드
- 시험 초안 검토에서 나온 대표 결정 3줄을 원문 그대로 작성 기준 개정 기록에 남김(sha256 27c82c49…)
  - HV19: 리콜·회수·판매 중지는 답글에 언급하지 않고 "불편을 드려서 죄송합니다" 정도로 사과. 코드 검사 `RECALL_MENTION`(차단) 추가
  - HV20: "따갑거나 가렵지 않아 좋다" 같은 긍정 반응에는 안전 안내 불필요. 부정 판단이 '~거나/~고/~며'로 이어진 첫 낱말을 놓치던 문제 수정(`_SKIN_CHAIN_RE`)
  - HV21: 가이드 기준 사용법 안내는 사람 확인 불필요. `USAGE_ADVICE_NEEDS_REVIEW`는 참고 경고로 바꾸고, 브라운 단독 권유(HV15 위반)만 계속 차단. 가이드에 없는 비율은 `GUIDE_RATIO_NOT_LISTED`로 그대로 차단
- 가이드 a39c6f2e → 40b0332b(사본 `governance/guide_releases/official_usage_guide_v2/40b0332bce7cba42.json`, canonical applied.local 갱신). NAS 가이드는 a39c6f2e 그대로
- 시험: 답글 전체 693 중 690 OK(실패 3건은 기존 CDP 백필 시험), 화면 178 OK. 기존 시험 4건은 새 규칙에 맞게 고치고 옛 기대값은 주석으로 보존
- 시험 초안 10건 재점검(코드 검사): 5번·6번 차단 해제, 10번 `RECALL_MENTION` 차단
- 커밋 9c81698(푸시). 로컬 이미지 analytics_20261210_173303(후보 173257, 변경 4파일). NAS 미반영

## 2026-12-10 16:50 · Claude Code · 리뷰 답글 시험 초안 10건(NAS)과 검증 AI 기준 확인
- 배경: 대표가 12-07 일일 답글 초안 일정을 끔(답글 생성이 지식 사전을 참조하지 않았고 지식 사전이 정리되지 않았기 때문). 11-23 이후 답글 없는 리뷰 344건
- 확인: 생성과 검증 AI(단건 `_review_reply_ai_review`, 묶음 `build_ai_review_batch_messages`) 모두 `load_guide_units()` = 지식 사전 '확정 지식 92'를 씀. 검증 AI는 생성 때 고른 항목 + 해당 상품의 확정 지식 전체 + 작성 기준(HV) + 운영자 반려 규칙으로 판정. 코드 규칙 검사(`check_reply_quality`)도 같은 가이드 기준(예: 공식 비율 3:7)
- 대표 승인 "시험 초안 10건": NAS에서 최근 미답글 리뷰 10건(지식 연결 6, 낮은 평점 2, 일반 2) 초안 생성(status generated, 승인·게시 없음). 검증 AI 판정만 실행(기록 저장 없음): PASS 9, HOLD 1(★1 불만 리뷰, INTENT_REVERSAL). 코드 규칙 검사 걸림 2(SAFETY_GUIDANCE_MISSING, USAGE_ADVICE_NEEDS_REVIEW)
- 결과 원본: scratchpad `trial_drafts.json`(저장소 밖). 일일 초안 일정은 그대로 꺼짐

## 2026-12-10 16:20 · Claude Code · NAS 배포 analytics_20261210_160256 (지식 화면 재구성)
- 상태: 완료 (NAS 150033 → 160256 FORWARD, 16:12:38). 대표 승인 "NAS 배포 진행"
- 사전 확인: 최근 2시간 수집 실행 없음. NAS DB 백업 `backups/analytics_nas_db_pre_160256_deploy_20261210_160555.dump`(442,094,069B, sha256 4b78ed26…, 표 데이터 105 = 실제 표 105, 답글 지식 승인 0건)
- 가이드는 바뀌지 않음(a39c6f2e). `canonical/main` 빨리감기 7bb430c → 9c1f3ad(origin 푸시)
- `-LocalRelease -VerifyOnly` PASS → 실제 배포 exit 0, 기록 `releases\_nas_deploys\analytics_20261210_160256__20261210_161238.json`
- 비교: CODE MATCH · POLICY MATCH · IMAGE MATCH → FULL MATCH
- NAS 화면 확인(브라우저 창, 로그인 상태): 확정 지식 92(주제 9개), 보류 2, 충돌 주제 카드 7개(6개 결정됨, 교환·반품 결정 불필요, "모든 주제가 정리됐습니다"), 답글·Q&A 자료는 접힘
- 되돌리기: 이전 이미지 150033(배포 도구 복구)
## 2026-12-10 16:05 · Claude Code · 지식 화면 재구성: 확정 지식 목록·충돌 주제 결정 카드·답글 자료 접기
- 대표 지시 "다음 진행"(OPC-20261210-CONFLICTS 반영 뒤 화면 정리)
- 새 API `GET /reviews/reply-knowledge/simple-review/inbox/overview`(읽기 전용, `api/review_reply_knowledge_confirmed.py`): 답글 AI가 실제로 읽는 가이드 항목 92개를 주제 9개로 묶어 출처(공식 사용가이드/대표 결정 기록 번호)와 함께, 보류 항목 2개, 충돌 주제 7개별 묶음·근거 답글 수와 결정 기록
- 화면: 지식 관리 첫 화면을 '확정 지식'(제품별 거르기, 주제별 접기) → '충돌 주제와 결정'(7개 카드, 6개 결정됨·교환·반품 결정 불필요) → '답글·Q&A 자료(참고용, 승인 제외)'(접힘, 열 때만 불러옴) 순서로 바꿈. 제외 중에는 '지식 아님'·'막힌 지식' 탭을 숨김. 옛 첫 화면 줄은 주석으로 보존
- 실제 로컬 데이터 확인: 충돌 주제 수 31·25·86·36·15·7·4가 질문 문서와 같음
- 시험: 백엔드 inbox 29 OK(새 시험 1), 화면 91 OK(새 시험 1, 기존 2건 새 배치에 맞게 수정), tsc OK
- 커밋 89587df(푸시). 로컬 이미지 analytics_20261210_160256(후보 160244, 변경 10파일). NAS 미반영


## 2026-12-10 15:25 · Claude Code · NAS 배포 analytics_20261210_150033 + NAS 가이드 a39c6f2e 적용 (OPC-20261210-CONFLICTS)
- 상태: 완료 (NAS 133006 → 150033 FORWARD, 15:18:44). 대표 승인 "NAS 배포 진행"
- 사전 확인: 실행 중 수집 없음(최근 토글 수집 13:52 SUCCESS)
- NAS DB 백업 `backups/analytics_nas_db_pre_150033_deploy_20261210_150340.dump`(442,094,069B, sha256 92fa3ecd…, 표 데이터 105 = 실제 표 105, 답글 지식 승인 0건)
- NAS 승인 가이드 교체: `policy/official_usage_guide_v2.json` 54826cad → a39c6f2e(444). 옛 파일 `policy/official_usage_guide_v2.20261210_54826cad.json`로 보관. canonical `applied.nas` 갱신(이전 값 `previous`에 보존), 런타임 폴더 governance에 canonical 기록·가이드 사본 동기화
- `canonical/main` 빨리감기 99eacef → 7bb430c(origin 푸시). `-LocalRelease -VerifyOnly` PASS → 실제 배포 exit 0, 기록 `releases\_nas_deploys\analytics_20261210_150033__20261210_151844.json`
- 비교: CODE MATCH · POLICY MATCH · IMAGE MATCH → FULL MATCH. NAS api 안에서 가이드 a39c6f2e, 공식 비율 3:7 포함, `opc5:*` 11개 확인
- 되돌리기: 이전 이미지 133006(배포 도구 복구) + 옛 가이드 사본 54826cad로 교체
## 2026-12-10 15:05 · Claude Code · 충돌 지식 대표 결정 OPC-20261210-CONFLICTS 가이드 반영과 로컬 재빌드
- 대표 답변 Q1~Q6 원문을 가이드 새 출처 `operator_confirmed_owner_decisions_20261210_conflicts`에 그대로 기록(sha256 46b63357…). 질문·반영표: `docs/sujata-ai-knowledge/OWNER_DECISION_QUESTIONS_CONFLICT_20261210.md`
- 새 확정 항목 11개(`opc5:*`): 3:7 비율, 브라운 단독·검은머리·검정 불가 결과색, 3시간 상한, 펌 2~3주·레드 후 브라운 당일/다음 날·재염색 2~6주, 패치 테스트 48시간, 패치 테스트 제공·알레르기 미개봉 반품, 남은 반죽 냉동·실온 해동
- `opc4:storage:red-aging-time` 보류 해제(실온 1~3시간·냉장 8~12시간 권장). 허가 문서 주의사항(혼합액 밀폐 보존 금지)과 다름을 알린 뒤 대표 결정. 옛 `opc3:storage:*` 숙성·남은 반죽 항목은 보류로 남김
- 작성 기준 HV04·HV15·HV17 개정(옛 문장 archivedTexts 보존). 답글 생성: 공식 비율에 3:7, 주제 interval·service 추가, 결과색 항목 연결, AI 점검의 '남은 반죽 보관 안내' HOLD를 '가이드에 없는 보관 방법'으로 좁힘
- 가이드 54826cad → a39c6f2e(사본 `governance/guide_releases/official_usage_guide_v2/a39c6f2ee6d8cd75.json`, canonical applied.local 갱신). NAS 가이드는 54826cad 그대로
- 시험: 생성·지식 사실 245 OK, 답글 전체 690 중 687 OK(실패 3건은 네트워크 차단 컨테이너의 CDP 백필 시험, 기존과 같음)
- 커밋 e78ce22(푸시). 로컬 이미지 analytics_20261210_150033(후보 150020, 변경 4파일), 컨테이너 가이드 sha a39c6f2e 확인. NAS 미반영


## 2026-12-10 13:55 · Claude Code · 지식 화면 참고용 문구 정리 + NAS 배포 analytics_20261210_133006
- 대표 요청 "문구 수정": NAS 화면에 남아 있던 옛 승인 안내 문구가 제외 안내와 맞지 않았음
  - 제목 아래 "나머지는 목록에서 바로 승인합니다", 탭 "막힌 지식 (이유 입력 승인)", 열 "이유 입력 승인", 충돌 탭 "이 탭만 꼭 검토", 막힌 지식 설명 "승인 이유를 한 번 적어 승인"
  - 제외 중에는 참고용 문구가 나오도록 바꿈. 옛 문구는 제외를 풀면 다시 나옴. `PRODUCT_UNRESOLVED` 설명의 승인 안내 문장은 삭제
- 커밋 99eacef(푸시). 화면 시험 90 OK, tsc OK. 로컬 이미지 analytics_20261210_133006(후보 132958, 변경 6파일)
- NAS DB 백업 `backups/analytics_nas_db_pre_133006_deploy_20261210_133104.dump`(442,055,675B, sha256 d8556d07…, 표 데이터 105 = 실제 표 105)
- `canonical/main` f0abce4 → 99eacef(푸시). VerifyOnly PASS → 배포 exit 0(125131 → 133006 FORWARD, 13:50:23), 기록 `releases\_nas_deploys\analytics_20261210_133006__20261210_135023.json`
- 비교 FULL MATCH. NAS 화면에서 새 문구 확인(지식 관리 부제, 탭 "막힌 지식", 충돌 탭 설명, 막힌 지식 참고용 설명)

## 2026-12-10 13:25 · Claude Code · NAS 배포 analytics_20261210_125131 (답글 지식 승인 제외)
- 상태: 완료 (NAS 085941 → 125131 FORWARD, 13:21:21). 대표 승인 "NAS 배포 진행"
- 사전 확인: 실행 중 수집 없음. 최근 3시간 토글 판매 수집 실패 3건(`cdp_command_timeout:Input.dispatchMouseEvent`, 2026-12-09분, 1시간 간격 자동 재시도 중, 마감 18:00). 이번 배포와 무관
- NAS DB 백업 `backups/analytics_nas_db_pre_125131_deploy_20261210_130553.dump`(442,000,234B, sha256 7906f6c4…, 표 데이터 105 = 실제 표 105, 답글 지식 승인 0건)
- `canonical/main` 빨리감기 a116902 → f0abce4(origin 푸시). 가이드는 바뀌지 않음(54826cad)
- `-LocalRelease -VerifyOnly` PASS → 실제 배포 exit 0, 기록 `releases\_nas_deploys\analytics_20261210_125131__20261210_132121.json`
- 비교: CODE MATCH · POLICY MATCH · IMAGE MATCH → FULL MATCH. NAS api에서 `reply_knowledge_excluded()` = True 확인
- 되돌리기: 이전 이미지 085941(배포 도구 복구)

## 2026-12-10 12:55 · Claude Code · 리뷰·Q&A 답글 지식 승인 제외(OPC-20261210-REPLY-KNOWLEDGE-EXCLUDED)와 로컬 재빌드
- 대표 결정: "리뷰 답글과 Q&A 답글의 지식은 제외를 하고 진행하는 것이 현재는 맞는 것 같다" → "제외 작업 진행"
- 사전 확인: NAS 승인 저장소의 답글 지식 승인 0건, 검증 기록 0건(보존할 승인 없음). 답글 생성 v3는 원래 공식 가이드·대표 결정만 사실 근거로 쓰고, 과거 답글은 말투 참고 사례로만 씀 → 생성 결과 변화 없음
- 변경: 단일 저장 경로 `save_claim_approval`에서 409 `REPLY_KNOWLEDGE_EXCLUDED`. 화면 상태값 `save.reason`에 제외 사유를 싣고, 지식 검토함·막힌 지식은 참고용(승인 버튼·선택·이유 입력 숨김, "승인 제외" 표시). 데이터 삭제 없음. 다시 열기: `REVIEW_KNOWLEDGE_REPLY_SOURCES_EXCLUDED=0`
- 그대로 둔 것: 옛 검증 API(`/validations`, `/unit-fact-validations`, `/claim-fact-validations`). 지금 화면에서 쓰지 않고, 답글 생성에도 쓰이지 않음
- 시험: 백엔드 688건 중 685 OK. 실패 3건은 `test_review_reply_drafts` 백필 시험으로, 네트워크를 끊은 컨테이너에서 브라우저 CDP에 연결하지 못한 것(이번 변경과 무관). 화면 시험 90 OK, tsc OK
- 커밋 5f3cf6b(푸시). 로컬 이미지 analytics_20261210_125131(후보 125121, 변경 10파일). NAS 미반영
- 문서: `docs/sujata-ai-knowledge/KNOWLEDGE_DICTIONARY_REDESIGN_20261210.md` 8-1절

## 2026-12-10 10:15 · Claude Code · NAS 배포 analytics_20261210_085941 + NAS 가이드 54826cad 적용
- 상태: 완료 (NAS 175422 → 085941 FORWARD, 10:11:20). 대표 승인 "코드·가이드 함께 반영"
- NAS DB 백업 `backups/analytics_nas_db_pre_085941_deploy_20261210_090348.dump`(440,794,105B, sha256 1f2b0ba9…, 목차 표 데이터 105 = 실제 표 105)
- NAS 승인 가이드 교체: `policy/official_usage_guide_v2.json` 06061354 → 54826cad(444). 옛 파일 `policy/official_usage_guide_v2.20261110_06061354.json`로 보관. canonical `applied.nas` 갱신(이전 값 `previous`에 보존)
- `canonical/main` 빨리감기 49ba2da → a116902(origin 푸시). 런타임 폴더 governance에 canonical 기록·가이드 사본 동기화(이전 기록 scratchpad 보관)
- `-LocalRelease -VerifyOnly` PASS → 실제 배포 exit 0, 기록 `releases\_nas_deploys\analytics_20261210_085941__20261210_101120.json`. NAS api 가이드 읽기 전용 연결 54826cad 확인
- 비교: CODE MATCH · POLICY MATCH · IMAGE MATCH → FULL MATCH
- 함께 반영: 같은 브랜치 다른 에이전트의 Cafe24 매출 변경(ef3ef2e 등)
- 되돌리기: 이전 이미지 175422·lock·compose(배포 도구 복구) + 옛 가이드 사본으로 교체

## 2026-12-10 09:01 · Claude Code · 임산부 안내 문구 확정(HV14 수정)과 로컬 재빌드
- 대표 결정(OPC-20261210-FACTS 5~6행): 식물성 원료 100%라 임산부 사용 문제없음, 답글 문구 1번 선택
- `opc4:caution:pregnancy` 확정. HV14: 고객이 임신·수유를 먼저 말하거나 물었을 때만 이 문장으로, 패치 테스트 필수, 단정 표현 금지
- 생성 v3: 임신 주제 추가, PREGNANCY_MENTION 게이트는 고객이 먼저 말했고 패치 테스트가 있으며 단정 표현이 없을 때만 통과. 임신·수유 리뷰는 계속 관리자 검토 대상(자동 게시 제외)
- 08:38경 로컬 컨테이너 전체 종료(255, PC·Docker 재시작 추정) → 첫 재빌드가 `HOLD_SEO_CATEGORY_DICTIONARY_DB_CONTAINER_NOT_FOUND`로 멈춤 → `cmd-analytics-local.ps1`로 024150 기동 후 재시도 PASS
- 가이드 54826cad…, 커밋 82fee41, 로컬 이미지 analytics_20261210_085941(이미지 안 가이드 해시 일치). 시험 484 OK. NAS 미반영

## 2026-12-10 02:45 · Claude Code · 대표 사실 결정 반영(OPC-20261210-FACTS)과 로컬 재빌드
- 확정: 헤어팩(암라·내추럴 포함) 40분~1시간, 호호바 오일 사용 시간 없음, `opc3:ingredient:plant-100`(제품별 전성분 자료). HV17에서 원료 100%·화학성분 문구 삭제
- 기록만, 답글 생성 제외(보류): 레드 숙성 실온 1~3시간·냉장 8~12시간(권장), 임산부 사용 가능·패치 테스트 필수(HV14와 충돌)
- 가이드 8d39f1db…, 커밋 a5ebf00, 로컬 이미지 analytics_20261210_024150(이미지 안 가이드 해시 일치). 시험 483 OK
- NAS 미반영

## 2026-12-10 03:40 · Claude Code · 화면: 카페24 '한국어 쇼핑몰'을 카페24 카드로 합침
- 대표 지시: "화면도 합치기"
- 한 일: `main.py` 판매처 키 함수에서 쇼핑몰분류 '카페24' + '한국어 쇼핑몰' → '카페24'. 대시보드 시험 1개 추가
- 결과(로컬 DB, 10월): 카페24 4,203,740 + 한국어 쇼핑몰 2,055,300 → 카페24 4,710,140. 기존 이중 계산 1,548,900 해소(카페24 SKU 없는 날 일일 통계가 한국어 몫을 포함)
- 문서: `docs/ERP_TOGLE_TRANSFER_SCOPE_20261210.md` 9-1절
- 로컬 반영: 커밋 `ef3ef2e`, 후보 `analytics_20261210_023106`(기준선 022403 + 파일 2개, 그 밖 차이 0) → 로컬 `analytics_20261210_023114` 승격. 승격 이미지 코드로 10월 카페24 4,710,140 확인. NAS 미배포

## 2026-12-10 03:10 · Claude Code · ERP API: 카페24 '한국어 쇼핑몰'을 수자타홈페이지(TG_CAFE24)로 묶음
- 대표 결정: 카페24 '한국어 쇼핑몰'은 자사몰(수자타홈페이지)과 같은 판매처. ERP2-dev 연결 API에만 적용
- 데이터 근거: 토글 일일 금액 표 10월 '카페24' 4,710,140 = 발송내역 한국어 쇼핑몰 2,055,300 + 카페24 2,654,840. 24(연동x)는 2021-12~2026-11-03 수기 업로드분, 10-18~11-03 연동분과 겹침(±2일 같은 상품 81/104행)
- 한 일: `sales_channel_split.py` 쇼핑몰분류 '카페24' + '한국어 쇼핑몰' → `TG_CAFE24`(CONFIRMED), 토글 행 `seller_name`, 코드표 행·이름 "토글 수자타홈페이지(카페24)". 시험 보강
- 화면 확인: 채널별 매출 현황은 쇼핑몰 이름 그대로 나눠 '카페24' 카드에 한국어 쇼핑몰 미포함(화면 코드 변경 없음)
- 검증: 채널 시험 33 OK, 매출 시험 107 중 기존 실패 6건 외 새 실패 없음, 로컬 DB 모의 조회 TG_OTHER 0행
- 문서: `docs/ERP_TOGLE_TRANSFER_SCOPE_20261210.md` 9절
- 로컬 반영: 커밋 `b18419f`, 후보 `analytics_20261210_022344`(기준선 020522 + 파일 2개, 그 밖 차이 0) → 로컬 `analytics_20261210_022403` 승격. 5189 확인(08-14~12-10): 토글 830행 그대로, TG_CAFE24 = 카페24 329행 18,721,660 + 한국어 쇼핑몰 44행 2,055,300, TG_OTHER 0, 대조 31일 MATCH. NAS 미배포

## 2026-12-10 02:40 · Claude Code · 지식 사전 재설계 분석·설계(확정 사실 중심)
- 대표 방향: 지식 사전에는 변하지 않는 확정 사실만, 리뷰·Q&A·사내 교육은 그 사실로 채널별 표현
- 분석(로컬): 지식 묶음 5,943 중 승인 대상 4,993, 그중 91%(4,546)가 답글 1건짜리. 상위 20문장이 답글 41%
- 설계: 지식 사전 / 운영 정보(기간) / 표현 규칙 / 과거 답글은 사례. 기존 가이드 80개 + 대표 결정이 출발점, 새 사실 후보 F1~F10·운영 O1~O4, 전환 5단계
- 문서: `docs/sujata-ai-knowledge/KNOWLEDGE_DICTIONARY_REDESIGN_20261210.md`. 코드 변경 없음

## 2026-12-10 02:10 · Claude Code · 유기농 인증 지식 확정(가이드 보류 해제)
- 대표 결정(OPC-20261210-ORGANIC): '최상위 유기농' 문장은 지식(유기농 인증 원료·좋은 품질)과 표현(최상위)의 차이. 주원료 인증이면 충분
- 증빙: USDA NOP 인증 품목(NOP ID 4920005449)에 헨나·인디고·암라·시카카이·님·바코파·리타 포함, 2026 수출 거래인증서 ORG/PC/2606/001537(Sujata Premium Henna RED·BROWN Organic). 원본: 대표 PC `SUJATA ORGANIC CERTIFICATE` 폴더(저장소에는 넣지 않음)
- 한 일: 가이드 `opc3:ingredient:organic-certified` HOLD → VERIFIED_CONSISTENT, HV17에서 유기농 제외(원문 보존), HV18 추가(최상급 표현 금지, '좋은(상급) 품질'), 가이드 버전 aa1791ed2be11115 기록·로컬 적용. NAS 적용 가이드는 그대로(06061354…, 별도 결정 필요)
- 검증: 생성 시험 174 OK, 지식 시험 308 OK. 커밋 `5afd40d`, 로컬 `analytics_20261210_020522` 승격, 시험 화면 갱신
- 남은 일: 막힌 지식의 '최상위 유기농' 54묶음(답글 2,828) 승인 경로는 대표의 '지식 사전 범위' 방향 결정 뒤 설계

## 2026-12-10 01:30 · Claude Code · 링크 조각·짧은 문장 조각은 지식 아님
- 사용자: 막힌 지식 승인 대상에 youtube, https://www., 좋은 인연 등 지식이 아닌 문장이 있음
- 원인: 문장 나누기가 링크의 점에서 끊어 링크 조각이 남음, 인사 규칙에 '환영·인연·뵙기' 등이 없었음
- 한 일: `is_fragment_sentence`(한글 2자 미만 링크 조각, 사실 단어 없는 한글 6자 미만 조각) + 인사 표현 추가 → '지식 아님(자동 제외)'으로 이동, 화면 표시 '링크 조각·짧은 문장 조각'
- 측정(로컬): 막힌 지식 3,263→3,213, 50묶음(답글 112) 이동. '염색이'를 사실에서 빼는 안은 실제 사용법 문장까지 빠져 되돌림
- 검증: API 308 OK, vitest 88 OK. 커밋 `4a7930d`, 계보 검사 통과 후 로컬 `analytics_20261210_012606` 승격, 시험 화면(5187) 갱신

## 2026-12-10 01:20 · Claude Code · ERP 조회 API 로컬 수신 시험(토글 판매처)
- 상태: 시험 완료, 코드 변경 없음
- 방법: ERP2-dev `analyticsErpClient.ts`와 같은 조건(127.0.0.1:5189, ERP 전용 토큰, 31일 창, limit 5000, include_unconfirmed)으로 2026-08-14~12-10 전체 조회 후 로컬 DB와 대조
- 결과: 8,007행(스마트스토어 2,471 / 쿠팡 4,706 / 토글 830행 37,553,434원), row_key 중복 0, 제외 판매처 행 0, 판매처별 행·금액 DB와 전부 일치, 토글 대조 117일 MATCH, row_hash 재조회 동일, 작은 페이지(300) 결과 동일
- 기존 문제(이번 변경과 무관): 2026-11-23 스마트스토어·쿠팡 `DETAIL_NOT_AVAILABLE`(채널 세부 표에 그날 자료 없음)
- 못 한 것: ERP2-dev 쪽 실제 수신 화면 시험(이 작업공간에서는 ERP2-dev 조작이 Hook으로 막힘)

## 2026-12-10 03:10 · Claude Code · ERP 토글 판매처 전송 재검증 (ERP 요청서 8번)
- 상태: 기존 구현(`7ddfe9f`) 확인, 시험·문서 보강 커밋. 코드 동작 변경 없음. NAS 미반영, 푸시 안 함
- 대표 확인: 로아글로벌 주식회사·R)기타 미용실·24(연동x)는 수동 매출이라 토글에서 받지 않음(현재 제외 목록과 같음)
- 검증: `test_sales_channel_split` 33 OK(`ANALYTICS_TESTING=1` 필요. 없으면 지식 화면 미리 계산 스레드 때문에 가끔 실패). 표준 로컬 API·임시 읽기 전용 API 모두 11월 토글 348행 16,723,490원, 12월 1~8일 57행 3,269,555원, 대조 MATCH
- 임시 자원: `analytics-erp-togle-check` 컨테이너(127.0.0.1:5197) 확인 후 삭제
- 문서: `docs/ERP_TOGLE_TRANSFER_SCOPE_20261210.md` 6~8절

## 2026-12-10 01:05 · Claude Code · 막힌 지식 열기·접기 수정
- 사용자: "열기 접기가 작동하지 않는다."
- 원인: 묶음 행이 그룹 표 전체 아래에 열려, 누른 자리에서는 아무 변화가 없는 것처럼 보임(API 요청은 정상)
- 한 일: 누른 묶음 바로 아래에 행이 열리도록 수정(`d88eec6`), vitest 88 OK
- 재빌드: 계보 검사 통과(실행 중 7ddfe9f 포함) → 로컬 `analytics_20261210_005719` 승격, 시험 화면(5187)도 같은 이미지로 갱신

## 2026-12-10 01:00 · Claude Code · 같은 폴더 여러 Agent 재빌드 보호
- 사용자 지시: 같은 폴더에서 Agent 2개가 돌고 있으니 재빌드가 서로 문제를 만들지 않게
- 한 일: `scripts/analytics_rebuild_and_verify.ps1`에 계보 검사(`HOLD_REBUILD_DROPS_RUNNING_COMMIT`)와 동시 재빌드 잠금(`HOLD_REBUILD_IN_PROGRESS`) 추가, 릴리스 폴더 사본(`D:\dev\ERP2-analytics-release-seo-20261130\scripts`)에도 같은 파일 복사. 규칙 `multi-agent-workspace-isolation.mdc`에 절 추가
- 검증: 현재 커밋 후보 DryRun PASS(Lineage OK), 옛 커밋(19f0403) 후보는 HOLD, 잠금 이중 열기 차단 확인. 검증용 후보는 삭제

## 2026-12-10 00:55 · Claude Code · ERP 조회 API에 토글 판매처 추가 (대표 결정)
- 상태: 커밋 `7ddfe9f`(로컬, 푸시는 권한 검사에서 보류), 로컬 재빌드·승격 완료(`analytics_20261210_005219`, 증거 3종 일치, 운영 응답 12월 토글 57행 3,269,555원 확인). NAS 미반영
- 재빌드 방식: 운영 기준 `analytics_20261210_004044` 대비 바뀐 파일이 이 작업 2개뿐인지 확인한 후보(UNEXPECTED 0)로 빌드. 같은 폴더 다른 에이전트의 재빌드와 겹치지 않음을 확인
- 결정: ERP 전송 = 스마트스토어 API + 쿠팡 판매자센터 + 토글 발송(스마트스토어·N배송·쿠팡·로켓그로스·로아글로벌·R)기타 미용실·24(연동x) 제외). Analytics 집계 범위는 그대로
- 한 일: `sales_channel_split.py`에서 조회 시점에 `togle_dispatch` 행을 붙임(DB 변경 없음), 판매처별 `TG_*` 코드, 제외 목록 `ERP_EXCLUDED_TOGLE_MALL_NAMES`, 대조 행(`channel-sales-check`)
- 검증: 채널 분리 시험 33 OK, 매출 시험 107개 중 기존 실패 6건 동일. 로컬 DB 읽기 전용 모의: 11월 토글 전송 16,723,490원·대조 MATCH
- 문서: `docs/ERP_TOGLE_TRANSFER_SCOPE_20261210.md`
- 남은 것: ERP2-dev 수신 쪽에 `togle_dispatch` 추가, NAS 배포(사내망·승인)

## 2026-12-10 00:55 · Claude Code · 막힌 지식 로컬 저장 시험 환경
- 상태: 기동 중(시험 끝나면 정리)
- 한 일: 로컬 DB 복제 `analytics_isolated_test`(승인 테이블 생성), 시험 API `analytics-isotest-api`(127.0.0.1:5186, ISOLATED_TEST, 저장 켬), 시험 화면 `analytics-isotest-web`(127.0.0.1:5187). 표준 로컬(5188/5189)·운영 DB는 그대로
- 정리 방법: `governance/RESOURCE_REGISTRY.json`의 "KM blocked local test" cleanup

## 2026-12-10 00:50 · Claude Code · 막힌 지식 분석·분류 + 관리자 이유 입력 승인
- 상태: 커밋 `b80bf3f` 푸시, 로컬 재빌드·승격 완료(`analytics_20261210_004044`). NAS 미반영
- 대표 결정(시작 전): 안전 차단 빼고 모두 이유 입력 승인, 막힌 이유 묶음 일괄 + 행별 제외, 분석→화면·저장 구현까지
- 한 일: 근거 유형 `ADMIN_JUDGEMENT`(이유 10자 이상, 단독 근거) + 안전 규칙 유지, `review_reply_knowledge_blocked.py`(분류·계획·저장 요청), API `/inbox/blocked`·`/items`·`/approve`, 검토함 '막힌 지식' 탭(`KnowledgeBlockedView.tsx`)
- 분석: 승인 가능 1,450묶음(답글 2,329), 안전 차단 1,758, 공식 값 충돌 27, 대표 보류 21, 추적 불가 7 → `docs/sujata-ai-knowledge/BLOCKED_KNOWLEDGE_ANALYSIS_20261210.md`
- 검증: API 지식 시험 304 OK, vitest knowledge 87 OK, tsc OK
- 참고: prettier 기본 설정이 KnowledgeInboxView.tsx 전체를 다시 써서, 커밋본 내용으로 되돌린 뒤 탭만 추가함

## 2026-12-10 00:20 · Claude Code · 대표 결정: 1~2일 후·48시간 이내도 같은 비교 시간
- 상태: 커밋 `19f0403` 푸시, 로컬 재빌드·승격 완료(`analytics_20261210_001000`). NAS 미반영
- 한 일: D12 간격 값 1~2일 추가, OTHER_INTERVAL 범위 제외 해제, 24·48시간은 "이내/후" 표현일 때만 간격 인정, REQUIRED는 "당일도 된다" 동반 시만, 준비 결정 예외 4→3(1~2일 답글 적용)
- 검증: API 지식 시험 298 OK. 모의 측정: 충돌 219→204, D12 등록 시 관리자 승인 가능 426묶음
- 남은 것: NAS 배포·D12 등록(사내망, 승인 필요)

## 2026-12-10 01:45 · Claude Code · 작업 폴더 보관본 16.7GB 삭제
- 상태: 완료(사용자 지시: 다시 쓸 이유가 없으면 남기지 않음)
- 삭제: `D:\dev\_archive\analytics-worktrees-20261209` 전체
- 근거: 이미지 tar 8개 = 로컬 Docker에 같은 이미지 존재 / 11월 DB·NAS 이전 백업 = 운영 폴더 `_backups\db` 12-06·12-07 전체 백업으로 대체 / release1 env 파일 = 운영 파일과 키·값 같음(서식만 다름) / 후보 스냅샷 = git으로 재생성 가능
- 유지: `preserve/worktree-*-20261209` 브랜치 5개, main 미반영 브랜치 3개(용량 거의 없음)

## 2026-12-10 01:30 · Claude Code · D:\dev analytics 작업 폴더 8개 정리(보관 후 제거)
- 상태: 완료(사용자 승인: 보관 후 제거). 운영 폴더·코드 변경 없음
- 제거한 worktree: agent-d1-single-agent, agent-host-1545-prep, agent-investigation, baseline-sync, canonical-togle-fix-tmp, final-approved-delta, period-delta, release1
- 보존: 미커밋 변경 5개 폴더 → `preserve/worktree-<폴더>-20261209` 브랜치. main 미반영 커밋 브랜치 3개(prep/host-agent-1545, investigation/runtime-v1, governance/baseline-sync-20261124)는 그대로 둠
- 보관: 옛 NAS 이미지 tar 8개·후보·백업 16.7GB → `D:\dev\_archive\analytics-worktrees-20261209`
- 건드리지 않음: release-seo-20261130(운영 런타임 루트), sujata·agent-km-shadow(수자타 보호 Block)
- 기록: `governance/RESOURCE_REGISTRY.json` `worktreeCleanup20261209`
- 남은 것: canonical-togle-fix-tmp 미커밋 코드와 main 내용 비교(브랜치로 보존됨), 보관 폴더 삭제 여부는 대표 판단

## 2026-12-10 01:10 · Claude Code · 대표 결정: 레드 후 브라운은 다음날 추천(산화 후 더 진함)
- 상태: 커밋 `73fcddb` 푸시, 로컬 재빌드·승격 완료(`analytics_20261209_234351`). NAS 미반영
- 한 일: D12에 다음날 쪽 추천(PREFERRED·COMPARATIVE) 허용 `OWNER_PREFERENCES`, 당일 추천 문장은 `same_day_preferred`로 계속 거부, 헤나 당일/다음날 차이 충돌 제외, 관리자 문장 "더 추천" 허용
- 되돌린 것: 준비 결정 예외 1건(1~2일 후 문장)을 적용으로 옮겼다가 다른 간격이라 원복(예외 4건 유지)
- 검증: API 지식 시험 297 OK. 모의 측정: D12 등록 시 관리자 승인 가능 415→422묶음
- 남은 것: 1~2일·48시간 등 다른 간격(C2 일부), D12 결정 문장에 다음날 추천 반영 여부(등록 전 개정 필요)

## 2026-12-10 00:40 · Claude Code · 대표 결정: 헤나 사용 시간 최소 2시간, 사람에 따라 2~3시간
- 상태: 커밋 `e26e1c7` 푸시, 로컬 재빌드·승격 완료(`analytics_20261209_232313`). NAS 미반영
- 한 일: `henna_duration_ok`(2~3시간) 추가, 사용법 앱 값 충돌·답글 간 충돌에서 헤나 2~3시간 제외, D12 결정 범위에 2~3시간·"2시간 이상" 포함, 관리자 문장에 "2·3시간 이상" 허용
- 검증: API 지식 시험 296(수정 후 해당 2개 묶음 재실행 OK). 모의 측정: '진한갈색' 228건 D12 등록 시 원문 승인 가능, 충돌 탭 242→219
- 다음: 사내망에서 NAS 배포 → D12 등록(K1 테이블·정책 쓰기 스위치, 승인 필요)

## 2026-12-10 00:10 · Claude Code · 대표 결정(혼합 비율·색상은 표본) 반영 + 검토함 관리자 승인
- 상태: 구현·시험·커밋 `d177f7b` 푸시, 로컬 재빌드·승격 완료(`analytics_20261209_230747`, 증거 3종 일치). NAS 미반영
- 한 일: claim_risk `SAMPLE_MIX_COLOR`(관리자 검토) 신설·D06/D12 색상 자동 차단 해제(D07 유지), policy `OWNER_PRINCIPLES["D06"]`, D12 색상 충돌 제외·준비 결정 예외 29→4, 검토함 `ADMIN_APPROVE`(잠긴 항목 보류·관리자 승인 문장) + 화면 승인 버튼·문장 입력
- 하지 않은 것: 가이드 작성 기준 규칙 16(3:7 금지) — 가이드 릴리스 관리 대상이라 별도 진행
- 검증: API 지식 시험 294 OK, vitest knowledge 83 OK, tsc OK. 로컬 모의 측정: 관리자 승인 가능 405묶음(D12 등록 시 415)
- 남은 문제: '진한갈색' 228건 묶음은 2건의 "2시간 이상" 범위 표현 때문에 여전히 막힘(D12 결정 범위 밖). 대표 판단 또는 답글 단위 승인 필요. 제품 불명확 2,400묶음은 계약 §2.3
- 상세: `docs/sujata-ai-knowledge/OWNER_DECISION_COLOR_MIXING_20261209.md` 적용 결과 절

## 2026-12-09 23:50 · Claude Code · 대표 결정 기록: 혼합 비율·색상은 표본, 3:7 허용, 문장 전체로 판단
- 상태: 결정 기록·충돌 위치 조사 완료. 규칙·코드 변경 없음
- 대표 결정 원문과 해석: `docs/sujata-ai-knowledge/OWNER_DECISION_COLOR_MIXING_20261209.md`. 질문지 C1·C3·C4 허용으로 정리, C2·C5 미결정
- 충돌 위치: claim_risk `UNAPPROVED_COLOR_RESULT`·`D06_RATIO_3_7_UNAPPROVED`, policy `REGISTRATION_HOLDS["D06"]`, claim_approval D12 `conflict_flags`, 가이드 작성 기준 규칙 16(3:7 금지, NAS 정책 자산)
- 다음: 위험 규칙·정책 반영 구현(승인 규칙 변경), 로컬 모의 측정, NAS 배포·등록

## 2026-12-09 23:30 · Claude Code · 색상 결과 대표 결정 질문지 준비
- 상태: 문서 완료, 저장·배포 없음
- 집계(로컬 실데이터): 색상 결과로 막힌 지식 168묶음·답글 2,097건
- 질문 5개: C1 진한 갈색 조건(320건) · C2 다음날 우열(68건) · C3 가이드 비율 결과색 표현(1,027건) · C4 3:7(347건, 2026-10-25 결정 기록과 작성 기준 규칙 16 충돌) · C5 브라운 단독 결과색(323건). 각 선택지·권장안 포함
- 문서: `docs/sujata-ai-knowledge/OWNER_COLOR_RESULT_DECISION_QUESTIONS_20261209.md`
- 다음: 대표 답 수령 → 정책 질문·결정 파일 반영, 로컬 모의 등록 측정, NAS 배포·등록(승인), 부분 승인 화면 연결

## 2026-12-09 23:00 · Claude Code · 승인 비활성 원인 분석, D12 대표 결정 등록 준비
- 상태: 분석·준비 완료, 저장·배포 없음(집, NAS 미연결)
- 사용자 지적: 충돌 지식 펼친 화면에서 승인 버튼이 계속 비활성
- 측정(로컬 실데이터): 승인 꺼진 약 4,400묶음 중 정책 질문 연결은 약 110묶음뿐. 나머지는 제품 불명확(여러 제품 동시 언급, 계약 §2.3)·고위험 표현 규칙
- 부분 승인(잠긴 항목 보류, 관리자 문장): 395묶음만 열림. 코드 `admin_plan`/`admin_payload`(simple_review)는 시험 전이라 미커밋
- D12: 대표 결정(2026-10-25) 준비 답안이 정책 저장소에 미등록(로컬 0건). 로컬 모의 등록(rollback)으로 검증 통과 확인. 단 '진한갈색' 228건 묶음은 D12 결정의 색상 예외(D12_EXCEPTION_COLOR)라 등록 후에도 막힘
- 문서: `docs/sujata-ai-knowledge/NAS_D12_POLICY_REGISTRATION_PREP_20261209.md` (NAS 등록 절차·판단 필요 사항)
- 다음: 사용자 판단 — D12 등록 진행(직접 효과 4묶음) / 색상 결과 조건 새 대표 결정 / 계약 §2.3 제품 조합 규칙 변경

## 2026-12-09 22:10 · Claude Code · 지식 검토함: 펼친 행 가독성·값이 다른 답글 표시·승인 버튼 항상 표시 (로컬 재빌드)
- 상태: 로컬 재빌드·승격 완료 (`analytics_20261209_220819`, gitSha `23a184d`). NAS 미반영
- 사용자 지적(스크린샷): 펼친 행이 밝은 배경이라 어두운 테마의 회색 글씨가 안 보임, "승인이 안보인다"
- 한 일: 펼친 행 배경을 테마 색으로, 강조 글씨 검정. "값이 다른 다른 답글"(같은 주제에서 다른 값을 말한 답글 묶음·원문) 표시. 판단 칸의 승인 버튼을 항상 표시하고 승인 불가면 비활성 + 이유 안내(조건부·대표 결정 승인은 2단계)
- 검증: vitest knowledge 81건, tsc 통과. DryRun PASS(MODIFIED 3·UNEXPECTED 0) → 승격, 증거 `220819`·`23a184d`
- 남은 문제 / 다음 작업: 사내망에서 NAS 배포. 충돌 지식 승인은 2단계(승인 규칙 변경) 필요

## 2026-12-09 21:45 · Claude Code · 지식 검토함 1단계: 행 안에서 제외·보류 + 첫 화면 속도 (로컬 재빌드)
- 상태: 로컬 재빌드·승격 완료 (`analytics_20261209_213956`, gitSha `0f2560a`). NAS 미반영(집이라 사내망 미연결)
- 브랜치/커밋: `block-km-simple-approve` `0f2560a` 푸시. canonical/main은 아직 49ba2da(NAS 배포 때 빨리감기)
- 사용자 지적: ① NAS 연결 안 됨 → 집이라 사내 유선 끊김(NAS 문제 아님) ② 불러오기 느림 ③ 검수·승인 UI 없음 → 충돌 242·주의 1,802건이 모두 "상세 검토 필요" 문구만 있고 판단 버튼이 없었음
- 사용자 결정: 충돌 판단 4버튼(조건부 제한 승인·답글 제외·보류·소유자 결정 승인) 중 1단계로 제외·보류 먼저. ①·④는 승인 규칙 변경이 필요한 2단계
- 한 일:
  - `/inbox/approve`에 `action`(APPROVE·EXCLUDE·HOLD)·`reason`·`note` 추가. 제외·보류는 지식 1건 전체 HOLD/EXCLUDED 기록으로 같은 단일 저장 경로 사용(근거 불필요, 사유 필수). 이미 결정된 지식은 다시 결정하지 않음
  - 화면: 행의 "상세 검토 필요" → "판단하기" 버튼(행 펼침). 펼친 행에 판단 칸: 승인(가능할 때) / 답글 제외(사유: 사용법 앱이 맞음 등 5개) / 보류(사유 6개) + 메모
  - 속도: API 시작 시 검토함 분류를 백그라운드로 미리 계산, 저장 가능 여부 표시는 60초 캐시(실제 저장 때는 매번 재확인), 예전 단계별 화면은 펼칠 때만 불러옴
- 검증: API 지식 시험 292건, vitest knowledge 81건, tsc 통과. 재빌드 DryRun PASS(MODIFIED 8·UNEXPECTED 0) → 승격, 증거 `213956`·`0f2560a`. 화면은 로그인 필요로 직접 확인 못 함
- 참고: 세션 임시 폴더가 정리돼 매니페스트 스크립트가 사라짐 → 대화 기록에서 복구하고 기준을 `CURRENT_PRODUCTION_BASELINE.json`에서 읽도록 수정
- 남은 문제 / 다음 작업: 사내망 연결 후 NAS 배포(canonical/main 빨리감기 → VerifyOnly → 배포). 2단계(조건부 제한 승인·소유자 결정 승인)는 승인 규칙 변경이라 별도 승인

## 2026-12-09 18:30 · Claude Code · 지식 검토함 목록 승인 NAS 저장 연결 + NAS 배포 analytics_20261209_175422
- 상태: 완료. NAS에서 목록 승인 저장 가능(운영 승인 기록 0행, 시험 승인 넣지 않음)
- 브랜치/커밋: `block-km-simple-approve` `6372404`(목록 승인 연결)·`20a0614`(관리대장) → `canonical/main` 빨리감기 632a308 → 20a0614 푸시
- 사용자 결정: 목록 승인 = 그 지식의 확인 항목(위험 표현·전문 내용)을 관리자가 모두 확인한 것으로 기록. 운영 작업 ①~⑦ "전체 진행" 승인
- 한 일:
  - `/inbox/approve`를 기존 단일 저장 경로(`save_claim_approval`: 같은 관문·검증·전용 계정·추가 전용 표)에 연결. 요청 ID `inbox:`(지식·버전 기준, 두 번 눌러도 1건), note "목록 승인…". 상세 검토가 필요한 지식은 저장하지 않고 "상세 검토 필요"로 돌려줌
  - 로컬 실데이터 기준 목록 승인 가능 1,343건(승인 대기 3,024 중). 주의 표현·충돌은 모두 상세 검토
  - compose에 승인 저장 env 6개(기본값 꺼짐·빈 값), 배포 스크립트는 NAS 전용 `docker/env.knowledge.approval.local`이 있으면 함께 읽음(로컬에서 올리지 않음), `.gitignore` 추가
  - 로컬 재빌드 `analytics_20261209_175422`(Candidate 175136, MODIFIED 7·UNEXPECTED 0) 승격
  - NAS DB 백업 `backups/analytics_nas_db_pre_knowledge_store_20261209_175431.dump`(437,395,348 bytes, sha256 ae8d1d1978cf…, 목차 632·TABLE DATA 105 = public 표 105)
  - NAS DB 계정 `rrk_claim_writer` 생성: 관리자·소유자 아님, 승인 표 SELECT·INSERT, K2 표 SELECT만. 비밀번호는 NAS에서 생성해 NAS 전용 env 파일(권한 600)에만 저장
  - NAS env: `NAS_OPERATIONAL`, 스위치 1, 운영 승인 ID `OWNER-20261209-KM-CLAIM-STORE`, DB 정체성 1f604195f93a…, K2 기준 356995f894a0…(41행)
  - 운영 폴더(`ERP2-analytics-release-seo-20261130`, 분리 HEAD c6726dc)의 배포 스크립트·NAS compose가 옛 canonical과 같아 이번 변경 19줄을 `git apply`로 적용(결과 해시 = 20a0614)
  - NAS 배포 `-VerifyOnly` PASS → 실제 배포 exit 0 (143318 → 175422 FORWARD, 기록 `releases\_nas_deploys\analytics_20261209_175422__20261209_182642.json`)
- 검증: API 지식 시험 290건, vitest knowledge 79건, tsc 통과. NAS API `write_target` allowed·DEDICATED_ROLE, 승인 표 0행, 로그인 없이 검토함 401
- 참고: NAS에 `ssh … 'sh -s'`로 스크립트를 보내면 안의 `docker exec -i`가 나머지 스크립트를 삼켜 중간부터 실행되지 않음 → 파일로 올려 실행
- 남은 문제 / 다음 작업: 사용자가 NAS 화면(6188)에서 첫 목록 승인. 저장 중단은 NAS env 스위치 0 + API 재생성. "최상위 유기농…" 주의 문장 처리 결정 대기

## 2026-12-09 15:50 · Claude Code · 수자타 AI 지식사전 검토함(첫 화면 단순화) + 로컬 재빌드
- 상태: 로컬 재빌드·승격 완료 (`analytics_20261209_154433`, gitSha `93ec962`). NAS 미반영, 승인 저장 미연결
- 브랜치/커밋: `block-km-simple-approve` `93ec962` (미푸시)
- 한 일:
  - 사용자 지시 1~4(첫 화면에서 내용 바로 확인, 펼쳐서 상세, 바로 승인, 인사·동조 문장 제외, 충돌만 관리자 검토) → 새 모듈 `api/review_reply_knowledge_inbox.py`
  - 분류(지식 1건당 1개): 충돌 확인 필요(사용법 앱 값 다름·다른 답글과 실질 충돌·같은 묶음 결과 색상 다름) / 주의 표현(효능·안전·광고 등 위험 규칙) / 승인 대기 / 지식 아님(원문 문장이 모두 인사·감사·공감·동의이고 사실 신호 없음, 자동 제외·삭제 아님)
  - 다른 답글과 "비교 불가"(UNVERIFIED)는 충돌로 보지 않고 참고 표시만(697→242건)
  - 같은 문장은 한 줄로 묶어 표시. API `GET simple-review/inbox`, `/inbox/items`, `/inbox/units/{key}`, `POST /inbox/approve`(저장 불가면 409, 저장 가능 환경도 NAS 저장소 연결 전이라 501 — 아무것도 쓰지 않음)
  - 화면 `KnowledgeInboxView.tsx`를 지식 관리 첫 화면에 배치, 기존 단계별 검토 화면은 접힌 "상세 검토 화면"으로 유지. 승인 버튼은 "승인 저장은 NAS에서만 됩니다" 안내
  - 로컬 실데이터 분류(읽기 전용): 지식 5,943건 → 충돌 242, 주의 1,802, 승인 대기 3,024, 지식 아님 875
- 검증: API 지식 시험 288건 OK(오프라인 컨테이너), vitest knowledge 78건, `tsc --noEmit` 통과. 재빌드 DryRun PASS → 실제 재빌드·승격 exit 0, 증거 3종 `154433`·`93ec962`. 화면은 로그인 필요로 직접 확인 못 함
- 참고: 레지스트리를 Python으로 다시 쓰면 PowerShell 5.1 형식이 깨짐 → Windows PowerShell `ConvertTo-Json`으로 저장 후 `'` 되돌림
- 남은 문제 / 다음 작업: 사용자 화면 확인. NAS 승인 저장소 구성·목록 승인 저장 연결은 별도 승인 대상. 주의 표현 1,802건 중 "최상위 유기농…" 같은 반복 문장 처리 방식은 사용자 판단 필요

## 2026-12-09 14:55 · Claude Code · NAS 배포 analytics_20261209_143318 (수집 화면 동기화·데이터 표시)
- 상태: 완료 (NAS 143010 → 143318 FORWARD, 14:50:09)
- 브랜치/커밋: `canonical/main` 빨리감기 `e58ceee` → `8e59d53`(배포 스크립트가 원본 커밋이 canonical/main에 있어야 진행), 이후 Hook 예외·이 기록까지 빨리감기. Hook 예외 `1543b01`
- 한 일:
  - 표준 배포 스크립트 `deploy-analytics-nas.ps1 -LocalRelease` 분석: 로컬 검증 이미지·canonical 원본 바이트 일치, NAS compose·승인 가이드 지문, 롤백 이미지·Firebase 관리자 env·DB 백업 필수, 배포 잠금, 전송 SHA-256·load 후·실행 컨테이너 확인, 실패 시 이미지·lock·compose 일괄 복구 → 문제 없음
  - 사용자 승인으로 Hook 예외 추가: NAS 분석 운영 폴더 경로만 교차 프로젝트 차단에서 제외(그 상위 폴더 이름 때문에 오탐). Hook 시험 52건 PASS
  - NAS DB 백업 `backups/analytics_nas_db_pre_143318_deploy_20261209_144333.dump` (437,395,348 bytes, sha256 a6197cb77a7b…, pg_restore 목차 617·TABLE DATA 105 = 실제 public 표 105, 복원 실행은 안 함). 배포 전 NAS 진행 중 수집 0건
  - `-VerifyOnly` PASS → M2 배포 exit 0. 배포 기록 `releases\_nas_deploys\analytics_20261209_143318__20261209_145009.json`(운영 폴더)
- 검증: NAS `/api/version` 143318·gitSha d03a0b4, 비교 CODE MATCH 0cda45be5403a6ca(737/737)·IMAGE MATCH(api 9/9, web 10/10)·POLICY DIFFERENT(의도, NAS 승인 가이드 06061354ddb3 읽기 전용)
- 참고: Bash의 ssh는 사용자 폴더(한글) 문제로 "Host key verification failed"가 남. 저장 키와 실제 키는 동일. Windows OpenSSH(`C:\Windows\System32\OpenSSH\ssh.exe`)로는 정상. NAS 웹 포트는 6188
- 남은 문제 / 다음 작업: 커밋 미푸시. NAS 화면은 실제 수집 기록 기준 판정 유지(데이터 확인 완료 표시는 로컬 화면만)

## 2026-12-09 14:35 · Claude Code · 로컬 수집 화면: 데이터가 있으면 수집 완료로 표시 + 재빌드
- 상태: 로컬 재빌드·승격 완료 (`analytics_20261209_143318`, 14:33). NAS 미반영
- 브랜치/커밋: `block-collection-sync-badge` `d03a0b4`
- 한 일:
  - 사용자 지적: 로컬 수집 화면이 모두 "미수집". 원인은 마지막 메뉴 동기화(11:37)가 동기화 기록 기능 재빌드(12:04) 이전이라 기록이 없고, 로컬은 수집을 끈 상태라 오늘 실행 기록도 없었기 때문
  - 사용자 지시 "해당 날짜 데이터가 있으면 수집완료": 로컬 접속 화면에서 오늘 실행 기록이 없고 빠진 날짜·계산 오류·진행 중이 없으면 "수집 완료 (데이터 확인)"으로 표시(상단 집계 포함). NAS 화면 판정은 그대로
  - 재빌드(사용자 승인 "재빌드 진행"): Candidate `analytics_20261209_143258`(`git archive d03a0b4`, 120408 대비 MODIFIED 3·UNEXPECTED 0) → DryRun CANDIDATE_ALLOWED → VERIFY PASS → 승격·기준 포인터 freeze(14:33:42)
- 변경 파일: `web/src/modules/settings/dataCollectionStatus.ts`·`.test.ts`·`DataCollectionView.tsx`, `governance/RESOURCE_REGISTRY.json`, 이 로그
- 검증: vitest settings 93건, `tsc --noEmit` 통과, 증거 3종 `143318`·gitSha `d03a0b4`. 화면은 로그인 필요로 직접 확인 못 함 → API 값으로 계산 시 21개 완료, 추가 수집 필요 3개(구매 키워드 12-07, 광고 성과(API) 12-08, 키워드 월검색량 12-09: 로컬 DB에 실제 누락)
- 남은 문제 / 다음 작업: NAS 배포는 사용자가 "잠시"로 보류(배포 스크립트 분석부터 재개). 커밋 미푸시

## 2026-12-09 13:00 · Claude Code · 수집 화면: 메뉴 동기화로 받은 항목을 수집 완료로 표시
- 상태: 로컬 재빌드·승격 완료 (`analytics_20261209_120408`, 12:04). NAS 미반영
- 브랜치/커밋: `block-collection-sync-badge` (`canonical/main` `e58ceee`에서 분기). 지식사전 미커밋 작업은 `block-km-list-approval`에 WIP 커밋으로 보존
- 한 일:
  - 사용자 지시 "상태는 수집 완료로 표시해야 한다"
  - API: 메뉴 동기화 가져오기 때 행을 받은 수집 항목별로 `app_settings`의 `menu_sync_receipt:<task_id>`에 받은 시각·기간·행 수를 기록(같은 날은 누적). `/collection/tasks` 응답에 오늘(KST) 기록만 `menu_sync_receipt`로 내려줌
  - 화면: 오늘 동기화 기록이 있고, 빠진 날짜·계산 오류·진행 중이 없고, 이 PC의 마지막 실행보다 동기화가 나중이면 "수집 완료 (NAS 동기화)"로 표시하고 상단 집계도 완료로 셈
  - `collection_job_run`은 계속 만들지 않음(L2 원칙 유지: 자동 재시도·부분 실패 판단은 수집기 기록만 사용). 이후 실제 수집 결과가 나오면 그 결과가 우선
- 변경 파일: `api/menu_sync_collection_status.py`, `api/main.py`, `api/test_menu_sync_api.py`, `web/src/modules/settings/dataCollectionStatus.ts`, `.test.ts`, `DataCollectionView.tsx`
- 검증: API `test_menu_sync_api`·`test_menu_sync_summary` 32건 OK(오프라인 컨테이너), vitest settings 92건 OK, `tsc --noEmit` 통과
- 재빌드(사용자 승인 "재빌드 진행"): Candidate `releases/_candidates/analytics_20261209_120324`를 `git archive 5a1bf29 api web`으로 만들고 143010 대비 BASELINE_UNCHANGED 729·APPROVED_MODIFIED 9·UNEXPECTED 0(이전 실행기 수정 `e58ceee` 3파일 포함). DryRun CANDIDATE_ALLOWED → 실제 실행 VERIFY PASS → 승격·기준 포인터 freeze(12:04:35). 증거 3종 `120408`·gitSha `5a1bf29`, `/collection/tasks` 25개 항목 모두 `menu_sync_receipt` 필드 확인(아직 기록 없음). `governance/RESOURCE_REGISTRY.json` 실행 태그 갱신·보호 태그 추가
- 남은 문제 / 다음 작업: 메뉴 동기화를 한 번 더 해야 표시됨(11:38 동기화는 새 코드 이전이라 기록 없음). NAS 반영은 별도 승인. `verify-host-agent-release`는 Host Agent 본체 변경이 없어 실행 안 함

## 2026-12-09 12:00 · Claude Code · 로컬 Host Agent 실행기 설치본 우선 실행
- 상태: 완료(코드). 운영 반영은 다음 표준 재빌드 때
- 브랜치/커밋: `canonical/main` (원격 미푸시)
- 한 일: 메뉴 동기화 "스크립트 이상: Agent 재설치 필요" 원인 조사. 11:12 데이터 수집 화면의 로컬 "Host Agent 실행기(cmd)"가 정상 설치본 Agent를 강제 종료하고 레포 모드 Agent를 띄움 → 레포 모드는 `menuSyncScripts=repo_unverified`로 메뉴 동기화 차단. 사용자가 설치본으로 수동 교체(11:26). 로컬 실행기를 설치본 우선(레포 모드 Agent는 `/shutdown` 후 교체, 메뉴 동기화 중이면 교체 안 함, 설치본 실패 시 레포 자동 전환 안 함, 설치본 없을 때만 레포)으로 수정
- 변경 파일: `web/public/local/Start-Analytics-HostAgent.ps1`, `web/public/local/Run-Start-Analytics-HostAgent.cmd`(재생성), `tools/test-public-host-agent-launchers.ps1`(설치본 우선·구문 검사 추가), `web/public/nas/Run-Install-Analytics-HostAgent.cmd`(현재 NAS 설치 파일 기준 재생성, prebuild 결과와 동일)
- 검증: 수정 cmd 실제 실행 — 설치본 같은 버전 실행 중 → 재시작 없음, exit 0, Agent·Worker PID 그대로. 시험 스크립트의 로컬 실행기 항목 PASS. 못 한 검증: 레포 모드 Agent가 떠 있을 때 교체 동작(일부러 레포 모드를 띄워야 해서 생략)
- 기존 실패(이번 변경 무관): `test-public-host-agent-launchers.ps1`의 NAS 설치 파일 "기존 작업 재사용" 안내 검사는 HEAD에서도 실패
- 묻지 않고 진행한 결정: Host Agent 버전은 올리지 않음(설치본 내부 실행기·NAS 실행기는 변경 없음). 메뉴 동기화 화면 문구(`repo_unverified`→"재설치 필요")는 그대로
- 남은 문제 / 다음 작업: 다음 표준 재빌드 때 웹 배포 파일에 반영. 설치본 실행기 `Test-InstalledAgentCurrent`가 버전만 비교해 같은 버전 레포 모드 Agent를 "실행 중"으로 보는 점은 후속 검토

## 2026-12-09 11:30 · Claude Code · 수자타 AI 지식사전 UI·승인 간소화 진행 현황 분석·인계
- 상태: 완료(분석·인계 문서). 구현 재개는 사용자 방향 결정 대기
- 브랜치/커밋: `canonical/main` (인계 문서·이 로그만, 원격 미푸시)
- 한 일: Cursor 대화 `45c5996f`(11-19~12-01)와 격리 미리보기 `_investigation_runs\sujata_km_preview_20261127\new`, 재설계 파일럿 `sujata_v2_pilot`을 읽기 전용으로 분석. 인계 문서 `docs/sujata-ai-knowledge/HANDOVER_KM_UI_SIMPLIFY_20261209.md` 작성
- 변경 파일: 위 인계 문서, 이 로그
- 검증: 미리보기 변경 12개 파일은 `5151b96` 이후 `canonical/main`에서 변경 없음, 인증 2개 제외 패치 `git apply --check` 통과. km-shadow 미커밋 E 충돌 검사 = 미리보기 파일과 동일
- 묻지 않고 진행한 결정: 인계 문서 위치 `docs/sujata-ai-knowledge/`
- 남은 문제 / 다음 작업: UI 간소화는 미리보기에서 Owner 검토까지 완료됐으나 11-28 Owner "기존 지식 사전 개선 중단·재설계" 결정으로 정지. 재개하려면 그 결정 변경 확인 필요. 승인 저장 스위치 OFF·정답표 0행이라 반영해도 실제 승인 저장·기계 판정 운영 사용 불가. 재설계 파일럿은 B01 불합격 후 E017·E025 특별 검수 대기

## 2026-12-09 10:55 · Claude Code · Block L3 이어받기 확인 (Cursor 종료 후 독립 검증)
- 상태: 완료 (코드 변경 없음, Block L3는 Cursor가 16:20 종료)
- 브랜치/커밋: `canonical/main` — Cursor 17:05 후속 기록(미커밋으로 남아 있던 Registry·로그)을 `952a0f4`로 커밋, 이 항목은 다음 커밋. 원격 푸시는 사용자 확인 대기, 로컬 `main`은 `8c9b31e`에 그대로(Hook이 `git branch -f` 차단)
- 한 일: 12-08 13:54 이어받기 요청 시 Cursor가 폴더를 수정 중이어서 대기 → `101ee5c` 커밋 후 독립 시험(파일 수정 없음). 오늘 로컬·NAS 비교 재확인
- 변경 파일: 이 로그(그리고 Cursor가 작성한 17:05 항목·`governance/RESOURCE_REGISTRY.json` 커밋만)
- 검증: API `test_menu_sync_summary`+`test_menu_sync_api` 31 OK(호스트 Python에 fastapi 없어 api 이미지 114055 임시 컨테이너 `--network none`, 소스 읽기 전용 연결), `menu_sync_reconcile_gap.test.py` ALL PASS, vitest MenuSyncView 18/18, typecheck·verify-host-agent-release PASS. 12-09 비교: 로컬·NAS 실행 태그 143010, CODE MATCH fd773a7ca65a8cd0(737/737)·IMAGE MATCH·POLICY DIFFERENT(의도)
- 묻지 않고 진행한 결정: Cursor 미커밋 후속 기록 커밋(내용이 Registry와 일치, 상태 완료)
- 남은 문제 / 다음 작업:
  - `scripts/analytics_compare_local_nas.ps1`를 기본값으로 실행하면 이 저장소의 `releases/`를 봐서 CODE UNKNOWN이 나옴. 실행 기준 폴더(`runtime-root.json` → `D:\dev\ERP2-analytics-release-seo-20261130`)를 `-RepoRoot`로 줘야 MATCH. 기본값을 runtime-root에서 읽도록 고치는 것은 후속 검토
  - 오늘 06:00 광고 상품 순위·06:20 구매 키워드 NAS 예약 수집 관찰은 미확인

## 2026-12-08 17:05 · Cursor · Block L3 후속: NAS 수집 PC Host Agent 확인
- 상태: 완료
- 브랜치/커밋: `canonical/main` (Registry·이 로그만) → 원격 푸시 + `main` fast-forward
- 한 일: 16:20 항목의 PENDING "NAS 수집 PC Host Agent 20261208-1500 확인"을 사용자 NAS 화면(17:04) 확인으로 종료. 버전 일치(Web 요구·실행 Agent·실행 Worker 모두 20261208-1500), Host Agent 정상·Worker 대기·서버 연결됨
- 변경 파일: `governance/RESOURCE_REGISTRY.json`(Block L3 검증·pending), 이 로그
- 검증: 사용자 화면 근거. 수집 현황(화면): 오늘 완료 23, 실행 중 0, 수집 필요 1, 실패 0
- 묻지 않고 진행한 결정: 없음
- 남은 문제 / 다음 작업: 내일 06:00 광고 상품 순위·06:20 구매 키워드 NAS 예약 수집 관찰. 실제 실패 후 재개는 자연 발생 시 확인

## 2026-12-08 16:20 · Cursor · Block L3 메뉴 동기화 성능·대용량 처리 개선 (종료)
- 상태: 완료 (Block L3 CLOSED_WITH_RETENTION, 13:30 "진행 중" 항목 종료 — 공식 폴더 담당 해제)
- 브랜치/커밋: 구현 `101ee5c`(`block-l3-menu-sync-gap` → `canonical/main`), 이 기록 커밋은 `canonical/main` → 원격 푸시 + `main` fast-forward
- 한 일: 표·날짜별 지문 요약 API(`/menu-sync/summary`), 차이 날짜만 고른 묶음 내보내기, 동기화 스크립트 gap_v1(최대 30일 구간·행 상한 50,000 묶음·진행 파일·실패 구간부터 재개), Host Agent 20261208-1500(`/menu-sync/progress`), 화면(기본 최근 7일·기간 버튼·구간 진행·결과 요약 정리). Candidate `analytics_20261208_143010` 표준 재빌드·로컬 승격(14:31) → NAS DB 백업 → VerifyOnly → NAS M2 배포(14:39:15, 114055 → 143010)
- 변경 파일: `api/menu_sync_summary.py`(신규)·`menu_sync_collection.py`·`menu_sync_registry.py`·`menu_sync_api.py`·`schemas.py`·`main.py`, `scripts/menu-sync-db-reconcile.ps1`, `tools/host-agent.ps1`, `web/src/modules/settings/MenuSyncView.tsx`, `web/src/modules/hostAgentRelease.ts`, 설치 파일, 시험 3종, `governance/RESOURCE_REGISTRY.json`, 이 로그
- 검증: 스크립트 시험 17/17, API 메뉴 동기화 56 OK(전체 신규 실패 0), typecheck·vitest 18/18·verify-host-agent-release PASS, 증거 3종 143010, NAS 백업 434MB(표 105), 비교 CODE MATCH fd773a7ca65a8cd0·IMAGE MATCH·POLICY DIFFERENT(의도), NAS api 오류 0·Worker 같은 deviceId. 실제 동기화: 최근 7일 89,976행 비교·35,254행 전송·2,337행 반영·NAS api 최고 약 407MB / 08-01~10-29 3구간 1,869,773행 비교(99.7% 생략)·38,910행 전송·7,159행 반영·최고 약 494MB(기존 장애 4.9GB) / 최근 7일 재실행 전송 0·반영 0. 리뷰 로컬 → NAS 차단 유지, 수집 완료 기록 신규 0, ZIP 잔여 0. PENDING: NAS 수집 PC Host Agent 1500 확인(원격 버전 확인 수단 없음), 실제 실패 후 재개(자연 발생 없음, 시험으로만)
- 묻지 않고 진행한 결정: 배포 중 Host Agent 예약 업데이트 일시 중지 후 재활성화, 임시 파일·NAS 빈 임시 폴더 이름 지정 삭제, 설치 폴더의 사용하지 않는 오래된 host-agent.ps1은 손대지 않음
- 남은 문제 / 다음 작업: NAS 수집 PC 화면에서 Agent 20261208-1500 확인. 내일 06:00 광고 상품 순위·06:20 구매 키워드 NAS 예약 수집 관찰. 과거 기간 메뉴 동기화(08-01~10-29)는 이번에 완료

## 2026-12-08 13:30 · Cursor · Block L3 메뉴 동기화 성능·대용량 처리 개선
- 상태: 진행 중 (Cursor 담당 — 다른 Agent는 공식 폴더 수정 금지)
- 브랜치/커밋: `block-l3-menu-sync-gap` (기준 `9617fdd`)
- 한 일: 승인 범위 — 기본 기간 최근 7일, 최대 30일 자동 분할(+처리량 상한 초과 시 더 작게), DB 내부 표·날짜 지문 비교, 차이 날짜만 전송, 구간별 진행·실패 구간부터 재개, 날짜 없는 메뉴 1회 처리 → Host Agent 신규 버전 → 표준 재빌드·로컬 승격 → NAS 배포 → 실제 검증 → 정리
- 남은 문제 / 다음 작업: 진행 중

## 2026-12-08 13:10 · Cursor · NAS Analytics API 메모리 고갈 중단·복구 + 메뉴 동기화 빈 곳만 보내기 분석
- 상태: 완료(복구) / 다음 Block 계획(메뉴 동기화 빈 데이터만 동기화) 승인됨, 설계 전
- 브랜치/커밋: `canonical/main` (이 로그만, 코드 변경 없음)
- 한 일: 사용자 2차 양방향 메뉴 동기화(01-01~12-08, 9개 메뉴) 중 2단계 NAS 받기 234만 행 비교 → 추가 0행. 3단계 NAS 묶기에서 NAS api 4.9GB, 13:02:35 `analytics-nas-api` 강제 종료(exit 137, OOMKilled=false = 운영체제 메모리 정리로 추정, 재시작 설정 없음). 사용자 승인 범위로 같은 컨테이너 `docker start`(13:06:56, 이미지 114055 그대로). 같은 날 06-10~07-31 경로 수집 SUCCESS(엑셀 1회·52일·3,684건·44초)도 확인
- 변경 파일: 이 로그
- 검증: NAS api·web 114055/64ecd63, 승인 가이드 06061354ddb3, Worker 재연결, 재시작 후 오류 0, 진행 중 수집 0, 가용 메모리 5.3GB, ERP2 컨테이너 2주 가동 유지(영향 없음). 중단 시간 약 4분 20초
- 분석: 묶기는 기간 안 모든 행을 메모리에 올려 보내고(`export_collection_sync_bundle` → `query.all()`), 받는 쪽에서만 빈 행을 고름. 수집 메뉴 표 23개 표·날짜별 건수 비교(양쪽 약 3초): 로컬→NAS 차이 14개 날짜 895행, NAS→로컬 186개 날짜 14,262행(대부분 오늘 NAS 구매 키워드 검색어 자료) — 전체 묶기 대비 99% 이상 감소 가능. 기존 `/menu-sync/inventory`도 행 전체를 올려 큰 표에 부적합 → DB 집계(표·날짜별 건수+키 지문) 방식 필요
- 묻지 않고 진행한 결정: 없음(동기화 중단·api 재시작은 사용자 선택)
- 남은 문제 / 다음 작업: 다음 Block — 메뉴 동기화 빈 데이터만 동기화(가벼운 표·날짜 지문 API, 양방향 동기화 스크립트 차이 날짜만 묶기, Host Agent 새 버전, 표준 재빌드·NAS 배포는 별도 승인). 그 전까지 메뉴 동기화는 최근 1~2주 기간으로만 실행. 후속 검토: NAS api 재시작 설정 부재(NAS compose는 보호 대상이라 별도 승인 필요)

## 2026-12-08 12:55 · Cursor · Block M4 NAS 배포 + 실제 60일 기간 수집 확인 (종료)
- 상태: 완료 (Block M4 CLOSED_WITH_RETENTION, 운영 안정화 단계로 전환)
- 브랜치/커밋: `canonical/main` (Registry·이 로그만, 코드 변경 없음) → 원격 푸시 + `main` fast-forward. 12:43 Claude Code 기록 커밋 `49152f8` 이어받음(겹침 없음, 그 항목은 완료 상태)
- 한 일: NAS DB 백업(`analytics_nas_db_pre_114055_deploy_20261208_114544.dump`, 434MB, 표 105) → VerifyOnly PASS → 사용자 메뉴 동기화 중 NAS 메모리 고갈 발견(NAS → 로컬 묶기 01-01~12-08 9개 메뉴, api 4.4GB·스왑 6.4GB) → 사용자 선택으로 멈춘 묶기 프로세스(PID 4380)만 종료, NAS api 같은 이미지(010857) 재시작으로 메모리 회복(가용 0.3→5.5GB) → 사용자 지시로 M2 배포 exit 0(12:44:55, 010857 → 114055) → 비교 → 사용자가 NAS 화면에서 08-13~10-29 수집 실행
- 변경 파일: `governance/RESOURCE_REGISTRY.json`(Block M4 종료·검증·nasReferencedTags 114055), 이 로그
- 검증: CODE MATCH ace0d139e4509aaa·IMAGE MATCH·POLICY DIFFERENT(의도), NAS installer 0100, api 오류 0, Worker 같은 deviceId 재연결. 실제 수집 65초, 경로만 파일 2개(60일·18일), 5,242건, 경로 성공 78일·실패 0, 수집 범위 경로 부족 0/120, 날짜마다 일별 합계 1행, 범위 밖 경로·채널상품 행 변경 없음, 화면 = DB. 회사 수집 PC Agent 0100은 11:11 실행이 경로를 다시 받지 않은 동작으로 간접 확인. 무실적 날짜·기간 일부 실패 재수집은 실제 대상 없어 PENDING(단위 시험만)
- 묻지 않고 진행한 결정: 없음(동기화 중단·NAS api 재시작·배포는 사용자 선택/지시)
- 남은 문제 / 다음 작업: 메뉴 동기화 NAS → 로컬 받기는 기간을 좁혀 다시 실행. 내일 06:20 NAS 예약 수집 관찰. 광고 상품 순위 차단 관찰(NAS 단독)

## 2026-12-08 12:50 · Claude Code · Block M4 로컬 승격 사후 기록 (analytics_20261208_114055)
- 상태: 완료(기록) / NAS 실제 배포는 승인 대기
- 브랜치/커밋: `canonical/main` (Registry·이 로그만, 코드 변경 없음) → 원격 푸시 + `main` fast-forward
- 한 일: 11:30 항목 이후 Block M4 Candidate `analytics_20261208_114055`(64ecd63, 변경 4, UNEXPECTED 0) 생성 → 표준 재빌드·검증·승격(REBUILD_EXIT=0, 11:41) → NAS `-LocalRelease -VerifyOnly` PASS(11:49)까지 실행됐으나 Registry·로그 기록이 빠져 있어 운영 폴더 증거(`_backups\blockm4_promotion_20261208`)로 확인 후 기록
- 변경 파일: `governance/RESOURCE_REGISTRY.json`(runtime current 114055·previous 010857·gitSha 64ecd63, 보호 태그 추가, Block M4 항목 신규), 이 로그
- 검증: 증거 3종 12:41 재확인(컨테이너·`/version.json`·`/api/version` = 114055 / 64ecd63), master lock·운영 기준점 114055(previous 010857), VerifyOnly 로그 NAS lock 010857 → 114055 FORWARD. Registry JSON 유효. 실제 60일 기간 내려받기는 미실행(PENDING)
- 묻지 않고 진행한 결정: 새 재빌드는 하지 않음(이미 승격됨). 저장소의 오래된 미추적 파일(10~12월 다른 Block 문서·코드, `nas_deploy_files_*`의 Firebase admin env 포함)은 이번 작업과 무관해 커밋하지 않음
- 남은 문제 / 다음 작업: (승인 필요) 회사 내부망에서 NAS DB 백업 → `-LocalRelease -VerifyOnly` 재확인 → 114055 NAS 배포 → NAS 다음 구매 키워드 수집에서 60일 기간 확인. M3 PENDING(채널상품 엑셀 NAS 반영, 수집 PC Agent 0100)도 유지

## 2026-12-08 11:30 · Cursor · Block M4 구매 키워드 최대 60일 기간 수집
- 상태: 완료(코드·검증) / 재빌드·승격·NAS 배포는 승인 대기
- 브랜치/커밋: `block-m4-purchase-query-60day` → `canonical/main` fast-forward (원격 푸시 + `main` fast-forward)
- 한 일: 부족 날짜를 1일씩 받지 않고, 기준(검색어/경로·검색어/채널상품)마다 이어진 부족 날짜를 최대 60일(시작·종료일 포함) 기간으로 묶어 작업 주소를 만든다(`_purchase_keywords_query_ranges`). 이미 저장된 날짜를 사이에 두고는 잇지 않아 저장 자료를 다시 받지 않는다. 두 기준 기간이 같으면 한 주소로 합침. 기간 결과의 성공·실패 날짜를 기간 전체 날짜로 집계(`_purchase_query_result_dates`). 작업 응답·params에 `query_ranges` 추가. 화면 안내 문구에 60일 묶음 설명 추가. Host Agent는 이미 기간 지정·파일 기간 검사·기간 업로드를 지원해 변경 없음(0100 유지)
- 변경 파일: `api/main.py`, `api/test_purchase_query_product.py`, `web/src/modules/settings/DataCollectionView.tsx`, `...period-collection.test.tsx`
- 검증: 구매 키워드 API 32건 OK(신규 2건: 60일·저장 날짜 분할, 기간 결과 날짜 집계), API 전체 1801건 실패 목록 = 변경 전 1799건 실패 목록(신규 실패 0), 설정 화면 vitest 7건 통과, typecheck PASS, verify-host-agent-release PASS(0100). 실제 스마트스토어 60일 기간 내려받기는 미실행(PENDING)
- 묻지 않고 진행한 결정: 저장된 날짜를 사이에 둔 부족 구간은 잇지 않음(덮어쓰기 방지), 기준별로 따로 묶음
- 남은 문제 / 다음 작업: 승인 시 Candidate → 표준 재빌드·로컬 승격 → NAS DB 백업 → `-LocalRelease -VerifyOnly` → NAS 배포 → NAS 다음 수집에서 60일 기간 내려받기 실제 확인

## 2026-12-08 10:30 · Cursor · NAS 배포 analytics_20261208_010857 (L2·M·M2·M3)
- 상태: 완료 (후속 자료 반영·수집 PC 업데이트 PENDING)
- 브랜치/커밋: `canonical/main` (Registry·이 로그만, 코드 변경 없음)
- 한 일: NAS DB 백업(`analytics_nas_db_pre_010857_deploy_20261208_101235.dump`, 434MB, 목차 610·표 데이터 104 = 실제 104) → `-LocalRelease -VerifyOnly` PASS → NAS 10:16 광고 상품 순위 자동 재수집 종료(SUCCESS, 오늘 384/384) 확인 후 M2 배포 exit 0 (164211 → 010857 FORWARD, 10:19:05). 배포 기록 `releases\_nas_deploys\analytics_20261208_010857__20261208_101905.json`
- 변경 파일: `governance/RESOURCE_REGISTRY.json`(operatingPhase.nasDeployment_20261208·collectionHost_20261208, M3 DEPLOYED)
- 검증: 비교 CODE MATCH·IMAGE MATCH·POLICY DIFFERENT(NAS 승인 가이드 의도), NAS installer Host Agent 0100, NAS 표 104→105(검색어/채널상품 신규), 기존 구매 표 유지, api 오류 로그 0, 진행 중 수집 0
- 묻지 않고 진행한 결정: 자동 재수집 끝날 때까지 배포 대기, 메뉴 동기화(로컬→NAS)는 판매/구매 메뉴 8개 표를 함께 보내 NAS 운영 자료를 덮을 위험이 있어 실행 안 함
- 남은 문제 / 다음 작업: NAS 검색어/채널상품 표 0행 — 원본 엑셀 3개가 내려받기 폴더에 없어 업로드 미실행(원본 재확보 필요). 회사 수집 PC 화면에서 Host Agent 0100 업데이트. 다음 NAS 06:20 구매 키워드 수집에서 기준별 동작 확인

## 2026-12-08 09:05 · Cursor · 광고 상품 순위 누락 원인 조사 + 로컬 수집 중지(NAS 단독 수집 운영)
- 상태: 완료 (운영 시험 중)
- 브랜치/커밋: `canonical/main` (이 로그만, 코드 변경 없음)
- 한 일: 광고 상품 순위 누락 원인 조사(읽기 전용). 12-04 무렵부터 네이버 노출진단 `ad_rank_rate_limited` 증가(오늘 로컬 47·NAS 25/384), 로컬(집 PC)과 NAS(회사 PC)가 같은 광고 계정을 06:00에 동시 조회, 혼자 실행 때도 차단(로컬 08:36 11회·NAS 08:08 7회) → 계정 단위 제한 추정. Host Agent는 차단 후 0.3초 즉시 재시도·대기 없이 다음 조건 진행(10-11 이후 변경 없음). 사용자 지시로 로컬 수집 중지: 로컬 화면에서 매일 자동 실행 23개 OFF, 광고 상품 순위는 09:46 예약 자동 재수집 취소를 위해 작업 활성화도 OFF. NAS 설정 변경 없음
- 변경 파일: 없음(운영 설정은 화면 경로로 로컬 DB `collection_task_config`만 변경)
- 검증: 로컬 DB에서 schedule_enabled 전부 false, 비활성은 광고 상품 순위 1개, 신규 작업 0. NAS 23개 수집기 예약 켜짐 확인. 메뉴 동기화가 23개 수집기 대상 표를 모두 포함(GFA 전략·콘텐츠 소구는 동기화 후 로컬 재계산) 코드 확인
- 묻지 않고 진행한 결정: 작업 활성화는 광고 상품 순위만 끔(다른 수집기는 수동 실행 가능하게 유지). 자동 재수집은 작업 활성화만 확인하므로 예약 OFF만으로는 막히지 않음
- 남은 문제 / 다음 작업: 메뉴 동기화(NAS→로컬)로 데이터 공유 운영 확인. 내일 NAS 단독 06:00 수집에서 차단이 줄어드는지 확인. 줄지 않으면 차단 시 대기·간격 늘리기 코드 개선(Host Agent 신규 버전) 필요. 로컬 수집 재개 시 화면에서 다시 켬(시간 값은 보존됨)

## 2026-12-08 00:45 · Cursor · Block M3 구매 키워드 기준별 독립 수집
- 상태: 완료 (이 폴더 수정 담당 해제, NAS 단계 대기)
- 브랜치/커밋: `block-m3-basis-independent` `758f4b0`·`d464e09` → `canonical/main` fast-forward, Registry·이 로그는 다음 커밋(원격 푸시 + `main` fast-forward)
- 한 일: 수집기 1개·실행 버튼 1개·예약 1개 유지. 날짜마다 비어 있는 기준만 수집(`analyticsQueryBases`), 경로 방문 0인 날 정상 완료, 기준별 결과(`basis_results`)·실패 분리·실패 기준만 자동 재수집, Host Agent `2026.12.08-query-basis-m3 / 20261208-0100`(기준별 순차 실행, 개별 오류 시 다른 기준 계속, 공통 오류는 기존 보호대로 중단), 카드 앞면 기준별 보유 기간·추가 수집 일수·이전 기간 미보유·마지막 자동 수집·다음 수집 대상. 1차 승격(010231) 후 기간 수집 안내 문구가 이전 동작을 설명해 정정·재승격 → 운영 `analytics_20261208_010857`(직전 010231). NAS 최종 배포 대상 = 010857
- 변경 파일: `api/main.py`, `api/test_purchase_query_product.py`, `tools/host-agent.ps1`, `tools/test-host-agent-purchase-query-basis.ps1`(신규), `web/src/modules/hostAgentRelease.ts`, `web/public/nas/Install-Analytics-HostAgent.ps1`, `web/src/modules/settings/DataCollectionView.tsx`, `...period-collection.test.tsx`, `governance/RESOURCE_REGISTRY.json`
- 검증: typecheck·verify-host-agent-release PASS(0100), API 구매 35건 OK·API 전체 신규 실패 0, Host Agent 기준별 시험 14/14, 설정 화면 vitest 84건 통과·전체 신규 실패 0, 표준 재빌드 2회 exit 0, 증거 3종 010857/d464e09, DB 건수 전후 동일, 실제 브라우저 접힌 화면·자세히 확인(캡처는 runtime `_backups\blockm3_promotion_20261208`), 개발 PC Host Agent 화면 자동 업데이트 2200→0100(설치본 = 저장소 파일, Worker 서버·deviceId 그대로). 실제 스마트스토어 기준별 수집과 과거 142일 내려받기 가능 여부는 미실행(PENDING)
- 묻지 않고 진행한 결정: 안내 문구 정정을 위한 2차 Candidate·재빌드(같은 Block 승인 범위), 카드 표시 문구 구성
- 남은 문제 / 다음 작업: 회사 내부망에서 NAS DB 백업 → `-LocalRelease -VerifyOnly` → 010857 배포 → 채널상품 엑셀 NAS 반영 → NAS 수집 PC Agent 0100 → 실제 수집 1회로 기준별 동작 확인 → NAS 화면·L2 검증

## 2026-12-07 23:45 · Cursor · Block M2 UI 보완: 구매 키워드 카드 앞면 기준별 상태
- 상태: 완료 (이 폴더 수정 담당 해제, NAS 단계 대기)
- 브랜치/커밋: `block-m2-basis-card-face` `68e75bd` → `canonical/main` fast-forward, Registry·이 로그는 다음 커밋(원격 푸시 + `main` fast-forward)
- 한 일: 사용자 A안 승인. 카드 1개 유지, 검색어/경로·검색어/채널상품 상태(자동 수집 최근 기준일·건수 / 엑셀·수동 업로드 / DB 보유 / 미수집)를 접힌 카드 앞면에 각각 한 줄로 표시. API `purchase_query_basis`(자동 수집과 파일 업로드 분리, 읽기 전용). Candidate `analytics_20261207_234539`(변경 4, UNEXPECTED 0) → 표준 재빌드·승격 → 운영 234539(직전 231324). NAS 최종 배포 대상 = 234539
- 변경 파일: `api/main.py`, `api/test_purchase_query_product.py`, `web/src/modules/settings/DataCollectionView.tsx`, `...period-collection.test.tsx`, `governance/RESOURCE_REGISTRY.json`
- 검증: typecheck·verify-host-agent-release PASS(2200), 설정 화면 vitest 83건 통과, vitest 전체·API 전체 신규 실패 0, 증거 3종 234539/68e75bd, DB 건수 전후 동일, 실제 브라우저 접힌 화면·자세히 화면 확인(캡처는 runtime 증거 폴더)
- 묻지 않고 진행한 결정: 표시 문구·배지 구성, 자동 수집/업로드 구분 기준을 source 값으로 정함
- 정정·참고: 재빌드 명령은 23:46:38에 정상 완료(DONE)됐으나 실행 도구가 종료 신호를 받지 못해 화면상 대기로 남았고, 사용자가 00:32에 중단함. 운영 상태에는 영향 없음
- 남은 문제 / 다음 작업: 회사 내부망에서 234539 NAS 통합 배포(백업 → VerifyOnly → 배포 → 엑셀 3개 업로드 → Agent 2200·Worker 확인 → 실제 수집으로 채널상품 '자동 수집 정상' 전환 확인 → NAS 화면 → L2 동기화 검증)

## 2026-12-07 23:15 · Cursor · 로컬 최종 통합 표준 재빌드 (L2·M·M2 포함)
- 상태: 완료 (이 폴더 수정 담당 해제, NAS 단계 대기)
- 브랜치/커밋: 빌드 소스 `canonical/main` `490a0eb`, Registry·이 로그는 다음 커밋(원격 푸시 + `main` fast-forward)
- 한 일: 사용자 지시로 최종 통합 릴리스 확정 목적의 표준 재빌드 실행. Candidate `analytics_20261207_231324`(736파일, 변경 0, UNEXPECTED 0) → 재빌드·검증·승격 exit 0 → 운영 `analytics_20261207_231324`(직전 223820). NAS 최종 배포 대상 = 231324
- 변경 파일: `governance/RESOURCE_REGISTRY.json`, 이 로그 (프로그램 코드 변경 없음)
- 검증: typecheck·verify-host-agent-release PASS(2200), 증거 3종·lock·기준점 231324/490a0eb, API 1741건 실패 목록 223820 이미지와 동일(신규 0), vitest 실패 27건(기존 기준, web 소스 변경 0), DB 표 112개·구매 표 3개 건수 전후 동일, 수집 메뉴·DB 수집 범위·상품 #1 구매기여도·메뉴 동기화 정책 ON 화면 확인
- 묻지 않고 진행한 결정: 정리 도구 DryRun만 실행하고 이전 이미지 2세트·lock 사본 14개는 미삭제(이번 작업 자원 아님, HOLD)
- 정정: 기록 커밋 `5e1403e`의 Registry JSON 문법 오류(쉼표 누락·항목 위치)를 다음 커밋에서 수정. 빌드 소스 `490a0eb`의 Registry는 정상이며 Registry는 프로그램 이미지에 포함되지 않음
- 남은 문제 / 다음 작업: 회사 내부망에서 231324 NAS 통합 배포(백업 → VerifyOnly → 배포 → 엑셀 3개 업로드 → Agent 2200·Worker 확인 → 실제 수집 → NAS 화면 → L2 동기화 검증)

## 2026-12-07 23:10 · Cursor · Block M2 최종 Review 반영 (기록만)
- 상태: 완료 (Block M·M2 로컬 PASS 확정, NAS 단계 대기)
- 브랜치/커밋: `canonical/main` 이 항목과 같은 커밋
- 한 일: 사용자 Review 결정을 Registry Block M `finalReview20261207`에 기록. 운영 기준 223820·Agent 2200, NAS는 223820 한 번만 배포(215341 중간 배포 없음), 내 상품 추적 화면은 7개 중 2개 확인으로 기록, '채널상품 확인 전' 표시는 정상 상태로 인정, Worker 연결 변경 금지
- 변경 파일: `governance/RESOURCE_REGISTRY.json`, 이 로그
- 검증: 추가 개발·시험·빌드 없음(지시). Registry JSON 유효성만 확인
- 묻지 않고 진행한 결정: 새 규칙 `main-branch-sync.mdc`에 따라 푸시할 때 `main`도 함께 맞춤
- 남은 문제 / 다음 작업: 회사 내부망에서 L2·M·M2 통합 작업 — NAS 백업 → VerifyOnly → 223820 배포 → 엑셀 3개 NAS 업로드(05:20 전) → Agent 2200·Worker 확인 → 실제 구매 키워드 수집(두 기준) → NAS 화면 → L2 동기화 검증 → Registry·정리

## 2026-12-07 22:55 · Claude Code · main 동기화 규칙 추가
- 상태: 완료
- 브랜치/커밋: `canonical/main` 이 항목과 같은 커밋 → 규칙대로 `main` fast-forward, 두 브랜치 원격 푸시
- 한 일: 공용 규칙 `.cursor/rules/main-branch-sync.mdc` 추가(Cursor·Claude Code 모두 적용, `CLAUDE.md` import 추가). `main`은 `canonical/main`의 거울 브랜치로, 통합·푸시 때마다 `git fetch . canonical/main:main` + `git push origin canonical/main main`으로 맞춘다. fast-forward가 안 되면 덮어쓰지 않고 `HOLD_MAIN_NOT_FAST_FORWARD`로 보고
- 변경 파일: `.cursor/rules/main-branch-sync.mdc`, `CLAUDE.md`, 이 로그
- 검증: 푸시 후 네 브랜치(로컬·원격 `main`, `canonical/main`) 같은 커밋 확인
- 묻지 않고 진행한 결정: 규칙 커밋을 `canonical/main`에 직접 커밋(규칙·로그만 변경)
- 남은 문제 / 다음 작업: Cursor 쪽에서 새 규칙이 적용되는지는 다음 Cursor 작업 시 확인

## 2026-12-07 22:50 · Claude Code · main을 canonical/main에 맞춤
- 상태: 완료
- 브랜치/커밋: `main` `f9e69d5` → `eb70676` fast-forward (로컬·원격), 이 로그 커밋 후 `main`·`canonical/main` 모두 같은 커밋으로 다시 맞춤
- 한 일: 사용자 지시로 `main`을 `canonical/main`과 같게 맞춤. `main`이 `canonical/main`의 조상이라 병합 커밋 없이 fast-forward만 사용(커밋 손실 없음, 강제 푸시 없음). 원격 `main`도 `36246aa` → `eb70676`
- 변경 파일: 이 로그만
- 검증: 푸시 전 Cursor 미푸시 4커밋(`1f6ceaa`~`eb70676`) 점검(20MB 초과 파일·비밀값 패턴·민감 파일명 없음), 푸시 후 `main` = `canonical/main` = `origin/main` = `origin/canonical/main` 확인
- 묻지 않고 진행한 결정: Cursor가 만든 미푸시 4커밋을 함께 원격에 푸시(사용자 지시 "main도 맞춰줘" 범위로 판단)
- 남은 문제 / 다음 작업: 앞으로 `main`을 계속 `canonical/main`과 같게 유지할지(매 통합 후 fast-forward), `main`을 공식 통합 브랜치로 바꿀지 규칙 결정 필요. 현재 규칙상 공식 통합 브랜치는 `canonical/main`

## 2026-12-07 22:40 · Cursor · Block M 추가 수정: 수집 메뉴에 검색어/채널상품 기준 표시
- 상태: 완료 (로컬 승격까지. 이 폴더 수정 담당 해제)
- 브랜치/커밋: `block-m2-collection-menu` `ebaef18` → `canonical/main` fast-forward, Registry·이 로그는 다음 커밋 (원격 미푸시)
- 한 일:
  - 사용자 지적: 수집 메뉴에 새로 수집하는 검색어/채널상품 자료가 안 보임. 원인은 purchase_keywords 대상 표(`target_tables`)에 새 표 누락, DB 수집 범위에 이전 표(~10-29)만 표시
  - 대상 표에 `naver_smartstore_search_query_product_daily` 추가, 기준별 미수집 날짜 분리(`_collection_purchase_keyword_missing_by_table`), 카드에 "기준별 저장"·기준별 누락 일수 표시, DB 수집 범위에 검색어 표 2개 추가
  - 표준 재빌드·승격 `analytics_20261207_223820`, 로컬 내 상품 추적 구매기여도 화면 확인
- 변경 파일: `api/main.py`, `api/test_purchase_query_product.py`, `api/test_purchase_query_report.py`, `web/src/modules/settings/DataCollectionView.tsx`, `...period-collection.test.tsx`, `governance/RESOURCE_REGISTRY.json`
- 검증: API 전체 신규 실패 0, vitest 신규 실패 0, typecheck·verify-host-agent-release PASS, 증거 3종 223820, 수집 메뉴·내 상품 추적 화면 확인. 시험 DB(SQLite)는 `source = any(...)`를 못 써 새 표 건수 시험은 운영 DB(Postgres)에서만 의미 있음
- 묻지 않고 진행한 결정: 카드 1개 유지(사용자 선택), 수집 없을 때 구매 키워드는 일반 누락 검사로 넘어가지 않게 함
- 남은 문제 / 다음 작업: NAS 배포 이미지는 223820으로 변경. 나머지 L2·M NAS 단계는 22:30 항목과 같음

## 2026-12-07 22:30 · Cursor · Block M 내 상품 추적 구매 기여도 복구 (로컬 완료, NAS 대기)
- 상태: 진행 중 (로컬 PASS, NAS 단계는 회사 내부망에서 Block L2와 통합 배포)
- 브랜치/커밋: `block-m-purchase-query-product` `9fd9dd9` → `canonical/main` 병합 `0e7f741`(원격 푸시됨, Claude Code 푸시에 포함), Registry `1f6ceaa`·이 항목 커밋(원격 미푸시)
- 한 일:
  - 검색어/채널상품 기준 구매 검색어 새 표 `naver_smartstore_search_query_product_daily`, 업로드 기준 자동 판별, `/purchase/keywords/daily` 빈 날짜 채움, Host Agent `2026.12.07-query-product-m / 20261207-2200`
  - 로컬 표준 재빌드·승격 `analytics_20261207_215341`, DB 백업 후 엑셀 3개(06-10~12-06) 로컬 반영: 180일·14765행·상품 9개·합계 불일치 0
  - 사용자 Review 반영: DB 호환성·재수집 범위·한 기준 실패 동작 코드 확인, NAS 전환 순서 Registry 기록, 다중 Agent 규칙 추가
- 변경 파일: `api/db.py`, `api/main.py`, `api/purchase_query_report.py`, `api/menu_sync_collection*.py`, `api/test_purchase_query_*.py`, `tools/host-agent.ps1`, `web/src/modules/hostAgentRelease.ts`, `web/public/nas/Install-Analytics-HostAgent.ps1`, `governance/RESOURCE_REGISTRY.json`, `.cursor/rules/multi-agent-workspace-isolation.mdc`
- 검증: API 전체 신규 실패 0, vitest 신규 실패 0, typecheck·verify-host-agent-release PASS, 증거 3종 215341. 못 한 검증: NAS 배포·NAS 화면·실제 두 기준 자동 수집(집에서 NAS 접속 불가)
- 묻지 않고 진행한 결정: 다른 Agent 커밋(0cf147d)과 파일 겹침 없음 확인 후 작업 폴더를 건드리지 않는 병합 커밋 생성, 기본 브랜치 전환
- 남은 문제 / 다음 작업:
  - 회사에서 L2·M 통합 배포: NAS 백업 → VerifyOnly → 215341 배포 직후 엑셀 3개 NAS 업로드(05:20 예약 수집 전) → 로컬·NAS Agent 2200 → 실제 수집 → NAS 화면 → L2 동기화 검증 → 종료 기록
  - 후속 검토: 한 기준만 실패한 날짜도 다음 재수집에서 두 기준을 모두 다시 내려받음(자료 손상 없음, 중복 다운로드). 기준 단위 재수집은 별도 코드 변경 필요
  - 이 폴더 수정 중에는 다른 Agent가 동시에 커밋·브랜치 전환하지 않도록 사용자 조율 필요(새 규칙)

## 2026-12-07 21:50 · Claude Code · canonical/main 원격 푸시
- 상태: 완료
- 브랜치/커밋: `canonical/main` `0e7f741` → `origin/canonical/main` 신규 생성 (원격 `main`은 그대로 `36246aa`)
- 한 일: 사용자 지시로 `canonical/main`을 처음 원격에 푸시. 푸시 범위(원격 `main` 이후 약 147커밋)에 20MB 넘는 파일, 비밀값 패턴(개인키·액세스 토큰), 민감 파일명 없음 확인
- 변경 파일: 이 로그만
- 검증: 푸시 후 로컬 `canonical/main` = `origin/canonical/main` 확인
- 묻지 않고 진행한 결정: 이 로그 항목 커밋·푸시
- 남은 문제 / 다음 작업:
  - 정정: 이전 항목의 "canonical/main은 원격에 푸시하지 않음"은 이 항목으로 바뀜
  - 푸시 직전 다른 세션이 Block M 병합(`9fd9dd9`, `0e7f741`, 21:43)을 `canonical/main`에 넣었고 함께 푸시됨. 이 폴더도 그 세션이 `canonical/main`으로 전환함
  - 원격 `main`은 계속 2026-10-11 상태. 정리 여부는 미정

## 2026-12-07 21:41 · Claude Code · Cursor → Claude Code 작업 환경 마이그레이션
- 상태: 완료 (Phase 1·2 + Phase 3 수정안)
- 브랜치/커밋: `chore/claude-code-migration` `45c11fb` (원격 푸시됨) → `canonical/main` 병합 `17b77d7`, 작업 로그 추가는 이 항목과 같은 커밋 (canonical/main은 원격에 푸시하지 않음)
- 한 일:
  - `CLAUDE.md`가 `.cursor/rules/*.mdc`를 원본 그대로 import (규칙 사본 없음, Cursor와 공용)
  - Claude Code 전용 규칙: `.claude/rules/claude-code-adapter.md`(Cursor 표현 해석), `.claude/rules/autonomy-and-approval.md`(되돌리기 쉬운 작업은 묻지 않음, 비용 큰 작업·운영 영향 작업만 승인)
  - `.claude/settings.json` 권한(차단 32 / 확인 14 / 허용 28) + 금지 명령 전체 검사 Hook `.claude/hooks/guard-bash.ps1`
  - 스킬: `analytics-git-management`(이전), `analytics-local-up`, `analytics-rebuild`, `analytics-compare-nas`, `analytics-nas-deploy-verify`
  - 공용 작업 로그(이 파일)와 공용 규칙 `.cursor/rules/agent-worklog.mdc` 추가
- 변경 파일: `CLAUDE.md`, `.claude/**`, `.cursor/rules/agent-worklog.mdc`, `docs/agent-worklog/WORKLOG.md`, `docs/claude-code-migration/CLAUDE_CODE_MIGRATION_DESIGN_V1.md`
- 검증: Hook 단위 시험 47건 PASS, 실제 세션에서 차단·통과 확인, 스킬 5개 로드 확인, settings JSON 유효. `.mdc` import 로드는 새 세션 `/memory`로 최종 확인 필요
- 묻지 않고 진행한 결정:
  - 병합 대상을 `main`(2026-10-27 정지, 최신 규칙 없음) 대신 공식 통합 브랜치 `canonical/main`으로 선택
  - Cursor를 계속 쓰므로 원래 Phase 3(규칙 원본을 `.claude/rules`로 이동)은 취소하고 공용 로그·공용 규칙 방식으로 대체
  - `.claude/rules`는 자동 로드되므로 `CLAUDE.md`의 중복 import 제거
- 남은 문제 / 다음 작업:
  - 사용자 개인 설정 `.claude/settings.local.json`은 사용자가 직접 생성함(커밋 대상 아님)
  - 이 폴더(`block-m-purchase-query-product`, Block M 미커밋 변경 있음)에서는 위 파일들이 미추적 상태로 보임. Block M을 `canonical/main`에 통합할 때 "untracked files would be overwritten"이 나면 내용이 같은지 확인 후 진행
  - 규칙 본문의 오래된 값(baseline `analytics_20260921_005100`, `C:\dev` 경로)은 원본 미정정, adapter 규칙에서 해석 보정 중
  - `main`과 원격 `origin/main`은 `canonical/main`보다 136커밋 뒤처져 있음 (이번 작업 범위 밖)
