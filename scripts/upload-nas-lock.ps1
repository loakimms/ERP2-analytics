param(
  [string] $NasHost = '192.168.0.50',
  [string] $NasUser = 'admin2',
  [string] $NasPath = '/volume1/projects/ERP2-Dev/ERP2-analytics'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# The local docker/analytics.nas.master.lock is a copy written by local promotion, not the NAS state.
# Uploading it would replace the NAS runtime tag without reading the live NAS lock, keeping the previous lock
# or verifying the NAS images, so the NAS lock is written only by deploy-analytics-nas.ps1 -CandidateLock.
throw ('BLOCKED_NAS_LOCK_UPLOAD: the local NAS lock copy is never uploaded. ' +
  'Use scripts/deploy-analytics-nas.ps1 -CandidateLock docker/analytics.nas.candidate.lock -NasDbBackupPath <NAS backup> ' +
  '(run -VerifyOnly first); it reads the live NAS lock, keeps the previous lock and rolls back on failure.')
