import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import json
from bilifocus import cli, state, diagnostics
from bilifocus.sources import bilibili as app
from bilifocus.models import Batch, Video
from bilifocus.processor import collect


class DailyTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.files = {key: str(self.root / key) for key in
                      ("SNAPSHOT_PATH", "LAST_RUN_PATH", "DAILY_PATH", "REPORT_DIR", "CONFIG_PATH")}
        stack.enter_context(patch.multiple(state, **self.files))
        stack.enter_context(patch.object(app, "MAX_ATTEMPTS", 1))
        stack.enter_context(patch.object(diagnostics, "enable"))
        self.out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.err = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.users = [dict(mid="1", uname="甲"), dict(mid="2", uname="乙")]
        self.original_fetch = app.fetch_recent_videos
        for name, result in [
            ("load_config", dict(uid="1", sessdata="demo", serverchan_sendkey="demo")),
            ("get_wbi_keys", ("a", "b", True, "测试")),
            ("fetch_special_follow", self.users),
            ("fetch_recent_videos", []),
            ("send_serverchan", (True, "ok")),
            ("http_get", None)
        ]:
            setattr(self, name, stack.enter_context(patch.object(cli if name in ("load_config", "send_serverchan") else app, name, return_value=result)))

    def invoke(self, *args):
        with patch.object(sys, "argv", ["demo", *args]):
            cli.main()

    def test_minimal_push(self):
        self.fetch_recent_videos.side_effect = [[dict(
            bvid="BV1", created=1790784001, title="标题", play=999, length="09:00",
            comment=888, description="简介")], []]
        self.invoke("--date", "2026-10-01", "--no-save")
        self.assertEqual(self.send_serverchan.call_args.args[2],
                         "### 甲\n\n- 标题  \n  https://www.bilibili.com/video/BV1")

    def test_daily_baseline(self):
        for _ in range(2):
            self.invoke("--yesterday", "--no-save")
        self.assertNotIn("新增", self.err.getvalue())
        self.assertFalse(Path(state.REPORT_DIR).exists())
        self.assertFalse(Path(state.LAST_RUN_PATH).exists())
        self.users.pop()
        self.invoke("--yesterday", "--no-save")
        self.assertIn("移除 乙", self.err.getvalue())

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
        self.assertEqual(list(state.read_state(state.DAILY_PATH)["pending"]), ["1"])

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
        saved = state.read_state(state.LAST_RUN_PATH)
        self.assertEqual(list(saved["pending"]), ["2"])
        self.fetch_recent_videos.reset_mock()
        self.fetch_recent_videos.side_effect = None
        with patch.object(cli, "resolve_window", return_value=(200, 300, False)):
            state.write_state(state.LAST_RUN_PATH, {"pending": {"2": 100}})
            self.invoke("--no-push", "--no-save")
        calls = {c.args[0]: c.args[-1] for c in self.fetch_recent_videos.call_args_list}
        self.assertEqual(calls, {"1": 200, "2": 100})
        self.assertEqual(state.read_state(state.LAST_RUN_PATH)["pending"], {})

    def test_push_failure(self):
        self.send_serverchan.return_value = False, "模拟失败"
        with self.assertRaises(SystemExit) as error:
            self.invoke("--strict-push", "--no-save")
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(Path(state.LAST_RUN_PATH).exists())
        self.invoke("--no-save")
        self.assertTrue(Path(state.LAST_RUN_PATH).exists())

    def test_silent_failure(self):
        self.get_wbi_keys.return_value = ("", "", False, "")
        with patch.object(cli, "notify_failure") as notify, self.assertRaises(SystemExit):
            self.invoke("--no-push")
        notify.assert_not_called()

    def test_state_warning(self):
        with patch.object(state.os, "replace", side_effect=OSError("模拟失败")):
            state.save_snapshot(self.users)
        self.assertIn("保存状态失败", self.err.getvalue())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_window(self):
        self.fetch_recent_videos.return_value = [
            dict(created=t, bvid=str(t)) for t in [99, 100, 199, 200]]
        hits = collect(app.BilibiliSource(self.load_config()), 100, 200).hits
        self.assertEqual([h["pubdate"] for h in hits], [199, 199, 100, 100])


    @patch.object(app.time, "sleep")
    def test_breaker_and_recovery(self, sleep):
        self.users[:] = [dict(mid=str(i), uname=str(i)) for i in range(26)]
        state.write_state(state.DAILY_PATH, {"pending": {str(i): 100 for i in range(16)}})
        self.fetch_recent_videos.side_effect = app.Banned("HTTP 412")
        self.invoke("--yesterday", "--no-save", "--strict-push")
        self.assertEqual(self.fetch_recent_videos.call_count, 4)
        sleep.assert_called_once_with(180)
        self.assertIn("采集失败", self.send_serverchan.call_args.args[1])
        self.assertIn("跳过 22", self.err.getvalue())
        pending = state.read_state(state.DAILY_PATH)["pending"]
        self.assertEqual(len(pending), 26)
        self.assertEqual(list(pending)[:2], ["4", "5"])
        self.fetch_recent_videos.reset_mock()
        self.assertTrue(all(pending[str(i)] == 100 for i in range(16)))
        self.fetch_recent_videos.side_effect = None
        self.invoke("--yesterday", "--no-save", "--no-push")
        self.assertEqual(self.fetch_recent_videos.call_args_list[0].args[0], "4")
        self.assertEqual(state.read_state(state.DAILY_PATH)["pending"], {})

    @patch.object(app.time, "sleep")
    def test_resume_once(self, sleep):
        self.users[:] = [dict(mid=str(i), uname=str(i)) for i in range(9)]
        error = app.Banned("HTTP 412")
        self.fetch_recent_videos.side_effect = [error] * 3 + [[], []] + [error] * 3
        self.invoke("--yesterday", "--no-save")
        sleep.assert_called_once_with(180)
        self.assertEqual(self.fetch_recent_videos.call_count, 8)
        self.assertIn("成功 2/9", self.err.getvalue())
        self.assertEqual(list(state.read_state(state.DAILY_PATH)["pending"]), list("8012567"))

    def test_aggregate_gap(self):
        from bilifocus.sources import select_source
        path = self.root / "aggregate.json"
        cfg = dict(self.load_config(), aggregate_path=str(path))
        source = select_source(None).create(cfg)
        data = dict(start=100, end=200, users=self.users, covered=["1"],
                    videos=[dict(mid="1", bvid="BV1", created=110, title="一")])
        path.write_text(json.dumps(data), encoding="utf8")
        self.fetch_recent_videos.side_effect = app.Banned("HTTP 412")
        digest = collect(source, 100, 200)
        self.assertEqual([h["bvid"] for h in digest.hits], ["BV1"])
        self.assertEqual(digest.pending, {"2": 100})
        self.assertEqual(self.fetch_recent_videos.call_args.args[0], "2")
        self.fetch_recent_videos.reset_mock()
        data["covered"].append("2")
        path.write_text(json.dumps(data), encoding="utf8")
        self.assertFalse(collect(source, 100, 200).pending)
        self.fetch_recent_videos.assert_not_called()
        self.assertEqual(collect(source, 100, 200, pending={"1": 90}).pending, {"1": 90})
        path.write_text("{}", encoding="utf8")
        with self.assertLogs("bilifocus", level="WARNING"):
            self.assertEqual(collect(source, 100, 200).pending, {"1": 100, "2": 100})

    def test_success_resets_breaker(self):
        self.users[:] = [dict(mid=str(i), uname=str(i)) for i in range(6)]
        error = app.Banned("HTTP 412")
        self.fetch_recent_videos.side_effect = [error, error, [], error, error, []]
        self.invoke("--yesterday", "--no-save")
        self.assertIn("成功 2/6", self.err.getvalue())
        self.assertIn("数据不完整", self.send_serverchan.call_args.args[1])

    def test_local_import(self):
        path = self.root / "input.json"
        post = dict(mid=1, created=100, bvid="BVtest", title="命中")
        data = dict(start=100, end=200, users=self.users, covered=["1"],
                    videos=[post, post, dict(post, mid=9), dict(post, created=200, bvid="end")])
        path.write_text(json.dumps(data))
        self.invoke("--import-json", str(path))
        self.assertEqual(self.out.getvalue().count("命中"), 1)
        self.assertIn("成功 1/2", self.err.getvalue())
        self.assertEqual(list(self.root.iterdir()), [path])
        self.load_config.assert_not_called()
        self.send_serverchan.assert_not_called()
        self.http_get.assert_not_called()

    def test_missing_page_is_not_empty(self):
        self.fetch_recent_videos.side_effect = self.original_fetch
        with patch.object(app, "wbi_sign", return_value={}):
            self.http_get.return_value = {"code": 0, "data": {}}
            with self.assertRaises(ValueError):
                app.fetch_recent_videos("1", "", "", "", 1)


