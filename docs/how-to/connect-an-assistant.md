---
audience: user
verified: 1.0
---

# Connect an assistant

*Since 0.5.0.*

Do this when you want an AI assistant, such as Claude Desktop or Claude Code, to look things up in your collection or, if you allow it, change it. Brick Work's MCP server gives the assistant tools that call the REST API with a token you create.

## Create a token

Give each assistant its own token with only the scopes it needs.

1. Open **Manage → Tools & Admin → Maintenance → API tokens**.
2. Press **Create token**.
3. Enter a **Name**, for example `assistant`.
4. Under **Scopes**, tick **read**. Tick **write** as well only if the assistant may change things. Assistants never need **admin**.
5. Press **Create token**.
6. Under **Your new token**, press **Copy**. The secret is shown once and cannot be shown again.

*Since 1.5.0.* With a [second factor](secure-your-sign-in.md), the page asks for your password and a code before it creates a token. What you typed stays filled in. Press **Create token** again. The browser stays confirmed for 10 minutes.

Or on the server:

```sh
docker compose exec brickwork brickwork token create --name assistant --scope read
```

Use `--scope read,write` for an assistant that may write, and `--expires 90d` for a token that runs out. The command prints the token as JSON; the secret is in `secret`.

Save the secret in a file of its own, for example `data/mcp-token`, with nothing else in it. Keep it private: `chmod 600 data/mcp-token`, owned like the rest of `data/` (`sudo chown 1000:1000 data/mcp-token` for the container). Inside the container the file is `/app/data/mcp-token`.

To stop an assistant, press **Revoke** next to its token, or run `brickwork token revoke TOKEN_ID`. Calls with it fail at once.

*Since 1.5.0.* **Revoke** needs no code. **Undo** after it does, when the second factor is on. The command line never asks.

## Run the MCP server read-only

By default the server offers read tools only, whatever the token's scopes:

```sh
docker compose exec -T brickwork brickwork mcp --in-process --token-file /app/data/mcp-token
```

`--in-process` uses the database directly through the same API routes, with no network. To talk to a running instance over HTTP instead, give its API address with `--api-url`, for example `--api-url http://127.0.0.1:3333/api/v2`.

You don't run this command yourself. The assistant starts it, as shown below.

## Allow writes

Write tools appear only when both are true:

- the token has the `write` scope, and
- the server runs with `--allow-write` (or `BW_MCP_WRITE=1`).

```sh
docker compose exec -T brickwork brickwork mcp --in-process --allow-write --token-file /app/data/mcp-token
```

Every write returns an `event_id`, and the `undo_event` tool takes it back. Archive tools archive; nothing is deleted. Settings, source keys, catalogue import, database export and tokens are never available as tools.

## Configure the assistant

### Claude Desktop

Add a server entry to Claude Desktop's `claude_desktop_config.json` and restart Claude Desktop. Use the full path to your Brick Work folder:

```json
{
  "mcpServers": {
    "brickwork": {
      "command": "docker",
      "args": ["compose", "-f", "/path/to/brick-work/compose.yaml", "exec", "-T", "brickwork",
               "brickwork", "mcp", "--in-process", "--token-file", "/app/data/mcp-token"]
    }
  }
}
```

### Claude Code

```sh
claude mcp add brickwork -- docker compose -f /path/to/brick-work/compose.yaml exec -T brickwork \
  brickwork mcp --in-process --token-file /app/data/mcp-token
```

Add `--allow-write` at the end of either command to enable write tools.

### Over the network

For an assistant on another machine, serve MCP over HTTP:

```sh
brickwork mcp --transport http --host 127.0.0.1 --port 5000
```

The endpoint is `/mcp`. Each request must carry its own token as `Authorization: Bearer YOUR_TOKEN`; the server never falls back to another token. It refuses to start when no login password is set, unless `BW_ALLOW_NO_LOGIN=1`. Put TLS in front of it before you expose it, and set `BW_TRUSTED_PROXIES` behind a reverse proxy.

### Through a sign-in proxy

Some assistants are cloud services and sign in with OAuth. Brick Work's MCP server has no OAuth sign-in: it wants a Brick Work token on every request. A small proxy of your own can join the two. This is a pattern, not a supported part of Brick Work: you build, run and update the proxy yourself.

