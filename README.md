# UK homecare signal engine

[![Homecare news](https://github.com/masonrobertg-web/homecare-signal-engine/actions/workflows/news.yml/badge.svg)](https://github.com/masonrobertg-web/homecare-signal-engine/actions/workflows/news.yml)

What changed in UK homecare since the previous scan? This repository runs the **provider news** component of an independent prospecting project. A headline is a reason to investigate, not a qualified sales lead.

[Inspect a run](https://github.com/masonrobertg-web/homecare-signal-engine/actions/workflows/news.yml) · [Read the scanner](scanner.py) · [Check the tests](test_scanner.py) · [Workflow](.github/workflows/news.yml)

```mermaid
flowchart LR
    A[UK news RSS] --> B[Validate dates and titles]
    B --> C[Compare headline fingerprints]
    C --> D[Replay the same batch]
    D -->|No new reviews| E[Save rolling state]
    D -->|Mismatch| F[Fail without saving]
```

## What a run proves

Weekdays at **06:17 UTC** is the requested GitHub Actions schedule, not a delivery guarantee. Manual runs use the same code. Open a run summary to check coverage, cache restoration and replay independently of the green tick.

| Condition | Decision |
| --- | --- |
| No cache or cache evicted | Establish a baseline. Do not interpret the backlog as new events. |
| Same headline with different spacing or case | Suppress the repeat within the publication window. |
| Different headlines about one transaction | Keep separate until a reviewer confirms the event and operator. |
| Valid RSS with no items | Quiet, not a network failure. All quiet is a successful check, not evidence of no events. |
| Transport error, timeout or 5xx | Retry that feed once after ten seconds. Defer 429 until a future run. |
| Stale, invalid or unavailable feeds | Warn if coverage is partial. Retain usable items, never future dates. |
| Fewer than half usable, or no eligible items unless all quiet | Fail without updating state. A usable feed is quiet or supplies eligible items. |
| Invalid cache or failed replay | Stop immediately without saving. |

**Example decision:** a branch opening and a transfer of registration can look similar. Check the original announcement, service address, previous operator and effective date before attributing expansion. The monitor does not make this judgement.

## Reproduce locally

Python 3.9+ and `/usr/bin/curl` on macOS or Linux. No pip dependencies. Unit tests need neither credentials nor network access.

```sh
python3 -B -m unittest -v
# Example configuration only. Use a dedicated working directory.
export FEED_CONFIG=$(printf '%s' '["UK domiciliary care"]' | openssl base64 -A)
export STATE_KEY=$(openssl rand -hex 32)
python3 -IB scanner.py --review
```

Keep the same key for subsequent runs. A local `--review` run outside CI writes newly seen titles to `.state/review.json`. Treat them as unverified text. The hosted job does not export the titles. It only caches keyed headline fingerprints and publication dates. The cache is not confidential storage; its signature detects modification, not rollback or eviction. Rotating the key requires a fresh cache namespace.

## Boundaries

The live search terms are passed via an Actions secret, not committed. Base64 is transport encoding, not protection. Google News receives the search terms. Ranked RSS coverage is incomplete; dates use UTC and the rolling window is inclusive, from today back 90 days. Identical titles can refer to different events. The workflow does not refresh a website, approve accounts, infer purchasing intent or send outreach.
