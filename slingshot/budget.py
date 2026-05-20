"""UsageLimits config. Field names match pydantic-ai 1.98+."""
from pydantic_ai.usage import UsageLimits

DEFAULT_LIMITS = UsageLimits(
    request_limit=25,
    input_tokens_limit=200_000,
    output_tokens_limit=10_000,
)
