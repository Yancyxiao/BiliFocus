import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bili_special_follow as app


class DailyTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.files = {key: str(self.root / key) for key in
                      ("SNAPSHOT_PATH", "LAST_RUN_PATH", "DAILY_PATH", "REPORT_DIR", "CONFIG_PATH")}
        stack.enter_context(patch.multiple(app, **self.files, MAX_ATTEMPTS=1))
        self.out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.err = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.users = [dict(mid="1", uname="甲"), dict(mid="2", uname="乙")]
        for name, result in [
            ("load_config", dict(uid="1", sessdata="demo", serverchan_sendkey="demo")),
            ("get_wbi_keys", ("a", "b", True, "测试")),
            ("fetch_special_follow", self.users),
            ("fetch_recent_videos", []),
            ("send_serverchan", (True, "ok")),
            ("http_get", None)
        ]:
            setattr(self, name, stack.enter_context(patch.object(app, name, return_value=result)))

    def invoke(self, *args):
        with patch.object(sys, "argv", ["demo", *args]):
            app.main()

    def test_daily_baseline(self):
        for _ in range(2):
            self.invoke("--yesterday", "--no-save")
        self.assertNotIn("新增", self.out.getvalue())
        self.assertFalse(Path(app.REPORT_DIR).exists())
        self.assertFalse(Path(app.LAST_RUN_PATH).exists())
        self.users.pop()
        self.invoke("--yesterday", "--no-save")
        self.assertIn("移除 乙", self.out.getvalue())

    def test_history_and_preview(self):
        for args in [("--date", "2026-10-01"), ("--since", "2026-10-01"), ("--no-state",)]:
            self.invoke("--no-push", "--no-save", *args)
        self.assertEqual(list(self.root.iterdir()), [])
        self.send_serverchan.assert_not_called()

    def test_blocked_user_waits_for_next_run(self):
        self.fetch_recent_videos.side_effect = [app.Banned("HTTP 412"), []]
        with patch.object(app, "MAX_ATTEMPTS", 4):
            self.invoke("--yesterday", "--no-save", "--no-push")
        self.assertEqual(self.fetch_recent_videos.call_count, 2)
        self.assertEqual(list(app.read_state(app.DAILY_PATH)["pending"]), ["1"])

    def test_request_spacing(self):
        clock = [100.0]
        def advance(seconds):
            clock[0] += seconds
        with patch.object(app, "_LAST_REQ", [0]), patch.object(app, "_PENALTY_UNTIL", [0]), \
             patch.object(app.time, "monotonic", lambda: clock[0]), patch.object(app.time, "sleep", advance):
            app._rate_wait()
            app._rate_wait()
            self.assertEqual(clock[0], 105)
            app._apply_penalty()
            app._rate_wait()
            self.assertGreaterEqual(clock[0], 120)

    def test_partial_failure(self):
        def fetch(mid, *args):
            if mid == "2":
                raise RuntimeError("模拟失败")
            return []
        self.fetch_recent_videos.side_effect = fetch
        self.invoke("--no-push", "--no-save")
        state = app.read_state(app.LAST_RUN_PATH)
        self.assertEqual(list(state["pending"]), ["2"])
        self.fetch_recent_videos.reset_mock()
        self.fetch_recent_videos.side_effect = None
        with patch.object(app, "resolve_window", return_value=(200, 300, False)):
            app.write_state(app.LAST_RUN_PATH, {"pending": {"2": 100}})
            self.invoke("--no-push", "--no-save")
        calls = {c.args[0]: c.args[-1] for c in self.fetch_recent_videos.call_args_list}
        self.assertEqual(calls, {"1": 200, "2": 100})
        self.assertEqual(app.read_state(app.LAST_RUN_PATH)["pending"], {})

    def test_push_failure(self):
        self.send_serverchan.return_value = False, "模拟失败"
        with self.assertRaises(SystemExit) as error:
            self.invoke("--strict-push", "--no-save")
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(Path(app.LAST_RUN_PATH).exists())
        self.invoke("--no-save")
        self.assertTrue(Path(app.LAST_RUN_PATH).exists())

    def test_silent_failure(self):
        self.get_wbi_keys.return_value = ("", "", False, "")
        with patch.object(app, "notify_failure") as notify, self.assertRaises(SystemExit):
            self.invoke("--no-push")
        notify.assert_not_called()

    def test_state_warning(self):
        with patch.object(app.os, "replace", side_effect=OSError("模拟失败")):
            app.save_snapshot(self.users)
        self.assertIn("保存状态失败", self.err.getvalue())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_window(self):
        self.fetch_recent_videos.return_value = [
            dict(created=t, bvid=str(t)) for t in [99, 100, 199, 200]]
        hits = app.collect(self.load_config(), 100, 200)[2]
        self.assertEqual([h["pubdate"] for h in hits], [199, 199, 100, 100])


class PageTests(unittest.TestCase):
    def test_pages(self):
        def page(start):
            items = [dict(created=t, bvid=str(t)) for t in range(start, start-30, -1)]
            return dict(code=0, data=dict(list=dict(vlist=items)))
        with patch.object(app, "wbi_sign", return_value={}), patch.object(
                app, "http_get", side_effect=[page(100), page(71)]) as get:
            videos = app.fetch_recent_videos("1", "", "", "", 71)
            self.assertEqual(len(videos), 59)
            self.assertEqual(get.call_count, 2)
        with patch.object(app, "wbi_sign", return_value={}), patch.object(
                app, "http_get", return_value=page(100)), self.assertRaises(RuntimeError):
            app.fetch_recent_videos("1", "", "", "", 50)


if __name__ == "__main__":
    unittest.main()
