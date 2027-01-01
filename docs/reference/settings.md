---
audience: user
verified: 0.9
---

# Settings

*Since 0.5.0.*

Every setting is an environment variable. Brick Work reads `data/.env` (or, if that file does not exist, a `.env` in the app folder) at start; a variable set in the environment wins over the file. Change a setting, then restart the app.

On/off settings take `1` for on. Where a setting accepts more spellings, the table says so.

## Login and security

| Variable | Default | What it does |
|---|---|---|
| `BW_AUTHENTICATION_PASSWORD` | none | The browser login password. Without it the server refuses to start, unless `BW_ALLOW_NO_LOGIN=1`. |
| `BW_ALLOW_NO_LOGIN` | off | `1` (or `true`, `yes`) runs without a password on purpose: anyone who can reach the app can edit the collection, export the database and create API tokens. |
| `BW_AUTHENTICATION_KEY` | generated | Signs browser sessions. When empty, a key is generated into `session.key` beside the database. Changing it ends every session. Whatever the key is, a session ends 30 days after the login. Brick Work keeps what it needs for that in `sign-in.json` beside the database; without a writable folder every restart ends the sessions, even with a key set. |
| `BW_SECOND_FACTOR` | none | `off` removes the second factor of the login and ends every session at the next start, also with `BW_READ_ONLY`. While it is set, no second factor can be set up and no new recovery codes are made. It also sets a damaged `sign-in.json` aside (as `sign-in.json.damaged`, or with a number, such as `.damaged-2`, when that name is taken) and starts a new one. It is the way back in when the authenticator app and the recovery codes are lost: then remove the setting again. Someone who knows your password can keep authenticator codes blocked with wrong codes; a recovery code still works then, unless too many wrong tries came from your own address. Any other value has no effect. See [Secure your sign-in with a second factor](../how-to/secure-your-sign-in.md). |
| `BW_SECURE_COOKIES` | off | `1` sends the session cookie only over HTTPS. On HTTPS requests the app then also sends `Strict-Transport-Security`, so the browser refuses plain HTTP for this address for a year. Set it only when HTTPS stays. Behind a proxy it needs `BW_TRUSTED_PROXIES`. |
| `BW_TRUSTED_PROXIES` | `0` | How many reverse proxies in front of the app are trusted for their `X-Forwarded-*` headers (client address, scheme, host). It also counts for `/mcp`, so a wrong token slows down only the client that sent it. Usually `1` behind a proxy; `0` trusts none, which is right when clients reach the app directly. With `0` behind a proxy, all visitors share one address for the login back-off, so one visitor's wrong tries block everybody's sign-in. |
| `BW_LOGIN_MAX_FAILURES` | `5` | Failed logins or API token checks per client address before the back-off starts. Also applies to codes of a second factor. A value that is not a positive whole number falls back to the default. |
| `BW_LOGIN_MAX_DELAY` | `300` | Longest back-off, in seconds. The wait starts at 1 s and doubles up to this; a successful login resets it. Also applies to codes of a second factor. |
| `BW_SECRET_KEY` | generated into `data/secret.key` on first use | Fernet key that encrypts the source keys you enter in **Tools & Admin → Settings → Keys and sources**. It also protects the secret of a second factor. When set, it always wins and no file is made. When unset, Brick Work makes a key once and keeps it in `secret.key` beside `brickwork.db` (mode 600). If the data folder is not writable, key entry stays disabled and keys come from the environment only; set `BW_SECRET_KEY` to a key made with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`, or make the folder writable. Keep the key safe: stored keys cannot be read without it. |
| `BW_API_TOKEN` | none | A bootstrap API token with admin scope, also used by `brickwork mcp` when no `--token-file` is given. Optional: stored tokens are created in the app or with `brickwork token create`. It cannot be revoked through the API. |
| `BW_MCP_WRITE` | off | `1` turns on the MCP server's write tools, as `brickwork mcp --allow-write` does. Only `1` counts. |
| `BW_MCP_INSTRUCTIONS_FILE` | none | A UTF-8 text file (at most 16 KB) with your own rules for assistants, sent after Brick Work's own text when an assistant connects. Read when `brickwork mcp` starts; a file it cannot use stops the start. The rules guide the assistant and are no access control. Example: `/app/data/mcp-rules.txt`. See [Connect an assistant](../how-to/connect-an-assistant.md#give-the-assistant-your-own-rules). |

The back-off counts per client address, for failed logins and for failed API token checks. The counters of passwords and API tokens live in memory per process, so a restart clears them and each worker process keeps its own count. `brickwork mcp` over HTTP is a second process that also serves the login page, so it counts on its own. Wrong codes of a second factor are also counted per login in `sign-in.json`, so a restart does not clear that count and all processes share it. A blocked address cannot use a recovery code either until the wait is over. Keep the app behind a VPN or a rate-limiting proxy when it is reachable from the internet.

With Docker, make the `BW_SECRET_KEY` key with this command, put it in `data/.env` and retain it securely:

```sh
docker compose run --rm --entrypoint python brickwork -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

