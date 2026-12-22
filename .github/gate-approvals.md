# Gate approvals after the fact

A gate commit that reached main without a `Gate-Approved:` trailer is approved here, by a later commit whose message names it. Each entry quotes Ulf's own words.

| Date | Commit | PR | What changed in the gate | Ulf's words |
|---|---|---|---|---|
| 2026-12-20 | c696ac609 | #1323 | Vale prose check in `scripts/check.sh` (merge commit; its PR commit 49f53784 carries the trailer) | "Approve all three now (Recommended)" |
| 2026-12-20 | ccdc5dc60 | #1325 | Dependabot raises a GitHub Actions version in `check.yml`, `gate-agree.yml` and `site-shots-agree.yml` | "Approve all three now (Recommended)" |
| 2026-12-20 | f6901d9af | #1399 | The private-name check finds SQLite files by their header and reads files that are not UTF-8 | "Approve all three now (Recommended)" |
