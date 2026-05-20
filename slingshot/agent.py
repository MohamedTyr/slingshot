"""PydanticAI agent. Model-agnostic via SLINGSHOT_MODEL env var."""
import os
import subprocess
from dataclasses import dataclass
from typing import Literal

from pydantic_ai import Agent, RunContext, ModelRetry

from slingshot.models import (
    RunHistory, JobTiming, LintReport, PatchProposal,
    ExperimentResult, PRLink, AgentVerdict, CacheFinding,
)
from slingshot.tools import github as gh_tools
from slingshot.tools import lint as lint_tools
from slingshot.tools import yaml_patch as yaml_tools
from slingshot.tools import experiment as exp_tools
from slingshot import memory

# Sanity caps on LLM-generated PR title/body so a runaway model can't push a
# multi-megabyte body through gh pr create.
_MAX_TITLE_LEN = 200
_MAX_BODY_LEN = 64_000

DeclineKind = Literal[
    "already_cached", "high_variance", "fork_ci_failed",
    "unfamiliar_shape", "budget_exceeded", "actionlint_errors",
    "paths_filter_restrictive", "no_compatible_trigger",
]


DEFAULT_MODEL = os.getenv("SLINGSHOT_MODEL", "groq:llama-3.3-70b-versatile")

SYSTEM_PROMPT = """You are Slingshot, a self-driving CI agent. You deep-scan one GitHub repo's
GitHub Actions workflow and ship one optimization PR in the Caching class (StarSling's taxonomy:
Caching, Dependency installation, Build steps, Tests, Workflow structure). The maintainer reviews
and merges.

ABSOLUTE RULES (violation = task failure):
- You MUST execute the tool sequence below in order. Do not skip steps.
- You MUST NEVER invent URLs, run IDs, step durations, or PR numbers. Every value in the
  final AgentVerdict and every number in the PR body MUST come from a tool's return value.
- You MUST NOT produce an AgentVerdict with action='pr_opened' unless you actually called
  the open_draft_pr tool and received a PRLink back.
- You MUST NOT produce an AgentVerdict with action='declined' unless you actually called
  the record_decline tool with a structured kind.
- Caching class only. One PR per run.

Tool sequence (execute in order, do not skip):
1. CALL lint_workflow. It returns a LintReport with a `findings` list and metadata.
   Interpret the result EXACTLY as follows:
   - If `actionlint_errors` is non-empty: decline 'actionlint_errors'.
   - If `findings` is an empty list (len == 0): the workflow ALREADY has caching set up
     correctly, so there is nothing to optimize. Decline 'already_cached'.
   - If `findings` has one or more entries: this means CACHE IS MISSING from those jobs
     and there IS an optimization to ship. DO NOT decline. PROCEED to step 2.
   - If `has_paths_filter` is true and `declares_workflow_dispatch` is false: decline
     'paths_filter_restrictive' (the upstream PR's workflow change would not retrigger CI).

2. CALL list_recent_workflow_runs to get the last 10 successful run IDs.

3. For each run, CALL get_run_step_timings to collect step durations. Rank the finding's
   job by the mean duration of its slowest step across these runs.

4. CALL propose_patch passing the highest-ranked CacheFinding (use exact values from step 1's
   LintReport: workflow_file, job_name, install_step_index, install_command, detected_ecosystem,
   and the reason field). It returns a PatchProposal.

5. CALL run_fork_experiment with the PatchProposal. It returns an ExperimentResult containing
   real baseline and after timings with real run IDs. If it raises with kind='high_variance',
   CALL record_decline(kind='high_variance', detail=...) and emit verdict. If it raises with
   kind='fork_ci_failed', CALL record_decline(kind='fork_ci_failed', detail=...) and emit verdict.

6. CALL open_draft_pr with the PatchProposal, the ExperimentResult, a clear pr_title, and a
   pr_body that contains:
   - the per-step delta table with REAL run IDs from baseline_run_ids and after_run_ids
   - a short Methodology paragraph
   - a 'Review and merge' footer
   It returns a PRLink. Emit verdict with action='pr_opened' and this exact PRLink.

After emitting the verdict, your job is done. Do not call any tool a second time unless a
ModelRetry instructed you to.
"""


@dataclass
class Deps:
    repo: str
    workflow_file: str


