---
audience: developer
verified: 1.0
---

# Leave a builder out of the list of builds

This guide is for the maintainers of `Ulef1005/brick-work`. Add a builder's name only when the builder asks for it. The list works without any left-out name.

Never write the name in an issue, a commit message, or a pull request.

## Steps

1. Open the repository on GitHub. Go to **Settings**, **Secrets and variables**, **Actions**.
2. Edit the secret `SITE_BUILDS_EXCLUDE`. If it does not exist yet, create it with **New repository secret**. GitHub never shows the old value, so enter the full list. Keep that list in a private place.
3. Put one name per line, as the site shows it. Upper and lower case, accents typed in another way, extra spaces and a leading `@` make no difference.
4. Start the workflow `site-builds` by hand: open **Actions**, **site-builds**, **Run workflow**, branch `main`. Or wait for the monthly run.
5. Check the output. Both **Read the site** and **Check the list** print `Left out by name:` and the number of names. They never print the names. With no secret, the number is 0. Check that this number is the one you expect. If someone deletes the secret or loses a line, the next run lists the builder again, and nothing else reports it.

## What happens

The builder's builds leave the list. The notes in the file hold nothing about their pages.

While at least one name is left out, every run reads all pages with a note again, not only the pages of that builder. The notes cannot say which pages belong to the builder, so the run takes longer. The rule that stops a list more than 10 % shorter ignores builds left out by name.

## What it does not do

An installation keeps its last list until its user fetches the list again. A 3D model a user has already loaded stays in that installation. GitHub can keep an older version of the file reachable by its hash for a while. The file of an earlier run also stays with that run under **Actions** for 7 days, where a signed-in GitHub user can download it.

## A limit

The script does not read an unchanged page again. Some pages name several builders, and the list shows one of them. If the shown builder is somebody else, also when the other name stands on a line of its own below "Submitted by", that build leaves the list only once its page changes.

See [ADR 0058](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0058-builds-from-one-published-list.md) for the design of the list.