class SourceTests(unittest.TestCase):
    def test_empty_and_missing_are_distinct(self):
        batch = Batch(posts={"a": []})
        batch.validate({"a", "b"})
        self.assertEqual(set(batch.errors), {"b"})
        self.assertEqual(batch.posts, {"a": []})

    def test_invalid_batch(self):
        for batch in (Batch(posts={"a": []}, skipped={"a"}), Batch(errors={"other": "失败"})):
            with self.assertRaises(ValueError):
                batch.validate({"a"})

    def test_adapter_can_supply_multiple_users_in_one_call(self):
        class Fixture:
            window = None
            calls = 0

            def roster(self):
                return "测试", [dict(mid=mid, uname=mid) for mid in "ab"]

            def fetch(self, starts, end):
                self.calls += 1
                return Batch(posts={"a": [Video("v", 101, "测试")], "b": []})

        source = Fixture()
        result = collect(source, 100, 200)
        self.assertEqual(source.calls, 1)
        self.assertEqual(len(result.hits), 1)
        self.assertEqual(result.pending, {})

    def test_offline_preview_never_loads_online_adapter(self):
        import subprocess
        code = """import sys
import runpy
sys.argv = ['demo', '--import-json', 'examples/digest.json']
runpy.run_path("bili_special_follow.py", run_name="__main__")
assert 'bilifocus.sources.bilibili'  not in sys.modules
"""
        subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(__file__).parent,
                       check=True, capture_output=True)

    def test_limits_unchanged(self):
        self.assertEqual((app.MIN_INTERVAL, app.PENALTY, app.MAX_ATTEMPTS), (5, 15, 4))
        source = app.BilibiliSource(dict(uid="1", sessdata="demo"))
        source.img = source.sub = ""
        with patch.object(app, "fetch_recent_videos", side_effect=TimeoutError) as fetch, \
             patch.object(app.time, "sleep"):
            source.fetch({"1": 100}, 200)
            self.assertEqual(fetch.call_count, 8)


