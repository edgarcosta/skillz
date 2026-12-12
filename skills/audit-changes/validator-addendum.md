Assign severity independently from the demonstrated consequence.
High means a demonstrated wrong answer or crash on supported input.
Medium means reachable incorrect behaviour with bounded impact, such as lost developer diagnostics.
Low means correct but misleading, fragile, or burdensome to maintain.
Apply the same scale to rule findings using the consequence you verified.

For a rule finding, reread the supplied raw repository rule and check its path scope at the changed location.
Reject citations to personal or global rules, unsupplied files, or rules outside their path scope.
Reject requests to edit the PR body or fill missing template items.
For an unclear-problem candidate, reread the supplied PR body and confirm at low severity only if it leaves the problem unclear.
For a factual claim, verify it against code, scripts for the build or release, or command output.
Reject a contradiction supported only by another claim.
For release notes, verify the build and startup paths that users of the last release actually reach.

For added dead code, compare the move evidence and the base to verify that the change adds the code.
Check that the added code is inactive across supported configurations.
Public API and documented support count as use.
Give maintenance cost low severity, including effort spent preserving or rewriting existing dead code.
Reject requests to delete code the change did not add.
Check whether a supported option performs the work it promises.
Rate unfinished implementation at low severity and assign any demonstrated incorrect behaviour its own consequence.

For a math finding, verify the domain and the source or derivation.
Check the witness or proof sketch, the expected result, and what the change caused.
