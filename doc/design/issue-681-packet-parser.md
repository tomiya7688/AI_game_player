# Issue #681 実装Packetの状態・依存・必要欄をpure parserで検証する

- Spec-Status: READY
- Depends-On: none
- Decision-Gaps: なし（判定順・追加キーの扱いは本書で決定）
- Parent: #678 / #680

## 要約

- 目的: 実装Packet（Issue本文）の状態・依存・必要欄を、ネットワークを使わない純粋関数で判定する。
- 状態: 設計確定、実装はこのPRで行う。
- 最終確認日: 2026-12-23
- 関連: #682（selector・CI・Issue書換えは別子）、`tools/issue_context.py`（select_issue / render_context を読むのみ）

## 賢者ミスクへの寄与

中立。ゲームのプレイ、賢者ミスクの目標決定、評価の判断には入らない。開発プロセスで「実行してよいPacketか」を機械的に確かめる補助であり、人間の判断を置き換えない。

## 現状

- `tools/issue_context.py` の `select_issue` は、Issue の番号・タイトル・ラベルを見て候補を選ぶ。Packet の本文（状態・依存・必要欄）は見ない。
- 本文の状態欄は人間が書くため、欠落・重複・引用中の `READY` を区別できない。

## 目標

- 本文から metadata（状態・Agent・effort・依存・Decision-Gaps）と必要欄を取り出し、実行可否を1つの値で返す。
- ネットワーク、時刻、環境変数、GitHub API に依存しない。入力は文字列だけ。
- 既存の Issue を一括で READY にしない。既存の selector と CI は変更しない（#682）。

## 入出力

- 関数: `parse_packet(body: str) -> ReadinessReport`
  - 責務: Packet 本文を検証し、結果を返す。
  - 引数: `body`（Issue 本文の全文）。
  - 戻り値: 不変の `ReadinessReport`。
- `ReadinessReport`（frozen dataclass）
  - `status: str` … 下記の判定順で決まる1つの状態。
  - `executable: bool` … `status == "READY"` かつ `reasons` が空の時だけ `True`。
  - `dependencies: tuple[int, ...]` … 依存 Issue 番号（出現順）。
  - `reasons: tuple[str, ...]` … 検出した理由（固定順）。

## 判定規則

1. サイズ: UTF-8 のバイト長が 65536 を超えたら `OVERSIZE`。以降の解析はせず、`executable=False`。65536 ちょうどは解析する。
2. metadata: 先頭から最初の 「## 」 見出しより前の行だけを対象にする。コードフェンス内と `>` 引用行は無視する。`Key: value` 形式の行を読む。
   - コードフェンスは開始の文字（` か ~）と長さを覚え、同じ文字で開始の長さ以上の行だけで閉じる。例: 4個のバッククォートの中にある3個のバッククォート行では閉じず、その中の `## ` 行は見出し・節として数えない。
   - 必須キー: `Spec-Status` / `Recommended-Agent` / `Reasoning-Effort` / `Depends-On` / `Decision-Gaps`。
   - `Spec-Status` 未指定は `UNREVIEWED`。状態は `READY` / `BLOCKED` / `DESIGN_NEEDED` / `RESEARCH` のみ許可し、未知の値は `INVALID`。
   - `Decision-Gaps` 未指定は `NEEDS_REVIEW`。値が `none` 以外も `NEEDS_REVIEW`。
   - その他の必須キーの欠落、同じキーの重複、`Recommended-Agent` が `Luna` 以外、`Reasoning-Effort` が `high` 以外は `INVALID`。
   - 未知のキー（`Parent` 等）は無視する。
3. 依存: `none` か、`#123, #456` のような正の10進数（先頭0なし）の列。重複・`#0`・負数・`true`・URL・その他の文字は `INVALID_DEPENDENCY`。
4. 必要欄（`READY` の時だけ）: `## 成果物` `## 入出力` `## 手順` `## テスト` `## 完了条件` の5見出しが、この順で存在し、各見出し（補足の接尾辞は可）の本文が非空であること。不足・空は `MISSING_SECTION`。見出し内容の意味（「未定」等の語）は判定しない。
5. 状態の決定（先にあたったもの）: `OVERSIZE` > `INVALID` > `INVALID_DEPENDENCY` > `UNREVIEWED` > `NEEDS_REVIEW` > `MISSING_SECTION` > 宣言された状態。
6. `reasons` は、検出した理由を「サイズ → metadata → 依存 → 必要欄 → Decision-Gaps」の固定順で並べる。

## 非目標

- Parent の除外、依存Issueが完了しているかの確認、設計の妥当性の判定は行わない（#682 または設計担当）。
- 既存 Issue への一括付与、GitHub 全件の走査、ゲーム Runtime への依存は行わない。

## テスト

`tests/test_spec_readiness.py`（標準ライブラリの unittest）で、受入条件ごとに試験する。

- 手書きの Packet（READY・全欄・Decision-Gaps: none）→ `READY`、`executable=True`。
- `Spec-Status: BLOCKED` の正常な本文 → `executable=False`。
- 引用（`> Spec-Status: READY`）だけの本文 → `UNREVIEWED`。
- 状態の重複 → `INVALID`。
- 依存 `#2, #3` → `(2, 3)`。`#2, #2` → `INVALID_DEPENDENCY`。`#0` `-1` `true` URL → `INVALID_DEPENDENCY`。
- 65536 バイト → 解析される。65537 バイト → `OVERSIZE`。
- 見出し1つだけ本文が空 → `MISSING_SECTION`。
- `Decision-Gaps` 未指定 → `NEEDS_REVIEW`。
- 日本語本文の「未定ではない」→ それだけでは拒否しない。

既存の `tests/test_issue_context*.py` の回帰は `python -m unittest discover -s tests -p "test_issue_context*.py"` で確認する。

## 制約

- 外部呼び出し・ファイル入出力・時刻・環境変数を使わない（pure）。
- 最大入力100件の所要時間とピークメモリを計測して PR に報告する（閾値は設けない）。

## 完了条件

- 上記の全ケースが実行され、成功している。
- `ruff format` / `ruff check` が通る。
- 変更した宣言に日本語の JSON 風コメントがあり、`tools/ci/check_japanese_comments.py` が通る。
- `python tools/generate_docs.py` の結果を反映している。
- `Check-Docs.ps1` で本設計書が検査を通る。
