"""Offline diagnosis by comparing deterministic one-step candidate functions."""

from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass, field

Point = Hashable
Name = Hashable
Answer = tuple[Hashable, Hashable]
Predict = Callable[[Point], Answer]


@dataclass
class Costs:
    screen: int = 0
    trace_steps: int = 0
    trace_checks: int = 0
    search: int = 0
    reread: int = 0
    hits: int = 0
    new_queries: int = 0

    @property
    def evaluations(self):
        return self.screen + self.trace_checks + self.search + self.reread


@dataclass
class Decision:
    status: str
    remaining: tuple[Name, ...]
    screened: tuple[Name, ...] = ()
    after_trace: tuple[Name, ...] = ()
    costs: Costs = field(default_factory=Costs)
    path: list = field(default_factory=list)


def _agrees(observed, predicted):
    return (observed[0] is None or observed[0] == predicted[0]) and observed[1] == predicted[1]


def select(
    candidates: Mapping[Name, Predict],
    trace: Iterable[tuple[Point, Answer]],
    *,
    anchor: int,
    points: Iterable[Point] = (),
    query: Predict | None = None,
    budget: int = 0,
    trace_first: bool = True,
) -> Decision:
    """Filter on the first mismatch, optionally reuse the trace, then query ties.

    Each point describes a complete pre-state and input. An answer is (output,
    next_state). Only recorded observations may use None for an unseen output.
    The caller provides an index into the trace, never an index into candidates.
    A unique survivor is provisional until independently checked.
    """
    trace = tuple(trace)
    if type(anchor) is not int or not 0 <= anchor < len(trace):
        raise ValueError("anchor must index the supplied trace")
    if type(budget) is not int or budget < 0:
        raise ValueError("budget must be a nonnegative integer")

    known = {}
    for p, obs in trace:
        previous = known.get(p)
        if previous is not None:
            if previous[1] != obs[1] or (
                None not in (previous[0], obs[0]) and previous[0] != obs[0]
            ):
                return Decision("conflict", ())
            if obs[0] is None:
                continue
        known[p] = obs

    names = tuple(candidates)
    result = Decision("pending", names)
    cost = result.costs

    def finish(status):
        result.status = status
        result.remaining = names
        return result

    def filter_row(row):
        p, answer = row
        return tuple(j for j in names if _agrees(answer, candidates[j](p)))

    cost.screen = len(names)
    names = result.screened = filter_row(trace[anchor])
    if trace_first:
        for t, row in enumerate(trace):
            if len(names) <= 1:
                break
            if t != anchor:
                cost.trace_steps += 1
                cost.trace_checks += len(names)
                names = filter_row(row)
    result.after_trace = names

    if len(names) > 1:
        domain = tuple(dict.fromkeys(points))
    while len(names) > 1:
        if not domain:
            return finish("no_query")

        def score(p):
            counts = Counter(candidates[j](p) for j in names).values()
            return max(counts), sum(x * x for x in counts)

        # A stable tie uses the first point in the supplied enumeration.
        cost.search += len(names) * len(domain)
        worst, _, index = min((*score(p), i) for i, p in enumerate(domain))
        if worst == len(names):
            return finish("indistinguishable")
        p = domain[index]
        answer = known.get(p)
        if answer is not None and answer[0] is not None:
            cost.hits += 1
        else:
            if query is None:
                return finish("no_query")
            if cost.new_queries >= budget:
                return finish("budget_exhausted")
            previous = answer
            answer = query(p)
            cost.new_queries += 1
            if answer[0] is None:
                raise ValueError("query must return a complete answer")
            if previous is not None and not _agrees(previous, answer):
                return finish("conflict")
            known[p] = answer
        cost.reread += len(names)
        values = {j: candidates[j](p) for j in names}
        if len(set(values.values())) < 2:
            raise ValueError("candidate functions must be deterministic")
        names = tuple(j for j in names if values[j] == answer)
        result.path.append((p, values, answer, names))
    return finish("unique" if names else "no_match")


def accepts(
    decision: Decision, candidates: Mapping[Name, Predict], checks: Iterable[tuple[Point, Answer]]
) -> bool:
    """Check a provisional selection separately. Reject missing evidence and non-unique outcomes."""
    if decision.status != "unique" or len(decision.remaining) != 1:
        return False
    candidate = candidates[decision.remaining[0]]
    tested = False
    for point, answer in checks:
        if not _agrees(answer, candidate(point)):
            return False
        tested = True
    return tested
