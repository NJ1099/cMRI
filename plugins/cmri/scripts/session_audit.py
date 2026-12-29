#!/usr/bin/env python3
"""Claude Code 작업 기록(JSONL)에서 도구 대기 시간, 반복 실패, 자원 부족 신호를 집계한다.

읽기 전용이며 네트워크를 쓰지 않는다. 표준 라이브러리만 사용한다.
"""
import argparse, json, os, re, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HUMAN = {"AskUserQuestion", "ExitPlanMode"}          # 사람의 답을 기다리는 도구
DELEGATE = {"Agent", "Task", "TaskOutput", "Workflow"}  # 하위 에이전트 시간과 겹치는 도구
WRAPPERS = {"sudo", "time", "env", "nohup", "command", "exec"}
SECRET = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[REDACTED]"),
    (re.compile(r"\b(sk-[\w-]{12,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|eyJ[\w-]{10,}\.[\w-]{10,}(\.[\w-]*)?)"), "[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)([\w-]*(?:api[_-]?key|token|secret|passw(?:or)?d|pwd)[\w-]*[\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"), r"\1[REDACTED]"),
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


def text_of(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
    return ""


def family(cmd):
    """'cd x && FOO=1 npm run build' -> 'npm run build'"""
    for part in re.split(r"&&|\|\||;|\n|\|", cmd):
        w = part.split()
        while w and (w[0] in WRAPPERS or re.match(r"^\w+=", w[0])):
            w.pop(0)
        if not w or w[0] in {"cd", "export", "set", "source", "echo", "true"} or w[0].startswith("#"):
            continue
        name = re.split(r"[\\/]", w[0].strip("\"'()"))[-1]
        keep = [name]
        limit = 3 if name in {"npm", "pnpm", "yarn", "bun", "npx", "python", "python3", "uv", "docker", "gh"} else 2
        for a in w[1:]:
            if len(keep) >= limit or a.startswith("-") or not re.match(r"^[\w:.@/\\-]+$", a):
                break
            keep.append(re.split(r"[\\/]", a)[-1])
        return redact(" ".join(keep))
    return "(기타 셸)"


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
    return v[min(len(v) - 1, int(p * len(v)))] if v else 0.0


def norm(p):
    return os.path.normcase(os.path.realpath(p))


def read(root, project, since):
    calls, seen, stat = [], set(), dict(files=0, bad_lines=0, unmatched=0, sessions=set(), first=None, last=None)
    want = norm(project) if project else None
    for f in sorted(root.rglob("*.jsonl")):
        pending, used = {}, False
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
                msg = r.get("message")
                content = msg.get("content") if isinstance(msg, dict) else None
                if not isinstance(content, list):
                    continue
                t = when(r.get("timestamp"))
                if t is None or (since and t < since):
                    continue
                cwd = r.get("cwd") or ""
                if want:
                    here = norm(cwd) if cwd else ""
                    if here != want and not here.startswith(want.rstrip(os.sep) + os.sep):
                        continue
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
                                          bytes=len(out.encode("utf-8", "replace")), session=sid, cwd=c0,
                                          background=bool(inp.get("run_in_background")), where=f"{f}:{n0}",
                                          input=redact(cmd or json.dumps(inp, ensure_ascii=False))[:240]))
        stat["files"] += used
        stat["unmatched"] += len(pending)
    return calls, stat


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
                         kind="사람 대기" if cs[0]["tool"] in HUMAN else "하위 에이전트" if cs[0]["tool"] in DELEGATE else "도구",
                         slowest=max(cs, key=lambda c: c["sec"])["where"]))
    slow.sort(key=lambda x: -x["wall_sec"])
    ordered = sorted((c for c in calls if c["tool"] not in HUMAN | DELEGATE and not c["background"]), key=lambda c: c["start"])
    # 같은 프로젝트에서 같은 명령을 바로 다시 돌린 횟수: 캐시·증분 실행 후보
    again, last = defaultdict(lambda: [0, 0.0]), {}
    for c in ordered:
        if c["tool"] in {"Bash", "PowerShell"}:
            k = (c["session"], c["input"])
            if k in last and (c["start"] - last[k]).total_seconds() < 1800:
                again[c["group"]][0] += 1; again[c["group"]][1] += c["sec"]
            last[k] = c["end"]
    def ex(cs, n=3):
        return [dict(where=c["where"], cwd=c["cwd"], input=c["input"]) for c in sorted(cs, key=lambda c: c["end"], reverse=True)[:n]]
    return dict(
        period=[stat["first"] and stat["first"].isoformat(), stat["last"] and stat["last"].isoformat()],
        files=stat["files"], sessions=len(stat["sessions"]), calls=len(calls), errors=sum(c["error"] for c in calls),
        bad_lines=stat["bad_lines"], unmatched=stat["unmatched"],
        slow=slow[:top],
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
         f"- 읽지 못한 줄 {r['bad_lines']}개, 결과가 없는 호출 {r['unmatched']}개", "",
         "시간은 호출 기록부터 결과 기록까지입니다. **권한 승인을 기다린 시간이 포함될 수 있고**, 백그라운드 실행은 시작 시간만 잡힙니다.", "",
         "## 오래 기다린 곳", "", "실제 대기는 병렬로 겹친 시간을 한 번만 센 값입니다.", "",
         "|대상|종류|횟수|실제 대기(초)|p50|p95|최대|오류|", "|---|---|--:|--:|--:|--:|--:|--:|"]
    o += [f"|{cell(x['group'])}|{x['kind']}|{x['calls']}|{x['wall_sec']}|{x['p50']}|{x['p95']}|{x['max']}|{x['errors']}|" for x in r["slow"]]
    o += ["", "## 30분 안에 그대로 다시 실행한 명령", "", "|명령|재실행|쓴 시간(초)|", "|---|--:|--:|"] + [f"|{cell(x['group'])}|{x['times']}|{x['sec']}|" for x in r["rerun"]]
    o += ["", "## 출력이 큰 도구", "", "|대상|횟수|합계(KB)|", "|---|--:|--:|"] + [f"|{cell(x['group'])}|{x['calls']}|{x['bytes'] // 1024}|" for x in r["big_output"]]
    o += ["", "## 자원 부족 신호", ""] + ([f"- **{x['kind']}** {x['count']}회: " + ", ".join(f"`{e['where']}`" for e in x["examples"]) for x in r["resource"]] or ["- 실패한 호출에서 찾지 못함"])
    o += ["", "## 반복된 실패", "", "|도구|오류|횟수|세션|최근 예|", "|---|---|--:|--:|---|"]
    o += [f"|{x['tool']}|{cell(x['signature'])}|{x['count']}|{x['sessions']}|{cell(x['examples'][0]['where'])}|" for x in r["failures"]]
    return "\n".join(o) + "\n"


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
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
