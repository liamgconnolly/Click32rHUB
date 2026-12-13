# Lessons (Click32rHUB)

Project lessons. Each line is a rule plus the failure that produced it. Seeded from the project-neutral list below.

## This project
- (none yet)

## Decisions and approval
- Anything that changes what is trained, scored or counted is a big change. A quiet filter on the evaluation
  set once turned "all pass" into a claim about half the design.
- Report counts as n of ALL parts, and check the run's actual config before saying what a run did.
- Approve at round level (problem, hypothesis, knobs), not per job; then run back to back.
- A relayed approval with the owner's message attached is the go. Asking for a second typed approval once left
  an approved round waiting overnight.
- Do not abandon a line of work on reasoning alone. Run it, and if nothing helps, audit grading, saved data and
  simulation consistency before concluding.
- No objective terms or filters tailored to one target pattern; fix the general method or find a new one.
- Flag silently introduced algorithm or structural changes from threads and sub-agents; record-keeping is exempt.

## Threads, context and roles
- One-off threads are noise for the owner. Standing leads plus sub-agents scale better.
- Leads drift into each other's jobs and act on stale copies of each other's state. Write "never does" beside
  "owns", and take job state only from the lead that polls.
- Keep STATE.md small and rewritten; put history in LOG.md. Restart on a context threshold the lead reports
  itself, never early.
- Keep thread ids in exactly one file. Messaging an old id reopens it and creates a duplicate lead.
- Never run two pollers. Do not double-submit when an approval arrives late.
- A sub-agent sees only its brief: put every rule the task touches in it.
- Keep big outputs out of lead context; sub-agents return 20 lines.

## Review
- Cheaper-model rounds until dry (at least 2), then 1 to 2 strongest-model reviews. Fixed "N reviewers x M
  rounds" spent the expensive model on issues the cheap one would have found.
- Result reviewers must not see the lead's reading or each other's.

## Compute and runs
- Queue time is usually the real cost. Pack work into held or batched jobs; never leave a held job empty.
- Precheck, then short probe, then full run. Size wall time from a measured run, with margin for the queue limit.
- Queued is not stalled: check the scheduler first. Verify exit codes before scoring.
- A landing check can die silently; confirm it is alive.
- No commits between upload and submit; never touch a checkout a pending job reads.
- Save intermediate outputs out of the job as they are written, not at the end.
- Compare like with like (same recipe, same start, same resources), quote changes against repeat-to-repeat
  scatter, and confirm a scored output is the end-of-run one.
- A measure taken at a fixed absolute level is confounded by overall scale; show a scale-free version beside it.
- Diagnostic submits need their own go.

## Storage and the shared folder
- A full shared folder fails silently: writes appear to succeed and revert. Check free space before large
  writes and re-read a file a few seconds after writing it.
- Mirror only small reports to the shared folder; bulk stays on the cluster. Before deleting, checksum-match
  against the canonical copy and keep a manifest.
- Network-mount listings can be stale.
- Container disk is temporary: push or copy out anything worth keeping.

## Git and GitHub
- Tools re-add attribution footers to pull requests; strip right after create and re-read to verify.
- Use the platform no-reply address as git author; pushes with a private address can be rejected.
- Cloud sessions often cannot force-push or delete remote branches; tell the owner which branch to delete.
- Merging a base pull request with "delete branch" auto-closes the one stacked on it; reopen against main.
- Never pipe a merge into another command; the pipe hides a failed merge.

## Talking to the owner
- Plain English; no invented acronyms or run codes; do not take examples literally.
- Decisions as numbered options, one line each with its consequence, and a recommendation.
- Ping at once when a job they are waiting on starts.
- Environment facts (devices, paths, access) go stale; re-check before relying on a remembered one.

