#!/usr/bin/env python3
"""Claude Code 작업 기록(JSONL)에서 도구 대기 시간, 반복 실패, 자원 부족 신호를 집계한다.

읽기 전용이며 네트워크를 쓰지 않는다. 표준 라이브러리만 사용한다.
"""
import argparse, json, os, re, subprocess, sys
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from math import ceil
from pathlib import Path

HUMAN = {"AskUserQuestion", "ExitPlanMode"}          # 사람의 답을 기다리는 도구. 이름이 request_access로 끝나는 도구도 같다
DELEGATE = {"Agent", "Task", "TaskOutput", "Workflow"}  # 하위 에이전트 시간과 겹치는 도구
WRAPPERS = {"sudo", "time", "env", "nohup", "command", "exec", "do", "then", "else", "if", "while", "until", "!"}
# 앞에 붙는 준비 명령. 뒤에 다른 명령이 있으면 시간은 그쪽이 쓴 것으로 본다
LIGHT = {"cd", "export", "set", "source", "echo", "true", "printf", "mkdir", "cat", "ls", "cp", "mv", "rm", "touch", "pwd", "for", "done", "fi", "test", "[", "function"}
# 앞뒤를 거드는 읽기 명령. "sed ...; npm test"의 시간은 npm test가 쓴 것으로 본다
FILTER = {"sed", "grep", "head", "tail", "cut", "wc", "sort", "uniq", "tr", "awk", "date", "sleep", "cmp", "seq", "tee", "xargs", "paste"}
SECRET = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[REDACTED]"),
    (re.compile(r"\b(sk-[\w-]{12,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|eyJ[\w-]{10,}\.[\w-]{10,}(\.[\w-]*)?)"), "[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)([\w-]*(?:api[_-]?key|token|secret|passw(?:or)?d|pwd)[\w-]*[\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(--?[\w-]*(?:api[_-]?key|token|secret|passw(?:or)?d|pwd)[\w-]*\s+)(\"[^\"]*\"|'[^']*'|[^\s\"'-]\S*)"), r"\1[REDACTED]"),
    (re.compile(r"((?:^|\s)(?:-u|--user)\s+['\"]?[^\s:'\"]+:)[^\s'\"]+"), r"\1[REDACTED]"),
    (re.compile(r"(://)[^/\s:@]+:[^/\s@]+@"), r"\1[REDACTED]@"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
]
RESOURCE = {
    "메모리 부족": re.compile(r"out of memory|heap limit|cannot allocate memory|\bENOMEM\b|\bMemoryError\b|OOMKilled|exit code 137\b", re.I),
    "디스크 부족": re.compile(r"no space left on device|\bENOSPC\b|disk quota exceeded", re.I),
    "프로세스·파일 한도": re.compile(r"too many open files|\bEMFILE\b|resource temporarily unavailable|\bEAGAIN\b", re.I),
    "시간 초과": re.compile(r"command timed out|timed out after|\bETIMEDOUT\b|exit code 124\b", re.I),
    "호출 한도": re.compile(r"rate limit|too many requests|overloaded_error", re.I),
}


def redact(s):
    for rx, sub in SECRET:
        s = rx.sub(sub, s)
    return s


def when(s):
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (AttributeError, ValueError):
        return None


def human(tool):
    return tool in HUMAN or tool.endswith("request_access")


