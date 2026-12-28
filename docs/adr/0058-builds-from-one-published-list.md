# 0058. Site builds come from one published list

- **Status:** accepted; amends [0054](0054-own-models-in-the-set-model-table.md)
- **Date:** 2026-12-28
- **Decided by:** brick-work session, in [#1343](https://github.com/Ulef1005/brick-work/issues/1343)

## Context

The website Back of the Box Builds shows builds that use the parts of one or more sets. Brick Work should be able to show the builds of a set. Many installations reading the site's pages to find them would be a lot of traffic. [0047](0047-3d-set-models-omr-python-glb.md) solved the same need for the LDraw OMR with one list.

## Decision

- **The project publishes one list of builds.** The source is one file on the branch `site-builds` of the project's repository, read from `raw.githubusercontent.com`. Installations fetch only that file, only when the user asks (button, API or MCP), not by themselves.
- **No installation reads the site's pages to find builds.**
- **A build's file is loaded only when a user taps.**
- **A loaded build is an own model with a fixed credit:** the builder and the link. This amends [0054](0054-own-models-in-the-set-model-table.md), where the user types the link.

## Consequences

- The switch `BW_OMR_FETCH` and read-only stop the request.
- No installation asks by itself, so a new list is seen only after a tap.
- After a failure the last good list stays in use.
- An empty list is valid, so builds can be taken out of the list.
- When no list is published yet, the address answers 404: "There is no list yet." and no error is written to the log.

## Links

- Issues: [#1343](https://github.com/Ulef1005/brick-work/issues/1343), [#1973](https://github.com/Ulef1005/brick-work/issues/1973), [#1975](https://github.com/Ulef1005/brick-work/issues/1975)
- Code: `brickwork/core/site_builds.py`
