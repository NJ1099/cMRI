#!/usr/bin/env python3
"""과거 실패를 격리된 임시 폴더에서 재현해 채점한다. 실행마다 Claude 사용량이 든다.

케이스 하나 = <cases>/<이름>/case.json + (선택) files/ 폴더
case.json의 setup과 command 검사는 이 컴퓨터에서 그대로 실행된다. 믿을 수 있는 케이스만 돌릴 것.
"""
import argparse, json, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HARNESS = ["CLAUDE.md", "AGENTS.md", ".claude/CLAUDE.md", ".claude/skills", ".claude/agents", ".claude/commands", ".claude/rules"]


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, dirs_exist_ok=True) if src.is_dir() else shutil.copy2(src, dst)


def sh(cmd, cwd, timeout=120):
    try:
        return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def check(c, ws, tools, reply):
    k = c["type"]
    if k == "command":
        return sh(c["run"], ws)
    if k == "file_exists":
        return (ws / c["path"]).exists() != c.get("not", False)
    if k == "file_matches":
        f = ws / c["path"]
        return f.is_file() and bool(re.search(c["pattern"], f.read_text(encoding="utf-8", errors="replace"), re.M)) != c.get("not", False)
    if k == "reply_matches":
        return bool(re.search(c["pattern"], reply, re.M)) != c.get("not", False)
    if k == "tool_used":
        n = sum(t["name"] == c["tool"] and bool(re.search(c.get("input", ""), json.dumps(t["input"], ensure_ascii=False))) for t in tools)
        return c.get("min", 1) <= n <= c.get("max", 10**9)
    raise ValueError(f"모르는 검사: {k}")


def run(case, harness, x):
    d = json.loads((case / "case.json").read_text(encoding="utf-8"))
    if not d.get("checks"):
        raise ValueError(f"{case.name}: checks가 비어 있음")
    ws = Path(tempfile.mkdtemp(prefix="checkup-eval-"))
    t0 = time.time()
    try:
        for h in HARNESS:
            if (harness / h).exists():
                copy(harness / h, ws / h)
        if (case / "files").is_dir():
            copy(case / "files", ws)
        if d.get("setup") and not sh(d["setup"], ws):
            return dict(error="setup 실패", passed=False, checks=[], cost=0, sec=0)
        cmd = [x.claude, "-p", "--output-format", "stream-json", "--verbose", "--setting-sources", "project",
               "--max-turns", str(d.get("max_turns", 15)), "--max-budget-usd", str(d.get("max_usd", 1))]
        if x.model:
            cmd += ["--model", x.model]
        cmd += ["--allowedTools", ",".join(d.get("allowed_tools", ["Read", "Glob", "Grep", "Skill"]))]
        try:
            p = subprocess.run(cmd, cwd=ws, input=d["prompt"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=d.get("timeout_sec", 600))
        except subprocess.TimeoutExpired:
            return dict(error="시간 초과", passed=False, checks=[], cost=0, sec=round(time.time() - t0, 1))
        tools, result = [], None
        for line in p.stdout.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "assistant":
                tools += [dict(name=b["name"], input=b.get("input")) for b in e["message"]["content"] if b.get("type") == "tool_use"]
            elif e.get("type") == "result":
                result = e
        if result is None:
            return dict(error=f"Claude 실행 실패: {(p.stderr or p.stdout).strip()[:300]}", passed=False, checks=[], cost=0, sec=round(time.time() - t0, 1))
        reply = str(result.get("result") or "")
        # 로그인 오류나 사용 한도로 끝난 실행을 '실패 재현'으로 세면 안 된다
        broken = result.get("is_error") and result.get("subtype") not in {"error_max_turns", "error_max_budget_usd"}
        cs = [dict(name=c.get("name") or c["type"], passed=bool(check(c, ws, tools, reply))) for c in d["checks"]]
        return dict(error=f"Claude 오류: {reply[:200]}" if broken else None, passed=not broken and all(c["passed"] for c in cs), checks=cs,
                    cost=result.get("total_cost_usd") or 0, sec=round(time.time() - t0, 1), reply=reply[:2000])
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--cases", type=Path, default=Path("evals/regressions"))
    a.add_argument("--harness", type=Path, default=Path("."), help="CLAUDE.md, AGENTS.md, .claude가 있는 폴더. 고친 사본을 지정할 수 있다")
    a.add_argument("--case", action="append", help="이 케이스만 (반복 가능)")
    a.add_argument("--split", choices=["train", "holdout"])
    a.add_argument("--runs", type=int, default=3)
    a.add_argument("--model")
    a.add_argument("--claude", default=shutil.which("claude") or "claude")
    a.add_argument("--out", type=Path, required=True, help="결과 JSON 파일")
    x = a.parse_args()
    cases = []
    for c in sorted(p.parent for p in x.cases.glob("*/case.json")):
        d = json.loads((c / "case.json").read_text(encoding="utf-8"))
        if (not x.case or c.name in x.case) and (not x.split or d.get("split", "train") == x.split):
            cases.append(c)
    if not cases:
        sys.exit("실행할 케이스가 없습니다.")
    res, cost, broken = {}, 0, 0
    for c in cases:
        rs = [run(c, x.harness.resolve(), x) for _ in range(x.runs)]
        ok = [r for r in rs if not r["error"] or r["error"] == "시간 초과"]
        broken += len(rs) - len(ok); cost += sum(r["cost"] for r in rs)
        res[c.name] = dict(score=round(sum(r["passed"] for r in ok) / len(ok), 3) if ok else None, runs=rs)
        print(f"{c.name}: {res[c.name]['score']}" + "".join(f"\n  ! {r['error']}" for r in rs if r["error"]), flush=True)
    sc = [r["score"] for r in res.values() if r["score"] is not None]
    mean = round(sum(sc) / len(sc), 3) if sc else None
    x.out.parent.mkdir(parents=True, exist_ok=True)
    x.out.write_text(json.dumps(dict(mean=mean, cost_usd=round(cost, 4), broken_runs=broken, cases=res), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"평균 {mean}, 실행 오류 {broken}회, 비용 추정 ${cost:.2f} -> {x.out}")
    sys.exit(2 if broken else 0)


if __name__ == "__main__":
    main()
