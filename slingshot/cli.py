"""Typer CLI: run (agent loop), show (memory)."""
import asyncio
import os

import typer

from slingshot.agent import DEFAULT_MODEL, build_agent, Deps
from slingshot.budget import DEFAULT_LIMITS
from slingshot import memory

app = typer.Typer(no_args_is_help=True, add_completion=False)


# Map a PydanticAI provider prefix to the env var that authenticates it.
# Used only to produce an actionable error before the agent constructs a client.
_PROVIDER_ENV_VAR = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "groq": "GROQ_API_KEY",
    "google-gla": "GEMINI_API_KEY",
    "google-vertex": "GOOGLE_APPLICATION_CREDENTIALS",
    "gemini": "GEMINI_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "cohere": "COHERE_API_KEY",
}


def _check_model_credentials(model: str) -> None:
    """Fail fast with an actionable message if the chosen model has no API key set."""
    if ":" not in model:
        return  # unknown shape: let the agent layer raise its native error
    provider = model.split(":", 1)[0]
    env_var = _PROVIDER_ENV_VAR.get(provider)
    if env_var is None:
        return  # unknown provider: let the agent layer raise its native error
    if os.environ.get(env_var):
        return
    typer.echo(
        f"Error: model '{model}' requires {env_var}, but it is not set.\n"
        f"Set {env_var}, or override the model with "
        f"SLINGSHOT_MODEL=<provider:model> (e.g. openai:gpt-4o, groq:llama-3.3-70b-versatile).",
        err=True,
    )
    raise typer.Exit(code=1)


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
    chosen_model = model or DEFAULT_MODEL
    _check_model_credentials(chosen_model)
    agent = build_agent(chosen_model)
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


if __name__ == "__main__":
    app()
