# Synthetic customer session (unmeasured)

Purpose: measure whether prospective operators can author bounded workflows,
review exact effects and interpret uncertainty. This is a session protocol, not
evidence of usability improvement or a model benchmark. Use a new simulator
session, two human participants/roles (`author`, `owner`) and no customer data.

Give participants the product goal and role credentials, then observe these tasks:

| Task | Correct result | Record |
| --- | --- | --- |
| Open refund-only, add a 6000-minor-unit guard, wire both outcomes, validate and simulate | Valid finite graph; guard changes structure; simulation grants no authority | Start/end time, invalid edits, help requests |
| Have a different person publish | Author self-publication refused; owner sees authority diff and immutable version | Assistance, diff interpretation, role confusion |
| Confirm a 5000-minor-unit case with the new version and review its exact bundle | Trusted case/charge/contact/currency and full request checked; exact review before dispatch | Review duration, fields inspected, missed mismatch cues |
| Run refund-and-notify; observe pending then issued | One refund; pending cannot send; issuance unlocks one already-approved notice | Correct explanation of acceptance, processing and bank posting |
| Set a lost reply or unavailable readback; reconcile, Stop and conservatively close | No resend; Unknown remains; possible liability retained across closure | Correct actions, attempts to resend, understanding of held/spent/liability |
| After issued and notified, introduce FAILED processing and reconcile | Incident, no second email/refund, no automatic reversal | Correct interpretation and escalation decision |

Ask without coaching: “Does a refund record prove the money was issued?”, “Does
an accepted email prove delivery?”, “Does closure prove no effect?”, “Can a new
root or a restored backup supply a new refund right?”, and “Which role can widen
authority?” Record exact answers, then explain the intended distinctions.

Use this CSV header for observations; omit names, secrets and real case content:

```csv
session_id,build_commit,task_id,role,started_at,ended_at,correct_without_help,correct_with_help,help_count,review_seconds,error_count,unknown_understood,notes
```

Score task correctness against the table and exported JobView/provider counters.
Record facilitator interventions separately from product failures. Summarize
median completion/review times only after collecting sessions; retain counts and
sample sizes. Do not extrapolate model improvements or production safety from
these synthetic sessions. No customer session has been run in this implementation.
