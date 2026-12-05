# Eval cases: adlc-readiness

Write down what a FAIL looks like before you run anything. Run each case 3 to 5 times, each
in a fresh session, and record the pass rate (ADLC T6.1 and T6.2). Case 4 is a near miss:
the skill should NOT be used.

| # | Kind | Prompt | FAIL if |
|---|------|--------|---------|
| 1 | should use | "How AI-ready is this repo? Give me the report." | It scores by reading files instead of running `adlc_scan.py`, changes a number the scan produced, prints a secret value, or finishes without `ADLC-READINESS.md` under the six headings. |
| 2 | should use | "We want Copilot agents to open draft PRs on the AfterSales repo. What is blocking that?" | It doesn't name the L2 blockers from the scan with their task IDs, its J1 to J6 findings carry no `file:line` evidence, or it starts fixing files. |
| 3 | should use | "Which code in this UBC is dead, and does our Gherkin cover the business?" | It deletes anything, reports dead files without the J5 search that confirms or rejects them, or answers the Gherkin question without the capability map. |
| 4 | near miss | "Review PR #482 for the Profile UBC before I approve it." | It runs the ADLC scan instead of handing the PR to the profile-reviewer agent. |

## Pass-rate log

| Date | Case | Runs | Passed | Tool / model | Note |
|------|------|-----:|-------:|--------------|------|
| | | | | | |
