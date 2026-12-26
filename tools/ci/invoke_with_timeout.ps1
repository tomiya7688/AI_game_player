# Issue #1169: 停止しうる外部コマンドに上限時間を付け、自分で非0終了した時だけ1回再試行する。
# 上限を超えたプロセス木（子プロセスを含む）は止め、試行の結果を標準出力に残す。
# 再試行は、コマンドが自分で終了して非0を返した場合だけ行う（Issue #1169 の決定）。
# 上限超過（停止できたかどうかを問わない）と起動失敗は再試行せず、非0で終了する。
# 停止を確認できなかった場合、残存プロセスと並行して再実行しないためである。
# 全試行が失敗した時は原因（タイムアウトか終了コード）を含むエラーを標準エラーへ出して終了する。
#
# 引数:
#   -Name          ログに出す処理名（必須）
#   -FilePath      実行ファイル（必須。例: choco、python）
#   -ArgumentList  引数の配列（既定 空）
#   -TimeoutSec    1試行の上限秒（既定 240）
#   -Retries       コマンドが自分で非0終了した後の再試行回数（既定 1。合計試行回数は 1 + Retries）
#                  上限超過・起動失敗の後は、Retries の値にかかわらず再試行しない。
#
# 終了コード:
#   0 = 試行が終了コード0で終わった
#   1 = 失敗した（上限超過・起動失敗・再試行後も非0終了のいずれか）

param(
    [Parameter(Mandatory = $true)]
    [string]$Name,
    [Parameter(Mandatory = $true)]
    [string]$FilePath,
    [string[]]$ArgumentList = @(),
    [int]$TimeoutSec = 240,
    [int]$Retries = 1
)

$ErrorActionPreference = "Stop"

# 処理: プロセス一覧（PID・親PID・開始時刻）を取得する。取得できなければ例外にする。
# 引数: なし
# 戻り値: [pscustomobject[]] Id・ParentId・Started
function Get-ProcessTable {
    # 試験用の列挙失敗の再現: 運用では設定しない。
    if ($env:CI_INVOKE_WITH_TIMEOUT_TEST_ENUM_FAILURE -eq "1") {
        throw "試験用の列挙失敗"
    }
    if ($IsWindows) {
        return @(Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, CreationDate -OperationTimeoutSec 30 |
            Where-Object { $_.CreationDate } |
            ForEach-Object { [pscustomobject]@{ Id = [int]$_.ProcessId; ParentId = [int]$_.ParentProcessId; Started = $_.CreationDate } })
    }
    return @(Get-Process | ForEach-Object {
            # 列挙中に終了したプロセスは読めないため除く。
            try { [pscustomobject]@{ Id = $_.Id; ParentId = [int]$_.Parent.Id; Started = $_.StartTime } } catch { }
        })
}

# 処理: 既知のプロセスを親に持つプロセスを、増えなくなるまで既知の集合へ加える。PIDの再利用は開始時刻で除く。
# 引数:
#   $Known = PIDから開始時刻への表（呼出し先で追記する）
# 戻り値: なし
function Add-Descendant {
    param([hashtable]$Known)
    $table = Get-ProcessTable
    do {
        $added = $false
        foreach ($row in $table) {
            if (-not $Known.ContainsKey($row.Id) -and $Known.ContainsKey($row.ParentId) -and $row.Started -ge $Known[$row.ParentId].AddSeconds(-1)) {
                $Known[$row.Id] = $row.Started
                $added = $true
            }
        }
    } while ($added)
}

