#!/usr/bin/env python3
"""과거 실패를 격리된 임시 폴더에서 재현해 채점한다. 실행마다 Claude 사용량이 든다.

케이스 하나 = <cases>/<이름>/case.json + (선택) files/ 폴더
case.json의 setup과 command 검사는 이 컴퓨터에서 그대로 실행된다. 믿을 수 있는 케이스만 돌릴 것.
"""
import argparse, json, os, re, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

# 부모 Claude 세션의 값이 새어 들어가면 평가가 다르게 돈다(CLAUDE_CODE_SIMPLE은 CLAUDE.md를 끈다)
PARENT = re.compile(r"^(CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_(SESSION_.*|CHILD_.*|HOST_.*|MESSAGING_.*|ENTRYPOINT|SIMPLE))$")
HARNESS = ["CLAUDE.md", "AGENTS.md", ".claude/CLAUDE.md", ".claude/skills", ".claude/agents", ".claude/commands", ".claude/rules"]


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, dirs_exist_ok=True) if src.is_dir() else shutil.copy2(src, dst)


def proc(cmd, cwd, timeout, **k):
    """시간이 넘으면 자식이 띄운 프로세스까지 끈다. 부모만 끄면 손자가 출력을 붙잡아 끝없이 기다린다."""
    text = k.pop("input", None)
    p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", start_new_session=os.name != "nt", **k)
    try:
        out, err = p.communicate(text, timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def sh(cmd, cwd, timeout=120):
    try:
        return proc(cmd, cwd, timeout, shell=True).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def problem(d):
    """Claude를 돌리기 전에 케이스가 채점할 수 있는 모양인지 본다. 나중에 걸리면 이미 쓴 비용과 결과를 잃는다."""
    need = dict(command=["run"], file_exists=["path"], file_matches=["path", "pattern"], reply_matches=["pattern"], tool_used=["tool"])
    if not d.get("prompt") or not d.get("checks"):
        return "prompt나 checks가 비어 있음"
    for c in d["checks"]:
        if c.get("type") not in need:
            return f"모르는 검사: {c.get('type')}"
        if any(k not in c for k in need[c["type"]]):
            return f"{c['type']}에 {', '.join(need[c['type']])} 필요"
        try:
            re.compile(c.get("pattern", "")); re.compile(c.get("input", ""))
        except re.error as e:
            return f"잘못된 정규식: {e}"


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
        return c.get("min", 0 if "max" in c else 1) <= n <= c.get("max", 10**9)


def run(case, harness, x):
    d = json.loads((case / "case.json").read_text(encoding="utf-8"))
    ws = Path(tempfile.mkdtemp(prefix="cmri-eval-"))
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
               "--strict-mcp-config", "--no-session-persistence",  # 내 MCP 서버를 띄우지 않고, 다음 점검의 작업 기록에 섞이지 않게
               "--max-turns", str(d.get("max_turns", 15)), "--max-budget-usd", str(d.get("max_usd", 1))]
        if x.model:
            cmd += ["--model", x.model]
        cmd += ["--allowedTools", ",".join(d.get("allowed_tools", ["Read", "Glob", "Grep", "Skill"]))]
        try:
            p = proc(cmd, ws, d.get("timeout_sec", 600), input=d["prompt"], env=x.env)
        except subprocess.TimeoutExpired:
            return dict(error="시간 초과", passed=False, checks=[], cost=0, cost_unknown=True, sec=round(time.time() - t0, 1))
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
        sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--cases", type=Path, default=Path("evals/regressions"))
    a.add_argument("--harness", type=Path, default=Path("."), help="CLAUDE.md, AGENTS.md, .claude가 있는 폴더. 고친 사본을 지정할 수 있다")
    a.add_argument("--case", action="append", help="이 케이스만 (반복 가능)")
    a.add_argument("--split", choices=["train", "holdout"])
    a.add_argument("--runs", type=int, default=3)
    a.add_argument("--model")
    a.add_argument("--claude", default=shutil.which("claude") or "claude")
    a.add_argument("--no-api-key", action="store_true", help="ANTHROPIC_API_KEY를 넘기지 않는다. 구독 로그인으로만 돌린다")
    a.add_argument("--out", type=Path, required=True, help="결과 JSON 파일")
    x = a.parse_args()
    x.env = {k: v for k, v in os.environ.items() if not PARENT.match(k) and not (x.no_api_key and k == "ANTHROPIC_API_KEY")}
    if x.env.get("ANTHROPIC_API_KEY"):
        print("알림: ANTHROPIC_API_KEY가 있어 구독이 아니라 API 요금으로 청구될 수 있습니다. 구독으로 돌리려면 --no-api-key를 붙이세요.", flush=True)
    if x.runs < 1:
        sys.exit("--runs는 1 이상이어야 합니다.")
    typo = [n for n in x.case or [] if not (x.cases / n / "case.json").is_file()]
    if typo:
        sys.exit(f"없는 케이스: {', '.join(typo)}")
    cases = []
    for c in sorted(p.parent for p in x.cases.glob("*/case.json")):
        d = json.loads((c / "case.json").read_text(encoding="utf-8"))
        if (not x.case or c.name in x.case) and (not x.split or d.get("split", "train") == x.split):
            if problem(d):
                sys.exit(f"{c.name}: {problem(d)}")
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
    unknown = sum(bool(r.get("cost_unknown")) for v in res.values() for r in v["runs"])
    x.out.parent.mkdir(parents=True, exist_ok=True)
    x.out.write_text(json.dumps(dict(mean=mean, cost_usd=round(cost, 4), cost_unknown_runs=unknown, broken_runs=broken, cases=res), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"평균 {mean}, 실행 오류 {broken}회, 비용 추정 ${cost:.2f}{f" + 시간 초과 {unknown}회(비용 모름)" if unknown else ""} -> {x.out}")
    sys.exit(2 if broken else 0)


if __name__ == "__main__":
    main()