def text_of(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
    return ""


def family(cmd):
    """'cd x && FOO=1 npm run build' -> 'npm run build'"""
    cmd = re.sub(r"<<-?\s*(['\"]?)(\w+)\1(.*?)\n.*?(\n\s*\2\b|$)", r"\3", cmd, flags=re.S)  # heredoc 본문은 명령이 아니다
    # 따옴표 안의 구분자도 마찬가지. 모든 따옴표를 차례로 짝지어야 두 문자열 사이의 명령이 지워지지 않는다
    cmd = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", lambda m: "''" if re.search(r"[;&|\n]", m[0]) else m[0], cmd)
    if re.search(r"\b(for|while|until)\b.*\bsleep\b", cmd, re.S):
        return "sleep 반복(다른 작업을 기다림)"
    cmd = re.sub(r"(^|[\s;&|(])(\w+)=(?:\"(?:\\.|[^\"\\])*\"|'[^']*')", r"\1\2=x", cmd)  # FOO="a b"의 b는 명령이 아니다
    light = weak = None
    for part in re.split(r"&&|\|\||;|\n|\|", cmd):
        w = part.split()
        while w and (w[0] in WRAPPERS or re.match(r"^\w+=", w[0])):
            w.pop(0)
            while w and w[0].startswith("-"):
                w.pop(0)
        if w and w[0] == "timeout":  # timeout -k 5 100 pytest
            w.pop(0)
            while w and re.match(r"-|\d", w[0]):
                w.pop(0)
        if not w or not re.search(r"\w", w[0]) or re.match(r"[#$]|.*\(\)|\[", w[0]):
            continue
        if w[0] in LIGHT:
            light = light or w[0]
            continue
        name = re.split(r"[\\/]", w[0].strip("\"'()").rstrip("\\/"))[-1]
        if not name:
            continue
        keep = [name]
        limit = 3 if name in {"npm", "pnpm", "yarn", "bun", "npx", "python", "python3", "uv", "docker", "gh"} else 2
        for a in w[1:]:
            if len(keep) >= limit or a.startswith("-") or not re.match(r"^[\w:.@/\\-]+$", a):
                break
            keep.append(re.split(r"[\\/]", a)[-1])
        if name in FILTER:
            weak = weak or redact(" ".join(keep))
            continue
        return redact(" ".join(keep))
    return weak or light or "(기타 셸)"


def signature(s):
    """같은 원인의 오류가 한 묶음이 되도록 경로, 숫자, 해시를 지운다."""
    lines = [l.strip() for l in s.splitlines() if l.strip()]
    generic = re.compile(r"^(<[^>]+>)?\s*(error:?\s*)?exit code \d+$", re.I)
    pick = next((l for l in lines if re.search(r"error|fail|not found|denied|cannot|invalid|unknown", l, re.I) and not generic.match(l)), None)
    pick = pick or next((l for l in lines if not generic.match(l)), lines[0] if lines else "(내용 없음)")
    pick = re.sub(r"</?[\w_]+>", "", redact(pick))
    pick = re.sub(r"(?:[A-Za-z]:)?(?:[\\/][\w.@~+-]+){2,}", "<path>", pick)
    pick = re.sub(r"\b[0-9a-f]{7,}\b", "<id>", pick)
    return re.sub(r"\d+", "<n>", pick)[:180]


def union_seconds(iv):
    total, end = 0.0, None
    for a, b in sorted(iv):
        if end is None or a > end:
            total += (b - a).total_seconds(); end = b
        elif b > end:
            total += (b - end).total_seconds(); end = b
    return total


def pct(v, p):
    v = sorted(v)
    return v[max(0, ceil(p * len(v)) - 1)] if v else 0.0


@lru_cache(maxsize=None)
def norm(p):
    return os.path.normcase(os.path.realpath(p))


def places(project):
    """작업 트리에서 실행해도 같은 저장소의 다른 작업 트리 기록까지 본다."""
    try:
        r = subprocess.run(["git", "-C", project, "worktree", "list", "--porcelain"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        top = subprocess.run(["git", "-C", project, "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    except OSError:
        return {norm(project)}
    # 저장소의 하위 폴더를 지정했으면 그 폴더만 본다
    trees = [l[9:] for l in r.stdout.splitlines() if l.startswith("worktree ")] if top and norm(top) == norm(project) else []
    return {norm(p) for p in [project, *trees]}


def read(root, project, since):
    calls, seen, stat = [], set(), dict(files=0, bad_lines=0, unmatched=0, sessions=set(), first=None, last=None, hooks={}, starts=[])
    want = places(project) if project else None
    for f in sorted(root.rglob("*.jsonl")):
        pending, used, started = {}, False, "subagents" not in f.parts
        try:
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for n, line in enumerate(fh, 1):
                try:
                    r = json.loads(line)
                except ValueError:
                    stat["bad_lines"] += 1
                    continue
                if not isinstance(r, dict):
                    continue
                msg = r.get("message") if isinstance(r.get("message"), dict) else {}
                hook = r.get("attachment") if isinstance(r.get("attachment"), dict) else {}
                hook = hook if str(hook.get("type")).startswith("hook_") and isinstance(hook.get("durationMs"), (int, float)) else None
                content = msg.get("content")
                if not isinstance(content, list):
                    if not hook:
                        continue
                    content = []
                t = when(r.get("timestamp"))
                if t is None or (since and t < since):
                    started = started or r.get("type") == "assistant"  # 기간 앞에서 시작한 에이전트의 중간 응답은 시작 비용이 아니다
                    continue
                cwd = r.get("cwd") or ""
                if want:
                    here = norm(cwd) if cwd else ""
                    if not any(here == w or here.startswith(w.rstrip(os.sep) + os.sep) for w in want):
                        continue
                if hook:
                    # 이어하기·분기 세션의 사본은 같은 키가 되어 한 번만 남는다
                    stat["hooks"][(hook.get("toolUseID"), hook.get("hookName"), hook.get("command"), hook["durationMs"])] = hook
                    continue
                if not started and r.get("type") == "assistant" and isinstance(msg.get("usage"), dict):
                    started = True
                    stat["starts"].append(sum(msg["usage"].get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")))
                used = True
                stat["first"] = min(filter(None, [stat["first"], t])); stat["last"] = max(filter(None, [stat["last"], t]))
                sid = r.get("sessionId") or f.stem
                stat["sessions"].add(sid)
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use":
                        pending[b.get("id")] = (t, b, cwd, n)
                    elif b.get("type") == "tool_result" and b.get("tool_use_id") in pending:
                        i = b["tool_use_id"]
                        t0, u, c0, n0 = pending.pop(i)
                        if i in seen:  # 이어하기·분기 세션은 같은 호출을 복사해 둔다
                            continue
                        seen.add(i)
                        inp = u.get("input") if isinstance(u.get("input"), dict) else {}
                        cmd = str(inp.get("command") or "")
                        name = str(u.get("name"))
                        out = text_of(b.get("content"))
                        calls.append(dict(tool=name, group=f"{name}: {family(cmd)}" if cmd else name, start=t0, end=max(t, t0),
                                          sec=max(0.0, (t - t0).total_seconds()), error=bool(b.get("is_error")), out=out,
                                          bytes=len(out.encode("utf-8", "replace")), session=sid, cwd=c0, key=hash((sid, c0, cmd)),
                                          background=bool(inp.get("run_in_background")), where=f"{f}:{n0}",
                                          input=redact(cmd or json.dumps(inp, ensure_ascii=False))[:240]))
        stat["files"] += used
        stat["unmatched"] += len(pending)
    return calls, stat


def hook_name(h):
    """이름 없는 훅은 도구마다 번호가 따로 매겨지므로 도구 이름을 붙여야 섞이지 않는다."""
    cmd = str(h.get("command") or "")
    return f"{cmd} ({h.get('hookName')})" if not cmd or re.match(r"command hook \d+$", cmd) else cmd


def analyse(calls, stat, top):
    groups, fails, res = defaultdict(list), defaultdict(list), defaultdict(list)
    for c in calls:
        groups[c["group"]].append(c)
        if c["error"]:
            fails[(c["tool"], signature(c["out"]))].append(c)
            # 성공한 출력에는 소스 코드나 문서가 섞이므로 실패한 호출만 본다
            for k, rx in RESOURCE.items():
                if rx.search(c["out"]):
                    res[k].append(c)
    slow = []
    for g, cs in groups.items():
        secs = [c["sec"] for c in cs]
        slow.append(dict(group=g, calls=len(cs), total_sec=round(sum(secs), 1), wall_sec=round(union_seconds([(c["start"], c["end"]) for c in cs]), 1),
                         p50=round(pct(secs, .5), 1), p95=round(pct(secs, .95), 1), max=round(max(secs), 1), errors=sum(c["error"] for c in cs),
                         kind="사람 대기" if human(cs[0]["tool"]) else "하위 에이전트" if cs[0]["tool"] in DELEGATE else "도구",
                         slowest=max(cs, key=lambda c: c["sec"])["where"]))
    slow.sort(key=lambda x: -x["wall_sec"])
    ordered = sorted((c for c in calls if not human(c["tool"]) and c["tool"] not in DELEGATE), key=lambda c: c["start"])
    # 같은 프로젝트에서 같은 명령을 바로 다시 돌린 횟수: 캐시·증분 실행 후보
    again, last = defaultdict(lambda: [0, 0.0]), {}
    for c in ordered:
        if c["tool"] in {"Bash", "PowerShell"} and not c["background"]:
            k = c["key"]
            if k in last and (c["start"] - last[k]).total_seconds() < 1800:
                again[c["group"]][0] += 1; again[c["group"]][1] += c["sec"]
            last[k] = c["end"]
    # 같은 순간에 몰아서 부르면 읽기 같은 가벼운 도구도 줄을 선다
    begin, crowd = [c["start"] for c in ordered], {"1~3": [], "4~7": [], "8+": []}
    for c in ordered:
        if c["tool"] in {"Read", "Grep", "Glob"}:
            n = bisect_right(begin, c["start"] + timedelta(seconds=3)) - bisect_left(begin, c["start"] - timedelta(seconds=3))
            crowd["1~3" if n < 4 else "4~7" if n < 8 else "8+"].append(c["sec"])
    hooks = defaultdict(list)
    for h in stat["hooks"].values():
        hooks[(str(h.get("hookEvent")), redact(" ".join(hook_name(h).split()))[:120])].append(h["durationMs"] / 1000)
    def ex(cs, n=3):
        return [dict(where=c["where"], cwd=c["cwd"], input=c["input"]) for c in sorted(cs, key=lambda c: c["end"], reverse=True)[:n]]
    return dict(
        period=[stat["first"] and stat["first"].isoformat(), stat["last"] and stat["last"].isoformat()],
        files=stat["files"], sessions=len(stat["sessions"]), calls=len(calls), errors=sum(c["error"] for c in calls),
        bad_lines=stat["bad_lines"], unmatched=stat["unmatched"],
        wait_sec=round(union_seconds([(c["start"], c["end"]) for c in ordered])),
        long_calls=sum(c["sec"] >= 60 for c in ordered), long_sec=round(union_seconds([(c["start"], c["end"]) for c in ordered if c["sec"] >= 60])),
        crowd=[dict(at_once=k, calls=len(v), p50=round(pct(v, .5), 1)) for k, v in crowd.items()],
        slow=slow[:top],
        hooks=[dict(event=k[0], command=k[1], runs=len(v), sec=round(sum(v), 1), p50=round(pct(v, .5), 2), max=round(max(v), 1))
               for k, v in sorted(hooks.items(), key=lambda x: -sum(x[1]))[:top]],
        subagents=dict(count=len(stat["starts"]), start_tokens_p50=pct(stat["starts"], .5), start_tokens_max=max(stat["starts"], default=0)),
        rerun=[dict(group=g, times=n, sec=round(s, 1)) for g, (n, s) in sorted(again.items(), key=lambda x: -x[1][1])[:top]],
        big_output=[dict(group=g, bytes=b, calls=n) for g, b, n in sorted(((g, sum(c["bytes"] for c in cs), len(cs)) for g, cs in groups.items()), key=lambda x: -x[1])[:top]],
        resource=[dict(kind=k, count=len(cs), examples=ex(cs)) for k, cs in sorted(res.items(), key=lambda x: -len(x[1]))],
        failures=[dict(tool=k[0], signature=k[1], count=len(cs), sessions=len({c["session"] for c in cs}), examples=ex(cs))
                  for k, cs in sorted(fails.items(), key=lambda x: (-len({c["session"] for c in x[1]}), -len(x[1]))) if len(cs) > 1][:top])


def md(r):
    def cell(s):
        return str(s).replace("|", "\\|").replace("\n", " ")
    o = ["# 작업 기록 집계", "", f"- 기간: {r['period'][0]} ~ {r['period'][1]}",
         f"- 세션 {r['sessions']}개, 도구 호출 {r['calls']}회, 오류 {r['errors']}회",
         f"- 도구를 기다린 시간 {r['wait_sec'] / 3600:.1f}시간(겹친 시간은 한 번만, 사람 대기와 하위 에이전트 제외). 60초 넘은 호출 {r['long_calls']}회가 {r['long_sec'] / 3600:.1f}시간",
         f"- 읽지 못한 줄 {r['bad_lines']}개, 결과가 없는 호출 {r['unmatched']}개", "",
         "시간은 호출 기록부터 결과 기록까지입니다. **권한 승인을 기다린 시간이 포함될 수 있고**, 백그라운드 실행은 시작 시간만 잡힙니다.", "",
         "## 오래 기다린 곳", "", "실제 대기는 병렬로 겹친 시간을 한 번만 센 값입니다.", "",
         "|대상|종류|횟수|실제 대기(초)|p50|p95|최대|오류|", "|---|---|--:|--:|--:|--:|--:|--:|"]
    o += [f"|{cell(x['group'])}|{x['kind']}|{x['calls']}|{x['wall_sec']}|{x['p50']}|{x['p95']}|{x['max']}|{x['errors']}|" for x in r["slow"]]
    o += ["", "## 한꺼번에 부를 때 읽기 속도", "", "앞뒤 3초 안에 시작한 호출 수별 Read·Grep·Glob 시간입니다.", "", "|동시에 시작한 호출|횟수|p50(초)|", "|---|--:|--:|"]
    o += [f"|{x['at_once']}|{x['calls']}|{x['p50']}|" for x in r["crowd"]]
    o += ["", "## 훅이 쓴 시간", "", "훅은 동시에 돌 수 있어 합계가 실제 대기보다 클 수 있습니다.", "", "|시점|명령|실행|합계(초)|p50|최대|", "|---|---|--:|--:|--:|--:|"]
    o += [f"|{x['event']}|{cell(x['command'])}|{x['runs']}|{x['sec']}|{x['p50']}|{x['max']}|" for x in r["hooks"]]
    s = r["subagents"]
    o += ["", "## 하위 에이전트 시작 비용", "", f"{s['count']}개, 첫 응답의 입력 토큰(캐시 포함) 중앙값 {s['start_tokens_p50']:,.0f}, 최대 {s['start_tokens_max']:,}"]
    o += ["", "## 30분 안에 그대로 다시 실행한 명령", "", "|명령|재실행|쓴 시간(초)|", "|---|--:|--:|"] + [f"|{cell(x['group'])}|{x['times']}|{x['sec']}|" for x in r["rerun"]]
    o += ["", "## 출력이 큰 도구", "", "|대상|횟수|합계(KB)|", "|---|--:|--:|"] + [f"|{cell(x['group'])}|{x['calls']}|{x['bytes'] // 1024}|" for x in r["big_output"]]
    o += ["", "## 자원 부족 신호", ""] + ([f"- **{x['kind']}** {x['count']}회: " + ", ".join(f"`{e['where']}`" for e in x["examples"]) for x in r["resource"]] or ["- 실패한 호출에서 찾지 못함"])
    o += ["", "## 반복된 실패", "", "|도구|오류|횟수|세션|최근 예|", "|---|---|--:|--:|---|"]
    o += [f"|{x['tool']}|{cell(x['signature'])}|{x['count']}|{x['sessions']}|{cell(x['examples'][0]['where'])}|" for x in r["failures"]]
    return "\n".join(o) + "\n"


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--root", type=Path, default=base / "projects", help="기록 폴더 (기본: Claude 설정 폴더의 projects)")
    a.add_argument("--project", help="이 폴더와 하위 폴더에서 한 작업만. 생략하면 모든 프로젝트")
    a.add_argument("--days", type=int, help="최근 N일만. 생략하면 전체")
    a.add_argument("--top", type=int, default=30)
    a.add_argument("--out", type=Path, help="report.md와 report.json을 쓸 폴더. 생략하면 화면에 출력")
    x = a.parse_args()
    if not x.root.is_dir():
        sys.exit(f"작업 기록 폴더가 없습니다: {x.root}")
    calls, stat = read(x.root, x.project, datetime.now(timezone.utc) - timedelta(days=x.days) if x.days else None)
    if not calls:
        sys.exit("조건에 맞는 도구 호출 기록이 없습니다.")
    r = analyse(calls, stat, x.top)
    if x.out:
        x.out.mkdir(parents=True, exist_ok=True)
        (x.out / "report.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        (x.out / "report.md").write_text(md(r), encoding="utf-8")
        print(f"{x.out / 'report.md'}\n{x.out / 'report.json'}")
    else:
        print(md(r))


if __name__ == "__main__":
    main()
