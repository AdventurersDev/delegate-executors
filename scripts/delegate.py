#!/usr/bin/env python3
"""delegate.py: run task cards on cheap executor CLIs (codex, agy), verify them
independently, and goldfish-review the results. Stdlib only, Python 3.10+.

Every command prints a compact summary meant for the orchestrating model.
Full artifacts live in .delegate/ (auto-excluded from git).

  doctor [--models]               binaries, versions, auth hints (agy model slugs)
  run CARD... [opts]              executor -> checks -> goldfish (tier M/L) -> one summary
  wait [ID...]                    block until background runs finish; report each once
  retry ID [--note TEXT]          resume the executor session with failing checks + findings
  probe CARD                      list the guesses an executor would have to make (no edits)
  review [--run ID | --base REF]  goldfish review of a diff, or --spec FILE --spec-only
  status | show ID [--log]        list runs / re-print one summary or its stderr tail
  merge ID                        commit a worktree run, merge its branch, clean up
  ledger                          executor spend, first-try pass rate and failure causes
  lessons [--all] [--done KEY... [--add RULE]]
                                  context gaps that recur across cards; record one as an AGENTS.md rule
  plan [--all]                    per-card board; rewrites the status part of .delegate/plan.md
"""
import argparse
import concurrent.futures as cf
import contextlib
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCHEMAS = SKILL_DIR / "schemas"

# Roles: "run" climbs `ladder` (tier 0, 1, ...); "probe" and "review" only read, so they
# default to the cheapest model. null model = the CLI's own default.
DEFAULTS = {
    "default_executor": "codex",
    "reviewer_for": {"codex": "agy", "agy": "codex"},
    "timeout_min": 30,
    "check_timeout_s": 600,
    "inline_diff_max_chars": 60000,
    "executors": {
        "codex": {
            "bin": "codex",
            "ladder": ["gpt-6.1-terra", "gpt-6.1-sol"],
            "effort": "medium",
            "probe": {"model": "gpt-6-luna", "effort": "medium"},
            "review": {"model": "gpt-6-luna", "effort": "high"},
        },
        "agy": {
            "bin": "agy",
            "ladder": [None, "gemini-3.1-pro-high"],
            "effort": None,
            "probe": {"model": None, "effort": None},
            "review": {"model": None, "effort": None},
        },
    },
    "sensitive": [
        "**/auth/**", "**/*auth*.*", "**/migrations/**", "**/*.sql", "**/billing/**",
        "**/payment*/**", ".env*", "**/.env*", "**/*.tf", "**/Dockerfile",
        ".github/workflows/**", "**/secrets*",
    ],
    # Repo files every executor is pointed at (in addition to AGENTS.md / CLAUDE.md), if they exist.
    "knowledge_files": ["docs/index.md"],
    # A gap is "recurring" once similar signals show up on this many different cards.
    # Two signals are similar when they share >= 2 words and >= `similarity` of the shorter one's words.
    "lessons": {"min_cards": 2, "similarity": 0.5},
}

# ------------------------------------------------------------------ prompts

P_RUN = """You are an implementation agent. A planner wrote the task card below: it holds the context, you hold the hands.
Rules:
- Do exactly what the card says. No unrelated refactors, renames, formatting sweeps or new dependencies unless the card allows them.
- If the card is ambiguous, pick the simplest reading consistent with the existing code and record it under "deviations".
- If blocked (missing info, contradictory constraints, broken environment), stop and return status "blocked" with "questions". Never guess on security, data deletion, money or public API shape.
- Follow the repository's AGENTS.md (and any instructions it points to) and the files under REPOSITORY KNOWLEDGE, where they don't conflict with the card. Read them before deciding anything the card leaves open.
- Every line under "## Invariants" in the card must still hold when you finish. If you cannot keep one, stop with status "blocked" and say which.
- Run the card's checks yourself before finishing and fix failures. Do not commit.
- Final message: ONLY a JSON object matching the provided schema. "summary" under 80 words. List every file you changed, as repo-relative paths.
"""

P_PROBE = """You are a probe. Do NOT implement anything and do NOT modify files.
Read the task card below and inspect the repository as needed (read files, run read-only commands). Read AGENTS.md and the files under REPOSITORY KNOWLEDGE first: anything they answer is not a guess.
List every decision you would have to GUESS to implement it: whatever the card, the repository rules and the code leave open.
risk "high" = a wrong guess would likely fail acceptance, cause rework, or harm security, data, money or API shape. risk "low" = any reasonable choice works.
"missing" = information you need but cannot find (absent files, unclear references).
ready = true only if there are no high-risk guesses and nothing missing. Max 10 guesses, highest risk first.
Final message: ONLY JSON matching the schema.
"""

P_REVIEW = """You are a Goldfish reviewer: you have no history with this work, and that is the point. Judge only what is on the page and in the repository.
You get the intended behaviour (SPEC and/or CARD) and the change (diff against BASE). You may read any file and run read-only commands. Do NOT modify files.
Read the repository's AGENTS.md (and what it points to) and the files under REPOSITORY KNOWLEDGE: their rules bind the change too.
Find: 1) behaviour that contradicts or misses the spec/card; 2) unstated assumptions the change relies on; 3) unhandled edge cases and error paths; 4) tests that pass without proving the claim; 5) security, data-loss or concurrency risks; 6) changes outside the card's scope; 7) violations of rules in AGENTS.md or the repository knowledge; 8) any INVARIANT the change breaks or puts at risk.
Check every listed INVARIANT explicitly and name it in the finding. A broken invariant is a blocker; one put at risk without a test that proves it still holds is major.
No style, naming or formatting remarks. Max 8 findings, most severe first, each with a concrete location (path:line) and a concrete fix.
severity: blocker = wrong or unsafe; major = likely bug, spec gap or rule violation; minor = worth knowing.
verdict: block if any blocker, changes if any major, else approve. Final message: ONLY JSON matching the schema.
"""

P_SPEC = """You are a Goldfish reviewer of a DESIGN, before any code exists. You have no history with it, and that is the point.
Read the spec below and inspect the repository as needed (read-only; do NOT modify files). Read AGENTS.md and the files under REPOSITORY KNOWLEDGE too.
Find: 1) ambiguity, where two competent engineers would build different things; 2) contradictions inside the spec, with existing code, or with AGENTS.md and the repository knowledge; 3) missing failure modes, edge cases, migration or rollback paths; 4) unstated assumptions about data, users, scale or external systems; 5) security, privacy and data-loss risks; 6) plan steps that cannot be verified or are too big for one change; 7) a Constraint or Invariant that no part of the design or plan keeps or verifies.
No style or wording remarks. Max 8 findings, most severe first. location = spec heading or path:line.
severity: blocker = would cause a wrong or unsafe build; major = likely rework; minor = worth knowing.
verdict: block if any blocker, changes if any major, else approve. Final message: ONLY JSON matching the schema.
"""

# ------------------------------------------------------------------ basics


