import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.cross_process_lock import cross_process_file_lock
from ai_game_player.window_selector import WindowInfo
from tools.run_windows_e2e import (
    TITLE,
    build_run_paths,
    find_window,
    new_run_id,
    read_completed,
    read_sample_owner,
    run_window_title,
)


# {
#   "責務": "実GUIを使わずに、試験用のウィンドウ一覧を返す",
#   "フィールド": ["windows: 列挙させるWindowInfoのlist"]
# }
class FakeSelector:
    def __init__(self, windows: list[WindowInfo]) -> None:
        self.windows = windows

    # {
    #   "責務": "試験用のウィンドウ一覧を返す",
    #   "処理": "保持している一覧のコピーを返す",
    #   "引数": [],
    #   "戻り値": "試験用のWindowInfoのlist"
    # }
    def list_windows(self) -> list[WindowInfo]:
        return list(self.windows)


# {
#   "責務": "試験用に、実行IDとPIDを持つサンプル状態JSONを書く",
#   "処理": "指定パスへJSONを書き、completedとowner情報を含める",
#   "引数": ["path: 状態JSONのパス", "run_id: 実行ID", "pid: サンプルのPID", "completed: 完了フラグ"],
#   "戻り値": []
# }
def write_sample_state(path: Path, run_id: str, pid: int, completed: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"completed": completed, "run_id": run_id, "pid": pid}),
        encoding="utf-8",
    )


