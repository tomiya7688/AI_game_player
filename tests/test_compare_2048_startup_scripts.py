"""描画準備が起動scriptの配信を確かめ、失敗時にブラウザlogを残すことを検証する。"""

from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from tools.comparison_page_readiness import page_probe_for
from tools.reference_browser_diagnostics import RESOURCE_NAMES
from tools.reference_game_2048_launcher import BrowserWindowSession
from tools.reference_episode_failure_diagnostics import (
    collect_episode_failure_diagnostics,
)

SCRIPTS = sorted(
    {name for name in RESOURCE_NAMES.values() if name.endswith("_js")},
)


# {
#   "責務": {"make_episode": "描画済みframeを返すlauncherを持つfake episodeを作る"},
#   "処理": ["probeは常にrenderedを返す", "resourcesがあればserverの配信counterとして返す"],
#   "引数": {"resources": "資源名ごとの配信counter。Noneなら診断無効"},
#   "戻り値": {"episode": "launcherを持つfake"}
# }
def make_episode(resources):
    summary = (
        {"status": "not_enabled"} if resources is None else {"resources": resources}
    )
    launcher = SimpleNamespace(
        probe_page_render=lambda: {"state": "rendered"},
        server=SimpleNamespace(resource_response_summary=lambda: summary),
    )
    return SimpleNamespace(launcher=launcher)


# {
#   "責務": {"served": "全scriptがHTTP200で完了した配信counterを作る"},
#   "処理": ["固定scriptごとにcompleted=1とlast_status=200を置く"],
#   "引数": {},
#   "戻り値": {"resources": "資源名ごとのdict"}
# }
def served():
    return {name: {"completed": 1, "last_status": 200} for name in SCRIPTS}


# {
#   "責務": {"StartupScriptTests": "描画準備と失敗logの回帰を検証する"},
#   "フィールド": {}
# }
class StartupScriptTests(unittest.TestCase):
    # {
    #   "責務": {"test_unrequested_script_is_not_ready": "seed 481の失敗(application_js未要求)を再現する"},
    #   "処理": ["application_jsだけ未完了にする", "renderedでなくscripts_unservedになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_unrequested_script_is_not_ready(self):
        resources = served()
        resources["application_js"] = {"completed": 0, "last_status": None}
        result = page_probe_for(make_episode(resources))()
        self.assertEqual(result["state"], "scripts_unserved")
        self.assertEqual(result["unserved_scripts"], ["application_js"])

    # {
    #   "責務": {"test_served_or_uncounted_stays_rendered": "全配信済みと診断無効はrenderedのまま"},
    #   "処理": ["両方のepisodeでprobeを呼ぶ"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_served_or_uncounted_stays_rendered(self):
        self.assertEqual(len(SCRIPTS), 10)
        for resources in (served(), None):
            result = page_probe_for(make_episode(resources))()
            self.assertEqual(result["state"], "rendered")

    # {
    #   "責務": {"test_malformed_entry_is_unserved": "壊れた配信counterは例外にせず未配信にする"},
    #   "処理": ["application_jsの値を不正値に差し替える", "scripts_unservedになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_malformed_entry_is_unserved(self):
        for bad in (None, [], "x", {"completed": None, "last_status": 200}):
            with self.subTest(bad=bad):
                resources = served()
                resources["application_js"] = bad
                result = page_probe_for(make_episode(resources))()
                self.assertEqual(result["unserved_scripts"], ["application_js"])

    # {
    #   "責務": {"test_failure_diagnostics_keep_browser_logs": "失敗診断がprofileのlogをepisodeへ複製する"},
    #   "処理": ["一時profileにstderrとnetlogを置く", "失敗診断を集め、複製とresultを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_failure_diagnostics_keep_browser_logs(self):
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root, "profile")
            output = Path(root, "episode")
            profile.mkdir()
            output.mkdir()
            (profile / "netlog.json").write_bytes(b"{}")
            (profile / "browser-stderr.log").write_bytes(b"log")
            session = BrowserWindowSession.__new__(BrowserWindowSession)
            session.post_failure_render_diagnostics = True
            session._profile = SimpleNamespace(name=str(profile))
            session._stderr_handle = None
            episode = SimpleNamespace(
                _save_browser_diagnostics=True,
                _failure_diagnostics_path=output / "failure-diagnostics.json",
                launcher=SimpleNamespace(
                    copy_failure_browser_logs=session.copy_failure_logs
                ),
            )
            result = collect_episode_failure_diagnostics(episode, frame_preserved=False)
            self.assertEqual((output / "netlog.json").read_bytes(), b"{}")
            self.assertEqual((output / "browser-stderr.log").read_bytes(), b"log")
            self.assertEqual(
                sorted(result["browser_logs"]), ["browser-stderr.log", "netlog.json"]
            )


if __name__ == "__main__":
    unittest.main()