def sh(cmd, cwd=None, check=False, timeout=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise SystemExit(f"{' '.join(map(str, cmd))} failed: {r.stderr.strip()[:400]}")
    return r


def git(*args, cwd=None, check=False):
    return sh(["git", *args], cwd=cwd, check=check)


def _root():
    r = git("rev-parse", "--show-toplevel")
    return Path(r.stdout.strip()) if r.returncode == 0 else Path.cwd()


ROOT = _root()
STATE = ROOT / ".delegate"
IS_GIT = git("rev-parse", "--git-dir", cwd=ROOT).returncode == 0


def deep_merge(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config():
    cfg = DEFAULTS
    for p in (Path.home() / ".config/delegate/config.json", STATE / "config.json"):
        if p.exists():
            cfg = deep_merge(cfg, json.loads(p.read_text()))
    return cfg


CFG = load_config()


def ensure_state():
    for d in ("runs", "cards", "reviews", "specs", "wt"):
        (STATE / d).mkdir(parents=True, exist_ok=True)
    if IS_GIT:
        gd = Path(git("rev-parse", "--git-common-dir", cwd=ROOT).stdout.strip())
        excl = (gd if gd.is_absolute() else ROOT / gd) / "info" / "exclude"
        excl.parent.mkdir(parents=True, exist_ok=True)
        cur = excl.read_text() if excl.exists() else ""
        if ".delegate/" not in cur.split():
            excl.write_text(cur.rstrip("\n") + ("\n" if cur else "") + ".delegate/\n")


def new_id():
    return time.strftime("%m%d-%H%M") + "-" + uuid.uuid4().hex[:4]


def tail(text, lines=30, chars=2000):
    return "\n".join((text or "").rstrip().splitlines()[-lines:])[-chars:]


def clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def ktok(n):
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def parse_json_loose(text):
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    for cand in (text, text[text.find("{"): text.rfind("}") + 1] if "{" in text else ""):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except (ValueError, TypeError):
            pass
    return None


# ------------------------------------------------------------------ cards


def parse_card(path):
    text = Path(path).read_text()
    meta, body = {}, text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            for line in text[3:end].splitlines():
                line = line.split("#", 1)[0].strip()
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip("'\"")
            body = text[end + 4:].lstrip("\n")
    title = next((l[2:].strip() for l in body.splitlines() if l.startswith("# ")), Path(path).stem)
    checks = []
    m = re.search(r"^##\s+Checks\s*$(.*?)(?=^##\s|\Z)", body, re.S | re.M)
    if m:
        fence = re.search(r"```[^\n]*\n(.*?)```", m.group(1), re.S)
        lines = fence.group(1).splitlines() if fence else [l[2:] for l in m.group(1).splitlines() if l.startswith("$ ")]
        checks = [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]
    return {"path": str(path), "text": text, "meta": meta, "title": title, "checks": checks,
            "invariants": section_items(body, "Invariants")}


def section_items(body, *names):
    """List items (or plain lines) under each `## <name>` heading, comments dropped."""
    items = []
    for n in names:
        m = re.search(rf"^##\s+{n}\b[^\n]*$(.*?)(?=^##\s|\Z)", body, re.S | re.M | re.I)
        if not m:
            continue
        text = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)
        start = len(items)
        for l in text.splitlines():
            s = l.strip()
            if not s or s.startswith("```"):
                continue
            bullet = re.match(r"^(?:[-*+]|\d+[.)])\s+(.*)", s)
            if bullet:
                items.append(bullet.group(1).strip())
            elif len(items) > start and l[:1].isspace():
                items[-1] += " " + s  # wrapped continuation of the previous item
            else:
                items.append(s)
    return items


def knowledge(cwd):
    """Repo rule files and knowledge indexes present in the working tree (relative paths)."""
    cwd = Path(cwd)
    rules = [n for n in ("AGENTS.md", "CLAUDE.md") if (cwd / n).is_file()]
    if "AGENTS.md" in rules and "CLAUDE.md" in rules and \
            (cwd / "AGENTS.md").resolve() == (cwd / "CLAUDE.md").resolve():
        rules = ["AGENTS.md"]  # symlinked: one file
    return rules, [f for f in CFG.get("knowledge_files") or [] if (cwd / f).is_file()]


def knowledge_block(cwd):
    rules, idx = knowledge(cwd)
    if not rules and not idx:
        return ""
    lines = [f"- {r}: repository rules" for r in rules]
    lines += [f"- {f}: knowledge index; open the entries relevant to this task" for f in idx]
    return "\n\n# REPOSITORY KNOWLEDGE (paths relative to the working directory)\n" + "\n".join(lines) + "\n"


def card_skills(card):
    raw = card["meta"].get("skills", "")
    return [x.strip() for x in re.split(r"[,\s]+", raw.strip("[]")) if x.strip()]


def find_skill(name, cwd):
    """SKILL.md path for a skill name in the shared agent-skills locations, or None."""
    here, roots = Path(cwd).resolve(), []
    for d in (here, *here.parents):
        roots += [d / ".agents/skills", d / ".codex/skills", d / ".claude/skills"]
        if (d / ".git").exists():
            break
    h = Path.home()
    roots += [h / ".agents/skills", h / ".codex/skills", h / ".gemini/config/skills",
              h / ".gemini/antigravity-cli/skills", h / ".claude/skills"]
    for r in roots:
        f = r / name / "SKILL.md"
        if f.is_file():
            return f
    return None


def skills_block(executor, names, cwd):
    """Prompt section naming the skills to use; returns (text, missing)."""
    if not names:
        return "", []
    lines, missing = [], []
    for n in names:
        f = find_skill(n, cwd)
        mention = f"${n}" if executor == "codex" else n
        if f:
            lines.append(f"- {mention}: read {f} before starting and follow it")
        else:
            missing.append(n)
            lines.append(f"- {mention}: use it if it is available to you")
    return "\n\n# SKILLS\nUse these skills for this task:\n" + "\n".join(lines) + "\n", missing


# ------------------------------------------------------------------ git state


def tree_fingerprint(cwd):
    if not IS_GIT:
        return None
    a = git("status", "--porcelain", "--untracked-files=all", cwd=cwd).stdout
    b = git("diff", "HEAD", cwd=cwd).stdout
    return hashlib.sha1((a + b).encode()).hexdigest()


def changed_files(cwd, base):
    """{path: (added, removed)} vs base incl. untracked; removed None = new file."""
    out = {}
    if not IS_GIT or not base:
        return out
    for line in git("diff", "--numstat", base, cwd=cwd).stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            out[parts[2]] = (parts[0], parts[1])
    for p in git("ls-files", "--others", "--exclude-standard", cwd=cwd).stdout.splitlines():
        if not p.startswith(".delegate/"):
            out.setdefault(p, ("new", None))
    return out


def file_hashes(cwd, paths):
    h = {}
    for p in paths:
        f = Path(cwd) / p
        h[p] = hashlib.sha1(f.read_bytes()).hexdigest() if f.is_file() else None
    return h


def is_sensitive(path):
    return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch("/" + path, g) for g in CFG["sensitive"])


def norm_path(p, cwd):
    p = str(p).strip()
    if os.path.isabs(p):
        try:
            p = os.path.relpath(p, cwd)
        except ValueError:
            pass
    return p[2:] if p.startswith("./") else p


# ------------------------------------------------------------------ executors


def exe(name):
    if name not in CFG["executors"]:
        raise SystemExit(f"unknown executor '{name}' (have: {', '.join(CFG['executors'])})")
    return CFG["executors"][name]


def pick(executor, role, tier=None, model=None, effort=None):
    """(model, effort) for a role. Explicit model/tier wins; read roles use their own defaults."""
    ec = exe(executor)
    if role == "run" or tier is not None:
        ladder = ec.get("ladder") or [None]
        m = ladder[min(tier or 0, len(ladder) - 1)]
        e = ec.get("effort")
    else:
        rc = ec.get(role) or {}
        m = rc.get("model", (ec.get("ladder") or [None])[0])
        e = rc.get("effort", ec.get("effort"))
    return model or m, effort or e