# {
#   "責務": "同時実行のE2E成果物・ウィンドウ・ロックが実行単位で分離されることを試験する",
#   "フィールド": []
# }
class RunIsolationTest(unittest.TestCase):
    # {
    #   責務: [test_run_paths_are_disjoint: 2つの実行IDの成果物パスが互いに重ならないことを確認する]
    #   処理: [2つのrun_idでbuild_run_pathsを呼び、全パスの重複がないことを比べる]
    #   引数: []
    #   戻り値: []
    # }
    def test_run_paths_are_disjoint_per_run_id(self) -> None:
        root = Path("runs-root")
        first = build_run_paths(root, "run-a")
        second = build_run_paths(root, "run-b")
        for key in ("run_dir", "state", "log", "data_dir"):
            self.assertNotEqual(first[key], second[key], key)
            for other in ("state", "log", "data_dir"):
                self.assertNotEqual(first[key], second[other], key)
        self.assertEqual(first["state"].parent, first["run_dir"])
        self.assertEqual(second["log"].parent, second["run_dir"])

    # {
    #   責務: [test_window_titles_differ_per_run: 同じ基本タイトルでも実行ごとにタイトルが異なることを確認する]
    #   処理: [2つのrun_idでrun_window_titleを作り、基本タイトルを含みつつ互いに異なることを比べる]
    #   引数: []
    #   戻り値: []
    # }
    def test_window_titles_differ_per_run(self) -> None:
        first = run_window_title(TITLE, "run-a")
        second = run_window_title(TITLE, "run-b")
        self.assertIn(TITLE, first)
        self.assertNotEqual(first, second)

    # {
    #   責務: [test_new_run_id_is_unique: 連続して作った実行IDが重複しないことを確認する]
    #   処理: [new_run_idを複数回呼び、集合の大きさが呼び出し回数と一致することを確かめる]
    #   引数: []
    #   戻り値: []
    # }
    def test_new_run_id_is_unique(self) -> None:
        ids = {new_run_id() for _ in range(50)}
        self.assertEqual(len(ids), 50)

    # {
    #   責務: [test_find_window_selects_only_owner_window: 同じタイトルの別実行のウィンドウを選ばず、自分の所有PIDのウィンドウだけを返すことを確認する]
    #   処理: [同タイトルで別PIDのウィンドウを並べ、状態JSONのrun_idとpidが一致する方を取得する]
    #   引数: []
    #   戻り値: []
    # }
    def test_find_window_selects_only_owner_window(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "run-b" / "sample_state.json"
            write_sample_state(state, "run-b", 200, completed=False)
            selector = FakeSelector(
                [
                    WindowInfo(1, "same", 100),
                    WindowInfo(2, "same", 200),
                ]
            )
            window = find_window(
                "same",
                state,
                0.2,
                expected_run_id="run-b",
                selector=selector,
                sleep=lambda _seconds: None,
            )
        self.assertEqual(window.handle, 2)

    # {
    #   責務: [test_same_title_other_pid_is_rejected: 状態JSONのPIDと合わないウィンドウを接続対象にしないことを確認する]
    #   処理: [PIDが一致しない同名ウィンドウだけを列挙させ、期限内に例外になることを確かめる]
    #   引数: []
    #   戻り値: []
    # }
    def test_same_title_other_pid_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "sample_state.json"
            write_sample_state(state, "run-b", 200, completed=False)
            selector = FakeSelector([WindowInfo(3, "same", 300)])
            with self.assertRaises(RuntimeError):
                find_window(
                    "same",
                    state,
                    0.05,
                    expected_run_id="run-b",
                    selector=selector,
                    sleep=lambda _seconds: None,
                )

    # {
    #   責務: [test_other_run_state_does_not_match: 別の実行の状態JSONでは、ウィンドウがあっても接続しないことを確認する]
    #   処理: [run-aの状態だけを置き、run-bを期待して取得すると失敗することを確かめる]
    #   引数: []
    #   戻り値: []
    # }
    def test_other_run_state_does_not_match(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "sample_state.json"
            write_sample_state(state, "run-a", 100, completed=False)
            selector = FakeSelector([WindowInfo(1, "same", 100)])
            with self.assertRaises(RuntimeError):
                find_window(
                    "same",
                    state,
                    0.05,
                    expected_run_id="run-b",
                    selector=selector,
                    sleep=lambda _seconds: None,
                )

    # {
    #   責務: [test_completion_is_per_state_file: 別の実行が完了を書いても、別の状態ファイルの完了判定に混ざらないことを確認する]
    #   処理: [2つの状態ファイルを別々に書き、それぞれのread_completedを比べる]
    #   引数: []
    #   戻り値: []
    # }
    def test_completion_is_per_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "a" / "sample_state.json"
            second = Path(directory) / "b" / "sample_state.json"
            write_sample_state(first, "run-a", 100, completed=False)
            write_sample_state(second, "run-b", 200, completed=True)
            self.assertIs(read_completed(first), False)
            self.assertIs(read_completed(second), True)

    # {
    #   責務: [test_read_sample_owner_rejects_incomplete_state: 書込み途中や所有者のない状態を所有者として扱わないことを確認する]
    #   処理: [不正JSONと所有者欄のない状態を置き、read_sample_ownerがNoneを返すことを確かめる]
    #   引数: []
    #   戻り値: []
    # }
    def test_read_sample_owner_rejects_incomplete_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broken = Path(directory) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            legacy = Path(directory) / "legacy.json"
            legacy.write_text(json.dumps({"completed": False}), encoding="utf-8")
            self.assertIsNone(read_sample_owner(broken))
            self.assertIsNone(read_sample_owner(legacy))

    # {
    #   責務: [test_state_lock_rejects_second_holder: 同じ状態ファイルを別の実行が同時に使うことを拒否することを確認する]
    #   処理: [ロックを保持したまま同じロックを取り直し、TimeoutErrorになることを確かめる。解放後は再取得できる]
    #   引数: []
    #   戻り値: []
    # }
    def test_state_lock_rejects_second_holder(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "sample_state.json.lock"
            with cross_process_file_lock(lock_path, timeout_seconds=0.05):
                with self.assertRaises(TimeoutError):
                    with cross_process_file_lock(lock_path, timeout_seconds=0.05):
                        pass
            with cross_process_file_lock(lock_path, timeout_seconds=0.05):
                pass

    # {
    #   責務: [test_lock_release_keeps_other_run_files: ロック解放が他の実行の成果物を消さないことを確認する]
    #   処理: [別の実行の状態ファイルを置いたままロックを取得して解放し、そのファイルが残ることを確かめる]
    #   引数: []
    #   戻り値: []
    # }
    def test_lock_release_keeps_other_run_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            other_state = Path(directory) / "sample_state.json"
            write_sample_state(other_state, "run-b", 200, completed=True)
            lock_path = Path(directory) / "other.lock"
            with cross_process_file_lock(lock_path, timeout_seconds=0.05):
                pass
            self.assertTrue(other_state.is_file())
            self.assertIs(read_completed(other_state), True)


if __name__ == "__main__":
    unittest.main()
