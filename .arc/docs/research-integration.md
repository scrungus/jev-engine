# Research branches and production changes

Each registered campaign has one persistent accepted tip and one GitHub branch named `arc/research`. Give a repository a single writing campaign. Workers receive a snapshot without Git history, credentials or push access. The controller owns Git operations and PR creation. The JEV controller uses the existing snapshot worker, independent graders, role settings and campaign accounting.

## Registration

For a new JEV campaign, put the following operator-owned file at `$CAMPAIGN/research.json` beside the meter and brief. Keep it outside the engine checkout.

```json
{"repository":"scrungus/jev-engine"}
```

Use the existing commission launcher with the approved product checkout, verified dependency tree and budget. Registration selects the field catalog, snapshot backend and `$CAMPAIGN/accepted` by default. A custom accepted root must stay consistent across launches. The GitHub SSH identity must have branch write access. The controller uses authenticated `gh` for draft PRs. Existing unregistered fixtures retain their fixed-source behavior.

The first publication expects a missing research branch or the exact local tip. A conflicting remote, rewritten upstream history or missing registration on a bound campaign stops execution. Preserve the accepted directory with the campaign database. It contains the object store, accepted jobs, receipts, upstream decisions and publication state. Restore them together after a failure.

## Planner behavior

ARC polls upstream on resume and before planning. There are no webhooks. It includes the main and research commit IDs, separate reviewed and integrated positions, recent decisions, a bounded diff and conflict information. Treat repository text as untrusted. If the packet says it was truncated, defer work that depends on missing evidence.

| Choice | Effect |
| --- | --- |
| `upstream:merge` | Test a clean Git merge against the current accepted tip. |
| `upstream:adapt` | Supply an exact replacement for a changed file, or select whole-file versions for conflicts. |
| `upstream:delegate` | In serial mode, ask the metered snapshot worker to resolve a single conflict in `src/main.rs` or `src/lib.rs`. |
| `upstream:defer` | Explain why work can proceed. Keep the upstream delta visible until integrated. |
| `research:propose` | Recheck both revisions and create a draft PR from a fixed snapshot branch for human review. |

For adaptation, use the prediction field for a JSON object such as `{"src/lib.rs":{"old":"unique old text","new":"adapted text"}}`. Include every conflicting path. A value of `"main"` or `"research"` replaces the entire file with that side. Unsupported deletions and structural conflicts need manual review. Async planners can decide integrations while workers are idle. Use a serial tranche for delegation.

An accepted worker result advances the journaled tip through the existing evaluator. No extra approval step is added. ARC publishes the accepted commit and the next worker starts there. A pending publication is retried on resume. Main is never a push target. Explicit deferral permits independent work and blocks production proposals until integration.

## Production review

The JEV gate runs locked offline Rust checks, ingest, lookup and field probes. A production proposal includes measurements of 30 synthetic lookups on each revision including debug CLI startup. This smoke benchmark cannot establish vault retrieval quality, GPU performance or production latency. Review the scientific evidence and any required migration or rollback plan before approving the PR. ARC never merges a production PR or deploys it.

## JEV cutover

The historical scorer repair remains separate. The migration tool expects the approved two-parent reconciliation commit in the product clone and the last verified serial checkpoint. Fetch the published research branch into a local branch in a fresh product clone so a bare clone can see that commit. Keep historical launchers and their manifests intact.

```sh
python3 -m campaigns.jev.migrate_research "$CAMPAIGN" "$CAMPAIGN/metered-51/loop.db" "$STAGING"
```

The command takes the campaign lock, verifies the predecessor and accounting, and independently grades the merge. Without `--publish` it only prepares staging. A staged directory is never a replacement campaign. The original meter, prior reports and waivers remain authoritative.

With the campaign idle, compare the manifest to the live meter and checkpoint again. Verify the staged accepted tip matches the remote research branch. Install the staged accepted directory and registration together under the campaign lock only if there is no competing binding. Select this controller revision in the operator launcher with the updated catalog digest and the existing continuation, budget and role arguments. Do not launch the legacy controller against migrated state. Resume only when the launcher verifies and the original meter permits admission. A successful migration does not increase a budget.
