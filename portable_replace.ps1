param([Parameter(Mandatory=$true)][string]$Stage)
$ErrorActionPreference = 'Stop'
$Stage = [IO.Path]::GetFullPath($Stage)
$root = Split-Path -Parent $Stage
Set-Location -LiteralPath $root
$gate = Join-Path $root '.gvi-update-active'
$result = Join-Path $root '.gvi-update-result'
$stageName = Split-Path -Leaf $Stage
$ready = Join-Path $Stage 'ready'
$restart = $null
$applied = New-Object 'System.Collections.Generic.List[object]'
$keepStage = $false

function Assert-PlainPath([string]$base, [string]$relative) {
    $p = $base
    foreach ($segment in ($relative -split '/')) {
        if ($segment -notmatch '^[A-Za-z0-9_+@(). -]{1,160}$' -or $segment -match '[. ]$' -or
            $segment -match '^(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(\.|$)') { throw 'bad_path' }
        $p = Join-Path $p $segment
        $item = Get-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'bad_path' }
    }
    return $p
}

function File-Digest([string]$name) {
    if ([IO.File]::Exists($name)) {
        return (Get-FileHash -LiteralPath $name -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    if ([IO.Directory]::Exists($name)) { throw 'not_file' }
    return ''
}

function Invoke-WithFileRetry([scriptblock]$operation) {
    for ($i=0; $i -lt 25; $i++) {
        try { & $operation; return }
        catch [IO.IOException] {
            if ($i -eq 24) { throw }
            Start-Sleep -Milliseconds 200
        }
    }
}

function Start-Replacement([string]$version) {
    $env:GVI_UPDATE_STAGE = $stageName
    [IO.File]::Delete($ready)
    $script:restart = Start-Process -FilePath (Join-Path $root 'GeminiVoiceInput.exe') -WorkingDirectory $root -WindowStyle Hidden -PassThru
    $until = [DateTime]::UtcNow.AddSeconds(45)
    while ([DateTime]::UtcNow -lt $until) {
        if ($restart.HasExited) { throw 'restart_failed' }
        if ([IO.File]::Exists($ready)) {
            if ([IO.File]::ReadAllText($ready).Trim() -eq ("$($restart.Id) $version")) { return }
        }
        Start-Sleep -Milliseconds 100
    }
    throw 'restart_timeout'
}

if ($stageName -notmatch '^\.gvi-update-[A-Za-z0-9_]+$' -or
    [IO.File]::ReadAllText($gate).Trim() -cne $stageName) { exit 2 }

try {
    $old = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Stage 'handoff.json') | ConvertFrom-Json
    $running = Get-Process -Id ([int]$old.pid) -ErrorAction SilentlyContinue
    if ($running -and ([string]$running.StartTime.ToUniversalTime().ToFileTimeUtc() -ne [string]$old.created -or
        $running.Path -ne (Join-Path $root 'GeminiVoiceInput.exe'))) { throw 'old_identity' }
    if ($running -and !$running.WaitForExit(30000)) { throw 'old_running' }
    $running = $null
} catch {
    [IO.File]::Delete($gate)
    [IO.File]::WriteAllText($result, 'restored')
    exit 2
}

try {
    $plan = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Stage 'portable-plan.json') | ConvertFrom-Json
    $changes = @($plan.changes)
    $payload = Join-Path $Stage 'payload'
    $backupRoot = Join-Path $Stage 'rollback'
    [void][IO.Directory]::CreateDirectory($backupRoot)
    foreach ($change in $changes) {
        if ($change.path -cnotmatch '^(?:_internal/.+|GeminiVoiceInput\.exe|LICENSE|THIRD_PARTY_NOTICES\.txt|distribution\.json)$') {
            throw 'not_program'
        }
        $dst = Assert-PlainPath $root $change.path
        if ((File-Digest $dst) -cne $change.before) { throw 'preflight_changed' }
        if ($change.after) {
            $src = Assert-PlainPath $payload $change.path
            if ((File-Digest $src) -cne $change.after) { throw 'payload_changed' }
        }
    }
    foreach ($change in $changes) {
        $dst = Assert-PlainPath $root $change.path
        if ((File-Digest $dst) -cne $change.before) { throw 'preflight_changed' }
        $src = Assert-PlainPath $payload $change.path
        $backup = Assert-PlainPath $backupRoot $change.path
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $dst))
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $backup))
        if ($change.before -and $change.after) {
            Invoke-WithFileRetry { [IO.File]::Replace($src, $dst, $backup, $true) }
        } elseif ($change.before) {
            Invoke-WithFileRetry { [IO.File]::Move($dst, $backup) }
        } else {
            Invoke-WithFileRetry { [IO.File]::Move($src, $dst) }
        }
        $applied.Add($change)
    }
    Start-Replacement $plan.to
    [IO.File]::WriteAllText($result, 'updated')
} catch {
    try {
        if ($restart -and !$restart.HasExited) {
            $restart.Kill()
            if (!$restart.WaitForExit(10000)) { throw 'restart_stuck' }
        }
        for ($idx=$applied.Count-1; $idx -ge 0; $idx--) {
            $change = $applied[$idx]
            $dst = Assert-PlainPath $root $change.path
            $backup = Assert-PlainPath $backupRoot $change.path
            if ((File-Digest $dst) -cne $change.after) { throw 'rollback_changed' }
            if ($change.before) {
                if ((File-Digest $backup) -cne $change.before) { throw 'backup_changed' }
                if ($change.after) {
                    $discard = Join-Path $Stage ([guid]::NewGuid().ToString())
                    Invoke-WithFileRetry { [IO.File]::Replace($backup, $dst, $discard, $true) }
                } else {
                    Invoke-WithFileRetry { [IO.File]::Move($backup, $dst) }
                }
            } else {
                Invoke-WithFileRetry { [IO.File]::Delete($dst) }
            }
        }
        Start-Replacement $plan.from
        [IO.File]::WriteAllText($result, 'restored')
    } catch {
        $keepStage = $true
        [IO.File]::WriteAllText($result, 'recovery_required')
    }
} finally {
    Remove-Item Env:GVI_UPDATE_STAGE -ErrorAction SilentlyContinue
    if (!$keepStage) {
        [IO.File]::Delete($gate)
        try { [IO.Directory]::Delete($Stage, $true) } catch { }
    }
}
