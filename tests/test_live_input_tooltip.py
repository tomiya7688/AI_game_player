import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_game_player.app import Application
from ai_game_player.config import AppConfig
from ai_game_player.ui.shell import ShellState
from ai_game_player.ui.tooltip import ToolTip


# {
#   "責務": "試験用Tk窓の大きさを、ホスト画面の既定上限に依存せず固定する",
#   "処理": "wm_maxsizeで既定の上限を指定サイズへ置き換え、画面外の位置へgeometryを設定してupdateで配置を確定する",
#   "引数": ["root: 試験用のTk窓", "width: 窓の幅ピクセル", "height: 窓の高さピクセル"],
#   "戻り値": [],
#   "補足": "高さが足りないと表示倍率が上がった環境で下段の操作ボタン行がpackで1pxに潰れ、非表示になる。呼出し側は操作ボタンが収まる高さ（960px以上）を指定する"
# }
def _place_test_window(root, width, height):
    root.wm_maxsize(width, height)
    root.geometry(f"{width}x{height}+30000+30000")
    root.update()


class LiveInputToolTipTests(unittest.TestCase):
    def test_live_input_guidance_shows_without_creating_an_input_runtime(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop is unavailable: {error}")
        self.addCleanup(root.destroy)
        tooltips = []

        def attach_tooltip(widget, text):
            tooltip = ToolTip(widget, text)
            tooltips.append(tooltip)
            return tooltip

        with (
            patch("ai_game_player.app.ConfigStore.load", return_value=AppConfig()),
            patch("ai_game_player.app.ShellStateStore.load", return_value=ShellState()),
            patch("ai_game_player.app.RuntimeLog"),
            patch.object(Application, "refresh_windows"),
            patch.object(Application, "_poll_global_stop"),
            patch.object(Application, "_poll_background_results"),
            patch.object(Application, "_create_session_runtime") as create_runtime,
            patch("ai_game_player.app.ToolTip", side_effect=attach_tooltip),
        ):
            application = Application(root, observation_service=SimpleNamespace())
            _place_test_window(root, 1120, 960)
            root.update()
            self.assertEqual(len(tooltips), 6)
            for tip in tooltips:
                self.assertTrue(
                    tip.widget.winfo_viewable(),
                    f"tooltip対象が表示されていません（窓幅={tip.widget.winfo_toplevel().winfo_width()}px）",
                )
            refresh_tooltip = tooltips[0]
            tooltip = tooltips[1]
            decision_tooltip = tooltips[2]
            execute_tooltip = tooltips[3]
            loop_tooltip = tooltips[4]
            resume_tooltip = tooltips[5]
            self.assertIs(refresh_tooltip.widget, application.refresh_windows_button)
            self.assertEqual(refresh_tooltip.delay_ms, 400)
            self.assertEqual(
                refresh_tooltip.text,
                "起動中のウィンドウ一覧を取得・更新します。対象ウィンドウを起動または再起動した後に押してください。",
            )
            self.assertIs(decision_tooltip.widget, application.run_decision_button)
            self.assertEqual(decision_tooltip.delay_ms, 400)
            self.assertEqual(
                decision_tooltip.text,
                "現在の画面観測と候補をもとに、実入力を送らずに1ステップの操作判断のみを行います。"
                "結果はPlay Workspaceおよび評価結果欄に表示されます。",
            )
            self.assertIs(execute_tooltip.widget, application.execute_button)
            self.assertEqual(execute_tooltip.delay_ms, 400)
            self.assertEqual(
                execute_tooltip.text,
                "1ステップの操作を判断し、設定された入力方式に従って実行します。"
                "「実入力を許可」がONの場合は選択中のゲームウィンドウへ入力し、OFFの場合はdry-run（実入力なし）でシミュレーションします。",
            )
            self.assertIs(loop_tooltip.widget, application.loop_button)
            self.assertEqual(loop_tooltip.delay_ms, 400)
            self.assertEqual(
                loop_tooltip.text,
                "画面取得・候補統合・判断・実行を停止されるまで連続して繰り返します。"
                "実入力の許可状態に応じて実際の操作またはdry-runを繰り返し、いつでも停止ボタンやEscで停止できます。",
            )
            self.assertIs(resume_tooltip.widget, application.resume_button)
            self.assertEqual(resume_tooltip.delay_ms, 400)
            self.assertEqual(
                resume_tooltip.text,
                "停止状態を解除して実行世代を更新（re-arm）し、新しい判断や連続実行を受け付け可能な状態に戻します。"
                "処理の終了待ち中は再開できません。ゲーム操作は自動では始まりません。",
            )
            checkbox = application.live_execution_toggle
            self.assertIs(tooltip.widget, checkbox)
            self.assertEqual(tooltip.delay_ms, 400)
            expected = (
                "実入力を許可してから操作を実行すると、アプリは選択したゲームウィンドウへ入力を送ります。"
                "判断だけの実行では入力しません。連続実行中や処理の完了待ちは変更できません。"
            )
            for event, end_event in (
                ("<Enter>", "<Leave>"),
                ("<FocusIn>", "<FocusOut>"),
            ):
                checkbox.event_generate(event)
                root.after(450, root.quit)
                root.mainloop()
                self.assertIsNotNone(tooltip._tip_window)
                self.assertEqual(
                    tooltip._tip_window.winfo_children()[0].cget("text"), expected
                )
                self.assertFalse(application.live_execution.get())
                checkbox.event_generate(end_event)
                self.assertIsNone(tooltip._tip_window)
            checkbox.invoke()
            self.assertTrue(application.live_execution.get())
            original_controller = application.session_controller
            try:
                for is_looping, has_pending_step in ((True, False), (False, True)):
                    application.session_controller = SimpleNamespace(
                        is_looping=is_looping, has_pending_step=has_pending_step
                    )
                    application._refresh_execution_controls()
                    self.assertTrue(checkbox.instate(["disabled"]))
                    checkbox.event_generate("<Enter>")
                    root.after(450, root.quit)
                    root.mainloop()
                    self.assertIsNotNone(tooltip._tip_window)
                    self.assertEqual(
                        tooltip._tip_window.winfo_children()[0].cget("text"), expected
                    )
                    checkbox.event_generate("<Leave>")
                    self.assertIsNone(tooltip._tip_window)
            finally:
                application.session_controller = original_controller
                application._refresh_execution_controls()
            self.assertTrue(checkbox.instate(["!disabled"]))
            create_runtime.assert_not_called()

    def test_refresh_windows_tooltip_shows_on_hover_and_focus(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop is unavailable: {error}")
        self.addCleanup(root.destroy)
        with (
            patch("ai_game_player.app.ConfigStore.load", return_value=AppConfig()),
            patch("ai_game_player.app.ShellStateStore.load", return_value=ShellState()),
            patch("ai_game_player.app.RuntimeLog"),
            patch.object(Application, "refresh_windows"),
            patch.object(Application, "_poll_global_stop"),
            patch.object(Application, "_poll_background_results"),
        ):
            application = Application(root, observation_service=SimpleNamespace())
            _place_test_window(root, 1120, 760)
            root.update()
            button = application.refresh_windows_button
            self.assertTrue(
                button.winfo_viewable(),
                f"更新ボタンが表示されていません（窓幅={root.winfo_width()}px）",
            )
            expected = "起動中のウィンドウ一覧を取得・更新します。対象ウィンドウを起動または再起動した後に押してください。"

            for event, end_event in (
                ("<Enter>", "<Leave>"),
                ("<FocusIn>", "<FocusOut>"),
            ):
                button.event_generate(event)
                root.after(450, root.quit)
                root.mainloop()
                popup = next(
                    (
                        child
                        for child in button.winfo_children()
                        if isinstance(child, tk.Toplevel)
                    ),
                    None,
                )
                self.assertIsNotNone(popup)
                self.assertTrue(popup.winfo_viewable())
                self.assertEqual(popup.winfo_children()[0].cget("text"), expected)
                button.event_generate(end_event)
                self.assertFalse(popup.winfo_exists())

    def test_resume_button_tooltip_shows_on_hover_and_focus(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop is unavailable: {error}")
        self.addCleanup(root.destroy)
        with (
            patch("ai_game_player.app.ConfigStore.load", return_value=AppConfig()),
            patch("ai_game_player.app.ShellStateStore.load", return_value=ShellState()),
            patch("ai_game_player.app.RuntimeLog"),
            patch.object(Application, "refresh_windows"),
            patch.object(Application, "_poll_global_stop"),
            patch.object(Application, "_poll_background_results"),
        ):
            application = Application(root, observation_service=SimpleNamespace())
            _place_test_window(root, 1120, 960)
            root.update()
            button = application.resume_button
            self.assertTrue(
                button.winfo_viewable(),
                f"再開ボタンが表示されていません（窓幅={root.winfo_width()}px）",
            )
            expected = (
                "停止状態を解除して実行世代を更新（re-arm）し、新しい判断や連続実行を受け付け可能な状態に戻します。"
                "処理の終了待ち中は再開できません。ゲーム操作は自動では始まりません。"
            )

            for event, end_event in (
                ("<Enter>", "<Leave>"),
                ("<FocusIn>", "<FocusOut>"),
            ):
                button.event_generate(event)
                root.after(450, root.quit)
                root.mainloop()
                popup = next(
                    (
                        child
                        for child in button.winfo_children()
                        if isinstance(child, tk.Toplevel)
                    ),
                    None,
                )
                self.assertIsNotNone(popup)
                self.assertTrue(popup.winfo_viewable())
                self.assertEqual(popup.winfo_children()[0].cget("text"), expected)
                button.event_generate(end_event)
                self.assertFalse(popup.winfo_exists())

    def test_play_action_buttons_tooltips_show_on_hover_and_focus(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop is unavailable: {error}")
        self.addCleanup(root.destroy)
        with (
            patch("ai_game_player.app.ConfigStore.load", return_value=AppConfig()),
            patch("ai_game_player.app.ShellStateStore.load", return_value=ShellState()),
            patch("ai_game_player.app.RuntimeLog"),
            patch.object(Application, "refresh_windows"),
            patch.object(Application, "_poll_global_stop"),
            patch.object(Application, "_poll_background_results"),
        ):
            application = Application(root, observation_service=SimpleNamespace())
            _place_test_window(root, 1120, 960)
            root.update()

            cases = [
                (
                    application.run_decision_button,
                    (
                        "現在の画面観測と候補をもとに、実入力を送らずに1ステップの操作判断のみを行います。"
                        "結果はPlay Workspaceおよび評価結果欄に表示されます。"
                    ),
                ),
                (
                    application.execute_button,
                    (
                        "1ステップの操作を判断し、設定された入力方式に従って実行します。"
                        "「実入力を許可」がONの場合は選択中のゲームウィンドウへ入力し、OFFの場合はdry-run（実入力なし）でシミュレーションします。"
                    ),
                ),
                (
                    application.loop_button,
                    (
                        "画面取得・候補統合・判断・実行を停止されるまで連続して繰り返します。"
                        "実入力の許可状態に応じて実際の操作またはdry-runを繰り返し、いつでも停止ボタンやEscで停止できます。"
                    ),
                ),
            ]

            for button, _expected in cases:
                self.assertTrue(
                    button.winfo_viewable(),
                    f"操作ボタンが表示されていません（窓幅={root.winfo_width()}px）",
                )
            for button, expected in cases:
                for event, end_event in (
                    ("<Enter>", "<Leave>"),
                    ("<FocusIn>", "<FocusOut>"),
                ):
                    button.event_generate(event)
                    root.after(450, root.quit)
                    root.mainloop()
                    popup = next(
                        (
                            child
                            for child in button.winfo_children()
                            if isinstance(child, tk.Toplevel)
                        ),
                        None,
                    )
                    self.assertIsNotNone(popup, f"Popup missing for {button}")
                    self.assertTrue(popup.winfo_viewable())
                    self.assertEqual(popup.winfo_children()[0].cget("text"), expected)
                    button.event_generate(end_event)
                    self.assertFalse(popup.winfo_exists())

    # {
    #   責務: [test_test_window_keeps_trailing_resume_button_mapped_under_narrow_default_cap: 試験窓の上限が狭くても再開ボタンが表示されることを確かめる]
    #   処理: [既定の上限を800x600に狭め、_place_test_window後に再開ボタンのwinfo_viewableを検証する。ヘルパーを外すとpackで隠れて失敗する]
    #   引数: [self: unittestのテストケース]
    #   戻り値: [None: 失敗時はassertで報告する]
    # }
    def test_test_window_keeps_trailing_resume_button_mapped_under_narrow_default_cap(
        self,
    ):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop is unavailable: {error}")
        self.addCleanup(root.destroy)
        # 既定の画面上限が狭い環境を模擬する。上限を置き換えない場合、再開ボタンはTkのpackで非表示になる。
        root.wm_maxsize(800, 600)
        with (
            patch("ai_game_player.app.ConfigStore.load", return_value=AppConfig()),
            patch("ai_game_player.app.ShellStateStore.load", return_value=ShellState()),
            patch("ai_game_player.app.RuntimeLog"),
            patch.object(Application, "refresh_windows"),
            patch.object(Application, "_poll_global_stop"),
            patch.object(Application, "_poll_background_results"),
        ):
            application = Application(root, observation_service=SimpleNamespace())
            _place_test_window(root, 1120, 960)
            self.assertTrue(application.resume_button.winfo_viewable())


if __name__ == "__main__":
    unittest.main()
