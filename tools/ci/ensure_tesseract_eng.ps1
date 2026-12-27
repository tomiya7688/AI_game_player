# Issue #1166 / #1169: choco install tesseract の直後に、eng 言語データが使えることを確認する。
# 無ければ状態を出力し、tesseract-ocr/tessdata_fast の固定 commit から eng.traineddata を取得して
# SHA256 を照合できた時だけ配置する。それでも無ければ原因の分かるエラーで止める。
# choco の --force 再インストールはインストーラが停止するため使わない。
#
# 引数:
#   -OcrPath            tesseract 実行ファイルのパス（必須）
#   -EngUrl             eng.traineddata の取得元（既定は固定 commit。試験で差し替える）
#   -EngSha256          期待する SHA256（試験で差し替える）
#   -DownloadTimeoutSec 1回の取得の上限秒（既定 120。再試行1回）
#
# 終了コード:
#   0 = eng が --list-langs に存在する
#   1 = 取得の失敗、SHA256 の不一致、配置後も eng が無い、のいずれか（throw）

param(
    [Parameter(Mandatory = $true)]
    [string]$OcrPath,
    [string]$EngUrl = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/923915d4ced2a7235221788285785a29c4a42d4a/eng.traineddata",
    [string]$EngSha256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    [int]$DownloadTimeoutSec = 120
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
    $runner = Join-Path $PSScriptRoot "invoke_with_timeout.ps1"
    $curlArguments = @("--fail", "--location", "--silent", "--show-error", "--max-time", "$DownloadTimeoutSec", "--output", $download, $EngUrl)
    & $runner -Name "eng.traineddata の取得" -FilePath curl -ArgumentList $curlArguments -TimeoutSec ($DownloadTimeoutSec + 30) -Retries 1
    if ($LASTEXITCODE -ne 0) {
        throw "eng.traineddata の取得に失敗しました（上限時間つき実行の終了コード $LASTEXITCODE）: $EngUrl"
    }
    $actual = (Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash
    if ($actual -ne $EngSha256) {
        throw "取得した eng.traineddata の SHA256 が一致しないため配置しません（期待 $EngSha256、実際 $actual）。"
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
