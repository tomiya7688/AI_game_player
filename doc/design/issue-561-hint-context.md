# Issue #561 版つきStage/Scene/Goal/Outcome Hint ContextとSoft/Hard区別

- Spec-Status: READY（スライス: 版つきHint Contextの型、鮮度検査、Soft/Hard適用の純粋関数と試験。実行経路へは配線しない）
- Depends-On: #150（StageEnvelope。`src/ai_game_player/stage_envelope.py` に実装済み。Hint Contextは `envelope_id` の不透明IDとして参照するだけで、型を取り込まない）、#843（GoalPlanSnapshot。未実装のため `goal_plan_ref` は不透明IDとして保持する）
- 関連（分担）: #408（元Issue。Fidelity Matrixで対比）、#12（Decision Context）、#29（Single Snapshot）、#419（Knowledge）
- Decision-Gaps: Hint Contextを実際のStage間で受け渡す配線、Goal昇格の実処理（#843）、ROI fallbackの実行、p50/p95の計測は未決。残件に記録する。
- 最終確認日: 2026-12-28

## 要約

- 目的: Stage・Scene・Goal・Outcomeの段で得た結果を、次段へ「版・有効期限・世代」つきの型付きHintとして渡し、Soft（順位づけ）とHard（決定論的な制約）を区別する。
- 状態: 型・検証・適用関数・試験を追加する。ActionCandidate、planner、run_control、GameSessionControllerには接続しない。
- 関連: `src/ai_game_player/hint_context.py`、`tests/test_hint_context.py`、[Deferred Stop Policy（#438）](issue-438-deferred-stop.md)、[設計の正本（目次）](../guide/implementation_status.md)

## 責務の分離

- Soft Hintは順位づけと減点にだけ使う。候補を除外も復活もしない。低いconfidenceのHintはSoftだけとして扱う。
- Hard Hintは決定論的な制約（ROIの内外、ホスト設定による明示禁止）だけに限る。検出器・OCR・モデル・友達の発言はHardの出所にできない。
- Safety判定（safety_blocked）は最優先である。Hintはこの除外を覆せない。
- 友達の発言（GUI Chat）は提案として保持する。HARDにもGoalにもしない。Goal参照（goal_ref）も持てない。

## 型

| 型 | 役割 |
|---|---|
| `HintScope` | STAGE、SCENE、GOAL、OUTCOMEの4値。GOALはgoal_plan_refを必須にする |
| `HintStrength` | SOFT、HARDの2値 |
| `HintSource` | HOST_CONFIG、DETERMINISTIC_RULE、DETECTOR、OCR、MODEL_PROPOSAL、GOAL_PLAN、FRIEND_UTTERANCEの7値 |
| `HintKind` | 17種。scene+confidence（SCENE_LABELと文脈のscene_id/scene_confidence）、ROI、INTERACTIVE_BBOX、TEXT/NUMERIC/ICON expectation、PREVIOUS_ACTION・PREVIOUS_OUTCOME・EXPECTED_TRANSITION、MODAL、GOAL_REF、INCLUDE・EXCLUDE・PRIORITY、ADDITIONAL_FRAME・DETECTOR・FALLBACK_REQUEST |
| `BoundingBox` | 画面座標の矩形。右端・下端は含まない |
| `HintProvenance` | 出所（HintSource）と参照ID |
| `HintGeneration` | frame・snapshot・turn・actionの世代番号 |
| `HintItem` | 1件のHint。種類ごとに必須フィールドが決まる（`_REQUIRED_FIELDS`） |
| `HintContext` | 版・schema_version・envelope_id・scene・発行時刻・ttl・世代・項目（最大32件） |
| `FreshnessDecision` | 鮮度判定の結果。ACCEPTED、SCHEMA_MISMATCH、VERSION_MISMATCH、NOT_YET_VALID、EXPIRED、GENERATION_MISMATCH |
| `CandidateRef` | 候補の識別子・対象・画面上の点 |
| `HintApplication` | 残った順位、除外理由、Soft順位スコア |

## 処理の流れ

1. 生成時（`HintContext.__post_init__`、`HintItem.__post_init__`）に型・範囲・組み合わせを検査する。違反は切り詰めず `HintContextError` で拒否する。
2. 使う前に `check_freshness` で判定する。順序は形式版、版、発行前、期限切れ（期限時刻ちょうどを含む）、世代の順。時刻と世代は引数で受け取り、時計を読まない。
3. `apply_hints` で候補へ適用する。順序は、(a) safety_blocked の除外、(b) HARD EXCLUDE（同じtarget）とHARD ROI（点が判明している候補はすべてのROIの内側が必要）の除外、(c) SOFT のスコアによる順位づけ（同点は入力順）。(c) は除外しない。

## 不変条件

- Hard にできるのは ROI と EXCLUDE だけ。出所はホスト設定か決定論的規則だけ。confidenceは `LOW_CONFIDENCE_THRESHOLD`（0.5）以上。
- 低いconfidenceのEXCLUDEはSoftの減点になり、合法候補を消さない。
- SoftのINCLUDE・PRIORITYは、safety_blocked や Hard除外を戻せない。
- GOALのHintは goal_plan_ref を必須にする。FRIEND_UTTERANCE由来はGOALにできない。
- 上限: 項目32件、テキスト2〜80文字（`screen_condition_model` の `MAX_HINT_LENGTH` と `MIN_HINT_LENGTH` に一致させ、試験で確認する）、ttl 1〜60000ms、座標0〜32768。bool値を整数として受け付けない。confidenceのNaN・無限大を拒否する。
- 複数のHard ROIは、すべてに含まれる必要がある（AND）。点が不明な候補はROI判定を行わず、除外もしない。

## Fidelity Matrix（#408との対比）

| #408の要求 | 状態 | 根拠・残件 |
|---|---|---|
| Stage間にtyped Hintを渡し、version・TTL・世代を検証する | 実装・検証（型と `check_freshness`）。配線は後回し | 実Stage間の受け渡しは未接続。残件: StageEnvelope（#150）の経路への接続 |
| Soft Priorが低confidenceだけで合法候補をhard excludeしない | 実装・検証（試験あり） | `test_low_confidence_soft_exclude_does_not_remove_legal_candidate` |
| ROI・priority・include・excludeの意味とfallback requestを明文化する | 実装（型）・明文化（本設計書）。fallbackの実行は後回し | FALLBACK_REQUESTは理由のテキストだけを持つ。実行は残件 |
| Negative fixture・failure/error/timeout/stop test | 実装・検証（拒否理由ごとの試験）。stopは後回し | timeoutはTTL期限切れの判定で検証。stopは#438のDeferred Stop Policyと接続する残件 |
| p50/p95や実機要件 | 後回し | 実行経路へ未接続のため計測対象がない。Open Issueとして残す |
| User command/OS Key由来、allowed target、Privacy、Safety hard rule の保持 | 実装（safety_blockedを最優先、Hintで覆せない）・検証 | Safety判定そのものは変更しない |

## テスト

- `tests/test_hint_context.py`（37件）。型・範囲の拒否、種類ごとの必須項目、Soft/Hardの区別、友達の発言の昇格拒否、鮮度の各拒否理由、世代の4項目それぞれの不一致を検査する。
- 実行: `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m pytest tests/test_hint_context.py`

## 未決事項

- Hint Contextの永続化は行わない。永続化が必要になった時に `data_inventory.json` の分類を追加する。
- GoalPlanSnapshot（#843）の実体が入った後に、goal_plan_refの参照先の検証を追加する。
- Stageの経路への配線と、Decisionへの接続は別Issueで扱う。
