# Paperzilla Lite server guide

[Back to the quick start](../README.md)

## Model settings

The guided installer uses Bash and Docker Compose v2. It creates a private `.env` in the project folder. Use an OpenAI-compatible provider that accepts non-streaming Chat Completions with system messages and plain JSON replies. The service appends `/chat/completions` to your base URL.

Choose **one** classifier and enter its base URL and model ID during setup. The same local embedding model works with every option.

| Classifier | Base URL |
| --- | --- |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | `https://api.openai.com/v1` |
| [Claude via Anthropic’s OpenAI compatibility layer](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk) | `https://api.anthropic.com/v1` |
| [Google Gemini](https://ai.google.dev/gemini-api/docs/openai) | `https://generativelanguage.googleapis.com/v1beta/openai` |
| [OpenRouter](https://openrouter.ai/docs/quickstart) | `https://openrouter.ai/api/v1` |

| Setting | Meaning |
| --- | --- |
| `LLM_BASE_URL` | For OpenAI, `https://api.openai.com/v1`. For another provider, enter its API base including any version suffix. |
| `LLM_MODEL` | An exact model ID available to your account. |
| `LLM_API_KEY` | Provider key. Leave blank for a keyless local provider. |
| `PUBLIC_URL` | The address your agent sees, without `/mcp`. Default `http://127.0.0.1:8765`. |
| `COMPOSE_PROFILES` | Set to `https` to run the bundled HTTPS proxy with your public domain. Omit for private access or your own proxy. |
| `LITE_PORT` | Port on the Docker host. If you change it for a private installation, change the port in `PUBLIC_URL` as well. |
| `DAILY_INPUT_CHARS` | Default 500,000 input characters per local day including retries. This limits input volume. Charges also depend on output and provider pricing. |
| `PDF_MEMORY` | Default `512m` for the network-isolated converter. |

For a local model on the Docker host, use an address reachable from the container. For example, on Docker Desktop a server on port 1234 might use `http://host.docker.internal:1234/v1`. Use HTTPS for remote providers. Keep file permissions at 600. Never paste the contents of `.env`, a token or a password into a chat or issue report.

For manual setup, start from `.env.example` only if you have no existing configuration. Edit the new file before building.

```sh
umask 077
cp -n .env.example .env
chmod 600 .env
```

Then run `./setup`. It reuses existing settings and checks the provider. To perform the same steps by hand, run

```sh
docker compose build
docker compose run --rm --no-deps lite setup
docker compose up -d
./setup --connect
```

## HTTPS

### Automatic HTTPS

On a new installation, entering your hostname in `./setup` enables the [HTTPS profile](https://docs.docker.com/compose/how-tos/profiles/) in Docker Compose. It starts [Caddy](https://caddyserver.com/docs/automatic-https) with the bundled configuration, requests and renews certificates, redirects HTTP to HTTPS and forwards the whole hostname to Lite. Keep the `caddy_data` volume private and persistent. It holds the certificate keys.

Before entering a hostname, point its DNS A record to your server’s public IPv4 address. If you have an AAAA record, it must also reach this server over IPv6. Allow incoming TCP 80 and 443 through the provider firewall and router. Both ports must be free. Keep Lite’s own port 8765 on loopback. Setup leaves DNS, router and firewall settings to you.

For **an existing installation**, `./setup` preserves your settings. To enable automatic HTTPS, update the existing `PUBLIC_URL` line and add the profile in the server’s `.env`. Substitute your own domain and keep all other settings.

```dotenv
PUBLIC_URL=https://papers.example.org
COMPOSE_PROFILES=https
```

Run `./setup` again, then reconnect your agent with the new URL and OAuth. If you go back to private access, run `docker compose stop caddy` before removing the profile line. Restore the loopback URL and rerun `./setup`.

**If HTTPS verification fails**, leave the services running while DNS and certificate issuance finish. Check `docker compose ps` and `docker compose logs --tail 30 caddy`. Retry with `./setup --connect` without another model request. The check runs from inside Lite. Some routers block access to their own public address from inside the network. In that case also try opening `https://papers.example.org/.well-known/oauth-protected-resource/mcp` from your agent’s computer. Use your real domain and check that the returned resource is your HTTPS URL ending in `/mcp`.

### Using an existing proxy

If a proxy already owns ports 80 and 443, leave `COMPOSE_PROFILES` unset. Set `PUBLIC_URL=https://papers.example.org` in `.env` using your own hostname. Forward the **whole hostname** to Lite so OAuth discovery and sign-in reach it. Keep the Docker port bound to loopback.

Example for [Caddy](https://caddyserver.com/docs/quick-starts/reverse-proxy) on the same host

```caddyfile
papers.example.org {
    reverse_proxy 127.0.0.1:8765
}
```

Avoid logging authorization headers, request bodies and query strings. Run `./setup` after changing the address. Reconnect in the agent using `https://papers.example.org/mcp`. Lite supports public OAuth clients with PKCE S256, client ID metadata documents and dynamic registration with `token_endpoint_auth_method=none`.

## Connect a client

The [quick start](../README.md#2-connect-your-agent) covers OAuth in your agent’s MCP settings. If your client has a prompt menu, Lite also provides `setup_paperzilla_lite` and `morning_brief`.

### MCP configuration files

If your client accepts `mcpServers` JSON with HTTP URLs, extract the download on the agent computer. From the extracted folder, use your server’s URL to print a configuration entry.

```sh
./connect-agent --url https://papers.example.org/mcp
```

Merge the entry into your existing MCP settings, restart the client if needed and sign in with OAuth. By default the helper prints settings and leaves your agent configuration untouched. Other clients can use the URL directly.

### Codex CLI

For [Codex](https://developers.openai.com/codex/mcp/), you can register the URL directly and install the optional skill in one step. Run this from the extracted download on the agent computer.

```sh
./connect-agent --client codex --url https://papers.example.org/mcp --skill
```

For the same computer or a private tunnel, use `http://127.0.0.1:8765/mcp`. Omit `--skill` to skip the shortcut. If you have only the URL, run this instead.

```sh
codex mcp add paperzilla-lite --url https://papers.example.org/mcp
```

Sign in when prompted. If authentication is still needed, run `codex mcp login paperzilla-lite`. Enter the owner password on your Lite server’s consent page. Restart Codex and check `/mcp` in a new local chat.

### Private tunnel

For browser sign-in to a server on another computer, open a terminal on the laptop, replace `user@host` with your SSH destination and run

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 user@host
```

A quiet terminal is normal. Leave it running while using `http://127.0.0.1:8765/mcp`. Closing it disconnects the client. The server continues collecting papers. If you changed the port, use the tunnel command and URL printed by `./setup --connect` on your server.

### Direct SSH

For an agent that supports stdio, you can use your SSH login for **full owner access** to Lite. You need a trusted, noninteractive SSH login and permission to run Docker on the remote host. For selective permissions, use OAuth through the [private tunnel](#private-tunnel).

On the agent computer, extract the download, open the folder in Terminal and replace `user@host` with the destination you use for SSH. The helper checks the server and prints an `mcpServers` configuration to merge into your client.

```sh
./connect-agent --ssh user@host
```

With the Codex CLI, register directly and install the optional skill with this command instead.

```sh
./connect-agent --client codex --ssh user@host --skill
```

The agent opens SSH when it connects. The command finds the running Lite container by its Docker label. You can close Terminal and move the extracted **laptop** folder. Keep the **server** folder and its data volumes.

### Manual stdio setup

On the same computer, set the command to `docker` and the arguments to `compose exec -T lite paperzilla-lite stdio` with the checkout as the working directory. Keep both services running in the background.

For another computer, set the command to `ssh` and pass `-T`, your SSH destination, and the quoted remote command as three arguments. Adjust the checkout path.

```sh
ssh -T user@host 'cd ~/paperzilla-lite && docker compose exec -T lite paperzilla-lite stdio'
```

If SSH can’t find Docker on a Mac with OrbStack, use

```sh
ssh -T user@host 'cd ~/paperzilla-lite && export PATH="$HOME/.orbstack/bin:/opt/homebrew/bin:/usr/local/bin:$PATH" && docker --context orbstack compose exec -T lite paperzilla-lite stdio'
```

## Private Atom and RSS feeds

Feeds are off by default. From the Lite folder on the server, run

```sh
docker compose exec lite paperzilla-lite feed create
```

Copy one complete URL, including `?token=…`, into **Add feed** in your reader. Both links share one read-only key. Lite stores only its hash and shows the links once. A second `feed create` leaves working subscriptions alone.

- **Private server** — A desktop reader can use the loopback link on the server itself or through the [SSH tunnel](#private-tunnel). Keep the tunnel open during refreshes. The direct SSH connection for an agent does not open a tunnel. A cloud reader cannot reach your loopback address.
- **HTTPS server** — Use a reader you trust. A synced or hosted reader may store the link and papers on its servers. Keep query strings out of proxy logs and avoid sharing the link in chat, public subscription lists or online validators.

Each item has the title, authors when available, abstract, match explanation or verified excerpt, and a link to the version on arXiv. The feed includes up to 100 matches from the last 30 local brief dates, newest day first. Dates correspond to midnight in your profile’s time zone. Within each day it follows `list_papers`, including your choice about related work. Your chat’s length limit applies only to the brief your agent writes.

Refreshes read saved results without calling the model or downloading papers. The feed can start empty and fill in as screening finishes. If it stays empty, ask your agent to check the latest collection status. Changes to your interests apply to the feed automatically. Readers may keep items they already downloaded.

**Lost or exposed a link?** Replace both links immediately, then update each reader with a new link.

```sh
docker compose exec lite paperzilla-lite feed rotate
```

To turn off both links while keeping your agent connected, run

```sh
docker compose exec lite paperzilla-lite feed disable
```

## Optional skill

The MCP server works on its own. For a named shortcut, install the [paperzilla-lite folder](../skills/paperzilla-lite) on the **agent’s computer** using the client’s skill installer. Keep `SKILL.md` and its folder together. The skill uses your existing MCP connection.

For clients that support `~/.agents/skills`, including [Codex](https://developers.openai.com/codex/skills/), run this from the extracted download on the agent computer. It copies the skill to `~/.agents/skills/paperzilla-lite` and leaves an existing skill alone.

```sh
./connect-agent --skill
```

Start a new chat and ask “Use Paperzilla Lite for my morning brief.” In clients that support named skills, try `$paperzilla-lite`. A skill does not create a scheduled task.

## Connection help

| What you see | Next step |
| --- | --- |
| HTTPS verification fails | [Check your hostname and ports](#automatic-https), then retry `./setup --connect`. |
| The Codex CLI is missing | Use the URL in MCP settings or [install the Codex CLI](https://developers.openai.com/codex/cli/). |
| SSH fails | Run `ssh user@host` from the laptop. Verify the host and key-based login. On the server, check `docker ps` and run `./setup --connect`. |
| No running Lite server | Start Lite from its server folder with `docker compose up -d`. Upgrading an earlier build? Run `./setup` from the updated folder to apply the service label. |
| Two servers found | Choose the exact server by URL. |
| Codex already has a connection | Check `codex mcp get paperzilla-lite` from your home folder. To replace it deliberately, run `codex mcp remove paperzilla-lite` and reconnect. |
| The skill appears but tools are missing | Connect the server, sign in, restart your agent and check its MCP settings. |
| The skill is missing | The plain-language prompt works without it. To add the shortcut, follow [Optional skill](#optional-skill), then restart your agent. |
| Forgot the owner password | [Reset it on the server](#reset-the-owner-password). |

To disconnect, remove `paperzilla-lite` from your agent’s MCP settings. If you also installed the shortcut, you can move just `~/.agents/skills/paperzilla-lite` to the Trash. For OAuth connections, revoke the grant on the server as described below.

## How papers are selected

1. The agent turns your questions into arXiv subjects and distinctive keywords. The optional `keywords` list accepts words, phrases and prefixes such as `quantiz*`. Without it, Lite extracts terms from your interests.
2. The CPU runs [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) locally. The API image includes a pinned, checksum-verified quantized ONNX model and tokenizer (Apache 2.0). Lite caches 384-dimensional vectors in SQLite and uses the best cosine similarity across interests and overlapping title/abstract passages. BM25 ranks keyword hits and gives title terms extra weight.
3. Each edition keeps the first 40 from each ranking, ignoring zero-score keyword results. [Reciprocal Rank Fusion](https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf) sums `1 / (60 + rank)` for each list containing a paper in its window. Ranks start at 1. Lite screens the union in that order, in batches of up to eight. Late additions can change the shortlist. Previously screened papers retain their decisions.
4. The classifier returns direct, adjacent, irrelevant or uncertain. Lite checks uncertain papers and also rechecks rejections in both the top three semantic and top ten keyword hits. It searches the full text for relevant evidence and sends up to ten passages of 1,600 characters each to the classifier. A changed verdict needs a quote found in the supplied text. A text match confirms the source, not the interpretation. Missing or inconclusive evidence leaves a paper unresolved.
5. The agent gets direct matches first, then related matches when enabled. Within each group, higher fusion scores come first. Ask the agent to inspect unresolved or filtered papers if useful. Local filtering can miss relevant work.

## What the server keeps

One installation serves one reader. SQLite stores the profile, password hash, connections, metadata, rankings and requested conversions. Keep the Docker `state` volume private. The converter shares only a temporary file queue and has no API key or network access.

- Lite collects new submissions from [arXiv OAI-PMH](https://info.arxiv.org/help/oa/index.html). The bundled subject codes and names come from [ListSets](https://oaipmh.arxiv.org/oai?verb=ListSets). It skips revisions and withdrawals. Collection recovers up to seven days. The paper history window is 30 days.
- Classification sends your criteria, shortlisted titles, IDs and abstracts to your configured model. Evidence checks also send selected full-text passages. Both stages count against the daily character limit. Lite stores usage counts when the provider supplies them. Your agent’s provider receives the tool output it requests.
- Full-text requests try arXiv HTML first. An evidence check or an agent request can queue one missing PDF for conversion. MarkItDown runs one job at a time with limits of 24 MiB, 100 pages and 100 seconds per conversion. Scans may have no extractable text. Estimated PDF headings can miss line breaks. Check the source before quoting and respect [arXiv’s terms](https://info.arxiv.org/help/api/tou.html).

## Tools and recovery

`ranked` counts locally ranked papers. `screened` counts abstracts sent for classification and successfully labeled. Compare it to `shortlisted`. `filtered` counts local skips. `full_text_checked` and `uncertain` distinguish evidence checks from still unresolved papers. If no matches are available and some remain uncertain, the status is `unresolved`. The classifier can finish a brief without reading every abstract.

| Tool | What to expect |
| --- | --- |
| `get_profile` | The first setup question or the saved preferences and current run. |
| `set_profile` | Save the reader’s confirmed profile. Include fields that have stayed the same. `invalid_profile` returns corrections and preserves the previous choices. |
| `list_papers` | Omit the date for today’s local brief or first preview. Pass `scope=all` for near misses. Continue with the same date, scope and `next_cursor`. |
| `read_paper` | Pass the versioned ID from the list. Choose `abstract`, `outline` or `full`. Use the same arguments with the next cursor. |
| `request_markdown` | Request one conversion if HTML is missing. Check with `read_paper` and `view=full` after the suggested delay. |

A preview’s source day can differ from its local brief date. While `preparing`, results are partial. Respect `retry_after_seconds`. A completed empty day is `no_publications`. A day with papers but no qualifying picks is `no_matches`. An unmonitored day is `outside_coverage`. An empty future brief is `not_yet_available`.

For `incomplete` results, check the coverage explanation and counts. Check the provider account if the model failed, or wait for the next collection if arXiv is unavailable. Failed conversions have a five-minute cooldown.

```sh
docker compose ps
docker compose logs --tail 30 lite
docker compose exec lite paperzilla-lite connections
docker compose exec lite paperzilla-lite revoke GRANT_ID
```

Replace `GRANT_ID` with the identifier of just the client you want to disconnect.

## Reset the owner password

Run the following on the server. Confirming the reset disconnects every agent and disables both feed links. Reconnect with the new password and [create new links](#private-atom-and-rss-feeds) if needed. Your research preferences stay in place.

```sh
docker compose run --rm --no-deps lite setup --reset-password
```

## Backup and update

Run a SQLite online backup before upgrading. Keep the backup private, along with a separate secure copy of your configuration.

```sh
umask 077
docker compose exec -T lite python - <<'PY'
import sqlite3
with sqlite3.connect("/data/lite.sqlite3") as db:
    db.backup(sqlite3.connect("/tmp/lite-backup.sqlite3"))
PY
docker compose cp lite:/tmp/lite-backup.sqlite3 ./lite-backup.sqlite3
```

Keep the Compose project name, the `state` volume and your `.env` when you update the source. Run `./setup` again from the same directory.

## Develop

Use Python 3.11+ and uv. The test suite runs offline with synthetic metadata, HTML, PDFs and provider responses.

```sh
uv sync --frozen --extra pdf --extra hybrid
uv run --frozen --extra pdf --extra hybrid pytest -q
uv run --frozen ruff check src tests
uv run --frozen ruff format --check src tests
```

For a native server, run `uv run --frozen --extra hybrid python -m paperzilla_lite.model_files` once before startup. Use `--extra hybrid` when running the API with uv. Set `LITE_MODEL_DIR` at download and test time to use real weights in the test suite. The Python CLI reads exported environment variables. Docker Compose reads `.env`. Prefer the isolated converter container for external PDFs.