def invoke(executor, prompt, cwd, schema, write, model, effort, timeout_min, out_dir, session=None):
    """One executor turn -> {ok, error, parsed, session, usage, duration_s}."""
    out_dir = Path(out_dir)
    binp = exe(executor)["bin"]
    if not shutil.which(binp):
        return {"ok": False, "error": f"'{binp}' not on PATH (run doctor)", "parsed": None,
                "session": None, "usage": {}, "duration_s": 0}
    schema_path = str(SCHEMAS / schema)
    (out_dir / "prompt.md").write_text(prompt)

    if executor == "codex":
        last = out_dir / "last_message.json"
        cmd = [binp, "exec", "--json", "-o", str(last), "--output-schema", schema_path, "-C", str(cwd),
               "--skip-git-repo-check", "--sandbox", "workspace-write" if write else "read-only"]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["-c", f'model_reasoning_effort="{effort}"']
        cmd += ["resume", session, prompt] if session else [prompt]
    elif executor == "agy":
        cmd = [binp, "-p", prompt, "--output-format", "json", "--json-schema", schema_path,
               "--print-timeout", f"{timeout_min}m"]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        if write:
            cmd += ["--sandbox", "--dangerously-skip-permissions"]
        if session:
            cmd += ["--conversation", session]
    else:
        raise SystemExit(f"no adapter for executor '{executor}'")
    (out_dir / "cmd.json").write_text(json.dumps(["<prompt.md>" if c == prompt else c for c in cmd]))

    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                           timeout=timeout_min * 60 + 120, stdin=subprocess.DEVNULL)
        stdout, stderr, rc = r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        dec = lambda b: b.decode(errors="replace") if isinstance(b, bytes) else (b or "")
        stdout, stderr, rc = dec(e.stdout), dec(e.stderr) + "\n[delegate] TIMEOUT", 124
    (out_dir / "executor.stdout").write_text(stdout or "")
    (out_dir / "executor.stderr").write_text(stderr or "")

    parsed, sess, usage, err = None, session, {"input": 0, "cached": 0, "output": 0}, None
    if executor == "codex":
        for line in (stdout or "").splitlines():
            ev = parse_json_loose(line) if line.lstrip().startswith("{") else None
            if not ev:
                continue
            t = ev.get("type")
            if t == "thread.started":
                sess = ev.get("thread_id") or sess
            elif t == "turn.completed":
                u = ev.get("usage", {})
                usage["input"] += u.get("input_tokens", 0)
                usage["cached"] += u.get("cached_input_tokens", 0)
                usage["output"] += u.get("output_tokens", 0) + u.get("reasoning_output_tokens", 0)
            elif t in ("turn.failed", "error"):
                err = clip(json.dumps(ev.get("error", ev)), 300)
        last = out_dir / "last_message.json"
        parsed = parse_json_loose(last.read_text()) if last.exists() else None
    else:
        env = parse_json_loose(stdout)
        if env:
            sess = env.get("conversation_id") or sess
            u = env.get("usage", {})
            usage = {"input": u.get("input_tokens", 0), "cached": u.get("cache_read_tokens", 0),
                     "output": u.get("output_tokens", 0) + u.get("thinking_tokens", 0)}
            parsed = env.get("structured_output") or parse_json_loose(env.get("response", ""))
            if env.get("status") not in (None, "SUCCESS"):
                err = f"agy {env.get('status')}: {clip(env.get('error', ''), 200)}"
    if rc != 0 and not err:
        err = f"exit {rc}: {clip(tail(stderr, 5), 300)}"
    if parsed is None and not err:
        err = "no parseable JSON result"
    return {"ok": parsed is not None, "error": err, "parsed": parsed, "session": sess,
            "usage": usage, "duration_s": round(time.time() - t0, 1)}


def run_checks(checks, cwd):
    res = []
    for c in checks:
        try:
            r = subprocess.run(["sh", "-c", c], cwd=str(cwd), capture_output=True, text=True,
                               timeout=CFG["check_timeout_s"], stdin=subprocess.DEVNULL)
            ok, code, outp = r.returncode == 0, r.returncode, (r.stdout or "") + (r.stderr or "")
        except subprocess.TimeoutExpired:
            ok, code, outp = False, 124, "[delegate] check timed out"
        res.append({"cmd": c, "passed": ok, "exit": code, "tail": "" if ok else tail(outp)})
    return res


# ------------------------------------------------------------------ records


def run_dir(rid):
    return STATE / "runs" / rid


