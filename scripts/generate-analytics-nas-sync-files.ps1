<#
.SYNOPSIS
  (차단됨) NAS 동기화 파일 묶음(zip) 생성

.DESCRIPTION
  예전에는 로컬 docker/analytics.nas.master.lock 을 master lock 으로 덮어쓰고,
  그 lock·NAS compose·동기화/배포 스크립트를 zip 으로 묶어 사람이 NAS 에 복사하게 했다.
  이 경로는 NAS 실제 lock 을 읽지 않고, 이전 lock 보관·이미지 확인·백업·롤백 없이 NAS 실행 태그를 바꿀 수 있어 차단한다.
  NAS 배포는 deploy-analytics-nas.ps1 -CandidateLock (먼저 -VerifyOnly) 으로만 한다.
#>
param(
  [string] $OutDir = 'artifacts\nas-sync'
)

$ErrorActionPreference = 'Stop'

throw ('BLOCKED_NAS_SYNC_PACKAGE: no local NAS lock rewrite and no NAS lock/compose zip for manual copying. ' +
  'Use scripts/deploy-analytics-nas.ps1 -CandidateLock docker/analytics.nas.candidate.lock -NasDbBackupPath <NAS backup> ' +
  '(run -VerifyOnly first); it reads the live NAS lock, keeps the previous lock and rolls back on failure.')
