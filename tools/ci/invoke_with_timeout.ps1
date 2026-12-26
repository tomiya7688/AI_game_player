# Issue #1169: 停止しうる外部コマンドに上限時間を付け、超過または失敗時に1回だけ再試行する。
# 上限を超えたプロセス木（子プロセスを含む）は止め、試行の結果を標準出力に残す。
# 全試行が失敗した時は原因（タイムアウトか終了コード）を含むエラーを標準エラーへ出して終了する。
#
# 引数:
#   -Name          ログに出す処理名（必須）
#   -FilePath      実行ファイル（必須。例: choco、python）
#   -ArgumentList  引数の配列（既定 空）
#   -TimeoutSec    1試行の上限秒（既定 240）
#   -Retries       超過・失敗後の再試行回数（既定 1。合計試行回数は 1 + Retries）
#
# 終了コード:
#   0 = いずれかの試行が終了コード0で終わった
#   1 = 全試行が失敗した（タイムアウト・起動失敗・非0終了のいずれか）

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

# 処理: 1回の試行として外部プロセスを起動し、上限秒まで待つ。上限を超えたらプロセス木を止める。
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
    if (-not $process.WaitForExit($TimeoutSec * 1000)) {
        # 子プロセス（インストーラ等）も含めて止める。停止を確認できたかを StopConfirmed に残す。
        # 試験用の停止失敗の再現: 環境変数 CI_INVOKE_WITH_TIMEOUT_TEST_STOP_FAILURE=1 のとき、停止命令を出さずに例外にする。
        $stopConfirmed = $false
        $detail = ""
        try {
            if ($env:CI_INVOKE_WITH_TIMEOUT_TEST_STOP_FAILURE -eq "1") {
                throw "試験用の停止失敗（停止命令を出していません）"
            }
            $process.Kill($true)
            $stopConfirmed = $process.WaitForExit(10000)
            if (-not $stopConfirmed) {
                $detail = "停止命令の後も終了を確認できませんでした"
            }
        }
        catch {
            # 既に終了していた場合は停止済みとみなす。それ以外は停止未確認。
            $stopConfirmed = $process.HasExited
            $detail = "停止命令が例外になりました: $($_.Exception.Message)"
        }
        return [pscustomobject]@{ Status = "timeout"; ExitCode = -1; Detail = $detail; StopConfirmed = $stopConfirmed; ProcessId = $process.Id }
    }
    return [pscustomobject]@{ Status = "exited"; ExitCode = $process.ExitCode; Detail = "" }
}

# 処理: 試行結果を、人が読める失敗理由の文字列にする。
# 引数: $Result = Invoke-OneAttempt の戻り値
# 戻り値: [string] 失敗理由
function Get-FailureReason {
    param([pscustomobject]$Result, [int]$TimeoutSec)
    switch ($Result.Status) {
        "timeout" { return "上限 $TimeoutSec 秒を超えたため、プロセスを止めました" }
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
    # 停止を確認できなければ、残存したプロセスと重なる再試行をせず、残存の旨を出して終える。
    if ($result.Status -eq "timeout" -and -not $result.StopConfirmed) {
        [Console]::Error.WriteLine("::error::[$Name] 上限超過後にプロセス木の停止を確認できませんでした（PID $($result.ProcessId)、$($result.Detail)）。プロセスが残存している可能性があるため再試行せず終了します。")
        exit 1
    }
}

[Console]::Error.WriteLine("::error::[$Name] $attempts 回の試行がすべて失敗しました。最後の原因: $reason")
exit 1
