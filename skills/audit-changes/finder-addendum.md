Apply only the supplied raw rules from the reviewed repository and check their path scope.
For each candidate, name the changed location and the hunk or PR claim that causes the problem.
Give the demonstrated consequence and a validation recipe.
For a rule finding, give the exact citation and why its scope covers the changed location.

The diff-first lens may report maintenance cost from added dead code or from work spent on existing dead code.
Use the diff-first lens's claim checks for inaccurate factual claims and for a PR whose problem is unclear.
Return the claim checks and thread comparisons requested by their lenses separately from candidates.
Audit findings cover defects and supported rule violations.
Leave PR-body edits, missing template items, pre-existing defects, and intended behaviour outside the findings.
Raise missing tests or documentation only for a demonstrated defect or a supplied rule.
Raise a tooling issue only when you can name the resulting behaviour.
