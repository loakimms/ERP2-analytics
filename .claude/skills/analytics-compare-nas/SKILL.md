---
name: analytics-compare-nas
description: >-
  Read-only comparison of the local ERP2-analytics release with the NAS
  (CODE / POLICY / IMAGE / FULL MATCH verdicts) via
  scripts/analytics_compare_local_nas.ps1. Use when the user says
  "analytics 로컬 NAS 비교해줘" or asks whether local and NAS run the same code
  or image.
---

# Analytics 로컬·NAS 비교 (읽기 전용)

근거 규칙(SoT): `.cursor/rules/command-phrases.mdc` ("analytics 로컬 NAS 비교해줘"), `analytics-operating-environment.mdc`.

## 순서

1. NAS(`192.168.0.50`)는 회사 내부 네트워크에서만 접속된다. 접속 실패 시 네트워크 위치를 먼저 의심하고 그대로 보고한다.
2. 실행:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\analytics_compare_local_nas.ps1
```

   결과를 남기려면 `-OutJson <경로>`를 쓴다. 산출물은 Git에 커밋하지 않는 위치(예: `artifacts/`)에 둔다.
3. 한국어로 보고: `CODE`, `POLICY`, `IMAGE` 각각의 판정과 `FULL MATCH / NOT FULL MATCH / UNKNOWN` 종합. 근거가 없으면 MATCH로 추정하지 않는다. DB 데이터 동일성은 비교 대상이 아니라고 밝힌다.

## 범위

- 로컬 docker 읽기, NAS SSH 읽기만 한다. 운영 서비스·lock·NAS 파일을 바꾸지 않는다.
- 불일치가 나와도 이 스킬에서 배포하지 않는다. 배포는 `analytics-nas-deploy-verify` 스킬과 별도 승인 절차를 따른다.
