"""End-to-end tests for scripts/delegate.py against stub `codex` and `agy` binaries.

Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "delegate.py"
STUBS = HERE / "stubs"

CARD = """---
tier: {tier}
executor: {executor}
---
# {title}

## Goal
A greeting file.
{extra}
## Checks
```sh
# must contain hello
grep -q hello hello.txt
test -f hello.txt
```
"""


class DelegateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.home = self.repo / "_home"  # isolate ~/.config/delegate
        self.home.mkdir()
        for c in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            subprocess.run(["git", *c], cwd=self.repo, check=True)
        (self.repo / ".gitignore").write_text("_home/\n")
        (self.repo / "README.md").write_text("base\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.repo, check=True)
        self.env = {**os.environ, "PATH": f"{STUBS}{os.pathsep}{os.environ['PATH']}", "HOME": str(self.home),
                    "STUB_LOG": str(self.home / "codex_args.json")}

    def tearDown(self):
        self.tmp.cleanup()

    def card(self, name="hello", tier="M", executor="codex", title="Create hello.txt", extra=""):
        p = self.repo / ".delegate" / "cards" / f"{name}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(CARD.format(tier=tier, executor=executor, title=title, extra=extra))
        return str(p.relative_to(self.repo))

    def commit(self, files):
        for name, text in files.items():
            f = self.repo / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "add files"], cwd=self.repo, check=True)

    def review_prompt(self):
        return next((self.repo / ".delegate" / "reviews").glob("*/*/prompt.md")).read_text()

    def d(self, *args, env=None, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, capture_output=True, text=True,
                           env={**self.env, **(env or {})}, timeout=60)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def recs(self):
        return sorted((json.loads(p.read_text()) for p in (self.repo / ".delegate/runs").glob("*/record.json")),
                      key=lambda r: r["created"])

    # ---------------------------------------------------------------- tests

    def test_run_fail_then_retry_resumes_session(self):
        out = self.d("run", self.card())
        self.assertIn("checks: 1/2 pass", out)
        self.assertIn("✗ grep -q hello hello.txt", out)
        self.assertIn("next: retry", out)
        first = self.recs()[0]
        self.assertEqual(first["model"], "gpt-6.1-terra")  # run role uses the ladder
        self.assertEqual(first["files"], {"hello.txt": ["new", None]})
        self.assertEqual(first["undeclared"], [])  # absolute path in files_changed is normalised

        out = self.d("retry", first["id"], "--note", "lowercase", env={"STUB_APPROVE": "1"})
        self.assertIn("checks: 2/2 pass", out)
        self.assertIn("(fixed)", out)
        second = self.recs()[-1]
        args = json.loads((self.home / "codex_args.json").read_text())
        self.assertIn("resume", args)  # same session, feedback only
        prompt = (self.repo / ".delegate/runs" / second["id"] / "prompt.md").read_text()
        self.assertTrue(prompt.startswith("These acceptance checks FAILED"))
        self.assertIn("Planner note: lowercase", prompt)

    def test_auto_review_uses_other_vendor_and_flags_findings(self):
        out = self.d("run", self.card(), env={"STUB_OK": "1"})
        self.assertIn("checks: 2/2 pass", out)
        self.assertIn("review: block by agy", out)
        self.assertIn("[blocker] extra.txt", out)
        self.assertNotIn("nit", out)  # minors hidden from the orchestrator
        self.assertIn("(+1 minor not shown)", out)
        self.assertIn("next: retry", out)

    def test_tier_s_skips_review_and_no_review_flag(self):
        out = self.d("run", self.card(tier="S"), env={"STUB_OK": "1"})
        self.assertNotIn("review:", out)
        self.assertIn("next: done", out)
        out = self.d("run", self.card(name="m"), "--no-review", env={"STUB_OK": "1"})
        self.assertNotIn("review: ", out)
        self.assertIn("next: review --run", out)

    def test_agy_undeclared_change_and_preexisting_dirt_ignored(self):
        (self.repo / "README.md").write_text("user edit, not the executor's\n")
        out = self.d("run", self.card(executor="agy"), "--no-review")
        self.assertIn("⚠ undeclared changes (read these): extra.txt", out)
        rec = self.recs()[0]
        self.assertNotIn("README.md", rec["files"])  # touched before the run, unchanged by it
        self.assertEqual(rec["undeclared"], ["extra.txt"])

    def test_sensitive_paths_flagged(self):
        cfg = self.repo / ".delegate" / "config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"sensitive": ["hello.*"]}))
        out = self.d("run", self.card(tier="S"), env={"STUB_OK": "1"})
        self.assertIn("⚠ sensitive paths (read these): hello.txt", out)

    def test_parallel_worktrees_wait_merge(self):
        a, b = self.card("a", tier="S"), self.card("b", tier="S")
        out = self.d("run", a, b, "--worktree", "-b", env={"STUB_OK": "1"})
        self.assertEqual(out.count("started "), 2)
        out = self.d("wait")
        self.assertEqual(out.count("checks: 2/2 pass"), 2)
        self.assertEqual(self.d("wait").strip(), "nothing to report")  # each run reported once
        rid = self.recs()[0]["id"]
        self.assertIn("merged delegate/", self.d("merge", rid))
        self.assertTrue((self.repo / "hello.txt").exists())
        self.assertFalse((self.repo / ".delegate" / "wt" / rid).exists())
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.repo, capture_output=True,
                                        text=True).stdout.strip(), "")  # .delegate is git-excluded

    def test_multi_card_requires_isolation(self):
        r = self.d("run", self.card("a"), self.card("b"), ok=False)
        self.assertNotEqual(r, 0)

    def test_probe_uses_cheap_model_and_reports_guesses(self):
        out = self.d("probe", self.card())
        self.assertIn("codex gpt-6-luna", out)
        self.assertIn("[high] casing", out)
        self.assertIn("ready: False", out)

    def test_spec_only_review_both_vendors(self):
        spec = self.repo / ".delegate" / "spec.md"
        spec.parent.mkdir(exist_ok=True)
        spec.write_text("# Spec\n## Intent\nGreeting\n")
        out = self.d("review", "--spec", str(spec), "--spec-only", "--reviewers", "codex,agy")
        self.assertIn("goldfish: codex gpt-6-luna, agy default", out)
        self.assertIn("verdict: block", out)
        self.assertIn("next: resolve findings in the spec", out)

    def test_missing_binary_is_reported_not_crashed(self):
        cfg = self.repo / ".delegate" / "config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"executors": {"codex": {"bin": "codex-does-not-exist"}}}))
        out = self.d("run", self.card())
        self.assertIn("not on PATH", out)
        self.assertIn("next: fix the executor error", out)

    def test_ledger_and_doctor(self):
        self.d("run", self.card(tier="S"), env={"STUB_OK": "1"})
        self.d("status")
        out = self.d("ledger")
        self.assertIn("codex  gpt-6.1-terra", out)
        self.assertIn("1/1", out)
        self.assertIn("cards written: 1", out)
        self.assertIn("command output read:", out)
        out = self.d("doctor", "--models")
        self.assertIn("✓ codex", out)
        self.assertIn("gemini-3.1-pro-high", out)

    def test_skills_resolved_and_missing_flagged(self):
        sk = self.repo / ".agents" / "skills" / "demo"
        sk.mkdir(parents=True)
        (sk / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n")
        card = self.repo / self.card(tier="S")
        card.write_text(card.read_text().replace("tier: S", "tier: S\nskills: [demo, nope]"))
        out = self.d("run", str(card), env={"STUB_OK": "1"})
        self.assertIn("⚠ skills not found locally (executor told to use them if available): nope", out)
        prompt = (self.repo / ".delegate/runs" / self.recs()[0]["id"] / "prompt.md").read_text()
        self.assertIn(f"- $demo: read {sk.resolve() / 'SKILL.md'}", prompt)
        self.assertIn("- $nope: use it if it is available", prompt)

    # ------------------------------------------------ repo knowledge, invariants

    def test_knowledge_files_reach_run_probe_and_review(self):
        self.commit({"AGENTS.md": "# Rules\n- Greetings are lowercase.\n", "docs/index.md": "# Index\n"})
        self.d("probe", self.card())
        self.d("run", self.card(), env={"STUB_OK": "1"})
        prompts = sorted((self.repo / ".delegate/runs").glob("*/prompt.md"))
        self.assertEqual(len(prompts), 2)
        for p in prompts:
            text = p.read_text()
            self.assertIn("# REPOSITORY KNOWLEDGE", text, p)
            self.assertIn("- AGENTS.md: repository rules", text)
            self.assertIn("- docs/index.md: knowledge index", text)
        review = self.review_prompt()
        self.assertIn("- AGENTS.md: repository rules", review)
        self.assertIn("7) violations of rules in AGENTS.md", review)
        out = self.d("doctor")
        self.assertIn("✓ rules: AGENTS.md", out)
        self.assertIn("✓ knowledge: docs/index.md", out)

    def test_doctor_flags_missing_rules(self):
        self.assertIn("✗ rules: no AGENTS.md", self.d("doctor"))
        self.commit({"CLAUDE.md": "rules\n"})
        self.assertIn("ln -s CLAUDE.md AGENTS.md", self.d("doctor"))

    def test_invariants_force_review_at_tier_s_and_are_listed(self):
        extra = "\n## Invariants\n- Never write personal data to the greeting\n- Keep the file\n  UTF-8 encoded\n"
        out = self.d("run", self.card(tier="S", extra=extra), env={"STUB_OK": "1"})
        self.assertIn("review: block by agy", out)  # tier S would normally skip review
        review = self.review_prompt()
        self.assertIn("# INVARIANTS (check each one against the change)", review)
        self.assertIn("1. Never write personal data to the greeting", review)
        self.assertIn("2. Keep the file UTF-8 encoded", review)  # wrapped line joined
        run_prompt = next((self.repo / ".delegate/runs").glob("*/prompt.md")).read_text()
        self.assertIn('Every line under "## Invariants"', run_prompt)

    def test_spec_constraints_join_card_invariants_in_review(self):
        spec = self.repo / ".delegate/specs/greet.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("# Greet\n## Constraints\n- No network calls\n## Design\nx\n")
        card = self.repo / self.card(extra="\n## Invariants\n- No network calls\n- Keep it short\n")
        card.write_text(card.read_text().replace("tier: M", f"tier: M\nspec: {spec}"))
        self.d("run", str(card), env={"STUB_OK": "1"})
        review = self.review_prompt()
        self.assertIn("1. No network calls\n2. Keep it short\n", review)  # deduplicated, spec first

    # ------------------------------------------------ learning loop

    def test_lessons_recurring_gap_recorded_as_rule_and_return_detected(self):
        self.d("run", self.card("a", executor="agy", title="Create hello.txt"), "--no-review")
        out = self.d("run", self.card("b", executor="agy", title="Write a greeting"), "--no-review")
        self.assertIn("⚠ 1 recurring context gap across cards: run lessons", out)  # agy stub: "chose lowercase"
        out = self.d("lessons")
        self.assertIn("lessons: 1 recurring context gap (on ≥2 cards)", out)
        self.assertIn("2 cards, deviation×2", out)
        self.assertIn('"chose lowercase"', out)
        key = re.search(r"^\[([0-9a-f]{8})\]", out, re.M).group(1)

        out = self.d("lessons", "--done", key[:5], "--add", "Greeting text is lowercase.")
        self.assertIn("recorded 1 gap (2 signals) as handled", out)
        self.assertIn("AGENTS.md: added", out)
        agents = (self.repo / "AGENTS.md").read_text()
        self.assertIn("## Learned from delegated runs\n- Greeting text is lowercase.\n", agents)
        self.assertIn("lessons: 0 recurring", self.d("lessons"))
        self.assertIn("rule already present", self.d("lessons", "--done", key, "--add", "Greeting text is lowercase."))

        self.d("run", self.card("c", executor="agy", title="Greet in Dutch"), "--no-review")
        out = self.d("run", self.card("d", executor="agy", title="Greet in Norwegian"), "--no-review")
        self.assertIn("(1 back after being recorded)", out)
        self.assertIn("↻ back after a rule was recorded", self.d("lessons"))

    def test_recurring_hint_printed_once_per_wait_batch(self):
        cards = [self.card(n, tier="S", executor="agy", title=f"Greeting {n}") for n in "abc"]
        self.d("run", *cards, "--worktree", "-b")
        out = self.d("wait")
        self.assertEqual(out.count("checks: 2/2 pass"), 3)
        self.assertEqual(out.count("recurring context gap"), 1)

    def test_single_card_gaps_stay_out_of_the_recurring_list(self):
        r1 = self.d("run", self.card("a", executor="agy"), "--no-review")
        self.assertNotIn("recurring context gap", r1)
        self.d("probe", self.card("a", executor="agy"), "-e", "codex")  # same card: high guess "casing"
        out = self.d("lessons")
        self.assertIn("lessons: 0 recurring context gaps (on ≥2 cards), 2 single-card (lessons --all)", out)
        out = self.d("lessons", "--all")
        self.assertIn("casing", out)
        self.assertIn("chose lowercase", out)

    def test_blocked_run_prompts_learning_and_ledger_names_cause(self):
        out = self.d("run", self.card(), env={"STUB_BLOCKED": "1"})
        self.assertIn("question: Which timezone", out)
        self.assertIn("learn: if an answer holds beyond this card, put it in AGENTS.md", out)
        out = self.d("ledger")
        self.assertIn("first tries: 1   blocked/asked (missing context) 1", out)
        self.assertIn("lessons --all", self.d("lessons"))  # one card: not recurring yet

    def test_ledger_separates_failure_causes(self):
        self.d("run", self.card("a"))  # checks fail
        self.d("run", self.card("b", executor="agy"), "--no-review")  # passes, but guessed
        out = self.d("ledger")
        self.assertIn("first tries: 2   ok 1 | checks failed 1", out)
        self.assertIn("with silent guesses (deviations): 1", out)

    def test_retry_fallback_carries_previous_attempt(self):
        self.d("run", self.card())
        first = self.recs()[0]
        self.d("retry", first["id"], env={"STUB_RESUME_FAIL": "1", "STUB_OK": "1"})
        second = self.recs()[-1]
        self.assertEqual(second["resume"], "fallback")
        prompt = (self.repo / ".delegate/runs" / second["id"] / "prompt.md").read_text()
        self.assertIn("# TASK CARD", prompt)
        self.assertIn(f"# PREVIOUS ATTEMPT (codex gpt-6.1-terra, run {first['id']}", prompt)
        self.assertIn("summary: wrote hello.txt", prompt)
        self.assertIn("files it changed: hello.txt", prompt)
        self.assertIn("# FEEDBACK ON A PREVIOUS ATTEMPT", prompt)
        self.assertIn("resume fell back to a fresh session: 1", self.d("ledger"))

    def test_retry_on_other_vendor_gets_previous_attempt(self):
        self.d("run", self.card())
        self.d("retry", self.recs()[0]["id"], "-e", "agy", "--no-review")
        prompt = (self.repo / ".delegate/runs" / self.recs()[-1]["id"] / "prompt.md").read_text()
        self.assertIn("# PREVIOUS ATTEMPT (codex gpt-6.1-terra", prompt)

    # ------------------------------------------------ plan

    def test_plan_board_and_notes_survive_rewrites(self):
        self.card("later", title="Translate greeting")
        self.d("run", self.card("now", tier="S"))
        plan = self.repo / ".delegate/plan.md"
        self.assertTrue(plan.exists())  # written after every run
        out = self.d("plan")
        self.assertIn("checks failing", out)
        self.assertIn("not started", out)
        self.assertIn("no goal or notes yet", out)
        plan.write_text(plan.read_text().replace("## Goal\n", "## Goal\nShip greetings in 3 languages\n"))
        self.d("retry", self.recs()[0]["id"], env={"STUB_APPROVE": "1"})
        text = plan.read_text()
        self.assertIn("Ship greetings in 3 languages", text)  # above the mark: kept
        self.assertEqual(text.count("## Status (generated by delegate.py"), 1)
        out = self.d("plan")
        self.assertIn("Ship greetings in 3 languages", out)
        self.assertIn("done 1", out)
        self.assertIn("done: 1 (plan --all)", out)

    # ------------------------------------------------ units

    def test_agents_rule_inserted_inside_existing_section(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import delegate  # noqa: E402
        old_root = delegate.ROOT
        delegate.ROOT = self.repo
        try:
            (self.repo / "AGENTS.md").write_text("# A\n\n## Learned from delegated runs\n- one\n\n## Other\nx\n")
            self.assertTrue(delegate.add_agents_rule("two"))
            self.assertFalse(delegate.add_agents_rule("- two"))
            self.assertEqual((self.repo / "AGENTS.md").read_text(),
                             "# A\n\n## Learned from delegated runs\n- one\n- two\n\n## Other\nx\n")
        finally:
            delegate.ROOT = old_root

    def test_similarity_groups_rephrasings_not_unrelated(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import delegate  # noqa: E402
        w = delegate._words
        self.assertTrue(delegate._similar(w("Should tenant_id come from the JWT?"), w("took tenant id from JWT claims")))
        self.assertFalse(delegate._similar(w("chose lowercase"), w("tenant id from JWT")))
        self.assertFalse(delegate._similar(w("lowercase"), w("lowercase")))  # one shared word is not enough

    def test_card_parsing_dollar_checks(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import delegate  # noqa: E402
        p = self.repo / "c.md"
        p.write_text("# T\n\n## Checks\n$ echo one\nnot a check\n$ echo two\n\n## After\n$ echo no\n")
        c = delegate.parse_card(p)
        self.assertEqual(c["checks"], ["echo one", "echo two"])
        self.assertEqual(c["title"], "T")


if __name__ == "__main__":
    unittest.main()
