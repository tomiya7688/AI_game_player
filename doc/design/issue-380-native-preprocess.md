Spec-Status: READY（今回のスライス）
Depends-On: #204（FAST_CV Native Frame Preprocess Core。実装済み）、#146（ObservationService）、#147（RuntimeComposition）、#264（Parity / Performance Gate。OPEN、合格記録なし）、#56（Native Runtime Parent）、#149（Windows Bundle Core）。
Decision-Gaps: 既定policyはPythonにしました（理由は「既定値の決定」節）。#264の合格を確認する仕組みは今回入れていません。使用中のNative失敗（preprocessがNativeRuntimeErrorを出した時）の途中Python切替も今回は扱いません。
Parent: #380
Last-Checked: 2026-12-25

# Issue #380 Native Frame Preprocess Runtime Selection（通常Sessionでのbackend選択とfallback）

## 要約

通常のObservation生成経路（`LiveObservationService`）が、FAST_CVのNative前処理を選べるようにします。backendの選択は`select_frame_preprocessor`の1関数に集め、Native runtimeが使えない時（読込失敗、ABI不一致、FAST_CVなし、初期化例外）は必ずPython前処理へ戻します。選んだNative runtimeは`LiveObservationService`の寿命で1回だけ読み込み、`close()`で解放します。既定はPythonのままにします。#264のParity / Performance Gateが合格していないためです。

- 状態: 実装済み（単体テスト通過）。C++ビルドと実DLLでの検証は今回行っていません。
- 最終確認日: 2026-12-25

## 関連

- 前提: [issue-389 motion profile](issue-389-motion-profile.md)（同じ設計書の書式の参考）
- 関連コード: `src/ai_game_player/runtime/frame_preprocess_selection.py`、`src/ai_game_player/observation_service.py`、`src/ai_game_player/frame_analyzer.py`、`src/ai_game_player/frame_preprocessor.py`、`src/ai_game_player/runtime/native.py`

## 現状調査

| 対象 | 状態 | 今回の扱い |
|---|---|---|
| `frame_analyzer.py` `FrameAnalyzer.__init__` | `frame_preprocessor`を注入できる。未指定なら`PythonFramePreprocessor`を作る | 変更しない。注入点をそのまま使う |
| `runtime/native.py` `NativeRuntime.preprocess` | `FramePreprocessor`と同じ呼出し形。`FAST_CV`capabilityが無い時は`NotImplemented`相当の例外 | 変更しない。runtimeをそのまま前処理器として渡す |
| `runtime/native.py` `discover_native_runtime` | 環境変数`KADOKA_NATIVE_RUNTIME`、exe隣接、`_MEIPASS`の順に探し、`NativeLoadResult`で状態を返す。例外を投げず結果で返す | 読込関数として注入可能にして使う |
| `runtime/native.py` `NativeRuntime.close` | `kadoka_runtime_shutdown(&handle)`を呼ぶ。handleは各インスタンスの値 | DLL全体ではなくインスタンスごとの解放である |
| `screen_capture.py` `WindowsScreenCapture` | WGC用に自分で`discover_native_runtime()`を呼び、自分のruntimeを所有する（346〜375行） | 変更しない。前処理用runtimeは別インスタンスとして所有する |
| `observation_service.py` `LiveObservationService` | `capture_observation`が毎回`analyzer_factory(ocr)`を呼ぶ。既定factoryは`FrameAnalyzer(ocr)`を作る | 既定factoryだけ、service寿命で選んだ前処理器を使うよう変える |
| `app.py` | `LiveObservationService(capture_region=...)`を作る | 変更しない。GUIはNative runtimeを直接扱わない |
| `tools/run_2048_campaign.py` | 明示比較用に`discover_native_runtime`を呼び、FAST_CVがなければ失敗させる | 変更しない。fallbackにすると比較の意味が変わるため |
| `captured_source.py` `FrameAnalyzer()` | 評価用の別経路。service寿命の所有者がいない | 今回は変更しない。残件に記載する |
| `doc/versions.md`、`key_info.md`、`doc/architecture/runtime_layers.md` | FAST_CVは明示注入時のみと記録 | 今回の変更に合わせて`versions.md`へ追記する |

## 既定値の決定（#264 Gate未合格）

既定policyは`PYTHON`です。根拠は次の3点です。

1. Issue #380の本文に「#264でNet Benefitが確認できない構成ではNativeを無条件既定化しない」とある。
2. `tools/compare_2048_windows_planning.py`の`frame_preprocessing_profile`が「campaign default remains Python」と記録している。
3. `key_info.md`と`doc/architecture/runtime_layers.md`が、FAST_CVは明示注入時のみと記録している。

#264はOPEN状態で、この作業の中には合格記録がありません。そこで、既定をPythonのまま、Nativeは環境変数で明示的に選ぶ形にしました。将来#264が合格したら、`GATED`を既定に変えて`parity_gate_passed`へ合格結果を渡せます。

## 入出力

### 入力

| 名前 | 型 | 意味 |
|---|---|---|
| 環境変数 `KADOKA_FRAME_PREPROCESS_BACKEND` | 文字列 | `python`（既定）・`native`（FAST_CVがあればNative）・`gated`（#264合格かつFAST_CVがある時だけNative）。未知の値は`python`とwarningを出す |
| `LiveObservationService(frame_preprocess_policy=..., frame_preprocess_discover=...)` | 任意 | テストや呼出し側からの上書き。未指定なら環境変数 |

### 出力

