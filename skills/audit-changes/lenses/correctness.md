Inspect the introduced behaviour, its callers and callees, the invariants it relies on, repository history when it helps, and any reachable security consequence.
Check behavioural rules that the compliance lanes cannot settle by reading.
For example, verify that a regression test fails on the base or that an algorithm meets its contract.

For each affected code path, state what the base did and whether the head preserves it.
Include paths the pull request body leaves unmentioned.
Report the comparisons separately from candidates, and record any path you could not compare as a coverage gap.
Raise an unexplained difference as a correctness candidate with the input or state that exposes it.
