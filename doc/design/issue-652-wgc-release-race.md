# Native WGCのC ABIでのclose競合と寿命の契約（Issue #652）

目的は、WGC C ABIのhandleの寿命と同時呼び出しの規則を明確にし、close競合による解放後参照を防ぐことです。状態は、sessionのclose競合を直した最初の縦切りです。最終確認日は2026-12-28です。関連は Issue #115・#233・#259・#571 です。

## 賢者ミスクへの寄与

賢者ミスクの画面取得が、終了操作と重なっても落ちないようにします。判断の能力は変えません。

## 原典で特定した箇所

対象は `native/src/wgc_capture.cpp` の修正前のコードです。いずれも実機での発生は再現していません。

| 箇所 | 内容 | 標準Python経路での発生 | 対応 |
|---|---|---|---|
| `kadoka_wgc_next_frame` と `kadoka_wgc_close` | closeが `delete *session` で状態を破棄し、next_frameが使用中の `request_mutex` も消える。next_frameは状態を参照固定していない | 発生しない（`NativeRuntime._lock` で直列化） | 台帳で参照固定する |
| `WgcSessionState::close` | `close_requested` を `command_mutex` の外で立てる。workerが条件を調べて待つ直前に通知が来ると失われ、joinが終わらない | 発生し得る（closeのたびの時間差） | mutex内で立てる |
| `NativeWgcWindow.close` | session値の検査がlockの外にある。2 threadが同時に閉じると、後の側がNULLを渡して例外になる | 同じobjectを2 threadから閉じた場合に発生（メモリ破壊はしない） | lock内で再検査する |
| `NativeWgcWindow.capture` | 検査の後にcloseされると、NULLのsessionをnativeへ渡す | nativeが `INVALID_ARGUMENT` で拒否する | lock内で再検査する |
| frameの `copy_bgra`・`get_info` と `release` | 同じleaseを並行に使うと解放後参照になり得る。排他の契約がなかった | 発生しない（同じlock内で順に呼ぶ） | 契約の明記だけ |

sessionとframe poolの作成・使用・終了は、従来どおり専用のMTA threadだけが行います。frame leaseの解放（`capture_frame.Close()`）は、`release` を呼んだthreadで実行します。

## 契約

正本は `native/include/kadoka/runtime_api.h` です。

- session
  - 別threadからの `kadoka_wgc_close` は、実行中の `kadoka_wgc_next_frame` の取り消しとして使えます。取り消された呼び出しは `TIMEOUT` を返します。HWNDが消えた場合は `CAPTURE_FAILED` です。
  - 同じsessionへの同時の `next_frame` は、従来どおり拒否します（`CAPTURE_FAILED`）。
  - close後の古いhandleと二重closeは `INVALID_ARGUMENT` です。解放済みaddressが新しいsessionに再利用されると区別できないため、保証は限定的です。
  - 複数threadで同じpointer変数を共有してはいけません。各threadは自分の変数を使います。
- frame lease
  - 所有者は1人です。`get_info`・`copy_bgra`・`release` は呼び出し側が排他します。
  - `native_surface_handle` は `release` の後は使えません。

## 構成

`native/src/handle_registry.hpp` に、開いているsession handleの台帳を置きます。Windowsに依存しないので、LinuxのASan/UBSanでも試験できます。

- 台帳はhandleの集合だけを持ち、状態を所有しません。閉じ忘れたsessionがDLL解放時の静的破棄でthreadをjoinすることを避けます。
- `pin` はlock内で状態の `shared_ptr` を複製します。lockを外した後はhandleに触れません。
- `remove` はlock内で登録を外します。成功した1人だけがcloseして解放します。
- joinは時間がかかるため、台帳のlockの外で行います。

## 試験

| 試験 | 確かめること | 実行 |
|---|---|---|
| `native/tests/handle_registry_test.cpp` | 参照固定中のcloseで状態が残る、古いhandleの拒否、二重closeは1回だけ成功 | LinuxとWindowsのCTest、sanitizer job |
| `native/tests/c_abi_test.c` | 登録のないhandleを `next_frame` と `close` が参照せず拒否する（Windows） | CTest |
| `tests/test_native_runtime.py` | 二重close、close後のcapture、frame処理中はlockを保持する | unittest |

順序は `promise`/`future` とlockの差し替えで固定し、sleepに頼りません。

## 制約と残件

- WindowsのWGC本体を対象にしたsanitizerのCI（MSVC `/fsanitize=address`）は未追加です。
- 実windowでの `held frame` とclose、resize、capture errorの試験は未追加です。
- frame leaseの台帳化はしていません。pointerの複製による二重releaseは契約違反のままです。
- 世代番号によるaddress再利用の対策は未実装です。
- D3D Mapの `pData`・`RowPitch` の防御検査は未実装です。
- 新しい `handle_registry_test` だけは `-fanalyzer` の対象外です。GCC 14で標準library内の誤検出が出たためです。ASan/UBSanは適用し、既存の試験の解析は変えていません。
- 通知の取りこぼしは、決定論的な試験がありません。原典の読み取りで確認しました。
