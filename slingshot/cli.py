"""Typer CLI: run (agent loop), show (memory), report (regenerate README)."""
import asyncio
import os
import typer

from slingshot.agent import build_agent, Deps
from slingshot.budget import DEFAULT_LIMITS
from slingshot import memory, render

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.command()
def run(
    repo: str = typer.Argument(..., help="owner/repo"),
    workflow: str = typer.Option(
        ..., "--workflow", "-w",
        help="path under .github/workflows, e.g. ci.yml",
    ),
    model: str | None = typer.Option(
        None, "--model", "-m",
        help="override SLINGSHOT_MODEL env var (e.g. openai:gpt-4o, groq:llama-3.1-8b-instant)",
    ),
) -> None:
    """Deep-scan REPO's WORKFLOW and ship one Caching-class PR (or decline)."""
    if model:
        os.environ["SLINGSHOT_MODEL"] = model
    agent = build_agent(model)
    deps = Deps(repo=repo, workflow_file=f".github/workflows/{workflow}")

    async def _go():
        result = await agent.run(
            f"Deep-scan {repo}'s workflow {deps.workflow_file} and ship one "
            "Caching-class optimization PR for the maintainer to review and merge, "
            "or decline cleanly with a structured reason.",
            deps=deps, usage_limits=DEFAULT_LIMITS,
        )
        verdict = result.output
        usage = result.usage
        typer.echo("---")
        typer.echo(f"Action: {verdict.action}")
        if verdict.pr_link:
            typer.echo(f"PR: {verdict.pr_link.url}")
        if verdict.decline:
            typer.echo(f"Declined: {verdict.decline.kind}: {verdict.decline.detail}")
        total = usage.input_tokens + usage.output_tokens
        typer.echo(f"Tokens: input={usage.input_tokens} output={usage.output_tokens} total={total} requests={usage.requests}")
        memory.append(repo, "run_complete", {
            "action": verdict.action,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "total_tokens": total,
            "requests": usage.requests,
        })

    asyncio.run(_go())


@app.command()
def show(repo: str = typer.Argument(..., help="owner/repo")) -> None:
    """Print the memory file for a repo."""
    typer.echo(memory.summary_for_prompt(repo))


@app.command()
def report() -> None:
    """Regenerate the README from real data in repros/ and evals/results.json."""
    render.write_readme()
    typer.echo("README.md regenerated.")


if __name__ == "__main__":
    app()
