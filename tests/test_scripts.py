import json, os, stat, subprocess, sys, tempfile, unittest
from pathlib import Path

S = Path(__file__).parents[1] / "plugins/codebase-checkup/scripts"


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

    def test_gaps_fail(self):
        ok = [("a.py", 10), ("b.py", 6)]; one = dict(id="1", type="legacy", file="a.py", start=1, end=2)
        self.assertEqual(self.put(ok[:1], [], []).returncode, 1)
        self.assertEqual(self.put([("a.py", 9), ok[1]], [], []).returncode, 1)
        self.assertEqual(self.put(ok, [one], []).returncode, 1)
        self.assertEqual(self.put(ok, [dict(one, end=11)], [dict(id="1", verdict="remove")]).returncode, 1)


@unittest.skipIf(os.name == "nt", "가짜 claude가 셸 스크립트라 Windows에서는 건너뜀")
class Evals(Tmp):
    def go(self, body, checks):
        c = self.d / "cases/one"; (c / "files").mkdir(parents=True); (c / "files/in.txt").write_text("hi")
        (c / "case.json").write_text(json.dumps(dict(prompt="p", checks=checks)))
        (self.d / "h").mkdir(); (self.d / "h/CLAUDE.md").write_text("rules")
        f = self.d / "claude"; f.write_text("#!/bin/sh\ncat >/dev/null\n" + body); f.chmod(f.stat().st_mode | stat.S_IXUSR)
        r = py("run_evals.py", "--cases", self.d / "cases", "--harness", self.d / "h", "--claude", f, "--runs", 2, "--out", self.d / "r.json")
        return r.returncode, json.loads((self.d / "r.json").read_text(encoding="utf-8"))

    RESULT = """echo '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Bash","input":{"command":"ls"}}]}}'
echo '{"type":"result","subtype":"success","is_error":false,"result":"done","total_cost_usd":0.1}'\n"""

    def test_pass_and_harness_copied(self):
        code, r = self.go("cp CLAUDE.md out.txt\n" + self.RESULT, [dict(type="file_matches", path="out.txt", pattern="rules"), dict(type="command", run="test -f in.txt"),
                          dict(type="tool_used", tool="Bash", input="ls"), dict(type="reply_matches", pattern="fail", **{"not": True})])
        self.assertEqual((code, r["mean"], r["cost_usd"]), (0, 1, 0.2))

    def test_reproduced_failure_scores_zero(self):
        self.assertEqual(self.go(self.RESULT, [dict(type="file_exists", path="nope")])[1]["mean"], 0)

    def test_login_error_is_not_a_reproduced_failure(self):
        code, r = self.go("echo 'not signed in' >&2; exit 1\n", [dict(type="file_exists", path="nope")])
        self.assertEqual((code, r["mean"], r["broken_runs"]), (2, None, 2))


if __name__ == "__main__":
    unittest.main()
