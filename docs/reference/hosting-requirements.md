---
audience: user
verified: 1.0
---

# Hosting requirements

*Since 1.5.0.*

What a host has to give Brick Work, and how to measure a first start on a machine of your own. To install it at home, start with [Docker Desktop](../how-to/install-docker-desktop.md), [Unraid](../how-to/install-unraid.md) or [a NAS](../how-to/install-nas.md).

## What the host provides

| Needs | Value |
|---|---|
| Image | One container. No command and no shell are needed: the image starts by itself. |
| Port | One, `3333`, plain HTTP inside the container. |
| Volume | One, mounted at `/app/data`. The app runs as user id 1000 and must be able to write there. It can be empty at the first start. |
| Reverse proxy | One, which handles HTTPS and sends `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host`. |
| Health check | `GET /api/v1/health` answers `200` without a login. |
| Outgoing connections | HTTPS. The first catalogue build needs `cdn.rebrickable.com`; the 3D part library comes from `library.ldraw.org` and is optional. |

Run one container for each volume: two containers must never share one.

## Settings

Set them as environment variables of the container. [Settings](settings.md) explains each one and lists all others.

| Variable | Value on a host |
|---|---|
| `BW_AUTHENTICATION_PASSWORD` | Required: your own long password. Without it the server does not start, unless `BW_ALLOW_NO_LOGIN=1` turns the login off on purpose: do not use that on a host. |
| `BW_TRUSTED_PROXIES` | `1` behind one reverse proxy. |
| `BW_SECURE_COOKIES` | `1` when the address uses HTTPS and stays on it. |
| `BW_AUTO_BACKUP` | `1` is recommended. The copies lie in the same volume, so also copy them to another place. |
| `BW_SECRET_KEY` | Optional. When empty, Brick Work makes a key in the volume. |
| `BW_AUTHENTICATION_KEY` | Optional. When empty, Brick Work makes a key in the volume. |

Before you use a public address, read the [security policy](https://github.com/Ulef1005/brick-work/blob/main/SECURITY.md).

## Measured numbers

There are no measured numbers yet: the check below has not been run against an image. This section will list the date, the image, the kind of machine and the result for each memory limit, with the smallest limit that passed and the largest that failed.

## Measure it yourself

`scripts/hosted_start_check.py` in the source code needs Python and Docker, and an image that is already on the machine. It starts the image with an empty volume, one port and a small reverse proxy in front. Then it signs in, builds the catalogue from the first page, opens a set, adds it, restarts the container and checks that everything is still there.

```sh
python3 scripts/hosted_start_check.py IMAGE --memory 2g,1g,512m --machine "Small server, 64-bit"
```

It begins with the largest memory limit and stops at the first one that fails. When the UTC day changes at a limit before its catalogue build starts, that limit fails, because the app looks for files of the current day. With `--real-download`, a day change before the build of a later limit also fails, so that the files are not loaded again. Start the check again in both cases. By default it uses a small made-up catalogue and blocks the outside addresses. That shows that the start works, but not how much memory the real catalogue needs.

`--real-download` uses the real catalogue. Brick Work then loads the files from Rebrickable once, and the later limits use the same files again. Add `--settle 300`, so that the work after the build is measured too:

```sh
python3 scripts/hosted_start_check.py IMAGE --real-download --settle 300 --memory 2g,1g,512m
```

| Column | Meaning |
|---|---|
| Peak memory | The highest memory use the system counted. It includes file cache, which can fill any limit. |
| Working memory | The highest use without file cache, read about once a second. A short peak between two readings can be missing. |
| Processor time | Seconds of processor time, over both starts. "(partial)" means that it could be read for only one of them. |
| Storage | The size of the volume at the end. |
| Duration | The time for all steps at this limit. |

| Exit code | Meaning |
|---|---|
| `0` | Every limit passed. |
| `1` | A step failed for another reason than memory, no limit passed, or something could not be removed. |
| `2` | An option is wrong. |
| `3` | At least one limit passed, and the next smaller one ran out of memory. |

The script publishes the port on `127.0.0.1` only and makes a new password for each run, which it never prints. It removes only the containers, networks and volumes it made, also after Ctrl-C. After a hard kill something can stay: list it with `docker ps -a --filter label=app.brickwork.hosted-check`, and in the same way with `docker volume ls` and `docker network ls`.
