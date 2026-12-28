# 0058. Site builds come from one published list

- **Status:** accepted; amends [0054](0054-own-models-in-the-set-model-table.md)
- **Date:** 2026-12-28
- **Decided by:** brick-work session, in [#1343](https://github.com/Ulef1005/brick-work/issues/1343)

## Context

The website Back of the Box Builds shows builds that use the parts of one or more sets. Brick Work should be able to show the builds of a set. Many installations reading the site's pages to find them would be a lot of traffic. [0047](0047-3d-set-models-omr-python-glb.md) solved the same need for the LDraw OMR with one list.

## Decision

- **The project publishes one list of builds.** Installations fetch only that file, at most once a week, as [0047](0047-3d-set-models-omr-python-glb.md) decided for the LDraw list.
- **No installation reads the site's pages to find builds.**
- **A build's file is loaded only when a user taps.**
- **A loaded build is an own model with a fixed credit:** the builder and the link. This amends [0054](0054-own-models-in-the-set-model-table.md), where the user types the link.

## Consequences

- The switch `BW_OMR_FETCH` covers the weekly request. Read-only stops it.
- After a failure the last good list stays in use.
- An empty list is valid, so builds can be taken out of the list.
- The step that publishes the list still waits for its decision. Until then the address answers 404 and nothing is shown.

## Links

- Issues: [#1343](https://github.com/Ulef1005/brick-work/issues/1343), [#1973](https://github.com/Ulef1005/brick-work/issues/1973)
- Code: `brickwork/core/site_builds.py`
