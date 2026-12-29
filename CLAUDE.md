# CLAUDE.md — instructions for Claude Code sessions

Permanent project instructions. The same rules are in `AGENTS.md` for other agents;
keep the two files in sync.

## Before any Auto-ID work

Read, in this order:

1. `docs/auto_id/SPEC_V1_2.md`: governing scientific contract (D-078; SPEC v1.1 as amended, with
   `docs/auto_id/SPEC_V1_1.md` as the archived normative predecessor)
2. `docs/auto_id/ROADMAP.md`: execution order and git protocol
3. `docs/auto_id/STATUS.json`: current stage, mini-step and status
4. `docs/auto_id/DECISIONS.md`: accepted decisions (append-only)
5. the latest entry in `docs/auto_id/CHANGELOG.md`
6. the relevant accepted entries in `docs/auto_id/EVIDENCE.md`

Precedence when documents disagree: SPEC > DECISIONS > ROADMAP > STATUS > accepted
EVIDENCE > older roadmap/design/history documents (`docs/auto_id/README.md`).

## Application development and research workflow — owner-approved policy

The priority is a useful working Windows scientific application, not reports or CI
maintenance. For ordinary application and research development outside governed
Auto-ID, the following rules take precedence over the mini-step granularity below.
The scientific contract, accepted evidence, registration, gates, and HUMAN
authorisation requirements remain unchanged.

- Assign one substantial, coherent functional block at a time: a complete user
  workflow combining calculation logic, GUI, diagnostics, persistence and export
  where relevant. Do not split connected work into micro-tasks or intermediate
  approval checkpoints.
- Reuse existing services and validated assets. Complete connected implementation
  and fix directly related defects within the allowed scope without asking for
  approval of routine technical decisions. No unrelated refactoring or scope creep.
- One coding agent, one working branch/tree, one integrated deliverable. Report
  and STOP after the block; do not self-ACCEPT or start an unrelated next block.
- Run only directly affected local tests, with a total budget of 300 seconds per
  assignment, one process and one BLAS thread. Report incomplete checks as
  NOT_RUN/INTERRUPTED; never weaken assertions, invent passes or delete coverage.
  A longer check requires a concrete reason and separate owner approval.
- No additional full regressions, serial repeats, stress runs, control tags, or
  CI-maintenance tasks without a demonstrated need and owner agreement. Do not
  wait for GitHub Actions to finish before reporting implementation or continuing
  authorised development. Existing automatic CI may run normally.
- Use a bounded Windows smoke check when relevant to the changed launcher, GUI
  or Windows-specific functionality and available. Do not repeat unchanged
  scenarios merely to produce another report.
- Preserve scientific limitations: M8 GATE NOT_MET, D-077
  NO_GLOBAL_PARAMETER_VALUE, Production Auto-ID BLOCKED. No solver/Abaqus run,
  real LM/Auto-ID identification, material release, PR creation, merge to main,
  scientific decision changes, or destructive Git operations without the
  required owner authorisation. Original experimental and FE data stay read-only.
- Check Git state and the actual owning code before editing. Commit and push
  normally to the authorised working branch. Deliver the implemented user
  workflow, targeted test results, changed files, SHA and remaining limitations.
  Do not change governed Auto-ID ROADMAP, STATUS, DECISIONS or frozen evidence
  as part of ordinary application development.

The completion criterion is a usable feature, not another verification stage.
Governed Auto-ID work still follows its own SPEC/DECISIONS/ROADMAP and the
supervised-stage-batch rules below.

## Work rules

- **Default: one mini-step at a time**, the one named in STATUS/ROADMAP.
- **Exception: a supervised stage batch.** When the SUPERVISOR explicitly authorises
  a coherent batch of named mini-steps within one roadmap stage, the worker may
  implement all of them without stopping between them. In such a batch:
  - roadmap order is still preserved;
  - each mini-step moves only `TODO → IN_PROGRESS → REVIEW_READY`;
  - the worker never self-ACCEPTs a mini-step or the stage;
  - no future stage may be started;
  - the HUMAN gates for Abaqus, destructive git and merges to `main` are unchanged;
  - the stage PR is created only after the whole authorised batch is `REVIEW_READY`;
  - the worker then STOPS for SUPERVISOR review.

  This changes execution granularity only; no scientific rule is relaxed.
- Never skip roadmap order. Never invent the next stage.
- Do not reopen global architecture audits unless a specific blocker demands it.
- Small, coherent diffs. No unrelated refactor or opportunistic cleanup.
- A behaviour change requires a reproducing test.
- No Abaqus run without an explicit HUMAN gate.
- No force push. No destructive git (reset --hard, clean, branch deletion, history
  rewrite). No direct push to `main`.
- No new `install_*` monkeypatch layers for Auto-ID. Scientific logic lives in
  reusable services that the CLI and GUI both call. The GUI comes last.
- Do not modify protected scientific/reference data (for example
  `docs/registrations/*.json`, `docs/baseline/`, frozen evidence) unless explicitly
  authorised.
- Never commit ODB/UNV/UFF files, solver scratch, caches or user data.
- Update ROADMAP, STATUS.json and CHANGELOG in the same mini-step commit.
- Commit message form: `auto-id(M<n>.<k>): <summary>` (docs-only: `docs(auto-id): ...`).
- Push the mini-step's `auto-id/*` branch before reporting.
- STOP after the report. Wait for SUPERVISOR ACCEPT / REWORK / ESCALATE.

## Status rule

- A worker may move: `TODO → IN_PROGRESS → REVIEW_READY`.
- Only explicit SUPERVISOR/HUMAN acceptance may move: `REVIEW_READY → ACCEPTED`.
- If the supervisor requests a correction: `REVIEW_READY → REWORK`.
- Never mark a future stage ACCEPTED. Never pre-fill pending scientific results.

## Branches and merges

- Stage branches: `auto-id/m0` … `auto-id/m8`. The freeze branch is `auto-id/v1.1-roadmap`.
- At stage end: all mini-steps ACCEPTED, gate tests pass, PR to `main` prepared, STOP.
- Never merge a stage PR without explicit HUMAN authorisation. After a merge, record
  the `main` merge SHA in STATUS.json and CHANGELOG.md before starting the next stage.

## Codebase orientation

- Entry point `src/main.py` builds the app from an ordered chain of `install_*`
  layers. The base definition of a function is often not its final owner. Check the
  chain (and `src/runtime_contracts.py`) before editing comparator behaviour.
- Domain contracts: `src/domain/`. Services: `src/services/`. Tests: `tests/`
  (`python -m unittest discover -s tests -v`).
