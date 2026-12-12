# SuperAgent RTS for OpenRA

[中文介绍](README.zh-CN.md) · [Reproduce the experiments](REPRODUCE.md) · [Chinese demo](https://github.com/fuxiaoji/superagent-rts-openra/releases/tag/v0.1.0)

SuperAgent RTS is a research framework for asynchronous multi-agent command in real-time strategy games. In a native OpenRA Red Alert match, the game keeps running at 25 ticks per second while language models deliberate. Strategy sets priorities and directives, logistics handles economy and production, and tactics directs units. Each role runs an installed program that can keep issuing legal actions between model calls.

## How it works

```mermaid
flowchart LR
    G[OpenRA running clock] --> O[Role observations]
    O --> P[Installed role programs]
    P -->|legal game actions| G
    O --> W[Wake policy]
    W --> Q[Pending role reviews]
    Q --> S[Call budget and worker slots]
    S --> L[Asynchronous model inference]
    L --> M[Typed interpretation memo]
    L --> C[Commit gate]
    M -->|exact request match| C
    C -->|accepted| P
    C -->|stale or incompatible| R[Wait or requery]
    R --> Q
```

- **Wake policies.** Fixed-time wake polls roles on a schedule. Event wake reacts to observable changes such as enemy contact or production completion. Model-programmed wake lets an installed role program express when the next consultation would be useful.
- **Continuous execution.** The controller submits requests to inference workers and polls for completed replies while installed programs keep running. Each returning action is evaluated against the receiving role's current directive, authority, and available execution window.
- **Sharing across roles.** An exact semantic request can reuse a typed interpretation from another role. The recipient still checks whether its derived action can commit. An interpretation can remain useful to a teammate after the original caller's action is rejected.
- **Consultation under a call budget.** The experiments compare policies that estimate which requests can change timely physical outcomes. The marginal comparison credits only additional completions over continuing the already-installed plan, with travel and required dwell included in the task deadline.

## What the experiments measure

| Study | Result |
| --- | --- |
| Three wake policies, 24 paired starts each | Model-programmed wake averaged 48.4 calls per full game, versus 60.0 for fixed-time and 59.2 for event wake. The corresponding win counts were 6, 4, and 3. |
| Team-shared versus role-local memo | 111 versus 105 timely holds out of 128 goals per arm, with 62 dispatched calls per arm. The 32 paired templates had 7 wins, 1 loss, and 24 ties for sharing, with two-sided exact sign-test p = 0.0703. |
| One remaining call, 24 paired tasks | Allocation by marginal value produced 44 timely holds versus 35 for the comparator that credited total expected completions. |
| Two-call native benchmark | One-step rollout and budget reservation yielded 60 and 59 timely holds out of 64 goals per arm. |

The hold benchmarks score whether units reach their target and stay for the required duration. Full-match win counts measure a different outcome. See [the archived native audit](consultation/README.md) and [paired rows](consultation/paired-differences.csv).

## Start here

From a clone with Python 3.10 or later:

```shell
cd consultation
python -B verify_cache_scope.py
python -B verify_native.py
```

These commands read archived receipts and native traces offline. [Reproduction instructions](REPRODUCE.md) cover additional scorers and the pinned engine setup for collecting new runs.

| Path | Contents |
| --- | --- |
| [`native-project/`](native-project/) | OpenRA bridge, resident role programs, asynchronous inference pool, engine locks and patches |
| [`consultation/`](consultation/) | Cache-scope audit, scheduling simulation, paired native benchmarks and checkers |
| [`research/`](research/) | Experiment runners and offline scorers |
| [`live-llm/`](live-llm/), [`multi-model/`](multi-model/), [`artifacts/`](artifacts/) | Archived model receipts, experiment registrations, native traces and included replays |
| [`demo/`](demo/) | Chinese subtitles. The 9:58 video is attached to the [release](https://github.com/fuxiaoji/superagent-rts-openra/releases/tag/v0.1.0). |

[Third-party notices](docs/third-party.md)
