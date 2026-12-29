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
- **A script reads the site once a month.** In the workflow `site-builds`, `scripts/site_builds.py` fetches one page at a time, at least a second apart. It obeys `robots.txt`. Later runs read only pages that changed.
- **Only build facts are kept:** address, name, builder, set numbers, file address, the date of the last change, and whether there is a PDF. No page and no picture is stored.
- **Builders can ask to be left out.** Their names stay in a secret of the repository, not in the list. The notes in the list hold nothing about their pages either. While at least one name is left out, every run reads all pages with a note again, so the run takes longer. A deleted secret or a lost line lists the builder again, so the maintainer checks the printed number.
- **The list sits on its own branch, not in a release.** Releases of the project cannot be changed after publishing.
- **One commit replaces the branch.** It has no parent, so every new list replaces the old one.
- **The top-level key `read` holds the script's notes.** It records read set numbers, non-build pages and builds with an unknown set number, so pages are not read twice. The app ignores it.

## Consequences

- The switch `BW_OMR_FETCH` and read-only stop the request.
- No installation asks by itself, so a new list is seen only after a tap.
- After a failure the last good list stays in use.
- An empty list is valid, so builds can be taken out of the list.
- When no list is published yet, the address answers 404: "There is no list yet." and no error is written to the log.
- A list that is broken, empty or more than 10 % shorter than the published one is not published. The 10 % rule does not count builds left out by any name of their page. The reading job hands the publishing job only their number.
- A run stops before the first page when reading would take more than 280 minutes. The estimate counts the pause plus one second for each answer. The run checks again after it reads the changed set pages, because a new set number means its builds are read again.
- GitHub can keep a replaced commit reachable by its hash for a while.
- A run by hand is possible for the maintainer.

## Links

- Issues: [#1343](https://github.com/Ulef1005/brick-work/issues/1343), [#1973](https://github.com/Ulef1005/brick-work/issues/1973), [#1975](https://github.com/Ulef1005/brick-work/issues/1975)
- Code: `brickwork/core/site_builds.py`, `scripts/site_builds.py`, `.github/workflows/site-builds.yml`
- How-to guide: [Leave a builder out of the list of builds](../developer/leave-a-builder-out.md)
