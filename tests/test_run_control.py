import threading
import unittest

from ai_game_player.run_control import ExecutionCancelled, RunController


class RunControllerTest(unittest.TestCase):
    def test_stops_and_can_start_again(self):
        controller = RunController()
        self.assertTrue(controller.is_running)
        self.assertEqual(controller.rearm_token, 0)
        controller.stop()
        self.assertFalse(controller.is_running)
        with self.assertRaises(RuntimeError):
            controller.ensure_running()
        controller.start()
        controller.ensure_running()
        self.assertEqual(controller.rearm_token, 1)
        controller.start()
        self.assertEqual(controller.rearm_token, 2)

    # {
    #   責務: [test_stop_invalidates_the_previous_execution_generation: 停止後に再開しても旧世代が有効化されないことを検証する]
    #   処理: [停止理由を保持し、停止時に取得したtokenが再開後に拒否されることを確認する]
    #   引数: []
    #   戻り値: []
    # }
    def test_stop_invalidates_the_previous_execution_generation(self):
        controller = RunController()
        old_token = controller.rearm_token
        controller.stop("F12")
        self.assertEqual(controller.stop_reason, "F12")
        controller.start()

        with self.assertRaisesRegex(ExecutionCancelled, "停止理由: F12"):
            controller.ensure_running(old_token)

    # {
    #   責務: [test_stop_returns_while_guarded_commit_is_blocked_in_io: commitのI/O待ち中でもstopが即座に戻ることを検証する]
    #   処理: [commitを待機させたままstopを呼び、停止が反映済みで、実入力前確認がcommit完了後に停止を観測することを確認する]
    #   引数: []
    #   戻り値: []
    # }
    def test_stop_returns_while_guarded_commit_is_blocked_in_io(self):
        controller = RunController()
        run_token = controller.rearm_token
        commit_started = threading.Event()
        allow_commit_to_finish = threading.Event()
        stop_finished = threading.Event()
        gate_result: list[BaseException | None] = []

        def commit():
            commit_started.set()
            # 安全網。正常系はfinallyのset()で即解除され、この上限には達しない
            if not allow_commit_to_finish.wait(timeout=30):
                raise TimeoutError("test did not release guarded commit")

        def stop():
            controller.stop("Stop during commit")
            stop_finished.set()

        def input_gate():
            # 実入力直前の確認は、commit完了後に停止を必ず観測する
            try:
                controller.ensure_running(run_token)
                gate_result.append(None)
            except ExecutionCancelled as error:
                gate_result.append(error)

        commit_worker = threading.Thread(
            target=lambda: controller.run_if_current(run_token, commit), daemon=True
        )
        stop_worker = threading.Thread(target=stop, daemon=True)
        gate_worker = threading.Thread(target=input_gate, daemon=True)
        # 途中のassert失敗でもcommitを必ず解除する(解除漏れが2秒待ち切れの原因だった)
        try:
            commit_worker.start()
            # 待ち時間はスレッド起動遅延への余裕。stopがlock待ちで塞がれる退行は、
            # commitがset()まで解除されないため、この上限で確実に失敗として検出される
            self.assertTrue(commit_started.wait(timeout=10))
            stop_worker.start()
            # commitが未完了のまま、stopが即座に戻る
            self.assertTrue(stop_finished.wait(timeout=10))
            self.assertFalse(controller.is_running)
            self.assertEqual(gate_result, [])
            gate_worker.start()
            gate_worker.join(timeout=10)
            # 停止済みなら入力前確認もI/O完了を待たず拒否される
            self.assertEqual(len(gate_result), 1)
            self.assertIsInstance(gate_result[0], ExecutionCancelled)
        finally:
            allow_commit_to_finish.set()
        commit_worker.join(timeout=10)
        stop_worker.join(timeout=10)
        self.assertFalse(commit_worker.is_alive())
        self.assertFalse(stop_worker.is_alive())
        with self.assertRaisesRegex(ExecutionCancelled, "Stop during commit"):
            controller.ensure_running(run_token)

    # {
    #   責務: [test_stop_before_commit_blocks_commit: 停止済みならcommitが実行されないことを検証する]
    #   処理: [stop後にrun_if_currentを呼び、commit callbackが呼ばれずキャンセルされることを確認する]
    #   引数: []
    #   戻り値: []
    # }
    def test_stop_before_commit_blocks_commit(self):
        controller = RunController()
        token = controller.rearm_token
        controller.stop("early")
        called: list[int] = []
        with self.assertRaisesRegex(ExecutionCancelled, "early"):
            controller.run_if_current(token, lambda: called.append(1))
        self.assertEqual(called, [])