## Serving

| Variable | Default | What it does |
|---|---|---|
| `BW_HOST` | `0.0.0.0` | Address the server listens on (inside the container). |
| `BW_PORT` | `3333` | Port the server listens on. |
| `BW_READ_ONLY` | off | `1` (or `true`, `yes`, `on`) refuses changes in the browser and the API. In the CLI it covers the `token` and `wishlist` commands, `import-file --apply` and `trim-prices`; other CLI commands, such as `settings set`, still write. `move export` works, and a file in `restore/` is not taken in. |
| `BW_DEBUG` | off | `1` shows the exception and traceback on error pages and logs at debug level. Never on a reachable install. |
| `BW_DARK_MODE` | off | `1` makes dark the default theme; each browser can still choose. |
| `BW_IMPORT_MAX_MB` | `200` | Largest database import upload, in MB. It is also the cap for any request body; smaller per-upload limits (photos, PDFs, order files) stay as they are. |
| `BW_HIDE_ADD_SET` | off | `1` hides **Add** from the navigation and the header. |
| `BW_HIDE_ALL_SETS` | off | `1` hides **Sets** and **Set Inspector** from the navigation. |
| `BW_HIDE_ALL_MINIFIGURES` | off | `1` hides **Minifigures** from the navigation. |
| `BW_HIDE_ALL_PARTS` | off | `1` hides **Parts** from the navigation. |
| `BW_HIDE_ALL_PROBLEMS_PARTS` | off | `1` hides **Complete sets** from the navigation. |
| `BW_HIDE_ALL_STORAGES` | off | `1` hides **Storage** from the navigation. |
| `BW_HIDE_WISHES` | off | `1` hides **Wishlist** from the navigation. |

The `BW_HIDE_*` settings only remove the entry; the pages still open from a link.

## Storage and media