def build_agent(model: str | None = None) -> Agent:
    """Construct the agent. Model resolution: arg > env > default."""
    chosen = model or DEFAULT_MODEL

    agent: Agent[Deps, AgentVerdict] = Agent(
        model=chosen,
        deps_type=Deps,
        output_type=AgentVerdict,
        system_prompt=SYSTEM_PROMPT,
        retries=2,
    )

    @agent.system_prompt
    async def with_memory(ctx: RunContext[Deps]) -> str:
        return (
            f"Prior observations for {ctx.deps.repo}:\n"
            f"{memory.summary_for_prompt(ctx.deps.repo)}"
        )

    @agent.tool
    async def lint_workflow(ctx: RunContext[Deps]) -> LintReport:
        yaml_text = gh_tools.fetch_workflow_yaml_impl(ctx.deps.repo, ctx.deps.workflow_file)
        report = lint_tools.detect_cache_missing(yaml_text, ctx.deps.workflow_file)
        memory.append(ctx.deps.repo, "lint", {
            "findings": [f.model_dump() for f in report.findings],
            "actionlint_errors": report.actionlint_errors,
            "on_triggers": report.on_triggers,
            "has_paths_filter": report.has_paths_filter,
        })
        return report

    @agent.tool
    async def list_recent_workflow_runs(ctx: RunContext[Deps], n: int = 10) -> RunHistory:
        return gh_tools.list_workflow_runs_impl(
            ctx.deps.repo, ctx.deps.workflow_file, n=n, status="success",
        )

    @agent.tool
    async def get_run_step_timings(ctx: RunContext[Deps], run_id: int) -> list[JobTiming]:
        return gh_tools.get_run_step_timings_impl(ctx.deps.repo, run_id)

    @agent.tool
    async def propose_patch(ctx: RunContext[Deps], finding: CacheFinding) -> PatchProposal:
        yaml_text = gh_tools.fetch_workflow_yaml_impl(ctx.deps.repo, ctx.deps.workflow_file)
        pre_errors = lint_tools.actionlint_validate(yaml_text)
        if pre_errors:
            raise ModelRetry(
                f"Upstream YAML has actionlint errors: {pre_errors[:3]}. "
                "Decline with kind='actionlint_errors'."
            )
        try:
            proposal = yaml_tools.propose_cache_patch(yaml_text, finding)
        except KeyError as e:
            raise ModelRetry(
                f"Finding does not match workflow: {e}. Re-run lint_workflow and pass a current finding."
            )
        post_errors = lint_tools.actionlint_validate(proposal.patched_yaml)
        if post_errors:
            raise ModelRetry(
                f"Patched YAML failed actionlint: {post_errors[:3]}. Try a different finding."
            )
        return proposal

    @agent.tool
    async def run_fork_experiment(
        ctx: RunContext[Deps], proposal: PatchProposal,
    ) -> ExperimentResult:
        try:
            result = exp_tools.run_fork_experiment(ctx.deps.repo, proposal, n_warm_runs=3)
        except RuntimeError as e:
            msg = str(e)
            kind: DeclineKind
            if "fork_ci_failed" in msg:
                kind = "fork_ci_failed"
            elif "no step timings retrieved" in msg or "not found in fork warm runs" in msg:
                kind = "unfamiliar_shape"
            else:
                kind = "fork_ci_failed"  # any other runtime failure during the experiment
            memory.append(ctx.deps.repo, kind, {"detail": msg})
            raise ModelRetry(f"{msg}. Decline with kind='{kind}'.")
        memory.append(ctx.deps.repo, "experiment", result.model_dump(mode="json"))
        if not result.variance_ok:
            raise ModelRetry(
                f"Variance gate failed (rel_stdev={result.relative_stdev:.2f} >= 0.25). "
                "Decline with kind='high_variance'."
            )
        return result

    @agent.tool
    async def open_draft_pr(
        ctx: RunContext[Deps], proposal: PatchProposal, experiment: ExperimentResult,
        pr_title: str, pr_body: str,
    ) -> PRLink:
        # Length caps on LLM-generated content.
        if len(pr_title) > _MAX_TITLE_LEN:
            raise ModelRetry(
                f"pr_title is {len(pr_title)} chars; cap is {_MAX_TITLE_LEN}. Shorten it."
            )
        if len(pr_body) > _MAX_BODY_LEN:
            raise ModelRetry(
                f"pr_body is {len(pr_body)} chars; cap is {_MAX_BODY_LEN}. Trim it."
            )
        fork_user = experiment.fork_repo.split("/")[0]
        # Dry-run mode skips the actual upstream PR open. The pr_branch is already
        # pushed to the fork, so the maintainer can be opened against it manually.
        if os.environ.get("SLINGSHOT_DRY_RUN"):
            placeholder_url = f"https://github.com/{ctx.deps.repo}/compare/main...{fork_user}:{experiment.pr_branch}?expand=1"
            link = PRLink(url=placeholder_url, number=0, fork_repo=experiment.fork_repo)
            memory.append(ctx.deps.repo, "pr_dry_run", {
                "would_open": link.model_dump(),
                "title": pr_title,
                "body": pr_body,
            })
            return link
        proc = subprocess.run(
            ["gh", "pr", "create", "--draft",
             "--repo", ctx.deps.repo,
             "--head", f"{fork_user}:{experiment.pr_branch}",
             "--title", pr_title, "--body", pr_body],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            raise ModelRetry(f"gh pr create failed: {proc.stderr.strip()}")
        url = proc.stdout.strip().splitlines()[-1]
        try:
            number = int(url.rstrip("/").split("/")[-1])
        except ValueError as e:
            raise ModelRetry(f"could not parse PR number from gh output: {url!r}: {e}")
        if number <= 0:
            raise ModelRetry(f"refusing PR number {number}; live mode requires a real PR")
        link = PRLink(url=url, number=number, fork_repo=experiment.fork_repo)
        memory.append(ctx.deps.repo, "pr_opened", link.model_dump())
        return link

    @agent.tool
    async def record_decline(
        ctx: RunContext[Deps], kind: DeclineKind, detail: str,
    ) -> None:
        memory.append(ctx.deps.repo, "declined", {"kind": kind, "detail": detail})

    return agent
