"""Pydantic models for all tool I/O. The agent never sees a raw dict."""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel


class StepTiming(BaseModel):
    name: str
    started_at: datetime
    completed_at: datetime
    duration_s: float


class JobTiming(BaseModel):
    job_id: int
    job_name: str
    run_id: int
    steps: list[StepTiming]


class RunSummary(BaseModel):
    run_id: int
    workflow_file: str
    head_sha: str
    started_at: datetime
    completed_at: datetime
    # GitHub returns many values here ('success', 'failure', 'cancelled',
    # 'skipped', 'in_progress', 'queued', 'waiting', 'timed_out', 'neutral',
    # 'action_required', 'stale', etc.). We accept any string and let
    # consumers compare against 'success' for the success path.
    conclusion: str | None


class RunHistory(BaseModel):
    repo: str
    workflow_file: str
    runs: list[RunSummary]


class CacheFinding(BaseModel):
    workflow_file: str
    job_name: str
    install_step_index: int
    install_command: str
    detected_ecosystem: Literal["npm", "pnpm", "yarn"]
    bottleneck_mean_s: float | None = None
    reason: str


class LintReport(BaseModel):
    workflow_file: str
    findings: list[CacheFinding]
    actionlint_errors: list[str]
    on_triggers: list[str]
    has_paths_filter: bool
    declares_workflow_dispatch: bool


class PatchProposal(BaseModel):
    workflow_file: str
    job_name: str
    patched_yaml: str
    experiment_yaml: str
    diff: str
    inserted_step: dict


class ExperimentResult(BaseModel):
    fork_repo: str
    experiment_branch: str
    pr_branch: str
    push_sha: str
    bottleneck_step_name: str
    bottleneck_job_name: str
    baseline_mean_s: float
    baseline_run_ids: list[int]
    after_median_s: float
    after_run_ids: list[int]
    cold_cache_run_id: int
    speedup_factor: float
    variance_ok: bool
    relative_stdev: float


class DeclineReason(BaseModel):
    kind: Literal[
        "already_cached", "high_variance", "fork_ci_failed",
        "unfamiliar_shape", "budget_exceeded", "actionlint_errors",
        "paths_filter_restrictive", "no_compatible_trigger",
    ]
    detail: str


class PRLink(BaseModel):
    url: str
    number: int
    fork_repo: str


class AgentVerdict(BaseModel):
    action: Literal["pr_opened", "declined"]
    pr_link: PRLink | None = None
    decline: DeclineReason | None = None
    summary: str