def save_rec(rec):
    d = run_dir(rec["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "record.json.tmp"
    tmp.write_text(json.dumps(rec, indent=2))
    tmp.replace(d / "record.json")


def all_recs():
    base = STATE / "runs"
    recs = [json.loads(p.read_text()) for p in base.glob("*/record.json")] if base.exists() else []
    return sorted(recs, key=lambda r: r.get("created", 0))


def load_rec(rid):
    p = run_dir(rid) / "record.json"
    if p.exists():
        return json.loads(p.read_text())
    hits = [r for r in all_recs() if rid in r["id"]]
    if len(hits) != 1:
        raise SystemExit(f"run '{rid}' " + ("is ambiguous" if hits else "not found"))
    return hits[0]


def print_run(rec):
    m = rec.get("model") or "default"
    eff = f"/{rec['effort']}" if rec.get("effort") else ""
    extra = (f"  [worktree {rec['branch']}]" if rec.get("branch") else "") + \
            (f"  (retry of {rec['parent']})" if rec.get("parent") else "")
    print(f"run {rec['id']}  {rec['executor']} {m}{eff}{extra}")
    print(f"card: {clip(rec.get('title'), 90)}")
    if rec["status"] in ("queued", "running"):
        print(f"status: {rec['status']}")
        return
    if rec.get("error"):
        print(f"⚠ executor error: {rec['error']}  (show {rec['id']} --log)")
    res = rec.get("result") or {}
    checks = rec.get("checks") or []
    ck = f"{sum(c['passed'] for c in checks)}/{len(checks)} pass" if checks else "none defined"
    u = rec.get("usage") or {}
    print(f"status: {res.get('status', 'n/a')}   checks: {ck}   executor tokens: "
          f"{ktok(u.get('input', 0))} in ({ktok(u.get('cached', 0))} cached) / {ktok(u.get('output', 0))} out"
          f"   {rec.get('duration_s', '?')}s")
    files = rec.get("files") or {}
    if files:
        items = [f"new: {p}" if r is None else f"{p} +{a}-{r}" for p, (a, r) in list(files.items())[:10]]
        print(f"files ({len(files)}): " + ", ".join(items) + (f" (+{len(files) - 10} more)" if len(files) > 10 else ""))
    else:
        print("files: none changed")
    for c in checks:
        if not c["passed"]:
            print(f"✗ {c['cmd']}  (exit {c['exit']})")
            for l in c["tail"].splitlines()[-8:]:
                print(f"    {l}")
    if rec.get("skills_missing"):
        print("⚠ skills not found locally (executor told to use them if available): " + ", ".join(rec["skills_missing"]))
    if rec.get("undeclared"):
        print("⚠ undeclared changes (read these): " + ", ".join(rec["undeclared"][:8]))
    if rec.get("sensitive"):
        print("⚠ sensitive paths (read these): " + ", ".join(rec["sensitive"][:8]))
    for key in ("deviations", "questions"):
        for item in (res.get(key) or [])[:5]:
            print(f"{key[:-1]}: {clip(item, 200)}")
    if res.get("summary"):
        print(f"summary: {clip(res['summary'], 400)}")
    rv = run_dir(rec["id"]) / "review.json"
    if rv.exists():
        r = json.loads(rv.read_text())
        serious = [f for f in r["findings"] if f["severity"] != "minor"]
        nminor = len(r["findings"]) - len(serious)
        print(f"review: {r['verdict']} by {', '.join(r['reviewers'])}" + (f"  (+{nminor} minor not shown)" if nminor else ""))
        for f in serious[:6]:
            print(f"  [{f['severity']}] {clip(f['location'], 50)}: {clip(f['issue'], 140)} → {clip(f['fix'], 100)}")
    if rec["kind"] == "run" and (res.get("status") == "blocked" or res.get("questions")):
        print("learn: if an answer holds beyond this card, put it in AGENTS.md (lessons --done KEY --add RULE), not only the card")
    gaps = [] if _SHOWN.get("gaps") else recurring_gaps()
    if gaps:
        _SHOWN["gaps"] = True  # once per command, not once per run in a `wait` batch
        again = sum(1 for g in gaps if g["again"])
        print(f"⚠ {len(gaps)} recurring context gap{'s' if len(gaps) > 1 else ''} across cards"
              + (f" ({again} back after being recorded)" if again else "") + ": run lessons")
    print(f"next: {rec.get('next', '')}")


def suggest_next(rec):
    res = rec.get("result") or {}
    if rec.get("error") and not res:
        return "fix the executor error (doctor / show --log), then run again"
    if res.get("status") == "blocked":
        return "answer the questions in the card, then run again"
    if any(not c["passed"] for c in rec.get("checks") or []):
        return f"retry {rec['id']}"
    verdict = (rec.get("review") or {}).get("verdict")
    if verdict in ("block", "changes"):
        return f"retry {rec['id']} (findings are passed on), or overrule in the card"
    steps = []
    if needs_review(rec) and not verdict:
        steps.append(f"review --run {rec['id']}")
    if rec.get("branch"):
        steps.append(f"merge {rec['id']}")
    return " → ".join(steps) or "done"


_SHOWN = {}


def needs_review(rec):
    """Tier M/L always get a goldfish; so does any card with invariants, whatever its tier."""
    return (rec.get("tier") or "M").upper() in ("M", "L") or bool(rec.get("invariants"))


def report(rid):
    rec = load_rec(rid)
    print_run(rec)
    rec["reported"] = True
    save_rec(rec)


# ------------------------------------------------------------------ run / retry


def cmd_run(args, retry_of=None, feedback=None, note=None):
    cards = args.card if isinstance(args.card, list) else [args.card]
    if len(cards) > 1:
        if not (args.background and args.worktree):
            raise SystemExit("several cards at once need --worktree --background")
        for c in cards:
            cmd_run(argparse.Namespace(**{**vars(args), "card": [c]}))
        print("next: wait")
        return
    ensure_state()
    card = parse_card(cards[0])
    meta = card["meta"]
    executor = args.executor or meta.get("executor") or CFG["default_executor"]
    model, effort = pick(executor, "run", args.tier, args.model or meta.get("model"), args.effort or meta.get("effort"))
    rid = new_id()
    rec = {"id": rid, "kind": "run", "card": card["path"], "title": card["title"],
           "card_chars": len(card["text"]), "tier": meta.get("tier", "M"), "executor": executor,
           "model": model, "effort": effort,
           "timeout_min": int(args.timeout or meta.get("timeout_min") or CFG["timeout_min"]),
           "status": "queued", "created": time.time(), "cwd": str(ROOT), "base": None, "branch": None,
           "parent": None, "session": None, "feedback": feedback, "note": note,
           "invariants": len(card["invariants"]), "auto_review": not args.no_review}
    if retry_of:
        rec.update(cwd=retry_of["cwd"], base=retry_of["base"], branch=retry_of.get("branch"),
                   parent=retry_of["id"], tier=retry_of.get("tier", "M"), card_chars=0)
        if executor == retry_of["executor"] and model == retry_of.get("model"):
            rec["session"] = retry_of.get("session")
    else:
        if IS_GIT:
            rec["base"] = git("rev-parse", "HEAD", cwd=ROOT).stdout.strip() or None
        if args.worktree or meta.get("worktree", "").lower() == "true":
            if not rec["base"]:
                raise SystemExit("--worktree needs a git repo with at least one commit")
            if git("status", "--porcelain", cwd=ROOT).stdout.strip():
                print("note: main tree has uncommitted changes; the worktree starts from HEAD without them")
            wt = STATE / "wt" / rid
            git("worktree", "add", "-b", f"delegate/{rid}", str(wt), "HEAD", cwd=ROOT, check=True)
            rec.update(cwd=str(wt), branch=f"delegate/{rid}")
    save_rec(rec)
    if args.background:
        with open(run_dir(rid) / "worker.log", "w") as log:
            subprocess.Popen([sys.executable, __file__, "_worker", rid], cwd=str(ROOT), stdout=log,
                             stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        print(f"started {rid} ({executor} {model or 'default'}): {clip(card['title'], 60)}")
        return
    execute(rid)
    report(rid)


def card_prompt(card, cwd, executor, feedback=None, previous=""):
    p = P_RUN + f"\nWorking directory: {cwd}\n\n# TASK CARD\n\n" + card["text"]
    p += skills_block(executor, card_skills(card), cwd)[0]
    p += knowledge_block(cwd)
    p += previous
    if feedback:
        p += ("\n\n# FEEDBACK ON A PREVIOUS ATTEMPT\nThe working tree already contains that attempt. "
              "Fix the issues below.\n\n" + feedback)
    return p


def execute(rid):
    rec = load_rec(rid)
    rec["status"] = "running"
    save_rec(rec)
    card, cwd, d = parse_card(rec["card"]), rec["cwd"], run_dir(rid)
    before = changed_files(cwd, rec["base"])
    before_h = file_hashes(cwd, before)
    args = (rec["executor"], None, cwd, "result.schema.json", True, rec["model"], rec["effort"], rec["timeout_min"], d)
    fresh = lambda: card_prompt(card, cwd, rec["executor"], rec.get("feedback"), previous_attempt(rec))
    rec["resume"] = None
    if rec.get("session"):  # resume: the session already holds the card
        r = invoke(*args[:1], rec["feedback"], *args[2:], session=rec["session"])
        rec["resume"] = "ok"
        if not r["ok"]:  # expired or failed resume: start fresh with card + previous attempt + feedback
            r = invoke(*args[:1], fresh(), *args[2:])
            rec["resume"] = "fallback"
    else:
        r = invoke(*args[:1], fresh(), *args[2:])
    rec.update(result=r["parsed"], error=r["error"], session=r["session"], usage=r["usage"],
               duration_s=r["duration_s"], skills_missing=skills_block(rec["executor"], card_skills(card), cwd)[1])
    rec["checks"] = run_checks(card["checks"], cwd)
    after = changed_files(cwd, rec["base"])
    after_h = file_hashes(cwd, after)
    touched = {p for p in after if p not in before or after_h.get(p) != before_h.get(p)}
    touched |= {p for p in before if p not in after}  # reverted to base during the run
    rec["files"] = {p: after.get(p, ("0", "0")) for p in sorted(touched)}
    declared = {norm_path(p, cwd) for p in (r["parsed"] or {}).get("files_changed") or []}
    rec["undeclared"] = sorted(touched - declared) if r["parsed"] else []
    rec["sensitive"] = sorted(p for p in touched if is_sensitive(p))
    rec.update(status="done", finished=time.time())
    save_rec(rec)

    res_ok = (r["parsed"] or {}).get("status") == "done"
    if rec["auto_review"] and res_ok and all(c["passed"] for c in rec["checks"]) and touched and needs_review(rec):
        spec = card["meta"].get("spec")
        ns = argparse.Namespace(run=rid, base=None, spec=spec if spec and Path(spec).exists() else None,
                                card=None, spec_only=False, reviewers=None, model=None, effort=None)
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_review(ns)
    rec = load_rec(rid)
    rec["next"] = suggest_next(rec)
    save_rec(rec)
    write_plan()


def previous_attempt(rec):
    """What the parent attempt reported, for a run that cannot resume its session."""
    if not rec.get("parent"):
        return ""
    try:
        prev = load_rec(rec["parent"])
    except SystemExit:
        return ""
    res = prev.get("result") or {}
    lines = [f"status: {res['status']}"] if res.get("status") else []
    if res.get("summary"):
        lines.append("summary: " + clip(res["summary"], 600))
    lines += ["deviation: " + clip(x, 300) for x in (res.get("deviations") or [])[:8]]
    lines += ["question: " + clip(x, 300) for x in (res.get("questions") or [])[:8]]
    files = list(prev.get("files") or {})
    if files:
        lines.append("files it changed: " + ", ".join(files[:30]) + (f" (+{len(files) - 30} more)" if len(files) > 30 else ""))
    if prev.get("error"):
        lines.append("executor error: " + clip(prev["error"], 200))
    if not lines:
        return ""
    who = f"{prev['executor']} {prev.get('model') or 'default'}"
    return (f"\n\n# PREVIOUS ATTEMPT ({who}, run {prev['id']}; its session is not available, so this is what it reported)\n"
            + "\n".join(lines) + "\n")


def cmd_worker(args):
    try:
        execute(args.id)
    except BaseException as e:
        rec = load_rec(args.id)
        rec.update(status="done", error=f"worker crashed: {e}", next=f"see .delegate/runs/{args.id}/worker.log")
        save_rec(rec)
        raise


def build_feedback(prev, note):
    parts = []
    failed = [c for c in prev.get("checks") or [] if not c["passed"]]
    if failed:
        parts.append("These acceptance checks FAILED when the planner ran them after you finished:")
        parts += [f"$ {c['cmd']}  (exit {c['exit']})\n{c['tail']}" for c in failed]
    rv = run_dir(prev["id"]) / "review.json"
    if rv.exists():
        fs = [f for f in json.loads(rv.read_text())["findings"] if f["severity"] in ("blocker", "major")]
        if fs:
            parts.append("An independent reviewer raised these. Fix each, or explain under deviations why it is wrong:")
            parts += [f"- [{f['severity']}] {f['location']}: {f['issue']} → {f['fix']}" for f in fs]
    if prev.get("undeclared"):
        parts.append("You changed files you did not report: " + ", ".join(prev["undeclared"]) +
                     ". Revert them unless the card requires them, and report every changed file.")
    if note:
        parts.append("Planner note: " + note)
    parts.append("Run the checks again before finishing. Final message: ONLY JSON per schema.")
    return "\n\n".join(parts)


def cmd_retry(args):
    prev = load_rec(args.id)
    ns = argparse.Namespace(card=[prev["card"]], executor=args.executor or prev["executor"], tier=args.tier,
                            model=args.model or (None if args.tier is not None or args.executor else prev["model"]),
                            effort=args.effort or prev.get("effort"), timeout=prev.get("timeout_min"),
                            worktree=False, background=args.background, no_review=args.no_review)
    cmd_run(ns, retry_of=prev, feedback=build_feedback(prev, args.note), note=args.note)


# ------------------------------------------------------------------ probe / review


def cmd_probe(args):
    ensure_state()
    card = parse_card(args.card)
    executor = args.executor or card["meta"].get("executor") or CFG["default_executor"]
    model, effort = pick(executor, "probe", None, args.model, args.effort)
    rid = new_id()
    d = run_dir(rid)
    d.mkdir(parents=True)
    fp = tree_fingerprint(ROOT)
    r = invoke(executor, P_PROBE + "\n# TASK CARD\n\n" + card["text"] + knowledge_block(ROOT), ROOT,
               "probe.schema.json", False, model, effort, CFG["timeout_min"], d)
    rec = {"id": rid, "kind": "probe", "card": card["path"], "title": card["title"], "card_chars": len(card["text"]),
           "executor": executor, "model": model, "effort": effort, "status": "done", "reported": True,
           "created": time.time(), "usage": r["usage"], "error": r["error"], "result": r["parsed"]}
    save_rec(rec)
    p = r["parsed"] or {}
    gs = p.get("guesses") or []
    hi = [g for g in gs if g.get("risk") == "high"]
    print(f"probe {rid}  {executor} {model or 'default'}  card: {clip(card['title'], 70)}")
    if r["error"]:
        print(f"⚠ executor error: {r['error']}")
    if fp is not None and fp != tree_fingerprint(ROOT):
        print("⚠ the probe modified the working tree: inspect `git status`")
    print(f"ready: {p.get('ready')}   guesses: {len(hi)} high / {len(gs) - len(hi)} low   missing: {len(p.get('missing') or [])}")
    for g in hi + [g for g in gs if g.get("risk") != "high"]:
        print(f"[{g.get('risk')}] {clip(g.get('about'), 80)} → would assume: {clip(g.get('assumption'), 140)}")
    for m in (p.get("missing") or [])[:6]:
        print(f"[missing] {clip(m, 160)}")
    print("next: " + ("run the card" if p.get("ready") else
                      "answer [high]/[missing] under ## Decisions in the card, then run (or probe again)"))


def cmd_review(args):
    ensure_state()
    prev = load_rec(args.run) if args.run else None
    cwd = Path(prev["cwd"]) if prev else ROOT
    spec_text = Path(args.spec).read_text() if args.spec else ""
    if args.spec_only:
        if not spec_text:
            raise SystemExit("--spec-only needs --spec FILE")
        prompt, base = P_SPEC + "\n# SPEC\n\n" + spec_text + knowledge_block(cwd), None
    else:
        if not IS_GIT:
            raise SystemExit("diff review needs a git repo (or use --spec FILE --spec-only)")
        base = args.base or (prev or {}).get("base") or "HEAD"
        card_path = args.card or (prev or {}).get("card")
        diff = git("diff", base, cwd=cwd).stdout
        if len(diff) > CFG["inline_diff_max_chars"]:
            diff = f"(too large to inline: run `git diff {base}` yourself)\n" + git("diff", "--stat", base, cwd=cwd).stdout
        untracked = [p for p in git("ls-files", "--others", "--exclude-standard", cwd=cwd).stdout.splitlines()
                     if not p.startswith(".delegate/")]
        invariants = section_items(spec_text, "Invariants", "Constraints") if spec_text else []
        if card_path:
            invariants += [i for i in parse_card(card_path)["invariants"] if i not in invariants]
        ctx = ("# SPEC\n\n" + spec_text + "\n\n" if spec_text else "") + \
              ("# CARD\n\n" + Path(card_path).read_text() + "\n\n" if card_path else "") + \
              ("# INVARIANTS (check each one against the change)\n" +
               "\n".join(f"{i}. {x}" for i, x in enumerate(invariants, 1)) + "\n\n" if invariants else "") + \
              f"# CHANGE (diff against {base})\n\n```diff\n{diff or '(no tracked changes)'}\n```\n" + \
              ("\nNew untracked files (read them): " + ", ".join(untracked) + "\n" if untracked else "")
        prompt = P_REVIEW + "\n" + ctx + knowledge_block(cwd)
    if args.reviewers:
        reviewers = [x.strip() for x in args.reviewers.split(",") if x.strip()]
    else:
        author = prev["executor"] if prev else CFG["default_executor"]
        reviewers = [CFG["reviewer_for"].get(author, author)]

    rid = new_id()
    rdir = STATE / "reviews" / rid
    rdir.mkdir(parents=True)
    fp = tree_fingerprint(cwd)

    def one(i_name):
        i, name = i_name
        d = rdir / f"{i}-{name}"
        d.mkdir()
        model, effort = pick(name, "review", None, args.model, args.effort)
        return name, model, invoke(name, prompt, cwd, "findings.schema.json", False, model, effort, CFG["timeout_min"], d)

    with cf.ThreadPoolExecutor(max_workers=len(reviewers)) as pool:
        results = list(pool.map(one, enumerate(reviewers)))

    rank = {"blocker": 0, "major": 1, "minor": 2}
    merged, seen, errors, usage = [], set(), [], {"input": 0, "output": 0}
    for name, _, r in results:
        usage["input"] += r["usage"].get("input", 0)
        usage["output"] += r["usage"].get("output", 0)
        if r["error"]:
            errors.append(f"{name}: {r['error']}")
        for f in (r["parsed"] or {}).get("findings") or []:
            key = (str(f.get("location", "")).split(":")[0], re.sub(r"\W+", " ", str(f.get("issue", "")).lower()).strip()[:50])
            if key not in seen:
                seen.add(key)
                merged.append({**f, "by": name})
    merged.sort(key=lambda f: rank.get(f.get("severity"), 3))
    if not any(r["parsed"] for _, _, r in results):
        verdict = "error"
    elif any(f["severity"] == "blocker" for f in merged):
        verdict = "block"
    elif any(f["severity"] == "major" for f in merged):
        verdict = "changes"
    else:
        verdict = "approve"
    out = {"id": rid, "verdict": verdict, "findings": merged, "reviewers": [n for n, _, _ in results],
           "models": [m for _, m, _ in results], "errors": errors, "base": base, "run": (prev or {}).get("id"),
           "spec_only": bool(args.spec_only), "usage": usage, "created": time.time(),
           "tree_changed": fp is not None and fp != tree_fingerprint(cwd)}
    (STATE / "reviews" / f"{rid}.json").write_text(json.dumps(out, indent=2))
    if prev:
        (run_dir(prev["id"]) / "review.json").write_text(json.dumps(out, indent=2))
        rec = load_rec(prev["id"])
        rec["review"] = {"id": rid, "verdict": verdict}
        rec["next"] = suggest_next(rec)
        save_rec(rec)
        write_plan()

    what = "spec" if args.spec_only else (f"run {prev['id']}" if prev else f"diff vs {base[:12]}")
    print(f"review {rid}  {what}  goldfish: " + ", ".join(f"{n} {m or 'default'}" for n, m, _ in results))
    for e in errors:
        print(f"⚠ {e}")
    if out["tree_changed"]:
        print("⚠ a reviewer modified the working tree: inspect `git status`")
    n = {s: sum(f["severity"] == s for f in merged) for s in rank}
    print(f"verdict: {verdict}   blocker {n['blocker']} / major {n['major']} / minor {n['minor']}   "
          f"tokens: {ktok(usage['input'])} in / {ktok(usage['output'])} out")
    for f in merged[:12]:
        print(f"[{f['severity']}] {clip(f.get('location'), 60)}: {clip(f.get('issue'), 160)} → {clip(f.get('fix'), 120)} ({f['by']})")
    if len(merged) > 12:
        print(f"(+{len(merged) - 12} more in .delegate/reviews/{rid}.json)")
    if prev:
        print(f"next: {suggest_next(load_rec(prev['id']))}")
    elif args.spec_only and verdict != "approve":
        print("next: resolve findings in the spec, then review --spec-only again")


# ------------------------------------------------------------------ status & co


def cmd_status(args):
    recs = all_recs()
    if not recs:
        print("no runs")
        return
    for r in recs[-args.n:]:
        ck = r.get("checks") or []
        cks = f"{sum(c['passed'] for c in ck)}/{len(ck)}" if ck else "-"
        print(f"{r['id']}  {r['kind']:<5} {r['status']:<8} {r['executor']:<5} {str(r.get('model') or 'default'):<16} "
              f"exec:{(r.get('result') or {}).get('status', '-'):<8} checks:{cks:<5} "
              f"review:{(r.get('review') or {}).get('verdict', '-'):<8}{' ⚠' if r.get('error') else ''} {clip(r.get('title'), 50)}")


def cmd_wait(args):
    ids = [load_rec(i)["id"] for i in args.ids] if args.ids else \
          [r["id"] for r in all_recs() if r["kind"] == "run" and not r.get("reported")]
    if not ids:
        print("nothing to report")
        return
    deadline, pending = time.time() + args.timeout * 60, set(ids)
    while pending and time.time() < deadline:
        pending = {i for i in pending if load_rec(i)["status"] in ("queued", "running")}
        if pending:
            time.sleep(3)
    for i in ids:
        if i in pending:
            print(f"run {i}: still running after {args.timeout} min (wait again)")
        else:
            report(i)
        print("---")


def cmd_show(args):
    rec = load_rec(args.id)
    if not args.log:
        return print_run(rec)
    f = run_dir(rec["id"]) / "executor.stderr"
    print(tail(f.read_text() if f.exists() else "(no stderr)", args.lines, args.lines * 100))


def cmd_merge(args):
    rec = load_rec(args.id)
    if not rec.get("branch"):
        raise SystemExit("not a worktree run: its changes are already in the main tree")
    wt = rec["cwd"]
    git("add", "-A", cwd=wt, check=True)
    if git("diff", "--cached", "--quiet", cwd=wt).returncode != 0:
        git("commit", "-m", f"{rec['title']}\n\ndelegate run {rec['id']} ({rec['executor']} {rec.get('model') or 'default'})",
            cwd=wt, check=True)
    m = git("merge", "--no-ff", "--no-edit", rec["branch"], cwd=ROOT)
    if m.returncode != 0:
        print(tail(m.stdout + m.stderr, 15))
        raise SystemExit(f"merge failed: resolve in the main tree, then `git worktree remove {wt}` and `git branch -d {rec['branch']}`")
    git("worktree", "remove", "--force", wt, cwd=ROOT)
    git("branch", "-d", rec["branch"], cwd=ROOT)
    rec["merged"] = time.time()
    save_rec(rec)
    write_plan()
    print(f"merged {rec['branch']} into {git('rev-parse', '--abbrev-ref', 'HEAD', cwd=ROOT).stdout.strip()}; worktree removed")


def first_try_cause(rec):
    """Why a first attempt did not pass on its own: tells context gaps apart from model weakness."""
    res = rec.get("result") or {}
    if rec.get("error") and not res:
        return "executor error"
    if res.get("status") == "blocked" or res.get("questions"):
        return "blocked/asked (missing context)"
    if any(not c["passed"] for c in rec.get("checks") or []):
        return "checks failed"
    if (rec.get("review") or {}).get("verdict") in ("block", "changes"):
        return "review changes/block"
    if res.get("status") == "partial":
        return "partial"
    return "ok"


def cmd_ledger(args):
    rows, cards = {}, {}
    for r in all_recs():
        row = rows.setdefault((r["executor"], r.get("model") or "default", r["kind"]),
                              {"n": 0, "in": 0, "cached": 0, "out": 0, "first": 0, "first_ok": 0})
        u = r.get("usage") or {}
        row["n"] += 1
        row["in"] += u.get("input", 0)
        row["cached"] += u.get("cached", 0)
        row["out"] += u.get("output", 0)
        if r["kind"] == "run" and not r.get("parent"):
            ck = r.get("checks") or []
            row["first"] += 1
            row["first_ok"] += bool(ck) and all(c["passed"] for c in ck) and \
                (r.get("review") or {}).get("verdict") in (None, "approve")
        if r.get("card_chars"):
            cards[r["card"]] = max(cards.get(r["card"], 0), r["card_chars"])
    reviews = [json.loads(p.read_text()) for p in (STATE / "reviews").glob("*.json")] if (STATE / "reviews").exists() else []
    print("executor side (billed to OpenAI/Google, not Claude)")
    print(f"  {'executor':<6} {'model':<18} {'kind':<6} {'n':>4} {'in':>8} {'cached':>8} {'out':>7} {'1st-try ok':>11}")
    for (e, m, k), v in sorted(rows.items()):
        ok = f"{v['first_ok']}/{v['first']}" if v["first"] else "-"
        print(f"  {e:<6} {m:<18} {k:<6} {v['n']:>4} {ktok(v['in']):>8} {ktok(v['cached']):>8} {ktok(v['out']):>7} {ok:>11}")
    ri = sum((x.get("usage") or {}).get("input", 0) for x in reviews)
    ro = sum((x.get("usage") or {}).get("output", 0) for x in reviews)
    print(f"  reviews: {len(reviews)}  {ktok(ri)} in / {ktok(ro)} out")
    firsts = [r for r in all_recs() if r["kind"] == "run" and not r.get("parent") and r["status"] == "done"]
    if firsts:
        causes = {}
        for r in firsts:
            c = first_try_cause(r)
            causes[c] = causes.get(c, 0) + 1
        order = ["ok", "blocked/asked (missing context)", "checks failed", "review changes/block", "executor error", "partial"]
        print(f"first tries: {len(firsts)}   " + " | ".join(f"{k} {causes[k]}" for k in order if causes.get(k)))
        guessed = sum(bool((r.get("result") or {}).get("deviations")) for r in firsts)
        fallback = sum(r.get("resume") == "fallback" for r in all_recs() if r["kind"] == "run")
        gaps = recurring_gaps()
        print(f"  with silent guesses (deviations): {guessed}   resume fell back to a fresh session: {fallback}   "
              f"recurring context gaps: {len(gaps)}" + (" (lessons)" if gaps else ""))
    print("claude side")
    cc = sum(cards.values())
    print(f"  cards written: {len(cards)}, {cc} chars ≈ {ktok(cc // 4)} output tokens")
    lo = STATE / "orchestrator_io.jsonl"
    if lo.exists():
        ev = [json.loads(l) for l in lo.read_text().splitlines() if l.strip()]
        tot = sum(e["chars"] for e in ev)
        print(f"  command output read: {len(ev)} calls, {tot} chars ≈ {ktok(tot // 4)} tokens "
              f"(avg {tot // max(len(ev), 1) // 4}/call)")


# ------------------------------------------------------------------ lessons (learning loop)
#
# Every run already records where the card and the repo fell short: questions when blocked,
# deviations (silent guesses), high-risk probe guesses, missing info, planner retry notes and
# blocker/major review findings. A gap seen on one card belongs in that card. A gap that shows
# up on several different cards is a repo-level fact that belongs in AGENTS.md.

LESSONS_HEADING = "## Learned from delegated runs"
_STOP = set("""a an and any are as at be been but by can could did do does done for from had has have if in into
is it its may might must no not of on or our should so than that the their them then there these this those to
too was we were when which while who will with would yet would assume assumed assuming use used using whether
what how where card task file files code change changes""".split())


def _words(text):
    out = set()
    for w in re.findall(r"[a-z0-9][a-z0-9_./-]*", str(text).lower()):
        for part in {w, *re.split(r"[_./-]+", w)}:
            if len(part) < 3 or part in _STOP:
                continue
            for suf in ("ing", "ed", "es", "s"):  # crude stemming: "tenants"/"tenant", "scoped"/"scope"
                if len(part) > len(suf) + 3 and part.endswith(suf):
                    part = part[: -len(suf)]
                    break
            out.add(part)
    return out


def _similar(a, b):
    shared = len(a & b)
    return shared >= 2 and shared / max(min(len(a), len(b)), 1) >= CFG["lessons"]["similarity"]


def lessons_state():
    p = STATE / "lessons.json"
    return json.loads(p.read_text()) if p.exists() else {"done": {}}


def gap_items():
    """Every context-gap signal recorded under .delegate/, oldest first."""
    items, recs = [], all_recs()
    by_id = {r["id"]: r for r in recs}

    def add(kind, text, src, card, t):
        text = " ".join(str(text or "").split())
        if text:
            iid = hashlib.sha1(f"{src}|{kind}|{text}".encode()).hexdigest()[:8]
            items.append({"id": iid, "kind": kind, "text": text, "card": card or "?", "src": src, "t": t,
                          "words": _words(text)})

    for r in recs:
        res, card, t = r.get("result") or {}, r.get("title") or r.get("card"), r.get("created", 0)
        if r["kind"] == "run":
            for q in res.get("questions") or []:
                add("question", q, r["id"], card, t)
            for x in res.get("deviations") or []:
                add("deviation", x, r["id"], card, t)
            if r.get("note"):
                add("note", r["note"], r["id"], card, t)
        elif r["kind"] == "probe":
            for g in res.get("guesses") or []:
                if g.get("risk") == "high":
                    add("guess", f"{g.get('about')}: {g.get('assumption')}", r["id"], card, t)
            for m in res.get("missing") or []:
                add("missing", m, r["id"], card, t)
    rdir = STATE / "reviews"
    for p in sorted(rdir.glob("*.json")) if rdir.exists() else []:
        rv = json.loads(p.read_text())
        run = by_id.get(rv.get("run") or "")
        if not run:  # spec-only and ad-hoc reviews are about a design, not a card's missing context
            continue
        for f in rv.get("findings") or []:
            if f.get("severity") in ("blocker", "major"):
                add("finding", f"{f.get('issue')} ({f.get('location')})", rv["id"], run.get("title"), rv.get("created", 0))
    return sorted(items, key=lambda i: i["t"])


def gap_clusters(include_done=False):
    """Group similar signals. Each cluster: key, items, cards, again (similar to a gap already recorded)."""
    done = lessons_state()["done"]
    items = gap_items()
    open_items = [i for i in items if include_done or i["id"] not in done]
    done_words = [_words(v.get("text", "")) for v in done.values()]
    clusters = []
    for it in open_items:
        home = next((c for c in clusters if any(_similar(it["words"], o["words"]) for o in c["items"])), None)
        if home:
            home["items"].append(it)
        else:
            clusters.append({"key": it["id"], "items": [it]})
    for c in clusters:
        c["cards"] = list(dict.fromkeys(i["card"] for i in c["items"]))
        c["again"] = any(_similar(i["words"], w) for i in c["items"] for w in done_words)
    clusters.sort(key=lambda c: (-len(c["cards"]), -len(c["items"]), c["items"][0]["t"]))
    return clusters


def recurring_gaps():
    try:
        return [c for c in gap_clusters() if len(c["cards"]) >= CFG["lessons"]["min_cards"]]
    except (OSError, ValueError):
        return []


def add_agents_rule(rule):
    """Append one rule under LESSONS_HEADING in <root>/AGENTS.md. Returns False if already present."""
    f = ROOT / "AGENTS.md"
    text = f.read_text() if f.exists() else "# AGENTS.md\n"
    line = "- " + " ".join(rule.split()).lstrip("- ")
    if line in text.splitlines():
        return False
    if LESSONS_HEADING in text.splitlines():
        i = text.index(LESSONS_HEADING) + len(LESSONS_HEADING)
        nxt = re.search(r"^#{1,2}\s", text[i:], re.M)
        end = i + nxt.start() if nxt else len(text)
        text = text[:i] + text[i:end].rstrip("\n") + "\n" + line + "\n" + ("\n" + text[end:] if nxt else "")
    else:
        text = text.rstrip("\n") + "\n\n" + LESSONS_HEADING + "\n" + line + "\n"
    f.write_text(text)
    return True


def cmd_lessons(args):
    ensure_state()
    if args.done:
        clusters = gap_clusters()
        st = lessons_state()
        hit = [c for c in clusters if any(c["key"].startswith(k) for k in args.done)]
        unknown = [k for k in args.done if not any(c["key"].startswith(k) for c in clusters)]
        for c in hit:
            for i in c["items"]:
                st["done"][i["id"]] = {"text": i["text"], "key": c["key"], "at": round(time.time()),
                                       "rule": args.add}
        (STATE / "lessons.json").write_text(json.dumps(st, indent=2))
        n = sum(len(c["items"]) for c in hit)
        if hit:
            print(f"recorded {len(hit)} gap{'s' if len(hit) != 1 else ''} ({n} signals) as handled")
        if unknown:
            print(f"no open gap with key: {', '.join(unknown)} (already handled, or see lessons --all)")
        if args.add:
            if add_agents_rule(args.add):
                print(f"AGENTS.md: added under '{LESSONS_HEADING}' (uncommitted: commit it before worktree runs, which start from HEAD)")
            else:
                print("AGENTS.md: rule already present")
        elif hit:
            print("dismissed without a rule (use --add RULE when the gap is a lasting fact)")
        return
    if args.add:
        raise SystemExit("--add needs --done KEY (the gap it answers)")
    clusters = gap_clusters()
    need = CFG["lessons"]["min_cards"]
    rec = [c for c in clusters if len(c["cards"]) >= need]
    single = [c for c in clusters if len(c["cards"]) < need]
    show = clusters if args.all else rec
    print(f"lessons: {len(rec)} recurring context gap{'s' if len(rec) != 1 else ''} (on ≥{need} cards), "
          f"{len(single)} single-card" + ("" if args.all or not single else " (lessons --all)"))
    for c in show[:7]:
        kinds = {}
        for i in c["items"]:
            kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
        ks = ", ".join(f"{k}×{n}" if n > 1 else k for k, n in kinds.items())
        print(f"[{c['key']}] {len(c['cards'])} card{'s' if len(c['cards']) != 1 else ''}, {ks}"
              + ("  ↻ back after a rule was recorded: that rule is unclear or not read" if c["again"] else ""))
        print(f"   \"{clip(c['items'][-1]['text'], 150)}\"")
        print("   cards: " + "; ".join(clip(x, 40) for x in c["cards"][:3]) + (f"; +{len(c['cards']) - 3}" if len(c["cards"]) > 3 else ""))
    if len(show) > 7:
        print(f"(+{len(show) - 7} more)")
    if show:
        print('next: for each lasting fact: lessons --done KEY --add "one imperative rule"; '
              "noise: lessons --done KEY. The answer is usually in that card's ## Decisions.")
    else:
        print("next: nothing to record")


# ------------------------------------------------------------------ plan (cross-session state)

PLAN_MARK = "## Status (generated by delegate.py; write only above this line)"
PLAN_HEAD = """# Delegation plan

<!-- For whoever picks this up next, including a fresh Claude session. Keep goal, order and
open decisions above the Status line. The driver rewrites everything below it after each run. -->

## Goal

## Order and open decisions

"""


def _card_key(p):
    path = Path(p)
    if not path.is_absolute():  # cards are opened relative to the cwd; fall back to the repo root
        path = Path.cwd() / path if (Path.cwd() / path).exists() else ROOT / path
    try:
        return str(path.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(path.resolve())


def card_state(rec):
    if rec is None:
        return "not started"
    if rec["status"] in ("queued", "running"):
        return rec["status"]
    res = rec.get("result") or {}
    if rec.get("error") and not res:
        return "executor error"
    if res.get("status") == "blocked":
        return "blocked"
    if any(not c["passed"] for c in rec.get("checks") or []):
        return "checks failing"
    v = (rec.get("review") or {}).get("verdict")
    if v in ("block", "changes", "error"):
        return f"review: {v}"
    if res.get("status") == "partial":
        return "partial"
    if needs_review(rec) and not v:
        return "needs review"
    if rec.get("branch") and not rec.get("merged"):
        return "ready to merge"
    return "done"


def plan_rows():
    latest = {}
    for r in all_recs():
        if r["kind"] == "run":
            latest[_card_key(r["card"])] = r  # sorted by created: last one wins
    paths = set(latest)
    cdir = STATE / "cards"
    if cdir.exists():
        paths |= {_card_key(p) for p in cdir.rglob("*.md")}
    rows = []
    for k in paths:
        f = ROOT / k if not os.path.isabs(k) else Path(k)
        card = parse_card(f) if f.is_file() else None
        rec = latest.get(k)
        rows.append({"card": k, "title": (card or {}).get("title") or (rec or {}).get("title") or k,
                     "spec": ((card or {}).get("meta") or {}).get("spec") or "", "rec": rec,
                     "state": card_state(rec), "t": (rec or {}).get("created") or (f.stat().st_mtime if f.exists() else 0)})
    return sorted(rows, key=lambda r: (r["spec"], r["t"]))


def write_plan():
    """Rewrite the generated part of .delegate/plan.md, keeping everything above PLAN_MARK."""
    try:
        f = STATE / "plan.md"
        cur = f.read_text() if f.exists() else PLAN_HEAD
        head = cur.split(PLAN_MARK)[0].rstrip("\n") + "\n\n"
        out = [PLAN_MARK, "", f"Updated {time.strftime('%Y-%m-%d %H:%M')}.", "",
               "| state | card | spec | last run | next |", "|---|---|---|---|---|"]
        for r in plan_rows():
            rec = r["rec"] or {}
            nxt = rec.get("next") or ("run the card" if not rec else "")
            out.append(f"| {r['state']} | {r['title']} (`{r['card']}`) | {r['spec'] or '-'} | {rec.get('id', '-')} | {nxt} |")
        tmp = STATE / f"plan.md.{uuid.uuid4().hex[:6]}.tmp"
        tmp.write_text(head + "\n".join(out) + "\n")
        tmp.replace(f)
    except (OSError, ValueError):
        pass  # the plan is a convenience; never fail a run over it


def cmd_plan(args):
    ensure_state()
    write_plan()
    rows = plan_rows()
    head = (STATE / "plan.md").read_text().split(PLAN_MARK)[0]
    notes = [l for l in re.sub(r"<!--.*?-->", "", head, flags=re.S).splitlines()
             if l.strip() and not l.startswith("# ")]
    filled = [l for l in notes if not l.startswith("## ")]
    print(f"plan: {len(rows)} cards  " + " | ".join(
        f"{s} {n}" for s, n in sorted({r['state']: sum(x['state'] == r['state'] for x in rows) for r in rows}.items()))
        + "   (.delegate/plan.md)")
    if filled:
        for l in notes[:8]:
            print("  " + clip(l, 140))
    else:
        print("  no goal or notes yet: write them above the Status line in .delegate/plan.md")
    open_rows = [r for r in rows if args.all or r["state"] != "done"]
    spec = None
    for r in open_rows[:12]:
        if r["spec"] != spec:
            spec = r["spec"]
            print(f"spec {spec}" if spec else "no spec")
        rec = r["rec"] or {}
        print(f"  {r['state']:<16} {clip(r['title'], 50)}  " + (f"run {rec['id']} → {clip(rec.get('next'), 50)}" if rec else r["card"]))
    if len(open_rows) > 12:
        print(f"  (+{len(open_rows) - 12} more in .delegate/plan.md)")
    done = sum(r["state"] == "done" for r in rows)
    if done and not args.all:
        print(f"done: {done} (plan --all)")


def cmd_doctor(args):
    ensure_state()
    print(f"repo: {ROOT}  git: {IS_GIT}")
    for name, ec in CFG["executors"].items():
        b = shutil.which(ec["bin"])
        if not b:
            print(f"✗ {name}: '{ec['bin']}' not on PATH")
            continue
        v = sh([ec["bin"], "--version"], timeout=30)
        roles = f"run={ec.get('ladder')} probe={(ec.get('probe') or {}).get('model')} review={(ec.get('review') or {}).get('model')}"
        print(f"✓ {name}: {clip(v.stdout or v.stderr, 40)}  {roles}")
        if name == "codex":
            s = sh([ec["bin"], "login", "status"], timeout=30)
            print(f"   auth: {clip(s.stdout or s.stderr, 100) or 'unknown'}")
        elif name == "agy":
            print("   auth: headless reuses the cached login; run `agy` once interactively if runs report 'authentication required'")
            if args.models:
                m = sh([ec["bin"], "models"], timeout=60)
                for l in [l for l in (m.stdout or m.stderr).splitlines() if l.strip()][:25]:
                    print("     " + l)
    rules, idx = knowledge(ROOT)
    if "AGENTS.md" in rules:
        print(f"✓ rules: {', '.join(rules)} (passed to every run, probe and review)")
    elif rules:
        print(f"⚠ rules: only {', '.join(rules)}. Codex reads AGENTS.md natively: `ln -s CLAUDE.md AGENTS.md`")
    else:
        print("✗ rules: no AGENTS.md: executors and reviewers get no repo rules (lessons --add creates one)")
    print(f"✓ knowledge: {', '.join(idx)}" if idx else
          f"– knowledge: none of {CFG.get('knowledge_files')} found (set knowledge_files in config to point executors at your docs)")
    gaps = recurring_gaps()
    if gaps:
        print(f"⚠ lessons: {len(gaps)} recurring context gap{'s' if len(gaps) > 1 else ''} not yet recorded (lessons)")
    cfgs = [str(p) for p in (Path.home() / ".config/delegate/config.json", STATE / "config.json") if p.exists()]
    print("config: " + (", ".join(cfgs) if cfgs else f"built-in defaults (override: {SKILL_DIR / 'config.example.json'})"))


# ------------------------------------------------------------------ main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)

    def model_opts(p, tier=True):
        p.add_argument("--executor", "-e")
        if tier:
            p.add_argument("--tier", type=int, help="index into the executor's run ladder (0 = default)")
        p.add_argument("--model", "-m")
        p.add_argument("--effort")

    p = sp.add_parser("run")
    p.add_argument("card", nargs="+")
    model_opts(p)
    p.add_argument("--timeout", type=int, help="minutes")
    p.add_argument("--worktree", action="store_true")
    p.add_argument("--background", "-b", action="store_true")
    p.add_argument("--no-review", action="store_true", help="skip the automatic goldfish review")
    p.set_defaults(fn=cmd_run)

    p = sp.add_parser("retry")
    p.add_argument("id")
    model_opts(p)
    p.add_argument("--note")
    p.add_argument("--background", "-b", action="store_true")
    p.add_argument("--no-review", action="store_true")
    p.set_defaults(fn=cmd_retry)

    p = sp.add_parser("probe")
    p.add_argument("card")
    model_opts(p, tier=False)
    p.set_defaults(fn=cmd_probe)

    p = sp.add_parser("review")
    for a in ("--run", "--base", "--spec", "--card"):
        p.add_argument(a)
    p.add_argument("--spec-only", action="store_true")
    p.add_argument("--reviewers", help="comma list, e.g. codex,agy (default: the other vendor)")
    p.add_argument("--model", "-m")
    p.add_argument("--effort")
    p.set_defaults(fn=cmd_review)

    p = sp.add_parser("wait")
    p.add_argument("ids", nargs="*")
    p.add_argument("--timeout", type=int, default=45, help="minutes")
    p.set_defaults(fn=cmd_wait)

    p = sp.add_parser("status")
    p.add_argument("-n", type=int, default=20)
    p.set_defaults(fn=cmd_status)

    p = sp.add_parser("show")
    p.add_argument("id")
    p.add_argument("--log", action="store_true")
    p.add_argument("--lines", type=int, default=25)
    p.set_defaults(fn=cmd_show)

    for name, fn in (("merge", cmd_merge), ("_worker", cmd_worker)):
        p = sp.add_parser(name)
        p.add_argument("id")
        p.set_defaults(fn=fn)
    sp.add_parser("ledger").set_defaults(fn=cmd_ledger)
    p = sp.add_parser("lessons")
    p.add_argument("--all", action="store_true", help="include single-card gaps")
    p.add_argument("--done", nargs="+", metavar="KEY", help="mark gaps handled (key prefix is enough)")
    p.add_argument("--add", metavar="RULE", help="with --done: append this rule to AGENTS.md")
    p.set_defaults(fn=cmd_lessons)
    p = sp.add_parser("plan")
    p.add_argument("--all", action="store_true", help="also list done cards")
    p.set_defaults(fn=cmd_plan)
    p = sp.add_parser("doctor")
    p.add_argument("--models", action="store_true", help="also list agy model slugs")
    p.set_defaults(fn=cmd_doctor)

    args = ap.parse_args()
    if args.cmd == "_worker":
        return args.fn(args)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            args.fn(args)
    finally:
        out = buf.getvalue()
        sys.stdout.write(out)
        sys.stdout.flush()
        if STATE.exists():  # measure what the orchestrator has to read
            with open(STATE / "orchestrator_io.jsonl", "a") as fh:
                fh.write(json.dumps({"cmd": args.cmd, "chars": len(out), "t": round(time.time())}) + "\n")


if __name__ == "__main__":
    main()
