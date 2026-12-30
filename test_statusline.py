"""Regression tests for the footer and its newline-delimited MCP transport."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import statusline as sl


def visible(node):
    if isinstance(node, str):
        return node
    gap = node.get("props", {}).get("gap", 0)
    joiner = {"row": " " * gap, "col": "\n"}.get(node["type"], "")
    return joiner.join(visible(child) for child in node.get("children", []))


def sample():
    return {
        "thread": {
            "workspace": {"cwd": "/projects/atlas"},
            "model": {"display_name": "GPT-6.3 Astra", "reasoning_level": "xhigh"},
            "agent": {"state": "working"},
            "usage": {
                "context": {"used_tokens": 96000, "context_window_size": 256000},
                "total": {
                    "total_input_tokens": 200000,
                    "cache_read_input_tokens": 164000,
                    "output_tokens": 8600,
                },
                "cost": {"total_credits": 8.21, "total_cost_usd": 0.53},
            },
        },
        "account": {
            "rate_limits": [
                {"limit_id": "other", "primary_limit": {"used_percent": 99}},
                {
                    "limit_id": "codex",
                    "primary_limit": {"used_percent": 76, "window_minutes": 300},
                    "secondary_limit": {"used_percent": 42, "window_minutes": 10080},
                },
            ]
        },
    }


class FooterTests(unittest.TestCase):
    def test_metrics_stay_next_to_their_groups_on_wide_screens(self):
        state = sample()
        for weekly_only in (True, False):
            with self.subTest(weekly_only=weekly_only):
                limits = state["account"]["rate_limits"][1]
                limits["primary_limit"] = None if weekly_only else {"used_percent": 20}
                top, bottom = sl.render(state)["children"]
                for line in (top, bottom):
                    self.assertEqual(line["type"], "row")
                    self.assertEqual(line["props"]["justify"], "start")
                    self.assertEqual(line["props"]["gap"], 1)
                    self.assertEqual(line["props"]["wrap"], "wrap")
                    self.assertNotIn("spacer", json.dumps(line))
                    for child in line["children"][1:]:
                        # Every divider travels with its group during wrapping.
                        self.assertRegex(visible(child), r"^│ \S")
                self.assertIn("atlas │ GPT-6.3 Astra xhigh │ ctx ", visible(top))
                self.assertIn("42% │ 200k in · 8.6k out │ 82% cache │ $0.53 · 8.21 cr",
                              visible(bottom))

    def test_partial_groups_do_not_leave_empty_dividers(self):
        state = sample()
        del state["account"]
        usage = state["thread"]["usage"]
        usage["total"] = {"output_tokens": 39000}
        usage["cost"] = {"total_credits": 1.5}
        self.assertEqual(visible(sl.render(state)["children"][1]), "39k out │ 1.50 cr")
        del usage["cost"]
        self.assertEqual(visible(sl.render(state)["children"][1]), "39k out")
        usage["total"] = {"total_input_tokens": 10000000, "output_tokens": 39000,
                          "cache_read_input_tokens": 9900000}
        self.assertEqual(visible(sl.render(state)["children"][1]),
                         "10m in · 39k out │ 99% cache")

    def test_usage_and_limits_have_different_denominators(self):
        tree = sl.render(sample())
        line = visible(tree)
        for field in ("Working", "atlas", "GPT-6.3 Astra xhigh", "38% 96k/256k",
                      "200k in", "8.6k out", "82% cache", "$0.53", "8.21 cr"):
            self.assertIn(field, line)
        self.assertRegex(line, "5h .+76%")
        self.assertRegex(line, "7d .+42%")
        self.assertNotIn("99%", line)
        self.assertLess(line.index("7d"), line.index("200k in"))
        self.assertIn(sl.WARN, json.dumps(tree))

    def test_fresh_thread(self):
        state = {"thread": {"agent": {"state": "ready"}, "usage": {"context": {}},
                            "permissions": {"display_name": "Default", "type": "managed"},
                            "approval": {"reviewer": "auto-review"}}}
        line = visible(sl.render(state))
        for field in ("Ready", "Default access", "Auto review"):
            self.assertIn(field, line)
        for field in ("0%", "cache", "$", " cr", "5h", "7d"):
            self.assertNotIn(field, line)
        state["thread"]["usage"]["context"]["used_percentage"] = 0
        self.assertIn("ctx ┄┄┄┄┄┄┄┄ 0%", visible(sl.render(state)))

    def test_partial_and_invalid_data(self):
        self.assertIsNone(sl.render({}))
        state = {
            "thread": {
                "workspace": None, "model": {"display_name": "Agent\r\n\x1b"},
                "usage": {"context": {"context_window_size": 200000},
                          "cost": {"total_cost_usd": float("inf")},
                          "total": {"total_input_tokens": 0, "output_tokens": 1,
                                    "cache_read_input_tokens": 90}},
            },
            "account": {"rate_limits": [None, {"limit_id": "codex",
                        "primary_limit": {"used_percent": True}, "secondary_limit": "?"}]},
        }
        line = visible(sl.render(state))
        self.assertIn("200k max", line)
        self.assertIn("1 out", line)
        for field in ("cache", "%", "$", "\x1b", "\r"):
            self.assertNotIn(field, line)

    def test_percentage_and_bar_bounds(self):
        state = sample()
        state["thread"]["usage"]["context"]["used_percentage"] = 93
        state["account"]["rate_limits"][1]["primary_limit"]["used_percent"] = 108
        tree = sl.render(state)
        self.assertIn("93% 96k/256k", visible(tree))
        self.assertIn("5h ━━━━━ 108%", visible(tree))
        self.assertIn(sl.HOT, json.dumps(tree))
        self.assertEqual(sl.percent_label(0.3), "<1%")
        self.assertEqual(sl.percent_label(99.9), ">99%")

    def test_single_window_local_reset_and_countdown(self):
        reset = datetime(2030, 3, 5, 12, 3).timestamp()
        primary = {"window_minutes": 90, "used_percent": 3, "resets_at": reset}
        account = {"rate_limits": [{"limit_id": "codex", "primary_limit": primary}]}
        with patch.object(sl.time, "time", return_value=reset - 3780):
            line = visible(sl.limit_items(account, False)[0])
        self.assertIn("90m ╸┄┄┄┄┄┄┄ 3% ↻ 12:03 · in 1h 03m", line)
        self.assertEqual(sl.reset_time(reset, reset + 1, False, True), " ↻ pending")
        self.assertEqual(sl.reset_time(None, reset, True, True), "")
        self.assertEqual(sl.reset_time(1e80, reset, False, True), "")

    def test_raw_and_compact(self):
        state = sample()
        compact = sl.render(state, compact=True)
        state["app"] = {"display_mode": "raw"}
        self.assertEqual(sl.render(state), compact)
        self.assertEqual(compact["type"], "row")
        line = visible(compact)
        self.assertIn("ctx 38%  5h 76%  7d 42%", line)
        self.assertNotIn("cache", line)

    def test_attention_indicators_and_long_names(self):
        state = sample()
        state["thread"].update(agent={"state": "waiting"}, permissions={"type": "disabled"})
        state["thread"]["model"].update(service_tier="fast", display_name="A" * 10000)
        tree = sl.render(state)
        line = visible(tree)
        for field in ("Waiting", "Full access", "Fast", "…"):
            self.assertIn(field, line)
        self.assertLess(len(json.dumps(tree)), 65536)

    def test_transport_and_switching_threads(self):
        requests = []
        def request(method, **params):
            requests.append({"jsonrpc": "2.0", "id": len(requests), "method": method,
                             "params": params})

        request("initialize")
        request("tools/list")
        for state in [sample(), {"thread": {"model": {"display_name": "Second"}}}, {}]:
            request("resources/read", uri=sl.URI,
                    _meta={"com.openai/codex-statusline-state": state})
        proc = subprocess.run(
            [sys.executable, "-B", "-u", sl.__file__], check=True, timeout=5,
            input="".join(json.dumps(r) + "\n" for r in requests),
            text=True, capture_output=True,
        )
        self.assertFalse(proc.stderr)
        results = [json.loads(line)["result"] for line in proc.stdout.splitlines()]
        self.assertEqual(results[0]["serverInfo"]["name"], sl.SERVER_NAME)
        entry = results[1]["tools"][0]["_meta"]["openai/ui"]["entrypoints"]
        self.assertEqual(entry, [{"type": "statusline", "resourceUri": sl.URI}])
        first, second, empty = [json.loads(r["contents"][0]["text"]) for r in results[2:]]
        self.assertIn("atlas", visible(first))
        self.assertEqual(visible(second), "Codex │ Second")
        self.assertIsNone(empty)


class GitTests(unittest.TestCase):
    def test_sync_and_conflicts(self):
        status = "# branch.head topic\0# branch.ab +2 -1\0u UU conflict\0"
        with patch.object(subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0, status), subprocess.CompletedProcess([], 0, "")
        ]) as run:
            parts = sl.git_info("/fake/project", 1)
            self.assertIn("topic ↑2 ↓1 !1", visible(sl.group(*parts)))
            self.assertEqual(sl.git_info("/fake/project", 1), parts)
            self.assertEqual(run.call_count, 2)

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_repository(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                     "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                    text=True,
                ).strip()

            git("init", "-q", "-b", "main")
            path = Path(repo, "file.txt")
            path.write_text("before\n")
            git("add", "file.txt")
            self.assertIn("main *", visible(sl.group(*sl.git_info(repo, 1))))
            git("commit", "-qm", "Initial")
            path.write_text("after\n")
            git("add", "file.txt")
            path.write_text("after\nextra\n")
            Path(repo, "other.txt").touch()
            self.assertIn("main +2 −1 ?1", visible(sl.group(*sl.git_info(repo, 2))))
            git("switch", "--quiet", "--detach")
            self.assertIn(git("rev-parse", "HEAD")[:8], visible(sl.group(*sl.git_info(repo, 3))))


if __name__ == "__main__":
    unittest.main()