A request passes four stations:

1. Your assistant, a cloud service.
2. Your sign-in service and your tunnel. The person signs in here, and the service adds a signed sign-in token to the request.
3. The proxy. It checks the sign-in token, removes it, and sets `Authorization: Bearer YOUR_TOKEN` with the stored Brick Work token.
4. `brickwork mcp --transport http`, which answers at `/mcp`.

Keep these rules:

- **Forward only the exact path `/mcp`** and answer 404 to every other path. Do not use a prefix rule: an address such as `/mcp/../api/v2/` could pass it. The MCP server's port also serves the whole app and the API, and `--allow-write` holds back only the tools, not the API.
- **Check the sign-in token on every request:** its signature, issuer, audience and expiry. Fix the signing method and the provider's keys in the proxy, and never take them from the token. Refuse the request when a check fails, when the token is missing, or when the keys cannot be loaded. A plain forwarded header with a name or an email address proves nothing, because anyone who reaches the proxy can send it.
- **Allow only your own account.** At a public sign-in provider, anyone can get a valid token. Compare the account id in the token (`sub`) with your own and refuse all others. Everyone who passes acts with the one stored Brick Work token.
- **Use a token with the read scope only,** unless the assistant may write. Never use one with the admin scope, and that includes `BW_API_TOKEN`.
- **Pass on nothing else that identifies the caller.** Drop the `Cookie` header, the sign-in token and any `Authorization` or `X-Forwarded-` header that came in.
- **Keep a login password set.** Do not run this server with `BW_ALLOW_NO_LOGIN=1`.
- **Leave no other way in.** The MCP server and the proxy are reachable only through the tunnel. Publish neither port on your network or your router; in a Docker `ports:` entry, put `127.0.0.1:` in front. Other containers on the same Docker network can still reach the ports, so give the proxy and the MCP server a network of their own.
- **Keep the Brick Work token in a file that only the proxy can read,** never in the assistant's settings. Keep the `Authorization` header out of the proxy's log.

## Give the assistant your own rules

*Since 1.4.0.*

Every assistant gets a short text from Brick Work when it connects. It says to name items by number, to use `undo_event` to take a change back, and never to state a condition or completeness you did not give. You can add rules of your own.

1. Write them in a text file, for example `data/mcp-rules.txt`:

   ```text
   Give prices in euros.
   New loose parts go to the storage "Inbox" unless I name another one.
   Ask me before you archive anything.
   ```

2. Add the file to `data/.env`, with its path inside the container:

   ```sh
   BW_MCP_INSTRUCTIONS_FILE=/app/data/mcp-rules.txt
   ```

3. Restart the assistant, or the MCP server when you serve it over the network. The file is read only at the start.

The file is UTF-8 text of at most 16 KB. If it is missing, unreadable, too large or not UTF-8, the MCP server does not start and names the reason.

**Rules guide the assistant; they do not stop it.** An assistant can overlook them. Only the token's scopes and `--allow-write` decide what it can do. The rules go to the assistant's provider like everything else it reads, so put no password or token in the file.

## How the assistant names things

An assistant names a set or a part by number, with a provider (`bricklink` unless it says `rebrickable`), never by a Brick Work id. You can say "what is the price of 3001?" and it works. If a number fits more than one item, the assistant is told which, and nothing is changed. Your copies, stock lines and wishes keep their ids; the assistant reads them from the lists.

## What it shares

The assistant sees whatever its token can read: sets, parts, prices, storage locations and notes. Brick Work sends nothing to the assistant's provider, but the assistant client does. Choose a client you are happy to share your collection with, and prefer a read-only token.

## What next

- [MCP tools and resources](../developer/mcp-reference.md) lists every tool and resource.
- The [API v2 reference](../developer/api-v2-reference.md) for calling the API directly.
- [Undo a change](undo-a-change.md) an assistant made.
- [Settings](../reference/settings.md) for `BW_MCP_WRITE`, `BW_MCP_INSTRUCTIONS_FILE`, `BW_API_TOKEN` and `BW_TRUSTED_PROXIES`.
- [Commands](../reference/cli.md) for `brickwork mcp` and `brickwork token`.
