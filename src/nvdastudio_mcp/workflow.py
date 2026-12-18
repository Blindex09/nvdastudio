"""Superpowers v7.1.0 engineering workflow playbooks, artifacts, snapshots, and diffs for NVDA add-ons.

Deterministic harness storage and phase playbooks:
- Serves focused workflow playbooks per phase so the agent loads only what the active phase needs.
- Stores design specs, implementation plans, persistent progress ledgers, and review notes under
  `<workspace>/.nvdastudio/<addon>/` without polluting the add-on folder or packaged `.nvda-addon`.
- Takes safe file snapshots before edits and generates bounded unified diffs wrapped as untrusted data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import difflib
import json
from pathlib import Path
import re
import shutil
from typing import Any

from .injection_guard import sanitize_untrusted_block
from .workspace import Workspace, WorkspaceError

ARTIFACT_KINDS = ("design", "plan", "ledger", "review")
_SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache", ".ruff_cache", "lib"}
_SKIP_SUFFIXES = (".pyc", ".pyo", ".nvda-addon", ".zip")
_MAX_ARTIFACT_READ_CHARS = 60_000
_MIN_READ_CHARS = 1_000
_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


class WorkflowError(Exception):
    """Invalid workflow artifact, snapshot, or state operation."""


@dataclass(frozen=True)
class WorkflowPhase:
    """Playbook for a single phase of the NVDA add-on engineering workflow."""

    name: str
    title: str
    summary: str
    text: str


PHASES: tuple[WorkflowPhase, ...] = (
    WorkflowPhase(
        name="overview",
        title="Workflow Overview & Phase Discipline",
        summary="Mandatory phase-loading rule, process priority, and anti-rationalization guardrails.",
        text="""# Workflow Overview & Phase Discipline

## The Rule
Load the active phase playbook with `workflow_guide(phase=...)` BEFORE acting, asking questions, exploring, or editing code:
- New add-on, new feature, or behavior change -> `workflow_guide(phase="brainstorming")` first.
- Design approved -> `workflow_guide(phase="planning")` before creating files or tasks.
- Approved plan ready to build -> `workflow_guide(phase="execution")` + `workflow_guide(phase="tdd")`.
- Bug, test failure, crash, or unexpected NVDA behavior -> `workflow_guide(phase="debugging")` first.
- Reviewing changes or accessibility -> `workflow_guide(phase="review")`.
- Before claiming fixed, passing, or ready -> `workflow_guide(phase="verification")`.
- Wrapping up delivery, packaging, or store prep -> `workflow_guide(phase="finishing")`.

## Process Priority
1. Understand & approve design (`brainstorming`) -> 2. Plan (`planning`) -> 3. Snapshot + TDD (`execution` + `tdd`) -> 4. Review (`review`) -> 5. Verify (`verification`) -> 6. Finish (`finishing`).
Do not skip a phase because a request "looks simple" or "feels productive" to code right away.

## Red Flags (Stop Rationalizing)
- "This is just a simple question" -> Check the relevant guide (`nvda_guide` / `workflow_guide`) before answering.
- "I'll inspect/code first and plan later" -> Inspect first when existing code answers questions, then follow `brainstorming` <HARD-GATE> before building.
- "I remember the workflow" -> Load the current phase playbook so you do not drop exact gates or contracts.
- "The user is waiting, skip TDD/review" -> Unverified shortcuts create rework and broken add-ons.""",
    ),
    WorkflowPhase(
        name="brainstorming",
        title="Brainstorming, Size Triage & Design Gate",
        summary="Look before asking, single-turn design proposal, 2-3 approaches, Builder Check, and <HARD-GATE>.",
        text="""# Brainstorming, Size Triage & Design Gate

## First: Look Before You Ask
Before asking the user anything:
- If an add-on already exists in the workspace or was attached, inspect it first (`addon_tree`, `addon_read`, `package_inspect`, `addon_validate`).
- Check `nvda_guide` / `nvda_rules` / `nvda_source` for NVDA API constraints.
- Never ask something the request or existing add-on code already answers.

## Size Triage
Classify the work before choosing how heavy the design step should be:
1. **Quick clear tweak** (the whole change fits in a message — exact lines or manifest edit): show the exact proposed edit and why, and ask for a "yes". No separate design doc or plan needed.
2. **Standalone 1-file add-on** with obvious defaults: state the sensible defaults you chose (type, shortcut, menu entry) clearly; if nothing architectural is open, propose the short design for immediate approval.
3. **Small change**: write a short design covering intent, constraints, chosen approach, and affected files.
4. **Full add-on / multi-module project**: run the full design flow (Approaches -> Play It Back -> Written Design -> Builder Check).