| Variable | Default | What it does |
|---|---|---|
| `BW_DB_PATH` | `data/brickwork.db` | The database file. The catalogue (`catalogue.db`), the session key, import and sync plans live in the same folder. |
| `BW_AUTO_BACKUP` | off | `1` (or `true`, `yes`) writes a backup file into `backup/` beside the database at the start and once a day, and keeps the newest two. Nothing is written on a read-only instance. See [Automatic backups](../how-to/back-up-and-restore.md#automatic-backups). |
| `BW_MEDIA_PATH` | the database folder | Where pictures, thumbnails, your own photos, identification thumbnails, instruction PDFs, 3D models (`data/models/`) and the 3D shapes of parts (`data/part-shapes/`) live, under its `data/` folder. Moving media means moving `data/images`, `data/thumbs`, `data/instructions`, `data/identifications` and `data/models` there; nothing in the database changes. |
| `BW_MIGRATION_REPORT` | `migration-report/` beside the database | The folder Tools & Admin reads the migration report from (`summary.md`, `proof.json` and the CSV files a 3.3 to 4.0 migration writes). Read only; the report download links serve only files in this folder. |
| `BW_INSTRUCTION_FOLDER` | `/app/instructions` | The folder with your own instruction PDFs. Brick Work only reads it, never writes to it, and does not include it in the backup. |

To keep the database on fast local storage and the pictures and PDFs on a NAS, set `BW_MEDIA_PATH` and mount both folders:

```yaml
services:
  brickwork:
    environment:
      BW_DB_PATH: /app/data/brickwork.db
      BW_MEDIA_PATH: /media/brickwork      # pictures and PDFs in /media/brickwork/data/...
    volumes:
      - ./data:/app/data                   # database, catalogue, import and sync plans
      - /mnt/nas/brickwork:/media/brickwork
```

Stored paths are relative, so moving the media means moving the five folders. The database snapshot in **Tools & Admin** and the `brickwork` exports never include media. Back the media folder up on its own: see [Back up the media folder](../how-to/back-up-and-restore.md#back-up-the-media-folder).

The LDraw parts library for the 3D models (about 620 MB unpacked) does not move with `BW_MEDIA_PATH`: it is in `catalogue-src/ldraw/` beside the database.

## Sources and budgets

| Variable | Default | What it does |
|---|---|---|
| `BW_BRICKLINK_CONSUMER_KEY` | none | BrickLink API consumer key. |
| `BW_BRICKLINK_CONSUMER_SECRET` | none | BrickLink API consumer secret. |
| `BW_BRICKLINK_TOKEN_VALUE` | none | BrickLink API access token. |
| `BW_BRICKLINK_TOKEN_SECRET` | none | BrickLink API token secret. All four together override the BrickLink key stored in the app. |
| `BW_REBRICKABLE_API_KEY` | none | Rebrickable API key; overrides the stored one. |
| `BW_BRICKSET_API_KEY` | none | Brickset API key; overrides the stored one. |
| `BW_BRICKOWL_API_KEY` | none | Brick Owl API key; overrides the stored one. Give it the collection, wishlist and orders permissions. |
| `BW_REBRICKABLE_USER_TOKEN` | none | Your Rebrickable account token for collection sync, instead of connecting it in the app. |
| `BW_BRICKSET_USER_HASH` | none | Your Brickset account hash for collection sync, instead of connecting it in the app. |
| `BW_BRICKOWL_DAILY_BUDGET` | `2000` | Brick Owl reads per day, one budget for every Brick Owl read together (collection, wishlist, orders and lookups); writes do not count. Brick Owl allows 2,000 reads a day on each collection, wishlist and order list; this can only lower it. Must be a positive whole number. |
| `BW_BRICKLINK_DAILY_BUDGET` | `4400` | BrickLink API calls per day. BrickLink allows 5,000; the rest is a margin for other tools on the same key. Must be a positive whole number. |
| `BW_REBRICKABLE_DAILY_BUDGET` | `1000` | Rebrickable API calls per day. Rebrickable has no daily limit, only about one request a second; this is Brick Work's own cap. Must be a positive whole number. |
| `BW_BRICKSET_DAILY_BUDGET` | `100` | Brickset API calls per day. Brickset allows 100 a day per key and counts every call; set this higher only after Brickset has raised your key's limit. Must be a positive whole number. |
| `BW_OMR_FETCH` | `1` in the released image; off in a source or venv run | `1` lets Brick Work look sets up on library.ldraw.org and download their official 3D models. It also allows fetching a file with the list of builds from GitHub, only when you ask for it. You can then load the Studio file of a listed build when you ask for it. Read-only stops the list request and loading a listed build. Any other value stops all four. It does not stop conversion of models already downloaded, or the parts library download. |
| `BW_BRICKOGNIZE_DAILY_BUDGET` | `100` | Photo identifications per day. |
| `BW_PRICE_SETTINGS_LOCK` | on | Refuses changes to the BrickLink region and currency, which every stored price depends on. Only `0` unlocks them. |

## Workers

| Variable | Default | What it does |
|---|---|---|
| `BW_EMBEDDED_WORKER` | on | The app works through queued imports itself. `0` (or `false`, `no`, `off`) leaves them to `brickwork worker`, for headless installs. |

## Development only

| Variable | Default | What it does |
|---|---|---|
| `BW_PRIVATE_PATTERNS_FILE` | none | A file of extra regular expressions, one per line, such as your own host names. The private-material scans of the source tree, the demo and the documentation site also reject them. |

See also: [Command line](cli.md).

## Address for labels

In **Tools & Admin > Settings > Labels**, set **Address on printed labels** to an HTTP or HTTPS origin your phone can open.
Leave it empty to use the incoming request address. Paths, credentials, queries and fragments are refused.
Localhost and bare IP addresses show a warning in the label dialog.
The save confirmation offers **Undo**. Saving the same address after trimming whitespace and trailing slashes says **Nothing changed**, without a new History entry or Undo banner. Changing this setting affects new labels. Previously printed codes keep their original address.

## Language

The language of the app's pages is not an environment variable. It is stored in the database; set it with `brickwork settings set language VALUE` or through API v2. `auto` (the default) means your browser's language, else English; `en` is English.

German is not offered yet, so `de` can be stored but has no effect until then.