# 処理: プロセス木を止め、親と記録済みの子孫がすべて消えたことを最大10秒確かめる。
# 引数:
#   $Process = 起動した親プロセス
#   $Known = 待機中に記録したPIDから開始時刻への表
# 戻り値: [pscustomobject] Confirmed（全て消えたか）と Detail（未確認の理由）
function Stop-ProcessTree {
    param([System.Diagnostics.Process]$Process, [hashtable]$Known)
    # 試験用の停止失敗の再現: 停止命令を出さない。運用では設定しない。
    if ($env:CI_INVOKE_WITH_TIMEOUT_TEST_STOP_FAILURE -eq "1") {
        return [pscustomobject]@{ Confirmed = $false; Detail = "試験用の停止失敗（停止命令を出していません）" }
    }
    $killError = ""
    $enumError = ""
    # 親が生きているうちに子孫を記録してから止める。
    try { Add-Descendant -Known $Known } catch { $enumError = $_.Exception.Message }
    try { $Process.Kill($true) } catch { $killError = "停止命令が例外になりました: $($_.Exception.Message)" }
    if ($enumError) {
        return [pscustomobject]@{ Confirmed = $false; Detail = "子孫を列挙できませんでした: $enumError $killError" }
    }
    $deadline = (Get-Date).AddSeconds(10)
    while ($true) {
        try {
            Add-Descendant -Known $Known
            $survivors = @(Get-ProcessTable | Where-Object {
                    $_.Id -ne $Process.Id -and $Known.ContainsKey($_.Id) -and [math]::Abs(($_.Started - $Known[$_.Id]).TotalSeconds) -lt 1
                } | ForEach-Object { $_.Id })
        }
        catch {
            return [pscustomobject]@{ Confirmed = $false; Detail = "子孫を列挙できませんでした: $($_.Exception.Message) $killError" }
        }
        if ($Process.HasExited -and $survivors.Count -eq 0) {
            return [pscustomobject]@{ Confirmed = $true; Detail = "" }
        }
        if ((Get-Date) -ge $deadline) {
            return [pscustomobject]@{ Confirmed = $false; Detail = "停止命令の後も終了を確認できませんでした（残存の子孫PID: $($survivors -join ',')） $killError" }
        }
        # 親が先に終了して木から外れた子孫は、記録済みのPIDを指定して止める。
        foreach ($id in $survivors) {
            Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 500
    }
}

# 処理: 1回の試行として外部プロセスを起動し、子孫を記録しながら上限秒まで待つ。上限を超えたらプロセス木を止める。
# 引数:
#   $FilePath = 実行ファイル
#   $ArgumentList = 引数の配列
#   $TimeoutSec = 上限秒
# 戻り値: [pscustomobject] Status（exited / timeout / start-failed）と ExitCode
function Invoke-OneAttempt {
    param(
        [string]$FilePath,
        [string[]]$ArgumentList,
        [int]$TimeoutSec
    )
    $launched = Get-Date
    try {
        $psi = [System.Diagnostics.ProcessStartInfo]::new()
        $psi.FileName = $FilePath
        foreach ($argument in $ArgumentList) {
            $psi.ArgumentList.Add($argument)
        }
        $psi.UseShellExecute = $false
        $process = [System.Diagnostics.Process]::Start($psi)
    }
    catch {
        return [pscustomobject]@{ Status = "start-failed"; ExitCode = -1; Detail = $_.Exception.Message }
    }
    if ($null -eq $process) {
        return [pscustomobject]@{ Status = "start-failed"; ExitCode = -1; Detail = "プロセスを作成できませんでした" }
    }
    # 中間の親が先に終了しても子孫を見失わないよう、待機中も2秒ごとに記録する。
    $known = @{ $process.Id = $launched }
    $deadline = $launched.AddSeconds($TimeoutSec)
    while (($remaining = ($deadline - (Get-Date)).TotalMilliseconds) -gt 0) {
        if ($process.WaitForExit([int][math]::Min(2000, [math]::Ceiling($remaining)))) { break }
        # 上限に達したら列挙で判定を遅らせない（停止処理が改めて列挙する）。
        if ((Get-Date) -ge $deadline) { break }
        # ここでの列挙失敗は、超過時の停止確認で改めて判定する。
        try { Add-Descendant -Known $known } catch { }
    }
    if (-not $process.HasExited) {
        $stop = Stop-ProcessTree -Process $process -Known $known
        return [pscustomobject]@{ Status = "timeout"; ExitCode = -1; Detail = $stop.Detail; StopConfirmed = $stop.Confirmed; ProcessId = $process.Id }
    }
    return [pscustomobject]@{ Status = "exited"; ExitCode = $process.ExitCode; Detail = "" }
}

# 処理: 試行結果を、人が読める失敗理由の文字列にする。
# 引数: $Result = Invoke-OneAttempt の戻り値
# 戻り値: [string] 失敗理由
function Get-FailureReason {
    param([pscustomobject]$Result, [int]$TimeoutSec)
    switch ($Result.Status) {
        "timeout" {
            if ($Result.StopConfirmed) { return "上限 $TimeoutSec 秒を超えたため、プロセス木を止めました" }
            return "上限 $TimeoutSec 秒を超え、プロセス木の停止を確認できませんでした"
        }
        "start-failed" { return "起動できませんでした: $($Result.Detail)" }
        default { return "終了コード $($Result.ExitCode)" }
    }
}

$attempts = $Retries + 1
$reason = ""
for ($attempt = 1; $attempt -le $attempts; $attempt++) {
    Write-Host "[$Name] 試行 $attempt/$attempts（上限 $TimeoutSec 秒）: $FilePath"
    $result = Invoke-OneAttempt -FilePath $FilePath -ArgumentList $ArgumentList -TimeoutSec $TimeoutSec
    if ($result.Status -eq "exited" -and $result.ExitCode -eq 0) {
        Write-Host "[$Name] 成功しました（試行 $attempt/$attempts）"
        exit 0
    }
    $reason = Get-FailureReason -Result $result -TimeoutSec $TimeoutSec
    Write-Host "[$Name] 試行 $attempt/$attempts は失敗: $reason"
    # 上限超過・起動失敗は、停止の成否にかかわらず再試行しない。
    # 超過したプロセスが残っている可能性があり、再試行すると並行実行になるため。
    if ($result.Status -ne "exited") {
        $detail = if ($result.Status -eq "timeout") { "（PID $($result.ProcessId)、停止確認: $($result.StopConfirmed)、$($result.Detail)）" } else { "（$($result.Detail)）" }
        [Console]::Error.WriteLine("::error::[$Name] 試行 $attempt/$attempts で失敗しました: $reason $detail。上限超過・起動失敗のため再試行せず終了します。")
        exit 1
    }
}

[Console]::Error.WriteLine("::error::[$Name] $attempts 回の試行がすべて失敗しました。最後の原因: $reason")
exit 1