| 名前 | 型 | 意味 |
|---|---|---|
| `FramePreprocessorSelection.preprocessor` | `FramePreprocessor` | `FrameAnalyzer`へ注入する前処理器（Pythonまたは`NativeRuntime`） |
| `FramePreprocessorSelection.backend` | `python`・`native_fast_cv` | 選ばれたbackend |
| `FramePreprocessorSelection.reason` | 列挙 | `policy_python`、`gate_not_passed`、`selected`、`unavailable`、`incompatible`、`load_failed`、`capability_missing`、`probe_error` |
| `LiveObservationService.frame_preprocess_diagnostics()` | dict または None | backend、reason、library_path、detailの診断値。Observation featuresには入れない |

## 手順（処理の流れ）

```mermaid
flowchart TD
    A[capture_observation] --> B[_create_frame_analyzer]
    B --> C{選択済み?}
    C -- はい --> E[FrameAnalyzer frame_preprocessor=選択結果]
    C -- いいえ --> D[select_frame_preprocessor 1回]
    D --> D1{policy}
    D1 -- python --> P[Python前処理]
    D1 -- gated かつgate未合格 --> P
    D1 -- native/gated合格 --> N[discover_native_runtime]
    N -- 例外 --> P
    N -- AVAILABLE以外 --> P
    N -- AVAILABLE --> F{FAST_CVあり?}
    F -- いいえ --> X[runtime.close] --> P
    F -- はい --> S[Native選択 runtimeを所有]
    P --> E
    S --> E
```

1. `select_frame_preprocessor`は、policyが`python`ならdiscoverを呼ばずPythonを返す。
2. `gated`でgate結果が未合格（`None`を含む）ならdiscoverを呼ばずPythonを返す。
3. discoverを呼ぶ。例外は`probe_error`としてPythonへ戻す。
4. 読込状態が`AVAILABLE`以外なら、その状態に対応する理由（`unavailable`、`incompatible`、`load_failed`）でPythonへ戻す。
5. `AVAILABLE`でも`FAST_CV`が無い時は、読込んだruntimeを`close()`してからPythonへ戻す。descriptorが読めない時も同じく閉じてから戻す。
6. 全て通った時だけNative runtimeを選択結果が所有し、`preprocessor`として返す。
7. `LiveObservationService`は選択結果を`_frame_preprocess_selection`に保存し、以後の`analyze`で再利用する。毎フレームでは読み直さない。
8. `close()`は、frame producerが停止した後に選択結果を`close()`する。closeに失敗した時は参照を残し、次回の`close()`で再試行する。`close()`の後は新しい選択を作らず`RuntimeError`を送出する。
9. 既定の`analyzer_factory`を使う時だけ、この経路を通る。呼出し側が独自の`analyzer_factory`を渡した時は、選択関数を呼ばない。

## テスト

| 種別 | 内容 | 場所 |
|---|---|---|
| 単体（選択関数） | Python policy、環境変数の既定と不正値、Native選択、closeの冪等性と失敗時の再試行、FAST_CVなし、読込状態ごとの理由、読込例外、descriptor例外、gated未合格と合格 | `tests/test_frame_preprocess_selection.py` |
| 単体（service） | 選択が1回だけでanalyzerに同じruntimeが渡る、既定では選択前にprobeしない、close時にruntimeのcloseが1回、close後の生成は拒否、独自factoryでは選択しない | `tests/test_frame_preprocess_selection.py` |
| 既存の回帰 | `test_observation_service.py`、`test_frame_analyzer.py`、`test_native_runtime.py`、`test_data_inventory.py`、`test_live_execution_validation.py` | 既存ファイル |

実DLLは使いません。`discover`を注入し、`SimpleNamespace`で作った偽runtimeを使います。

## 完了条件

- [x] 通常Session経路（`LiveObservationService`の既定factory）から前処理backendを選べる（環境変数の明示時）
- [x] FAST_CV利用可能な構成で、Native前処理器がanalyzerに注入される（単体テスト）
- [x] DLL欠落・ABI不一致（INCOMPATIBLE）・FAST_CVなし・読込例外でPythonへ戻る（単体テスト）
- [x] backend選択と理由を`frame_preprocess_diagnostics()`で確認できる
- [x] Native runtimeを毎フレーム生成せず、service寿命で1回だけ選ぶ（単体テスト）
- [x] service終了時にNative runtimeを解放する（単体テスト）
- [ ] 実DLLでの動作確認（C++ビルドが必要なため今回は行わない）
- [ ] #264のGate結果を既定policyへ反映する（#264が合格していないため未実施）

## 範囲外・残件

- 使用中のNative失敗（`preprocess`が`NativeRuntimeError`を出した時）の途中Python切替。観測が途中で切り替わると不連続になるため、今回は例外を送出のままにする。
- #264の合格結果の読込と、`GATED`を既定にする変更。
- `captured_source.py`の評価用`FrameAnalyzer()`。service寿命の所有者がないため、この経路はPythonのままです。
- `tools/run_2048_campaign.py`の明示比較プロファイル。仕様どおり利用不可なら失敗させる。
- Native DLLの二重読込。`WindowsScreenCapture`のWGC runtimeと前処理runtimeは別インスタンスで、それぞれhandleを解放する。DLL全体の共有は行わない。
- closeとanalyzeの競合。`capture_observation`の解析は`_lock`の外で行うため、Sessionを止めた後に`close()`する前提です。`close()`と同時に解析が走る場合は、解放済みruntimeを使う恐れがあります。App側でSession停止を`close()`より先に行うことを前提とします。
- 診断をObservationのfeaturesへ入れること（`test_data_inventory`や既存スナップショットを揺らすため今回は見送る）。
