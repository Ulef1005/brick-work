# 0046. No rc.2: v1.2.1 is tagged on main after gate #525

- **Status:** accepted
- **Date:** 2026-12-02
- **Decided by:** Ulf, in the product session, 2026-12-02: "after the gate #525 we'll tag 1.2.1 - refactor should its prep work but can't start before the GitHub milestone is approved (issues and gates have to be defined first)", and "Right, no rc.2 (Recommended)".

## Context

Milestone N's fixes from the #886 review round were collected for a second release candidate (rc.2). The code refactor (milestone Y) was to follow v1.2.1. A separate rc.2 tag would add a round of tagging and checking without testing anything new.

## Decision

- No rc.2 tag. Gate #525's checks run on main: Ulf's check on the test instance (main `e455c6d2`), the b17, b25 and b31 baselines and the deck.
- Gate #525 closes, then Ulf tags v1.2.1 on main.
- Until the tag, main is frozen. Only #525 work, the refactor settings of PR #884 and, right before the tag, the release change with PR #908 and #909 land. Everything else, #907 included, waits until after the tag.
- The code refactor runs after v1.2.1 in its own milestone Y (#916 to #922). Until Ulf approves that milestone, it does phase 0 prep only.

## Alternatives

- **Tag rc.2 now.** Rejected: the candidate is main itself, and it is already deployed and checked on the test instance.
- **Tag rc.2 after #884.** Rejected for the same reason; #884 changes settings only.

## Consequences

- The checked commit and the released one differ only by the gate's frame data and the release change (CHANGELOG, version, `SYNC_SHIPPED`).
- Sessions with work outside #525 hold their pull requests until the tag.
