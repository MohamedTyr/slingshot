# Slingshot

A four-day study of [StarSling](https://starsling.dev)'s self-driving CI pattern.

**What it did:** Opened a draft PR adding install caching to job `test`, measured 38.31x speedup on step `Run npm install`.

**Which repo:** [`sindresorhus/cli-spinners`](https://github.com/sindresorhus/cli-spinners)

**How it decided:** Ranked steps by mean duration across the last 10 successful runs, checked the job for any `actions/cache` or `setup-*` with `cache:`, patched on a fork branch with `workflow_dispatch:` injection, and measured the warm-run median (cold-cache run discarded) vs the baseline. Timings measured in a local container, not on GH-hosted ubuntu-latest. Speedup ratio is representative; absolute seconds reflect the host network.

The PR is linked below. The maintainer reviews and merges. Methodology, limitations,
and decline log are all generated from real data, no hand-written prose.

## The PR

[https://github.com/sindresorhus/cli-spinners/compare/main...MohamedTyr:slingshot/cache-3ed5c9e4?expand=1](https://github.com/sindresorhus/cli-spinners/compare/main...MohamedTyr:slingshot/cache-3ed5c9e4?expand=1)

## Eval suite

**3/3 passing.** Detection AND decline cases graded the same.

| Fixture | Expected | Actual | Pass |
| --- | --- | --- | --- |
| 01_npm_no_cache.yml | finding | finding | yes |
| 02_pnpm_no_cache.yml | finding | finding | yes |
| 03_already_cached.yml | decline | decline | yes |

## Limitations

- **Single-step measurement.** Total wall-clock may shift if other steps depend on the cached output.
- **`workflow_dispatch:` injection for measurement.** The fork's experiment branch adds a `workflow_dispatch:` trigger to deterministically run the workflow N times. The PR opened upstream contains only the cache change.
- **Variance gate at 25%.** If the after-runs' relative standard deviation exceeds 25% of the mean, Slingshot declines rather than shipping a noisy claim.
- **Caching class only.** Slingshot does not optimize Dependency installation, Build steps, Tests, or Workflow structure (StarSling's four other classes).

## Decline log

(no declines recorded)
