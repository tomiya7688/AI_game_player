# Issue #1166: choco install tesseract の直後に、eng 言語データが使えることを確認する。
# 無ければ choco を1回だけ --force で入れ直し、それでも無ければ原因の分かるエラーで止める。
#
# 引数:
#   -OcrPath  tesseract 実行ファイルのパス（必須）
#   -ChocoPath choco 実行ファイルのパス（既定 choco。入れ直しにだけ使う）
#
# 終了コード:
#   0 = eng が --list-langs に存在する
#   1 = 入れ直し後も eng が無い、または入れ直しの choco が失敗した（throw）

param(
    [Parameter(Mandatory = $true)]
    [string]$OcrPath,
    [string]$ChocoPath = "choco"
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

$languages = Get-TesseractLanguages -Path $OcrPath
if (Test-EngAvailable -Languages $languages) {
    Write-Host "eng の言語データを確認しました: $OcrPath"
    exit 0
}

Write-Host "eng が無いため、choco install tesseract --force を上限時間つきで実行します（失敗時は1回だけ再試行）。"
# Issue #1169: 再インストールのインストーラが止まることがあるため、上限時間つきの実行を通す。
$runner = Join-Path $PSScriptRoot "invoke_with_timeout.ps1"
& $runner -Name "choco install tesseract --force" -FilePath $ChocoPath -ArgumentList @("install", "tesseract", "--no-progress", "--yes", "--force") -TimeoutSec 240 -Retries 1
if ($LASTEXITCODE -ne 0) {
    throw "Tesseract の再インストールに失敗しました（上限時間つき実行の終了コード $LASTEXITCODE。タイムアウトか choco の失敗）。"
}

$languages = Get-TesseractLanguages -Path $OcrPath
if (-not (Test-EngAvailable -Languages $languages)) {
    throw "Tesseract に eng 言語データがありません（tessdata/eng.traineddata が使えません）。$OcrPath --list-langs に eng が出ないため、Tesseract のインストール状態を確認してください。"
}

Write-Host "再インストール後に eng の言語データを確認しました: $OcrPath"
exit 0
