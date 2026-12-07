---
name: analytics-nas-deploy-verify
description: >-
  Pre-deployment verification for sending the locally verified ERP2-analytics
  image to the NAS: runs deploy-analytics-nas.ps1 -LocalRelease -VerifyOnly
  with PowerShell 7 and reports the result. Does not perform the real M2
  deployment. Use when the user asks to check, prepare, or verify a NAS
  deployment ("NAS 배포 검증해줘", "NAS 배포 준비").
---

# Analytics NAS 배포 사전 검증 (`-VerifyOnly`)

근거 규칙(SoT): `.cursor/rules/command-phrases.mdc` ("동일 이미지 NAS 배포", "로컬 → NAS 표준 개발·배포 순서"), `block-approval-operation.mdc`.
이 스킬은 규칙을 다시 정의하지 않는다. 규칙과 다르면 규칙이 우선이다.

## 순서

1. 상태 확인: `governance/CURRENT_PRODUCTION_BASELINE.json`의 `runtimeTag`, `docker/analytics.master.lock`, 실행 중 로컬 이미지 태그가 같은지(LOCAL VERIFIED 전제).
2. NAS DB 백업 경로가 필요하다(`-NasDbBackupPath`). 배포 직전에 만든 백업 경로가 없으면 사용자에게 받는다. 경로를 임의로 지어내지 않는다.
3. 반드시 PowerShell 7(`pwsh`)로 실행한다. `powershell.exe`(5.1)는 `BLOCKED_NAS_DEPLOY_REQUIRES_PWSH7`.

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\deploy-analytics-nas.ps1 -LocalRelease -NasDbBackupPath <NAS 백업 경로> -VerifyOnly
```

4. 한국어로 보고: PASS/HOLD 판정과 Decision 코드(예: `HOLD_NAS_CODE_NOT_LOCALLY_VERIFIED`, `HOLD_NAS_POLICY_ASSET_UNAPPROVED`), NAS 승인 가이드(`policy/official_usage_guide_v2.json`) 지문 검사 결과.
5. 여기서 멈춘다. `-VerifyOnly` 없는 실제 M2 배포는 Block 승인 예외 5에 해당하는 별도 승인 대상이다. 사용자가 승인하면 같은 명령에서 `-VerifyOnly`만 빼고 실행하며, 이 명령은 `.claude/settings.json`에서 실행 전 확인 대상이다.
6. 배포 후에는 `analytics-compare-nas` 스킬로 CODE·POLICY·IMAGE 판정을 확인한다.

## 금지

- `-LocalRelease`와 `-CandidateLock` 동시 지정(`BLOCKED_NAS_DEPLOY_MODE_CONFLICT`)
- `upload-nas-lock.ps1`, `generate-analytics-nas-sync-files.ps1`, `verify-analytics-nas-after-copy.ps1` (Hook이 차단한다)
- 날짜 역행 전환 기록의 승인 근거를 임의로 채우기
