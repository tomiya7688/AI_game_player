# Issue #1166 / #1169: choco install tesseract の直後に、eng 言語データが使えることを確認する。
# 無ければ状態を出力し、tesseract-ocr/tessdata_fast の固定 commit から eng.traineddata を取得して
# SHA256 を照合できた時だけ配置する。それでも無ければ原因の分かるエラーで止める。
# choco の --force 再インストールはインストーラが停止するため使わない。
#
# 引数:
#   -OcrPath            tesseract 実行ファイルのパス（必須）
#   -EngUrl             eng.traineddata の取得元（既定は固定 commit。試験で差し替える）
#   -EngSha256          期待する SHA256（試験で差し替える）
#   -DownloadTimeoutSec 1回の試行の上限秒（既定 120）。curl の --max-time に使う。
#   -EngFallbackUrl     主の取得元が失敗した時だけ使う予備の取得元（既定は同じ固定 commit の jsDelivr 配信）。
#   -TotalTimeoutSec    取得（主と予備の合計）の総上限秒（既定 480 = 4 x DownloadTimeoutSec）。
#                       workflow の job timeout（choco 導入の上限と合わせて20分）を超えないための上限。
#   -CachePath          SHA256 検証済みの eng.traineddata を置くパス（任意。actions/cache 用）。
#                       あれば SHA256 を照合して使い、無い・不一致なら取得し直す。取得・検証できた時だけ書く。
#
# 取得の上限:
#   主と予備の順に試す。各取得元は curl --retry 3 --retry-delay 5 --retry-max-time (2 x DownloadTimeoutSec) --retry-all-errors で再試行する（503 等の一時障害と途中切断）。
#   取得元ごとのラッパーは 4 x DownloadTimeoutSec + 30 秒と残りの総上限の小さい方で打ち切り、ラッパー自体の再試行は行わない（試行の二重化を防ぐ）。
#   取得の失敗（curl の非0終了）と SHA256 不一致はどちらも「その取得元が使えない」として次の取得元へ進む。
#   どの取得元からも SHA256 が一致しなければ配置せず失敗する。SHA256 照合は弱めない。
#
# 終了コード:
#   0 = eng が --list-langs に存在する
#   1 = 取得の失敗、SHA256 の不一致、配置後も eng が無い、のいずれか（throw）

param(
    [Parameter(Mandatory = $true)]
    [string]$OcrPath,
    [string]$EngUrl = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/923915d4ced2a7235221788285785a29c4a42d4a/eng.traineddata",
    [string]$EngFallbackUrl = "https://cdn.jsdelivr.net/gh/tesseract-ocr/tessdata_fast@923915d4ced2a7235221788285785a29c4a42d4a/eng.traineddata",
    [string]$EngSha256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    [int]$DownloadTimeoutSec = 120,
    [int]$TotalTimeoutSec = 480,
    [string]$CachePath = ""
)

$ErrorActionPreference = "Stop"

# 処理: tesseract --list-langs を実行し、行として trim した言語名の一覧を返す。
# 引数: $Path = tesseract 実行ファイル
# 戻り値: [string[]] 言語名の一覧（ヘッダ行を含む場合があるが eng の判定には影響しない）
function Get-TesseractLanguages {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "tesseract 実行ファイルが見つかりません: $Path"
    }
    $lines = & $Path --list-langs 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "tesseract --list-langs が終了コード $LASTEXITCODE で失敗しました: $Path"
    }
    return @($lines | ForEach-Object { "$_".Trim() })
}

# 処理: 言語一覧に eng の完全一致行があるかを判定する（部分一致の誤判定を防ぐ）。
# 引数: $Languages = Get-TesseractLanguages の戻り値
# 戻り値: [bool] eng があれば $true
function Test-EngAvailable {
    param([string[]]$Languages)
    return [bool]($Languages | Where-Object { $_ -ceq "eng" })
}

# 処理: tesseract が読む tessdata の場所を決める。--list-langs の見出し行を優先する。
# 引数:
#   $Languages = Get-TesseractLanguages の戻り値
#   $Path = tesseract 実行ファイル
# 戻り値: [string] tessdata ディレクトリ
function Get-TessdataDirectory {
    param([string[]]$Languages, [string]$Path)
    foreach ($line in $Languages) {
        if ($line -match '^List of available languages in "(.+)"') {
            return $Matches[1]
        }
    }
    if ($env:TESSDATA_PREFIX) {
        return $env:TESSDATA_PREFIX
    }
    return Join-Path (Split-Path -Parent $Path) "tessdata"
}

$languages = Get-TesseractLanguages -Path $OcrPath
if (Test-EngAvailable -Languages $languages) {
    Write-Host "eng の言語データを確認しました: $OcrPath"
    exit 0
}