## Your First Message (v7.1.0 Calibration)
- **If the user already gave clear requirements**: echo back in plain words what you understood (what it does, who it serves, and why, plus key facts found in existing code/NVDA APIs). Invite corrections.
- **Ask at most ONE focused question per message**, and ONLY when the answer changes what gets built and nothing in the request/code already answers it. State why the answer changes the design.
- **When the user did NOT explicitly ask for a brainstorming discussion**: pair your single question with the concrete design you would build if it were your call ("If I were designing this myself, I would... If that sounds right, say so and I'll run with it") so they can approve in one turn instead of a long interview.
- **If nothing architectural is open**: end with the short design directly (the approach, why alternatives do not fit, and the behavior) and ask for approval.

## Lay Out Approaches (For Non-Trivial Add-ons)
Before writing the design doc, compare 2 to 3 real NVDA approaches in plain terms with concrete trade-offs and your recommendation:
- `GlobalPlugin` vs `AppModule` vs `SynthDriver` / `BrailleDisplayDriver`.
- Entry point: `Tools` menu item vs `SettingsPanel` (`NVDASettingsDialog.categoryClasses`) vs `script` gesture / layered gestures vs `Object` / `NVDAObject` overlay.
- Logic vs UI/NVDA boundary (`ARCH-004`): pure Python service module vs `wx` dialog / `ui.message` / COM/UIA/threading workers.

## Play It Back & Written Design
- For multi-part designs, play back understanding in ~200-300 word chunks, clearly labeling any defaults you filled in as proposals.
- Save the approved or ready-for-review design with `workflow_write(addon, kind="design", content=...)` BEFORE calling `addon_create` or `addon_write`:
  - Intent and why
  - Goals, non-goals, and anti-goals (what would make it a failure even if it runs)
  - Constraints (NVDA baseline `2026.1.1+`, keyboard-only & screen-reader UX, `ARCH-004`, localization `i18n`)
  - Approaches considered (trade-offs, chosen approach, and why)
  - Parts decided by the user vs parts left to implementation discretion

## Builder Check (For Full Projects)
Before handing over a full written design:
- Dispatch a fresh subagent (if available) or perform an explicit detached read of the `design` artifact asking: "What would an implementer still have to guess that would change the build?"
- Sort questions into: **Answered already** (add to design), **Minor** (settle and mark as your call), **Theirs** (ask the user in one prioritized round, then update `design`).

## <HARD-GATE>
NO PRODUCT CODE BEFORE DESIGN APPROVAL:
- Do NOT call `addon_create`, `addon_write` (on product/test code), or `addon_dependencies` until the user approves the design (the exact edit for a quick tweak, the short design, or the full written design).
- Exceptions: (1) the user explicitly opted out of questions ("just build it"), or (2) the user explicitly approved a throwaway spike (keep spikes clearly labeled throwaway).
- Once approved, immediately load `workflow_guide(phase="planning")`.""",
    ),
    WorkflowPhase(
        name="planning",
        title="Writing Implementation Plans",
        summary="Scope check, file structure, Global Constraints, top-5 Review Focus failure modes, Interfaces, and atomic RED->GREEN steps.",
        text="""# Writing Implementation Plans

## Overview
Write an unambiguous plan from the approved `design` so any implementer can execute task-by-task without guessing file paths, signatures, or verification criteria. Save the plan via `workflow_write(addon, kind="plan", content=...)`.

## Scope & File Structure Lock-In
- If the design covers independent add-ons or subsystems, split them into separate plans.
- Map every file to create or modify before writing tasks:
  - `manifest.ini`, `doc/en/readme.html`, `doc/pt_BR/readme.html`
  - Pure-logic modules separated from wx/NVDA UI (`ARCH-004`)
  - Entry point (`globalPlugins/<Addon>/__init__.py` or `appModules/<app>.py`) with `terminate()` cleanup
  - `tests/test_*.py` unit tests with literal expectations
  - `locale/<lang>/LC_MESSAGES/nvda.po` + `.mo` when localized

## Required Plan Header
Start the `plan` artifact with:
- **Goal**: one sentence describing what this builds.
- **Architecture**: 2-3 sentences on module boundaries and NVDA integration.
- **Tech Stack / NVDA APIs**: Python 3.13, `wx`, `scriptHandler`, `gui.settingsDialogs`, `addonHandler`, `lib/` dependencies (if any).
- **Design**: reference to `workflow_read(addon, kind="design")`.
- **Global Constraints**: verbatim binding rules — NVDA `2026.1.1+` baseline, non-conflicting gestures, `WX-A11Y` / `NVDA-UX` keyboard & screen-reader rules, `ARCH-004` separation, `i18n` `_()` + `initTranslation()`, safe subprocess/path rules.
- **Review Focus**: the top 5 input classes or failure modes implied by the design that are most likely to bite a real NVDA user (e.g. empty/invalid input, missing focus or `NVDAObject`, worker thread timeout/network error, COM/UIA failure, incomplete cleanup in `terminate()`). Bind a concrete test to each one in its owning task.

