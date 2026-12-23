import re
import unittest
from pathlib import Path

WORKFLOW_DIRECTORY = Path(".github/workflows")
GROUP = "  group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.ref }}\n"
CANCEL = "  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}\n"
JOB_HEADER = re.compile(r"^  ([\w-]+):[ \t]*(?:#.*)?$", re.MULTILINE)
TIMEOUT = re.compile(r"^    timeout-minutes: [1-9][0-9]*[ \t]*(?:#.*)?$", re.MULTILINE)


# {"責務": "全workflowのjob時間上限と同時実行の取消設定が抜けないことを固定する（Issue #1096）。", "フィールド": {}}
class WorkflowLimitsTest(unittest.TestCase):
    # {"責務": "workflowのfile名と本文の一覧を返す。", "処理": "ymlとyamlを読み、1件も無ければ失敗にする。", "引数": {}, "戻り値": "(file名, 本文)の一覧"}
    def workflows(self) -> list[tuple[str, str]]:
        paths = sorted(WORKFLOW_DIRECTORY.glob("*.y*ml"))
        self.assertTrue(paths)
        return [(path.name, path.read_text(encoding="utf-8")) for path in paths]

    # {"責務": "全jobにtimeout-minutesがあることを確かめる。", "処理": "jobs以下をjobごとに区切り、job直下の指定を探す。", "引数": {}, "戻り値": []}
    def test_every_job_has_timeout_minutes(self) -> None:
        for name, text in self.workflows():
            jobs = text.split("\njobs:\n", 1)[1]
            # split結果は [前置き, job名, 本文, job名, 本文, ...] の並び
            parts = JOB_HEADER.split(jobs)
            self.assertGreater(len(parts), 1, name)
            for job, body in zip(parts[1::2], parts[2::2]):
                with self.subTest(workflow=name, job=job):
                    self.assertRegex(body, TIMEOUT)

    # {"責務": "全workflowがmain以外の古い実行だけを取り消すことを確かめる。", "処理": "top levelのconcurrency blockがgroupと取消条件の定型に一致するかを見る。", "引数": {}, "戻り値": []}
    def test_every_workflow_cancels_superseded_runs_except_on_main(self) -> None:
        for name, text in self.workflows():
            with self.subTest(workflow=name):
                self.assertIn(f"\nconcurrency:\n{GROUP}{CANCEL}", text)


if __name__ == "__main__":
    unittest.main()