# 原因を次の失敗ログから確かめられるよう、判定に使った状態を出力する。
$tessdata = Get-TessdataDirectory -Languages $languages -Path $OcrPath
Write-Host "eng が無いと判定しました。--list-langs の出力:"
$languages | ForEach-Object { Write-Host "  $_" }
Write-Host "TESSDATA_PREFIX: '$($env:TESSDATA_PREFIX)'"
Write-Host "tessdata の場所: $tessdata"
if (Test-Path -LiteralPath $tessdata) {
    Get-ChildItem -LiteralPath $tessdata -File | ForEach-Object { Write-Host "  $($_.Name) ($($_.Length) バイト)" }
}
else {
    Write-Host "  tessdata ディレクトリがありません"
}

$work = Join-Path ([System.IO.Path]::GetTempPath()) ("eng-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $download = Join-Path $work "eng.traineddata"
    $verified = $false
    # キャッシュは SHA256 を照合してから使う。一致しなければ破棄して取得し直す。
    if ($CachePath -and (Test-Path -LiteralPath $CachePath)) {
        $cachedHash = (Get-FileHash -LiteralPath $CachePath -Algorithm SHA256).Hash
        if ($cachedHash -eq $EngSha256) {
            Copy-Item -LiteralPath $CachePath -Destination $download
            $verified = $true
            Write-Host "キャッシュの eng.traineddata を使います（SHA256 一致）: $CachePath"
        }
        else {
            Write-Host "キャッシュの SHA256 が一致しないため破棄して取得し直します: $CachePath"
            Remove-Item -LiteralPath $CachePath -Force
        }
    }
    if (-not $verified) {
        $runner = Join-Path $PSScriptRoot "invoke_with_timeout.ps1"
        # curl の --retry は 503 等の一時障害だけを対象に、回数と総時間を上限で止める。
        $retryMaxSec = 2 * $DownloadTimeoutSec
        # 主と予備の取得元を順に試す。総上限は $TotalTimeoutSec を起点の期限として共有する。
        $deadline = (Get-Date).AddSeconds($TotalTimeoutSec)
        $sources = @(
            [pscustomobject]@{ Label = "主"; Url = $EngUrl },
            [pscustomobject]@{ Label = "予備"; Url = $EngFallbackUrl }
        )
        $downloaded = $false
        $failures = @()
        foreach ($source in $sources) {
            $remaining = [int][Math]::Floor(($deadline - (Get-Date)).TotalSeconds)
            if ($remaining -lt 1) {
                $failures += "$($source.Label): 総上限 $TotalTimeoutSec 秒を使い切ったため試行しませんでした"
                break
            }
            # --retry-all-errors は途中切断(終了コード18)も再試行対象にする。curl は再試行時に出力を作り直すため、部分ファイルへの追記は起きない（試験で確認）。
            $curlArguments = @("--fail", "--location", "--silent", "--show-error", "--max-time", "$DownloadTimeoutSec", "--retry", "3", "--retry-delay", "5", "--retry-max-time", "$retryMaxSec", "--retry-all-errors", "--output", $download, $source.Url)
            # curl 自身が再試行するため、ラッパーの再試行は 0 にする（合計の上限を読めるように）。
            $wrapperSec = [Math]::Min($remaining, 4 * $DownloadTimeoutSec + 30)
            & $runner -Name "eng.traineddata の取得（$($source.Label)）" -FilePath curl -ArgumentList $curlArguments -TimeoutSec $wrapperSec -Retries 0
            if ($LASTEXITCODE -ne 0) {
                $failures += "$($source.Label): 取得に失敗（終了コード $LASTEXITCODE）: $($source.Url)"
                continue
            }
            $actual = (Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash
            if ($actual -ne $EngSha256) {
                # 不一致の取得物は配置もキャッシュもしない。次の取得元で取り直す。
                $failures += "$($source.Label): SHA256 が一致しません（期待 $EngSha256、実際 $actual）: $($source.Url)"
                Remove-Item -LiteralPath $download -Force -ErrorAction SilentlyContinue
                continue
            }
            Write-Host "eng.traineddata を取得しました（$($source.Label)、SHA256 一致）: $($source.Url)"
            $downloaded = $true
            break
        }
        if (-not $downloaded) {
            throw "eng.traineddata を検証済みの形で取得できませんでした。配置しません。 " + ($failures -join " / ")
        }
        if ($CachePath) {
            # ファイル名だけの指定では親が空になるため、親がある時だけ作成する（空の -Path で New-Item が失敗するのを防ぐ）。
            $cacheDirectory = Split-Path -Parent $CachePath
            if ($cacheDirectory) {
                New-Item -ItemType Directory -Path $cacheDirectory -Force | Out-Null
            }
            Copy-Item -LiteralPath $download -Destination $CachePath -Force
        }
    }
    New-Item -ItemType Directory -Path $tessdata -Force | Out-Null
    Copy-Item -LiteralPath $download -Destination (Join-Path $tessdata "eng.traineddata") -Force
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}

$languages = Get-TesseractLanguages -Path $OcrPath
if (-not (Test-EngAvailable -Languages $languages)) {
    throw "Tesseract に eng 言語データがありません（tessdata/eng.traineddata が使えません）。$tessdata へ配置した後も $OcrPath --list-langs に eng が出ないため、Tesseract のインストール状態を確認してください。"
}

Write-Host "固定版の eng.traineddata を配置し、eng を確認しました: $OcrPath"
exit 0
