# Issue #498: CompositionResolverを実Session生成へ接続する

Spec-Status: READY

Depends-On: #219（Capability Manifest。完了）、#220（CompositionResolver。完了）。

Decision-Gaps: なし。今回扱わない項目は「残件」に列挙します。

Parent: #220

Last-Checked: 2026-12-26

## 目的

実Sessionの判断Providerを、固定の名前辞書ではなく、登録したCapability ManifestとCompositionResolverから選びます。GUIの名前と設定は変えません。

## 現状

- `RuntimeComposition` は `{"Ollama": ..., "ローカル規則": ...}` の固定辞書からProviderを作ります。
- `CompositionResolver` は本番の経路から呼ばれていません。
- GUIのProvider欄は、同じ2つの名前を画面側に直接書いています。

## 今回の範囲

登録単位は `DecisionProviderEntry` です。Manifest、GUI表示名（設定に保存する名前）、生成関数、remote区分を1件にまとめます。`DecisionProviderCatalog` が登録を持ち、選択のたびにResolverを使います。実装は `runtime/provider_selection.py` です。

| 表示名 | Manifest ID | Capability |
|---|---|---|
| ローカル規則 | `decision.rule` | `decision.choose` |
| Ollama | `decision.ollama` | `decision.choose`、`decision.outcome` |

### 選択の決まり

1. 名前が未登録なら、資源を作る前に `ValueError` にします。文面は従来と同じです。
2. 候補は、選んだProviderと、そのManifestが宣言した代替先の列だけです。優先順はこの列の順です。同じCapabilityを持つだけの別Providerへは切り替えません。
3. 組み込みの2件は代替先を持ちません。そのため既定の挙動は従来と同じです。
4. remoteと登録した代替先は、`allow_remote_fallback=True` を指定しない限り使いません。登録でremote区分を省略した場合と、注入した未知のfactoryはremoteとみなします。既定は不許可です。利用者が直接選んだProviderは、この制限の対象外です。
5. 代替先がなく生成関数が例外を出した場合は、元の例外をそのまま送出します。それ以外の利用不可は `ProviderUnavailableError`（`LookupError`）にし、Manifest IDと理由の列を持たせます。
6. 初期化とhealth checkに失敗したProviderは、Resolverが閉じます。成功したProviderは従来どおりSession runtimeが閉じます。
7. `is_healthy` を持たないProviderは、生成できれば利用可とみなします。組み込みの2件は通信を伴う確認をしません。
8. 無効化（`disable`）したProviderは表示名の一覧から外れ、選択しても生成しません。代替先があればそちらを使います。
9. 代替や機能低下があった場合は、選択結果（要求名、選んだManifest ID、degraded、理由、所要時間）を `provider_resolution` としてRuntimeLogへ残します。Session Journalにも届くように、Pipelineがログを接続した後に記録します。要求どおりに選べた場合は記録せず、従来の記録の列を変えません。記録の失敗はSession生成を止めません。

`GameOutcome` の評価（`assess_outcome`）も同じ登録を使います。Session外では、`decision.outcome` を持たないProviderはローカル評価を使います。Session内では、生成済みProviderに `assess_outcome` がない場合にローカル評価を使います。

従来の `RuntimeComposition(provider_factories=...)` も使えます。組み込みと同じ名前はそのManifestを使い、ほかの名前は汎用のManifestを割り当てます。

`CompositionResolver` には、`is_healthy` を持たないProvider向けの判定を渡す引数 `default_health_check` を足します。省略時の挙動は変わりません。

## 解決の所要時間

組み込みの「ローカル規則」を1,000回解決した実測は、p50が0.032ミリ秒、p95が0.089ミリ秒です（2026-12-26、Windows 10、Python 3.14、1回の測定）。上限は、代替先の列の長さ（登録件数以下）で決まります。

## 試験

`tests/test_provider_selection.py` で、fakeだけを使います。外部呼出しはしません。

- 同じSession APIで、Aが利用不可のときBへ切り替わること
- 代替先を宣言しないProviderが失敗しても、ほかへ切り替わらないこと
- remoteの代替先は、許可がなければ使わないこと
- health失敗と初期化失敗でcloseされること
- 無効化、未登録、重複登録
- 組み込み2件の名前と型が従来どおりであること

## 残件

- GUIに、degradedや利用不可の理由を一覧で表示すること。利用可否を事前に示すことも含みます。今回は例外の文面とRuntimeLogまでです。
- Ollamaの到達確認とモデルの有無の確認。通信を伴うため、今回は行いません。
- GUIのOllama専用処理（モデル一覧の更新）を、Capabilityで切り替えること。
- #8/#9/#10の軽量Methodを、同じ登録へ接続すること（#491、#492、#493）。
- Methodのsource/versionとcostを含むTrace。
- #441 Model Registryとの接続。接続点は `DecisionProviderCatalog.register` です。Registry側が `DecisionProviderEntry` を登録します。
- 代替先とremoteの許可を、設定と画面から指定すること。
- `pipeline.py`、`game_session.py`、`decision_provider_contract.py` は変更しません。実行中の失敗に対する再解決が必要になった場合は、これらの変更が要ります。