class PageTests(unittest.TestCase):
    def test_online_adapter_with_simulated_responses(self):
        nav = dict(isLogin=True, uname="demo", wbi_img=dict(
            img_url="a"*32+".png", sub_url="b"*32+".png"))
        pages = [nav, [dict(mid=1, uname="A")],
                 dict(list=dict(vlist=[dict(created=150, bvid="BVdemo")]))]
        replies = [(200, json.dumps(dict(code=0, data=d)).encode(), "") for d in pages]
        source = app.BilibiliSource(dict(uid="1", sessdata="demo"))
        with patch.object(app, "_raw_get", side_effect=replies), patch.object(app, "_rate_wait"), \
             patch.object(state, "diff_snapshot", side_effect=AssertionError):
            digest = collect(source, 100, 200)
        self.assertEqual(digest.hits[0]["bvid"], "BVdemo")
        self.assertFalse(digest.pending)

    def test_http_block_is_logged_without_credentials(self):
        with patch.object(app, "_raw_get", return_value=(412, b"", "")) as raw, \
             patch.object(app, "_rate_wait"), patch.object(app, "_apply_penalty"), \
             self.assertLogs("bilifocus", level="INFO") as logs, self.assertRaises(app.Banned):
            app.http_get("https://example.invalid/search?mid=private", cookie="private")
        self.assertEqual(raw.call_count, 1)
        self.assertIn("HTTP=412", str(logs.output))
        self.assertNotIn("private", str(logs.output))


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
