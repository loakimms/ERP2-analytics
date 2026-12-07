---
name: analytics-local-up
description: >-
  Starts the local ERP2-analytics stack (web 5188, api 5189) from the existing
  lock without building. Use when the user says "analytics 로컬 기동해줘",
  "재기동만 해줘", or asks to start/restart local analytics without a rebuild.
---

# Analytics 로컬 기동

근거 규칙(SoT): `.cursor/rules/command-phrases.mdc`, `analytics-roll-back-prevention.mdc`, `ops-agent-process.mdc`.
이 스킬은 규칙을 다시 정의하지 않는다. 규칙과 다르면 규칙이 우선이다.

## 순서

1. 상태 확인 (4단계 절차 1단계): `git status -sb`, `docker ps`, `docker/analytics.local.lock`의 `ANALYTICS_IMAGE_TAG`, 등록된 운영 폴더(`pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\analytics_runtime_root.ps1 -Show`).
2. 기동은 등록된 운영 폴더에서만 된다. 현재 폴더가 운영 폴더가 아니면 스크립트가 `BLOCKED_NON_RUNTIME_ROOT`로 멈춘다. 이때 우회하지 말고 운영 폴더 경로와 함께 보고한다.
3. 실행:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\cmd-analytics-local.ps1
```

4. 증거 3종 확인:
   - 컨테이너 이미지 태그 = lock 태그
   - `http://localhost:5188/version.json`의 `imageTag`
   - `http://localhost:5189/api/version`의 `imageTag`
5. 한국어로 완료 브리핑: 기동 태그, 증거 3종 결과, 남은 문제.

## 금지

- `start-analytics*.ps1` 직접 실행, lock 없는 `docker compose up`, `--build`, 포트 변경으로 살리기 (Hook이 일부를 차단한다)
- `-ApplyConfigChange`는 compose 설정 변경을 반영하는 옵션이다. 사용자가 요청한 경우에만 쓴다.