## Task Structure (Right-Sized & Atomic)
Each Task must be independently testable and carry:
- **Files**: exact `Create:`, `Modify:`, `Test:` paths relative to the add-on.
- **Interfaces**:
  - `Consumes:` exact signatures/types from earlier tasks.
  - `Produces:` exact function/class names, parameter types, and return types for later tasks.
- **Steps (RED -> GREEN -> REFACTOR)**:
  1. Write the failing test in `tests/...` via `addon_write` (with exact test name and literal assertions).
  2. Run `addon_test(addon, stages=["tests"])` -> Expected: FAIL because behavior is missing.
  3. Write minimal code via `addon_write` (exact signatures and NVDA constraints).
  4. Run `addon_test(addon, stages=["tests"])` -> Expected: PASS.
  5. Run `addon_validate(addon)` / log task completion to `ledger`.

## Self-Review Checklist (Before Handoff)
1. **Spec coverage**: every requirement in `design` maps to a task.
2. **Step scan**: no vague placeholders ("handle edge cases", "TBD") and no full-program transcripts.
3. **Type consistency**: `Produces` and `Consumes` match across tasks verbatim.
4. **Review Focus**: all 5 failure modes have an explicit test in their owning task.
5. **Proportion**: plan specifies decisions, not redundant boilerplate.

## Execution Handoff
Once saved and self-reviewed, ask the user to confirm the plan (unless they already authorized proceeding straight through execution). When multiple independent tasks exist and subagent execution is available, offer Inline vs Subagent-driven execution with a recommendation; otherwise proceed with `workflow_guide(phase="execution")`.""",
    ),
    WorkflowPhase(
        name="execution",
        title="Plan Execution, Ledger & Fix Loops",
        summary="Baseline snapshot, persistent ledger, continuous execution with Rulings, inline vs subagent-driven, and final whole-addon review.",
        text="""# Plan Execution, Ledger & Fix Loops

## Setup & Safety Snapshot
1. **Snapshot before editing**: if the add-on already exists (or right after `addon_create` for a brand-new skeleton), call `workflow_snapshot(addon, label="baseline")`.
2. **Persistent Ledger**: check `workflow_read(addon, kind="ledger")`. If resuming after compaction or across turns, trust the ledger and `addon_tree` over memory — never redo tasks already marked `Task <N>: complete`.
   Initialize the ledger via `workflow_write(addon, kind="ledger", content="# Ledger - <addon>\\n", append=False)` if none exists.
3. **Pre-flight Interface Scan**: compare `Produces` vs `Consumes` across tasks in `plan`. Resolve any mismatch against `design` and log it in the ledger (`Pre-flight: ...` or `Ruling: ...`).

## Execution Discipline
- **Continuous execution**: once the plan is approved, execute all tasks without pausing to ask "should I continue?" between tasks.
- **Rulings, not stalls**: resolve minor ambiguities or plan gaps against `design` and log each decision in the ledger:
  `Ruling: <what you decided> -- <why> -- <cost if wrong>`
- **Only 4 valid stops**:
  1. Irreversible or destructive action (`addon_delete` of non-scratch data, overwriting user customizations).
  2. Security-sensitive action (handling credentials, arbitrary shell/network behavior outside spec).
  3. External side effect requiring user action (`package_open_in_nvda` dialog confirmation, `store_submission` posting).
  4. A plan contradiction so severe every path forward is a guess.

## Inline Execution (Default / Single-Context)
For each Task `N`:
1. Load `workflow_guide(phase="tdd")` before Task 1 and follow RED -> GREEN strictly.
2. Execute the task steps in order; verify every `Expected:` outcome against real tool output.
3. Append completion to the ledger via `workflow_write(addon, kind="ledger", append=True, content=...)`:
   `Task <N>: complete (tests: <passing/total>, validate: <ok|problems>)`
4. After the last task, perform Final Review (fresh subagent on most capable model if `Agent` tool is enabled, otherwise a detached self-review pass following `workflow_guide(phase="review")` and logging `Final review: self-review (no subagent tool)`).

## Subagent-Driven Execution (When Subagent Tool Is Enabled)
For multi-module or larger add-ons:
1. Dispatch a fresh implementer per task with ONLY: task scope, `Global Constraints`, consumed interfaces, and strict no-nested-subagents contract (never paste accumulated session history).
2. Capture a pre-task snapshot (`workflow_snapshot(addon, label="task-<N>-base")`) before dispatching, then inspect `workflow_diff(addon, snapshot_id=...)` after implementation.
3. Dispatch a fresh task reviewer following `workflow_guide(phase="review")` with the task requirements, `Global Constraints`, and `workflow_diff`.
4. **Fix loop (max 5 rounds)**:
   - Minor findings -> append `Task <N>: minor (deferred): <one-liner>` to ledger (never enter fix loop).
   - Critical / Important / Spec X -> rounds 1-3 resume/fix with exact findings; rounds 4-5 escalate model capability or fresh implementer; re-review only the fix diff.
   - At round 5 cap -> adjudicate against `design` and log `Task <N>: parked -- <finding> -- Ruling: <reason>` or `Task <N>: Ruling: ...`.

