---
audience: developer
verified: 1.0
---

# Brick Work MCP server

Brick Work ships an [MCP](https://modelcontextprotocol.io) server, so an AI assistant can read your collection and, if you allow it, change it. The server is a thin layer over the [REST API](api-v2.md). Every tool call is one API request with your token, so scopes, Undo, idempotency, and the audit log behave exactly as for any other API client.

## Before you start

1. A running Brick Work with the API on (see the README).
2. An API token. Create one in **Tools & Admin → API tokens**, or on the server:

   ```sh
   brickwork token create --name assistant --scope read
   ```

   Use `--scope read,write` only if the assistant may change things. The secret is shown once; keep it in a file only you can read, for example `data/mcp-token` (mode 600).

## Connect an assistant

### On the same computer (stdio)

The assistant starts the server itself. With Brick Work installed from source:

```sh
brickwork mcp --in-process --token-file data/mcp-token
```

`--in-process` uses the local database through the same API routes, with no network. To talk to a running instance instead, give its API address:

```sh
brickwork mcp --api-url http://127.0.0.1:3333/api/v2 --token-file data/mcp-token
```

In an assistant's MCP settings this is one server entry: the command `brickwork`, the arguments `mcp --in-process --token-file /path/to/mcp-token`, and the working directory of your Brick Work checkout. With Docker, run the same command through `docker compose exec -T brickwork brickwork mcp ...`.

### From the MCP Registry (Docker)

Brick Work's entry in the MCP Registry is `io.github.Ulef1005/brick-work`, listed since 1.2.0; each release publishes its own version. It starts the published image over stdio and talks to the Brick Work that already runs on your computer.

It runs `brickwork mcp` in the container, reads the token from the file you mount read-only (your `data/mcp-token`), and reaches the app at `http://host.docker.internal:3333/api/v2`. Change that address if your install listens elsewhere.

On Docker Desktop that address reaches an install published on `127.0.0.1`. On Linux it reaches the Docker bridge instead, so the install must listen there, or use the address of your computer.

The container runs as user 1000, so that user must be able to read the token file.

<!-- vale Google.Headings = NO -->
### Over the network (HTTP)
<!-- vale Google.Headings = YES -->

```sh
brickwork mcp --transport http --host 127.0.0.1 --port 5000
```

This serves the MCP endpoint at `/mcp` next to the app. Each request must carry the caller's own token (`Authorization: Bearer ...`); the server never falls back to another token. Without a reverse proxy it listens on this computer only; put TLS in front of it before exposing it, and set `BW_TRUSTED_PROXIES` as described in the README.

## Reading and writing

- **Read tools** are always available.
- **Write tools** appear only when the token has the `write` scope **and** the server runs with `--allow-write` (or `BW_MCP_WRITE=1`). Both are needed: a write token alone does not enable them.
- **Instructions.** The `initialize` answer carries a short built-in text and, after it, the text of `BW_MCP_INSTRUCTIONS_FILE` when it is set (#1920). They guide the assistant and are no access control.
- **Administrator work** (settings, source keys, catalogue import, database export, tokens) is never available as a tool. Use the app or the command-line tool.
- Every write returns an `event_id` and, where possible, an `undo_url`. The `undo_event` tool takes that id back.
- A write tool accepts an optional `idempotency_key`. Pass the same key when retrying a call, and the first result is returned instead of applying the change twice.
- `archive_*` tools archive. Nothing is hard-deleted through MCP, and archived records can be restored in the app.
- **Renamed after 0.9.0:** the wishlist tools `post_wishlists`, `patch_wishlists_id`, `delete_wishlists_id`, `post_wishlists_id_restore` and `post_wishlists_id_transfer` are now `create_wishlist`, `edit_wishlist`, `archive_wishlist`, `restore_wishlist` and `transfer_wishes`. A client that calls an old name gets *unknown tool* ([ADR 0017](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0017-api-v2.md), amendment of November 8, 2026).

## Items go by number

A tool never asks for a Brick Work item id. Ids are per install, and an assistant has no way to know them. It names an item the way you do, by number:

- `provider`: `bricklink` (the default) or `rebrickable`. A set has the same number in both.
- `kind`: `set`, `part`, `minifigure`, `instructions`, `box`, `gear`, `book` or `catalog`.
- `no`: the number, such as `1000-1` or `3001`.

`get_item`, `get_prices`, `record_price`, `refresh_price`, `import_item` and `set_figure_missing` take these three. Before the call, the server looks the number up (`lookup_item` does the same on its own). A number that names nothing is `not_found`. A number that names several items is `ambiguous`, and the answer lists them as `candidates`; nothing is written, so ask for a more exact number or the other provider.

A tool that adds something (`add_copies`, `add_stock`, `add_wish`, `take_for_gap`) takes `item` as `{"provider": "bricklink", "kind": "set", "key": "1000-1"}`. `provider` can be left out. In `get_prices` the provider also says whose colour number `color` is, and the colour takes part in the lookup: some BrickLink numbers (legs, for example) name a different item in each colour. `record_price` takes its `color` the same way, as the provider's colour number, and stores the Brick Work colour it maps to.

A merged item answers a read with `moved` and its `survivor`. The tool reports it as an error, so look the number up again.

Copies, stock lines, wishes, wishlists, storages, lots, events, jobs, and orders keep their ids. Take them from the `list_*` tools, which also filter by number and provider (`list_copies` with `number`, for example).

## Data and privacy

The assistant sees what its token can read: your sets, parts, prices, storage locations, and notes. Brick Work itself sends nothing to the assistant's provider. The assistant client does, so choose a client and provider you are comfortable sharing your collection with, and prefer a read-only token.

## Tools and resources

[MCP tools and resources](../developer/mcp-reference.md) lists every read tool, write tool, and resource. The list is generated from the server's own tool table when the docs site is built, so it always matches the release.

A resource is a read-only document an assistant can open by its address, for example `brickwork://summary` or `brickwork://items/bricklink/part/3001`.

### Models in 3D and stand-ins

- Reading a set's models: `get_set_models`, `get_model_match`, `get_model_instance`, `get_part_places`, `get_model_steps`, `get_model_sections` and `get_model_buildable`.
- Reading for a copy: `get_copy_model_state` and `get_copy_other_models`.
- Writing: `check_set_models` queues the lookup of models.
- A model file of your own: `read_model_parts_list` returns its parts list and the number of pieces and building steps. It also returns what the file says about itself: name, builder, licence. It stores nothing; it needs write tools.
- Stand-ins: `get_part_alternatives` (read), `take_stand_in` and `give_back_stand_in` (write).
- Builds of Back of the Box Builds: `get_set_site_builds` (read) lists the builds from the stored list without asking any site. `fetch_site_builds` (write) fetches the list from GitHub now, with one request, and nothing else fetches it. `load_site_build` (write) downloads the Studio file of one listed build by its `page` and adds it as an own model of the set. Its builder and link stay fixed.

### Custom sets

`add_custom_set` creates a custom set with its first copy and `update_custom_set` changes it. `preview_custom_set_parts` shows what a parts list holds and what was found for it. It stores nothing; it needs write tools. `add_custom_set` takes the parts list as `parts_file`, an object `{name, text}`. A Studio file (.io) is not text, so it goes through the REST API. No tool matches the open lines of a parts list; do that in the app or through the REST API. `get_planning_set_scores`, `get_lot_candidate_sets` and `get_part_supersets` include custom sets.

No tool takes or removes the photo or the PDF of a custom set. They are not text, so they go through the REST API, as a `.io` file does.

### Instruction links

`get_instruction_links` (read) takes `provider`, `kind` and `no` of a set (a booklet names its set) and an optional `region`. It returns the set's instructions page on LEGO for that region (the retail country setting by default) and its Rebrickable set page, as plain `https` links. Nothing is fetched. The user downloads the PDF there and attaches it with the Upload a PDF operation ([ADR 0035](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0035-instructions-link-out.md)).

### Instruction discovery and downloads

`find_instructions` accepts an ordered `items` list using provider, kind, and key. It queues discovery and returns jobs.
Poll `get_job` for candidates and sources tried. Official is registered by default but needs a configured page renderer. Until then discovery reports “Official needs a page renderer: not set up”. Rebrickable and Peeron require separately configured adapters.
`download_instructions` accepts only selected `candidate_ids`. An empty list fails validation.
Use `retry_job` after a failed download; finished files stay finished. Both tools require write permission.

The API jobs drain pass also runs confirmed instruction downloads on headless installs. Booklet discovery targets the set with its number. UK and GB share region defaults. Kind changes refuse sets with discovery references; merges refuse active downloads. A removed candidate fails its download step with “Candidate was removed”.
