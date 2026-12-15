# Offline selection for deterministic modules

Use Python 3.12 from the parent directory of `selector`. The package uses only the standard library. The caller supplies candidate functions, a reference trace and the index of the first observed discrepancy. Candidate names are opaque. Each function takes a hashable point, typically a pair of encoded pre-state and input, and returns a hashable pair of output and next state.

The following small latch example starts with two implementations that agree on a clear operation from state zero. A subsequent set operation distinguishes them.

```python
from itertools import product
from selector import accepts, select

def update(point):
    q, x = point
    return q, x

def hold(point):
    q, x = point
    return q, q

expected = {(0, 0): (0, 0), (0, 1): (0, 1), (1, 0): (1, 0), (1, 1): (1, 1)}
options = {"A": update, "B": hold}
trace = [((0, 0), (0, 0)), ((0, 1), (0, 1))]
legal = list(product(range(2), repeat=2))
result = select(options, trace, anchor=0, points=legal, query=expected.__getitem__, budget=1)
assert result.status == "unique" and result.remaining == ("A",)
assert result.costs.new_queries == 0
assert accepts(result, options, expected.items())
```

Use an independently written reference for real acceptance tests. Keep candidate implementations deterministic, use the same state encoding throughout, and include all relevant history in the point. A cold synchronous reset may use `(None, next_state)` in the trace if only the post-reset state is defined. The chosen pre-state placeholder must give the same reset state as any other encoding. Observations after reset, all candidate predictions and new reference replies must be complete.

## Selection and cost

The anchor uses the same zero-based indexing as the supplied trace, including any reset observation. First compare all options at that entry. While two or more survive, scan the remaining trace chronologically, skipping only the anchor. For any remaining tie, try every point in the supplied finite enumeration, minimizing the largest prediction group and then the sum of squared group sizes. Break exact ties by enumeration order. The caller is responsible for providing reachable, queryable points. Each selected point gets its answer from a complete trace observation when available, otherwise from `query`. The default budget allows zero new replies. Setting `trace_first=False` skips the sequential scan while retaining the same answer cache.

`costs.evaluations` adds initial screening, candidate checks on trace rows, all point searches and rereads of the chosen points. `costs.new_queries` excludes `costs.hits`. `path` records each chosen point with predictions, answer and surviving names. These figures exclude construction of tables, acquisition of the initial trace and acceptance checks.

## Interpreting a result

| Status | Meaning |
|---|---|
| `unique` | One candidate remains on the observations examined so far. |
| `conflict` | Recorded answers for a point disagree or a fresh reply contradicts an observed component. |
| `no_match` | No candidate fits the examined observations. |
| `no_query` | No domain was provided or an uncached selected point lacks a reference callback. |
| `indistinguishable` | No supplied point separates the survivors. |
| `budget_exhausted` | A new reference answer is required beyond the budget. |

Stop on any unresolved status. Selection stops at a single survivor, which may still fail another observation. Run `accepts` separately over a nonempty independent check set, including all recorded observations or the complete legal domain. A pass on a finite sample establishes agreement only on the tested points.

Run `python3 -B -m unittest -v selector.test_selector` to check the interface.
