import json, os, stat, subprocess, sys, tempfile, time, unittest
from pathlib import Path

S = Path(__file__).parents[1] / "plugins/cmri/scripts"


def py(script, *a, **k):
    return subprocess.run([sys.executable, str(S / script), *map(str, a)], capture_output=True, text=True, encoding="utf-8", **k)


class Tmp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name).resolve()


class SessionAudit(Tmp):
    def log(self, name, rows):
        p = self.d / "projects/p"; p.mkdir(parents=True, exist_ok=True)
        (p / name).write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows), encoding="utf-8")

    def call(self, i, a, b, cmd, out="ok", err=False, cwd=None, sid="s1"):
        f = lambda s: f"2026-01-01T00:{s // 60:02}:{s % 60:02}.000Z"
        base = dict(cwd=str(cwd or self.d / "app"), sessionId=sid)
        return [dict(base, type="assistant", timestamp=f(a), message=dict(content=[dict(type="tool_use", id=i, name="Bash", input=dict(command=cmd))])),
                dict(base, type="user", timestamp=f(b), message=dict(content=[dict(type="tool_result", tool_use_id=i, content=out, is_error=err)]))]

    def report(self, *a):
        r = py("session_audit.py", "--root", self.d / "projects", "--out", self.d / "o", *a)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads((self.d / "o/report.json").read_text(encoding="utf-8"))

    def test_parallel_copied_and_broken_lines(self):
        a, b = self.call("1", 0, 100, "npm run build"), self.call("2", 50, 150, "cd x && npm run build")
        self.log("a.jsonl", ["{broken", a[0], b[0], a[1], b[1]]); self.log("fork.jsonl", a)
        r = self.report(); g = r["slow"][0]
        self.assertEqual((g["group"], g["calls"], g["total_sec"], g["wall_sec"], r["bad_lines"]), ("Bash: npm run build", 2, 200, 150, 1))

    def test_failures_grouped_resources_and_secrets(self):
        rows = []
        for n in (1, 2):
            rows += self.call(str(n), n, n + 1, "node x --token=abc123secret", f"Exit code 137\nError: heap limit at /a/b/{n}.js key=sk-abcdefghijklmnop{n}", True, sid=f"s{n}")
        rows += self.call("9", 5, 6, "cat doc", "how to fix out of memory")
        self.log("a.jsonl", rows); r = self.report()
        self.assertEqual((r["failures"][0]["count"], r["failures"][0]["sessions"]), (2, 2))
        self.assertEqual([(x["kind"], x["count"]) for x in r["resource"]], [("메모리 부족", 2)])
        t = (self.d / "o/report.json").read_text(encoding="utf-8")
        self.assertNotIn("abc123secret", t); self.assertNotIn("sk-abcdef", t)

    def test_project_filter_is_not_a_prefix_match(self):
        self.log("a.jsonl", self.call("1", 0, 1, "ls", cwd=self.d / "app/sub") + self.call("2", 2, 3, "ls", cwd=self.d / "app2"))
        self.assertEqual(self.report("--project", str(self.d / "app"))["calls"], 1)

    def test_worktree_sees_the_whole_repository(self):
        app, wt = self.d / "app", self.d / "wt"
        g = lambda *a: subprocess.run(["git", "-C", str(app), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
        app.mkdir(); (app / "sub").mkdir(); g("init", "-q"); g("commit", "-q", "--allow-empty", "-m", "x"); g("worktree", "add", "-q", str(wt))
        self.log("a.jsonl", self.call("1", 0, 1, "ls", cwd=app) + self.call("2", 2, 3, "ls", cwd=wt))
        self.assertEqual(self.report("--project", str(wt))["calls"], 2)
        r = py("session_audit.py", "--root", self.d / "projects", "--project", app / "sub")
        self.assertIn("기록이 없습니다", r.stderr)

    def test_command_names_skip_setup_and_heredocs(self):
        cmds = ["mkdir -p a && npm run build", "cat > a.txt <<'E'\nrm -rf x; git push\nE\nnode a.js", "for i in 1 2; do sleep 5; done", "cat a.txt", "echo 'a; b' && git status",
                "sed -n 1,2p a && (npm test 2>&1 | tail -3)", "grep 'x' a; timeout -k 5 100 pytest -q; echo ' '", "grep -rn x . | head", "FOO=\"a b\" make", "time -p cargo build"]
        self.log("a.jsonl", sum((self.call(str(n), n, n + 1, c) for n, c in enumerate(cmds)), []))
        self.assertEqual({x["group"][6:] for x in self.report()["slow"]}, {"npm run build", "node a.js", "sleep 반복(다른 작업을 기다림)", "cat", "git status", "npm test", "pytest", "grep", "make", "cargo build"})

    def test_space_separated_secrets_are_hidden(self):
        cmds = ["curl -u bob:hunter2x http://h", "tool --api-key 'hunter2x'", "tool --password hunter2x --out a.txt"]
        self.log("a.jsonl", sum((self.call(f"{n}{i}", n, n + 1, c, f"error: no {c[:9]}", True, sid=str(i)) for n, c in enumerate(cmds) for i in (1, 2)), []))
        t = json.dumps(self.report()); self.assertNotIn("hunter2x", t); self.assertIn("a.txt", t)

    def test_rerun_needs_the_same_whole_command(self):
        long = "node -e " + "x" * 300
        self.log("a.jsonl", self.call("1", 0, 1, long + "1") + self.call("2", 2, 3, long + "2") + self.call("3", 4, 5, long + "2") + self.call("4", 6, 7, long + "2", cwd=self.d / "b"))
        self.assertEqual([x["times"] for x in self.report()["rerun"]], [1])

    def test_percentiles_are_not_shifted(self):
        self.log("a.jsonl", sum((self.call(str(n), n * 100, n * 100 + n, "ls") for n in range(1, 21)), []))
        g = self.report()["slow"][0]; self.assertEqual((g["p50"], g["p95"], g["max"]), (10, 19, 20))

    def test_total_wait_leaves_out_people_and_shows_crowding(self):
        rows = self.call("1", 0, 100, "npm test") + self.call("2", 50, 120, "npm run build") + self.call("3", 200, 900, "x")
        rows[4]["message"]["content"][0]["name"] = "mcp__a__request_access"
        for n in range(8):
            r = self.call(f"r{n}", 1000, 1009, "x"); r[0]["message"]["content"][0].update(name="Read", input={}); rows += r
        self.log("a.jsonl", rows); r = self.report()
        self.assertEqual((r["wait_sec"], r["long_calls"], r["long_sec"]), (129, 2, 120))
        self.assertEqual([(x["at_once"], x["calls"], x["p50"]) for x in r["crowd"]][-1], ("8+", 8, 9.0))

    def test_unnamed_hooks_are_kept_apart_by_tool(self):
        h = [dict(type="attachment", cwd="a", sessionId="s1", timestamp="2026-01-01T00:00:01Z",
                  attachment=dict(type="hook_success", hookEvent="PreToolUse", hookName=f"PreToolUse:{t}", command="command hook 1", durationMs=1000, toolUseID=t)) for t in ("Bash", "Read")]
        self.log("a.jsonl", self.call("1", 0, 1, "ls") + h)
        self.assertEqual({x["command"] for x in self.report()["hooks"]}, {"command hook 1 (PreToolUse:Bash)", "command hook 1 (PreToolUse:Read)"})

    def test_hook_time_counted_once_and_subagent_start_tokens(self):
        h = dict(type="attachment", cwd=str(self.d / "app"), sessionId="s1", timestamp="2026-01-01T00:00:01Z",
                 attachment=dict(type="hook_success", hookEvent="PreToolUse", hookName="PreToolUse:Bash", command="lint.sh --token=abc123secret", durationMs=1500, toolUseID="1"))
        rows = self.call("1", 0, 1, "ls") + [h]
        self.log("a.jsonl", rows); self.log("fork.jsonl", rows)
        sub = self.call("2", 2, 3, "ls") + self.call("3", 4, 5, "ls")
        sub[0]["message"]["usage"] = dict(input_tokens=10, cache_read_input_tokens=90); sub[2]["message"]["usage"] = dict(input_tokens=999)
        (self.d / "projects/p/subagents").mkdir(); self.log("subagents/x.jsonl", sub)
        r = self.report()
        self.assertEqual([(x["runs"], x["sec"]) for x in r["hooks"]], [(1, 1.5)]); self.assertNotIn("abc123", json.dumps(r))
        self.assertEqual((r["subagents"]["count"], r["subagents"]["start_tokens_p50"]), (1, 100))


class Ledger(Tmp):
    def setUp(self):
        super().setUp(); self.r, self.o = self.d / "r", self.d / "o"; self.r.mkdir()
        (self.r / "a.py").write_text("x = 1\n" * 10); (self.r / "b.py").write_text("y = 1\n" * 5 + "z = 2")
        (self.r / "gen.py").write_text("# @generated\n")
        self.assertEqual(py("slop_ledger.py", "plan", "--root", self.r, "--out", self.o).returncode, 0)
        (self.o / "read").mkdir(); (self.o / "verdict").mkdir()

    def put(self, files, finds, verdicts):
        (self.o / "read/0.json").write_text(json.dumps(dict(files_read=[dict(file=f, lines=n) for f, n in files], findings=finds)))
        (self.o / "verdict/0.json").write_text(json.dumps(verdicts))
        return py("slop_ledger.py", "merge", "--out", self.o)

    def test_overlap_counted_once_and_kept_excluded(self):
        f = lambda i, a, b: dict(id=i, type="legacy", file="a.py", start=a, end=b)
        r = self.put([("a.py", 10), ("b.py", 6)], [f("1", 1, 5), f("2", 4, 8), f("3", 9, 10)],
                     [dict(id="1", verdict="remove", risk="낮음"), dict(id="2", verdict="remove", risk="낮음"), dict(id="3", verdict="keep")])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); s = json.loads(r.stdout)
        self.assertEqual((s["removable_lines"], s["kept"], s["excluded"]), (8, 1, 1))

    def test_batches_are_capped_by_bytes_too(self):
        (self.r / "c.py").write_text("v = '" + "x" * 900 + "'\n"); (self.r / "d.py").write_text("v = '" + "x" * 900 + "'\n")
        self.assertEqual(py("slop_ledger.py", "plan", "--root", self.r, "--out", self.o, "--batch-kb", 1).returncode, 0)
        b = json.loads((self.o / "plan.json").read_text(encoding="utf-8"))["batches"]
        self.assertEqual([[x["file"] for x in y] for y in b], [["a.py", "b.py", "c.py"], ["d.py"]])

    def test_old_results_are_not_counted_as_this_run(self):
        self.put([("a.py", 10), ("b.py", 6)], [], [])
        r = py("slop_ledger.py", "plan", "--root", self.r, "--out", self.o)
        self.assertEqual(r.returncode, 1); self.assertIn("이전 결과", r.stderr)

    def test_gaps_fail(self):
        ok = [("a.py", 10), ("b.py", 6)]; one = dict(id="1", type="legacy", file="a.py", start=1, end=2)
        self.assertEqual(self.put(ok[:1], [], []).returncode, 1)
        self.assertEqual(self.put([("a.py", 9), ok[1]], [], []).returncode, 1)
        self.assertEqual(self.put(ok, [one], []).returncode, 1)
        self.assertEqual(self.put(ok, [dict(one, end=11)], [dict(id="1", verdict="remove")]).returncode, 1)


class Evals(Tmp):
    def go(self, body, checks, *a, **case):
        c = self.d / "cases/one"; (c / "files").mkdir(parents=True); (c / "files/in.txt").write_text("hi")
        (c / "case.json").write_text(json.dumps(dict(case, prompt="p", checks=checks)))
        (self.d / "h").mkdir(); (self.d / "h/CLAUDE.md").write_text("rules")
        (self.d / "fake.py").write_text("import json, os, shutil, subprocess, sys, time\nsys.stdin.read()\n" + body)
        f = self.d / ("claude.cmd" if os.name == "nt" else "claude")
        f.write_text(f'@"{sys.executable}" "{self.d / "fake.py"}" %*\n' if os.name == "nt" else f'#!/bin/sh\nexec "{sys.executable}" "{self.d / "fake.py"}" "$@"\n')
        f.chmod(f.stat().st_mode | stat.S_IXUSR)
        env = dict(os.environ, ANTHROPIC_API_KEY="k", CLAUDE_CODE_SIMPLE="1")
        r = py("run_evals.py", "--cases", self.d / "cases", "--harness", self.d / "h", "--claude", f, "--runs", 2, "--out", self.d / "r.json", *a, env=env)
        self.err = r.stderr
        return r.returncode, json.loads((self.d / "r.json").read_text(encoding="utf-8")) if (self.d / "r.json").exists() else None

    RESULT = """print(json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Bash", input=dict(command="ls"))]))))
print(json.dumps(dict(type="result", subtype="success", is_error=False, result="done", total_cost_usd=0.1)))\n"""

    def test_pass_and_harness_copied(self):
        code, r = self.go("shutil.copy('CLAUDE.md', 'out.txt')\n" + self.RESULT, [dict(type="file_matches", path="out.txt", pattern="rules"), dict(type="command", run=f'"{sys.executable}" -c "open(\'in.txt\')"'),
                          dict(type="tool_used", tool="Bash", input="ls"), dict(type="reply_matches", pattern="fail", **{"not": True})])
        self.assertEqual((code, r["mean"], r["cost_usd"]), (0, 1, 0.2))

    def test_reproduced_failure_scores_zero(self):
        self.assertEqual(self.go(self.RESULT, [dict(type="file_exists", path="nope")])[1]["mean"], 0)

    def test_bad_input_stops_before_claude_runs(self):
        body = f"open({str(self.d / 'ran')!r}, 'w')\n" + self.RESULT
        for n, (checks, a) in enumerate([([dict(type="nope")], ()), ([dict(type="file_matches", path="a")], ()), ([dict(type="reply_matches", pattern="(")], ()), ([], ()),
                                         ([dict(type="file_exists", path="a")], ("--case", "one", "--case", "typo")), ([dict(type="file_exists", path="a")], ("--runs", 0))]):
            with self.subTest(n):
                base, self.d = self.d, self.d / str(n); self.d.mkdir()
                try:
                    code, r = self.go(body, checks, *a)
                finally:
                    self.d = base
                self.assertNotEqual(code, 0); self.assertIsNone(r); self.assertFalse((self.d / "ran").exists()); self.assertNotIn("Traceback", self.err)

    def test_forbidden_tool_needs_only_max(self):
        self.assertEqual(self.go(self.RESULT, [dict(type="tool_used", tool="Write", max=0)])[1]["mean"], 1)

    def test_login_error_is_not_a_reproduced_failure(self):
        code, r = self.go("sys.exit('not signed in')\n", [dict(type="file_exists", path="nope")])
        self.assertEqual((code, r["mean"], r["broken_runs"]), (2, None, 2))

    def test_flags_and_environment(self):
        body = "open('seen.txt', 'w').write(' '.join(sys.argv) + ' key=' + str('ANTHROPIC_API_KEY' in os.environ) + ' simple=' + str('CLAUDE_CODE_SIMPLE' in os.environ))\n" + self.RESULT
        m = lambda p: dict(type="file_matches", path="seen.txt", pattern=p)
        code, r = self.go(body, [m("--strict-mcp-config"), m("--no-session-persistence"), m("key=False"), m("simple=False")], "--no-api-key")
        self.assertEqual((code, r["mean"]), (0, 1), r)

    def test_timeout_kills_grandchildren(self):
        t = time.time()
        code, r = self.go("subprocess.run([sys.executable, '-c', 'import time; time.sleep(30)'])\n", [dict(type="file_exists", path="x")], timeout_sec=2)
        self.assertLess(time.time() - t, 20); self.assertEqual((r["mean"], r["cases"]["one"]["runs"][0]["error"]), (0, "시간 초과")); self.assertEqual(r["cost_unknown_runs"], 2)


class Docs(unittest.TestCase):
    def test_plugin_readme_matches_root(self):
        root = Path(__file__).parents[1]
        for n in ("README.md", "README.ko.md"):
            self.assertEqual((root / n).read_text(encoding="utf-8"), (root / "plugins/cmri" / n).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