## Final Whole-Addon Review & Fix Pass
1. Generate the full diff from baseline via `workflow_diff(addon, snapshot_id=<baseline>)`.
2. Review against `design`, `plan`, `Review Focus`, and ledger `Ruling:` lines (use the most capable model when dispatching a fresh reviewer).
3. Re-grade findings by real impact on a keyboard + screen-reader user (a spec's silence is NOT permission for bad UX).
4. Fix Critical and Important findings in ONE TDD pass (reproduce with failing test -> RED -> GREEN -> full validation + 6-stage `addon_test`). Log Minor items as `Final: minor (deferred): <one-liner>`.
5. Save the review summary via `workflow_write(addon, kind="review", content=...)`.""",
    ),
    WorkflowPhase(
        name="tdd",
        title="Test-Driven Development (NVDA Add-ons)",
        summary="Iron Law (no production code without a failing test first), separate addon_write RED->GREEN cycle, and honest test design.",
        text="""# Test-Driven Development (TDD)

## The Iron Law
NO PRODUCTION CODE WITHOUT A FAILING TEST FIRST.
If you wrote production code before watching a failing test, delete that production code and start over from the failing test.

## Strict NVDAStudio Sequence
1. **RED -- Write failing test(s) first**:
   - Write test file(s) in `tests/` in their OWN `addon_write` call (do NOT bundle new production code and tests in the same first `addon_write`).
   - Test one clear behavior per test function, named after the break it catches.
   - Derive expected outputs by hand as literal constants (never copy or import production formulas into expected values).
   - Keep pure logic decoupled from `wx`/NVDA (`ARCH-004`) so unit tests run real code without mocking everything; mock only true external boundaries (OS, network, COM, `wx`, `ui.message`, `api`).
2. **Verify RED -- Watch it fail**:
   - Call `addon_test(addon, stages=["tests"])`.
   - Confirm status is `failed` for the EXPECTED reason (missing module/function or failed assertion — NOT a syntax error or import typo).
   - If the test already passes before implementation, it is not testing new behavior — fix the test.
3. **GREEN -- Minimal code**:
   - Write the simplest production code via `addon_write` that makes the failing test pass (YAGNI: do not add unrequested features).
4. **Verify GREEN -- Watch ALL tests pass**:
   - Call `addon_test(addon, stages=["tests"])` and confirm the entire `tests/` suite passes with clean output.
5. **REFACTOR**:
   - Remove duplication, extract helpers, check docstrings and `terminate()` cleanup, and re-run `addon_test(addon, stages=["tests"])` to stay green.

## Common Rationalizations to Reject
- "Tests and code in one `addon_write` saves a tool call" -> Skips watching RED; tests written after or alongside code often pass vacuously or mirror implementation bugs.
- "Too simple to test" -> Simple NVDA scripts, manifest parsers, and gesture handlers break silently; a unit test takes seconds.
- "I tested load in sandbox" -> Import/load does not prove behavior or edge cases.
- "I'll add tests after I finish the UI" -> Design hard-to-test code becomes tangled with `wx` (`ARCH-004`); testing first enforces clean separation.""",
    ),
    WorkflowPhase(
        name="debugging",
        title="Systematic Root-Cause Debugging",
        summary="Iron Law, safety snapshot, 4-phase root-cause investigation, regression test RED->GREEN, and 3-strike architecture rule.",
        text="""# Systematic Debugging

## The Iron Law
NO FIXES WITHOUT ROOT CAUSE INVESTIGATION FIRST.
Symptom patches (swallowing exceptions, guessing fixes, tweaking timeouts blindly) are failures.

## Before Changing Anything
1. Inspect the add-on (`addon_tree`, `addon_read`, `addon_validate`, `addon_test`).
2. If you are debugging an existing add-on, capture a safety snapshot first: `workflow_snapshot(addon, label="before-fix")`.

## The Four Phases
### Phase 1: Root Cause Investigation
1. Read full error messages, tracebacks, validator codes, and sandbox output (`addon_validate`, `addon_test`).
2. Reproduce reliably (run `addon_test` or write a minimal reproduction test in `tests/`).
3. Inspect recent changes via `workflow_diff(addon)` if a snapshot exists.
4. Trace data flow backward from the crash/wrong spoken output to the original bad input, missing `terminate()` cleanup, wrong thread (`wx.CallAfter`), or outdated NVDA API (check `nvda_source` / `nvda_guide`).

### Phase 2: Pattern Analysis
- Find working patterns in `nvda_guide` or `nvda_source` (e.g., `SettingsPanel`, `toolsMenu` binding/unbinding, `scriptHandler`, `controlTypes.Role`/`State`).
- List every difference between working reference code and the broken add-on.

### Phase 3: Single Hypothesis & Minimal Test
- State one concrete hypothesis: "X fails because Y."
- Write a regression test in `tests/` that reproduces the failure and confirm it FAILS (`addon_test(stages=["tests"])`).

### Phase 4: Root-Cause Fix & Defense-in-Depth
- Fix the root cause (not a downstream symptom) with `addon_write`.
- Add defense-in-depth across boundaries (entry validation, pure-logic guards, `terminate()` teardown, safe thread dispatch via `wx.CallAfter`).
- Confirm the regression test and full suite pass (GREEN), and run `addon_validate` + all 6 stages of `addon_test`.

## 3-Strike Architecture Rule
If 3 fix attempts fail or reveal another layer breaking each time, STOP patching. Question the architecture with the user (`GlobalPlugin` vs `AppModule`, threading/COM model, or `wx` lifecycle) before attempting a 4th fix.""",
    ),
    WorkflowPhase(
        name="review",
        title="Independent Code & Accessibility Review",
        summary="Read-only reviewer contract, spec-as-vision grading, Declined-to-judge list, Code Quality + WX-A11Y/NVDA-UX rubric.",
        text="""# Independent Code & Accessibility Review

## Reviewer Contract (Fresh Context / Detached Pass)
- **Read-Only**: inspect `design`, `plan`, `Review Focus`, `workflow_diff`, and add-on files (`addon_read`, `addon_validate`, `nvda_rules`). Do not mutate files during review.
- **No Nested Subagents**: perform the entire review in one reviewer pass.
- **Do Not Trust Self-Reports**: verify claims against actual code and diff; rationalizations ("kept simple per YAGNI") never downgrade a real defect.
- **The Spec Is a Vision Document**: if the spec is silent on an input, error path, or screen-reader interaction, judge by what a reasonable keyboard-only NVDA user expects.
- **Declined to Judge**: before your verdict, list any behavior you considered setting aside as outside scope, one line each with reason, so the controller/user can rule on it explicitly.

## Part 1: Spec Compliance
- **Missing**: requirements in `design` / `plan` / `Review Focus` not implemented or missing tests.
- **Extra**: unrequested features or over-engineering.
- **Misunderstood**: right feature implemented the wrong way for NVDA.

## Part 2: Code Quality & NVDA Architecture
- `ARCH-004` separation of pure logic from `wx`/NVDA UI.
- Complete cleanup in `terminate()` (menus unbound/removed, dialogs closed, settings panel removed, patches/hooks/timers/threads stopped).
- Thread safety: no `wx` GUI calls from background threads (`wx.CallAfter` used), timeouts & error handling on network/subprocess/COM calls.
- Real tests (`tests/` assert actual behavior with literal expectations, not mocks testing mocks; `Review Focus` cases covered).
- `addon_validate` has 0 defects, and `advisory`/`policy` items were consciously evaluated.

## Part 3: NVDA Accessibility, UX & i18n
Consult `nvda_rules(prefix="WX-A11Y")` and `nvda_rules(prefix="NVDA-UX")`:
- Accessible names/labels on all controls (`SetName` or explicit label), logical `Tab` order, `Escape` closes dialogs, `Enter` activates default action.
- Focus moves cleanly when dialogs open/switch state and restores cleanly on close.
- Every user-triggered action gives clear spoken/braille feedback (`ui.message` / `speech.speakMessage`).
- Gestures use `kb:NVDA+...` without conflicting with reserved NVDA shortcuts (`NVDA-009`), and every `@script` has `description` + `category`/`scriptCategory`.
- All user-visible strings wrapped in `_()` with `# Translators:` comments and `addonHandler.initTranslation()`, verified via `i18n_status`.

## Output Format & Severity Calibration
- **Strengths**: specific `file:line` praise for what is solid.
- **Declined to Judge**: list or "None".
- **Issues** (`Critical (Must Fix)` / `Important (Should Fix)` / `Minor (Nice to Have)`), each with `file:line`, what is wrong, why it matters, and how to fix.
- **Verdict**: Spec Compliance (`PASS` / `ISSUES`) + Task/Addon Quality (`Approved` / `Needs fixes`).""",
    ),
    WorkflowPhase(
        name="verification",
        title="Verification Before Completion",
        summary="Iron Law (no completion claims without fresh tool evidence after the last edit) and full NVDAStudio gate checklist.",
        text="""# Verification Before Completion

## The Iron Law
NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE AFTER THE LAST EDIT.

## The Gate Function
Before saying "fixed", "passing", "working", "ready", or calling `addon_package`:
1. **IDENTIFY**: Which tools prove every claim?
2. **RUN**: Execute them AFTER the final `addon_write` / `i18n_apply` edit:
   - `addon_validate(addon)`
   - `addon_test(addon, stages=["syntax", "lint", "types", "load", "resilience", "tests"])`
   - `i18n_status(addon)` (whenever the add-on has user-facing strings or translations)
3. **READ**: Read every output completely — check `blocking_total`, `failed`, `not_run`, and test counts.
4. **VERIFY**: Confirm `validation["ok"] == True`, `failed == []`, and note every `not_run` stage honestly.
5. **CLAIM**: Only then state exact results backed by observed output.

## Red Flags (Stop Immediately)
- Saying "should pass now", "probably works", or "looks clean" without a fresh run.
- Citing an `addon_test` run from BEFORE your last edit.
- Reporting `not_run` (e.g., Docker unavailable) as "passed" or omitting it.
- Claiming the add-on loaded in real NVDA without calling `package_open_in_nvda` and observing `dialog_detected: True` (and reminding the user to confirm in the NVDA dialog).""",
    ),
    WorkflowPhase(
        name="finishing",
        title="Finishing & Delivering the Add-on",
        summary="Final checks, packaging, NVDA install dialog, store submission prep, and reporting Rulings + Deferred Minors.",
        text="""# Finishing & Delivering the Add-on

## Checklist Before Handoff
1. Confirm `workflow_guide(phase="verification")` gates all ran after the last edit (`addon_validate` + all 6 stages of `addon_test`).
2. Check documentation & metadata:
   - `manifest.ini` accurate (`name`, `summary`, `description`, `author`, `version`, `minimumNVDAVersion`, `lastTestedNVDAVersion` `2026.1.1+`).
   - `doc/en/readme.html` (and `doc/pt_BR/readme.html` when applicable) describes features, gestures, and settings.
   - `i18n_status` checked (no missing `initTranslation()`, `.mo` compiled when translated).
3. Keep workspace clean: no leftover scratch files inside `<addon>/`; `.nvdastudio/<addon>/` holds workflow state safely outside `.nvda-addon` packaging. Never delete user files or uncommitted work without asking.

## Packaging & NVDA Delivery
- Build `.nvda-addon` via `addon_package(addon)` and inspect `final_package_validation` (`ok` vs `not_run`).
- If requested, hand the package to running NVDA via `package_open_in_nvda(package)`:
  - Report `dialog_detected` honestly; if `True`, tell the user to confirm installation in NVDA's dialog; if `False`, ask them to check NVDA.
- If publishing to NVDA Add-on Store, prepare metadata/URL check via `store_submission(package, ...)`.

## Final Delivery Contract
Your final response must report directly and concisely:
1. What was built or fixed and where (`<addon>` / `.nvda-addon` path).
2. Exact results of `addon_validate` and every `addon_test` stage (`ok`, `failed`, or `not_run` with reason).
3. `i18n_status` and `package_open_in_nvda` status (if run).
4. **Rulings made** (every `Ruling:` recorded in `ledger`, with what it costs if wrong).
5. **Deferred minors** (every `minor (deferred)` from `ledger` / `review`).
6. Clear next options (e.g., open in NVDA to test live, translate to another language, or prepare store submission).""",
    ),
)

_PHASE_BY_NAME: dict[str, WorkflowPhase] = {phase.name: phase for phase in PHASES}


def list_phases() -> list[dict[str, object]]:
    """Returns metadata for every workflow phase playbook."""
    return [
        {
            "phase": p.name,
            "title": p.title,
            "summary": p.summary,
            "characters": len(p.text),
        }
        for p in PHASES
    ]


def read_phase(query: str) -> list[WorkflowPhase]:
    """Looks up phase playbooks by exact name or case-insensitive substring."""
    needle = query.strip().lower()
    if not needle:
        return []
    exact = _PHASE_BY_NAME.get(needle)
    if exact is not None:
        return [exact]
    return [
        p
        for p in PHASES
        if needle in p.name.lower() or needle in p.title.lower()
    ]


def _validate_kind(kind: str) -> str:
    cleaned = kind.strip().lower()
    if cleaned not in ARTIFACT_KINDS:
        allowed = ", ".join(ARTIFACT_KINDS)
        raise WorkflowError(f"invalid workflow artifact kind {kind!r}; expected one of: {allowed}")
    return cleaned


def _artifact_path(wf_dir: Path, kind: str) -> Path:
    validated = _validate_kind(kind)
    return wf_dir / f"{validated}.md"


def _snapshots_root(wf_dir: Path) -> Path:
    return wf_dir / "snapshots"


def _sanitize_label(label: str) -> str:
    cleaned = _SLUG_RE.sub("-", label.strip()).strip("-_")
    return cleaned[:32]


def _validate_snapshot_id(snapshot_id: str) -> str:
    cleaned = snapshot_id.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or any(sep in cleaned for sep in ("/", "\\", ":"))
    ):
        raise WorkflowError(f"invalid snapshot_id: {snapshot_id!r}")
    return cleaned


def _collect_addon_tree(root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    if not root.is_dir():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        if path.name.lower().endswith(_SKIP_SUFFIXES):
            continue
        files[rel.as_posix()] = path
    return files


def _read_snapshot_meta(snap_dir: Path) -> dict[str, Any]:
    meta_file = snap_dir / "meta.json"
    if meta_file.is_file():
        try:
            loaded = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
        except (OSError, ValueError):
            pass
    files_dir = snap_dir / "files"
    return {
        "snapshot_id": snap_dir.name,
        "label": "",
        "created_at": "",
        "file_count": len(_collect_addon_tree(files_dir)),
    }


def _list_snapshots(wf_dir: Path) -> list[dict[str, Any]]:
    snaps_root = _snapshots_root(wf_dir)
    if not snaps_root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(snaps_root.iterdir()):
        if entry.is_dir() and (entry / "files").is_dir():
            items.append(_read_snapshot_meta(entry))
    return items


def workflow_status(ws: Workspace, addon: str) -> dict[str, Any]:
    """Returns which workflow artifacts and snapshots exist for an add-on."""
    wf_dir = ws.workflow_dir(addon)
    try:
        ws.addon_dir(addon, must_exist=True)
        addon_exists = True
    except WorkspaceError:
        addon_exists = False

    artifacts: dict[str, dict[str, Any]] = {}
    for kind in ARTIFACT_KINDS:
        path = _artifact_path(wf_dir, kind)
        if path.is_file():
            raw = path.read_text(encoding="utf-8", errors="replace")
            artifacts[kind] = {
                "exists": True,
                "bytes": path.stat().st_size,
                "lines": len(raw.splitlines()),
            }
        else:
            artifacts[kind] = {"exists": False, "bytes": 0, "lines": 0}

    return {
        "addon": addon.strip(),
        "addon_exists": addon_exists,
        "artifacts": artifacts,
        "snapshots": _list_snapshots(wf_dir),
    }


def read_artifact(ws: Workspace, addon: str, kind: str, max_chars: int = 30_000) -> dict[str, Any]:
    """Reads a persisted workflow artifact wrapped as untrusted data."""
    wf_dir = ws.workflow_dir(addon)
    validated_kind = _validate_kind(kind)
    target = _artifact_path(wf_dir, validated_kind)
    if not target.is_file():
        raise WorkflowError(f"workflow artifact {validated_kind!r} not found for add-on {addon!r}")
    text = target.read_text(encoding="utf-8", errors="replace")
    limit = max(_MIN_READ_CHARS, min(max_chars, _MAX_ARTIFACT_READ_CHARS))
    return {
        "addon": addon.strip(),
        "kind": validated_kind,
        "bytes": target.stat().st_size,
        "lines": len(text.splitlines()),
        "truncated": len(text) > limit,
        "content": sanitize_untrusted_block(text[:limit], f"{addon.strip()}/.nvdastudio/{validated_kind}.md"),
    }


def write_artifact(
    ws: Workspace,
    addon: str,
    kind: str,
    content: str,
    *,
    append: bool = False,
) -> dict[str, Any]:
    """Writes or appends a workflow artifact inside `<workspace>/.nvdastudio/<addon>/`."""
    wf_dir = ws.workflow_dir(addon)
    validated_kind = _validate_kind(kind)
    target = _artifact_path(wf_dir, validated_kind)
    ws.ensure()
    wf_dir.mkdir(parents=True, exist_ok=True)

    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    if append and target.is_file():
        existing = target.read_text(encoding="utf-8", errors="replace")
        if existing and not existing.endswith("\n"):
            existing += "\n"
        final_text = existing + normalized
    else:
        final_text = normalized

    if final_text and not final_text.endswith("\n"):
        final_text += "\n"

    target.write_text(final_text, encoding="utf-8", newline="\n")
    return {
        "addon": addon.strip(),
        "kind": validated_kind,
        "appended": bool(append),
        "bytes": target.stat().st_size,
        "lines": len(final_text.splitlines()),
    }


def create_snapshot(ws: Workspace, addon: str, label: str = "") -> dict[str, Any]:
    """Captures a clean point-in-time snapshot of an existing add-on folder."""
    addon_dir = ws.addon_dir(addon, must_exist=True)
    wf_dir = ws.workflow_dir(addon)
    snaps_root = _snapshots_root(wf_dir)
    ws.ensure()
    snaps_root.mkdir(parents=True, exist_ok=True)

    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%d_%H%M%S_%f")
    slug = _sanitize_label(label)
    snapshot_id = f"{stamp}_{slug}" if slug else stamp
    snap_dir = snaps_root / snapshot_id
    while snap_dir.exists():
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
        snapshot_id = f"{stamp}_{slug}" if slug else stamp
        snap_dir = snaps_root / snapshot_id

    files_dir = snap_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    tree = _collect_addon_tree(addon_dir)
    for rel, src_path in tree.items():
        dest_path = files_dir / rel
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest_path)

    meta = {
        "snapshot_id": snapshot_id,
        "label": label.strip(),
        "created_at": now.isoformat(),
        "file_count": len(tree),
    }
    (snap_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "addon": addon.strip(),
        **meta,
    }


def _read_text_or_binary(path: Path) -> tuple[list[str] | None, bytes]:
    raw = path.read_bytes()
    if b"\x00" in raw:
        return None, raw
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, raw
    return decoded.replace("\r\n", "\n").splitlines(keepends=True), raw


def diff_snapshot(
    ws: Workspace,
    addon: str,
    snapshot_id: str = "",
    max_chars: int = 40_000,
) -> dict[str, Any]:
    """Computes a bounded unified diff between a baseline snapshot (or empty) and current add-on files."""
    addon_dir = ws.addon_dir(addon, must_exist=True)
    wf_dir = ws.workflow_dir(addon)
    snaps_root = _snapshots_root(wf_dir).resolve()

    requested = snapshot_id.strip()
    if requested == "empty":
        base_name = "empty"
        base_tree: dict[str, Path] = {}
    elif not requested:
        snaps = _list_snapshots(wf_dir)
        if not snaps:
            base_name = "empty"
            base_tree = {}
        else:
            base_name = str(snaps[-1]["snapshot_id"])
            base_files_dir = (snaps_root / base_name / "files").resolve()
            base_tree = _collect_addon_tree(base_files_dir)
    else:
        valid_id = _validate_snapshot_id(requested)
        snap_dir = (snaps_root / valid_id).resolve()
        if snaps_root not in snap_dir.parents or not (snap_dir / "files").is_dir():
            raise WorkflowError(f"snapshot not found for add-on {addon!r}: {valid_id}")
        base_name = valid_id
        base_tree = _collect_addon_tree(snap_dir / "files")

    curr_tree = _collect_addon_tree(addon_dir)
    all_rels = sorted(set(base_tree) | set(curr_tree))

    added: list[str] = []
    modified: list[str] = []
    deleted: list[str] = []
    diff_chunks: list[str] = []
    insertions = 0
    deletions = 0

    for rel in all_rels:
        old_path = base_tree.get(rel)
        new_path = curr_tree.get(rel)
        if old_path is None and new_path is not None:
            added.append(rel)
            new_lines, _ = _read_text_or_binary(new_path)
            if new_lines is None:
                diff_chunks.append(f"Binary file {rel} added\n")
            else:
                lines = list(difflib.unified_diff([], new_lines, fromfile="/dev/null", tofile=f"b/{rel}", n=3))
                insertions += sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
                diff_chunks.append("".join(lines))
        elif old_path is not None and new_path is None:
            deleted.append(rel)
            old_lines, _ = _read_text_or_binary(old_path)
            if old_lines is None:
                diff_chunks.append(f"Binary file {rel} deleted\n")
            else:
                lines = list(difflib.unified_diff(old_lines, [], fromfile=f"a/{rel}", tofile="/dev/null", n=3))
                deletions += sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
                diff_chunks.append("".join(lines))
        elif old_path is not None and new_path is not None:
            old_lines, old_bytes = _read_text_or_binary(old_path)
            new_lines, new_bytes = _read_text_or_binary(new_path)
            if old_bytes == new_bytes:
                continue
            modified.append(rel)
            if old_lines is None or new_lines is None:
                diff_chunks.append(f"Binary file {rel} differs\n")
            else:
                lines = list(difflib.unified_diff(old_lines, new_lines, fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3))
                insertions += sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
                deletions += sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
                diff_chunks.append("".join(lines))

    raw_diff = "\n".join(chunk.rstrip("\n") for chunk in diff_chunks if chunk).strip()
    limit = max(_MIN_READ_CHARS, min(max_chars, _MAX_ARTIFACT_READ_CHARS))
    truncated = len(raw_diff) > limit
    bounded_diff = raw_diff[:limit] if raw_diff else "(no changes)"
    return {
        "addon": addon.strip(),
        "base": base_name,
        "has_changes": bool(added or modified or deleted),
        "added": added,
        "modified": modified,
        "deleted": deleted,
        "insertions": insertions,
        "deletions": deletions,
        "truncated": truncated,
        "diff": sanitize_untrusted_block(bounded_diff, f"{addon.strip()}/diff:{base_name}"),
    }
