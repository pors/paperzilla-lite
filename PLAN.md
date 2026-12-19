# Paperzilla Lite

## Coding plan for v0.1

One person installs Lite on an always-on machine, connects a coding agent over MCP and describes what makes a paper worth reading. Lite monitors arXiv and filters new papers while the reader is away. The agent writes the morning brief and discusses the papers with the reader.

**The server keeps the full list of matches. The reader decides what makes the brief.** They can ask for two highlights, one paper per topic or every relevant paper without running classification again.

Start a new open-source repository called `paperzilla-lite`. Write the code, prompts, tests and documentation from scratch. Use Paperzilla’s OAuth experience and Chat2Digest conversation as references. Lite runs independently of Paperzilla. The proposed license is MIT.

## 1. Install and connect

Ship one Docker Compose configuration for a VPS or always-on computer.

1. Download a release and configure the public HTTPS URL, `LLM_BASE_URL`, `LLM_MODEL` and, if required, `LLM_API_KEY`.
2. Run the setup command to set an owner password and check the model connection. Store only a [salted password hash](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).
3. Start Lite with `docker compose up -d`. Include an HTTPS reverse proxy example in the quickstart.
4. Add `https://your-host/mcp` to an MCP client. The browser opens, the owner signs in, reviews the requested permissions and approves the connection.

**OAuth is built in and required for HTTP access.** The only browser screens are sign-in and consent. The model key stays on the server.

Use the [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/) and a maintained OAuth library. Follow the [MCP authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization) for Streamable HTTP.

- Publish protected resource and authorization server metadata. Respond to unauthenticated requests with a discovery challenge.
- Support Client ID Metadata Documents and dynamic client registration for compatibility with older clients.
- Use authorization code flow with [PKCE S256](https://www.rfc-editor.org/rfc/rfc9700.html), validated redirect URIs and single-use codes.
- Issue short-lived access tokens bound to this installation’s MCP endpoint. Rotate refresh tokens so approved clients can run scheduled briefs after a restart. Let the owner list and revoke connections from the server CLI.
- Use separate permissions for reading papers and preferences, updating the profile and requesting conversion. A scheduled brief can read and request conversions without permission to edit preferences.

Also support local or SSH-based stdio clients through the same tool handlers. Only the always-on service runs collection.

## 2. Set up through conversation

Ship one starter message that works across clients.

> Set up Paperzilla Lite for me. Ask what research I care about, help me narrow it down, then show me a sample morning brief.

The agent asks one question at a time and skips anything the reader has already answered.

1. **What are you trying to learn or decide?** Capture one or more interests in the reader’s own words.
2. **What would make you stop and read a paper?** Ask for a good example, a likely false positive and whether adjacent discoveries are welcome.
3. **What should mornings look like?** Ask about length, grouping, depth, time and time zone. Establish when the agent should investigate a promising paper beyond the abstract.
4. **Does this sound right?** Show the proposed criteria, exclusions, [arXiv subject areas](https://arxiv.org/category_taxonomy) and brief preferences in plain language. Explain what the selected subjects might miss.

Once confirmed, save the profile and preview the most recent nonempty day from the past week. Show real matches and let the reader refine the criteria against the same papers. If nothing qualifies, offer to inspect near misses. Save subsequent changes only when the reader confirms them.

## 3. Prepare the morning brief

Where scheduling is available, the agent offers to run this instruction at the chosen local time.

> Check my Paperzilla Lite preferences and list today’s new papers. Read the abstracts and pick the papers that fit my brief. If a promising result deserves a closer look, read the relevant section. If HTML is unavailable, request Markdown for that paper. Link each pick, explain why it matters to me and say what evidence you checked. Flag incomplete coverage or pending conversions.

“Give me my brief” runs the same workflow on demand. The server keeps monitoring while clients are offline. A scheduled conversation requires a client that can reach the server at the scheduled time.

The agent can request conversion on its own during the brief. It does not need to ask the reader about each PDF. It should finish the brief even if a conversion is pending and clearly identify any claims based only on the abstract.

## 4. Expose five MCP tools

| Tool | Behavior |
| --- | --- |
| `get_profile()` | Return interests, brief preferences, coverage and run status. On a fresh install, return the first setup question. |
| `set_profile(profile)` | Validate and save confirmed settings. Repeating the same request is safe. Presentation changes never trigger classification. |
| `list_papers(date?, scope?, cursor?)` | Default to today’s matches in the reader’s time zone. Also allow all new papers in the watched subjects. Return stable pages, counts, coverage, versioned IDs, titles, match reasons and source links. |
| `read_paper(id, view?, section?, cursor?)` | Return the abstract and metadata by default. For full text, return HTML-derived content, prepared Markdown or the current availability and job status. Reading never starts conversion. |
| `request_markdown(id)` | Request conversion of one specific paper version when HTML is unavailable. Report availability if already converted, or reuse a pending job. |

Use standard tool discovery, concise descriptions and both structured and readable text results. No client-specific plugin is required.

## 5. Collect and filter on the server

Run a Python service with SQLite on a persistent volume. Store the profile, OAuth grants and token hashes, collection checkpoints, paper metadata, decisions, daily lists and conversion jobs. Keep 30 days of paper data by default.

### Collection

Use [arXiv OAI-PMH](https://info.arxiv.org/help/oa/index.html) with the selected subject sets and `arXivRaw` version history. Start after setup, collect after the usual announcement window and catch up on restart.

- Save each subject’s checkpoint after all pages are stored. Overlap the last successful date so interrupted runs can safely resume.
- Use version history to distinguish new submissions from revisions and metadata edits. Skip withdrawals, merge cross-listings by arXiv ID and pin the version used in each brief.
- Assign arrivals to the next local morning cutoff. Recover up to seven missed days automatically and disclose older gaps.
- Follow [arXiv’s API limits](https://info.arxiv.org/help/api/tou.html). Use one connection and space legacy API requests at least three seconds apart. Distinguish no new publications, no relevant matches and incomplete collection.

### Classification

Use an OpenAI-compatible [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) endpoint with plain messages. Support hosted and local providers without requiring embeddings, tool calling or a vector database.

1. Send small batches of titles and abstracts with the matching criteria. Keep full papers and unrelated chat history out of classification.
2. Ask the model for each paper’s ID, matched interest, relevance tier and a reason grounded in the abstract. Distinguish direct evidence, adjacent findings and irrelevant mentions.
3. Validate each result and retry missing or invalid items within a limit. Cache decisions by paper version, criteria, model and prompt revision.
4. Sort by relevance with a stable tie break. Cap daily model input and report screened versus total papers if a limit or failure interrupts processing.

## 6. Read HTML first and convert PDFs on request

For a full-text request, try the [arXiv HTML version](https://info.arxiv.org/about/accessible_HTML.html) of the exact paper first. Return an outline, a selected section or bounded pages with source links. Preserve headings, captions, table text and equation alternatives where available.

**Only `request_markdown` can start PDF conversion.** Harvesting, classification, listing, reading abstracts and checking job status never start it.

1. If HTML is missing or unusable, `read_paper` checks for existing Markdown or a pending job. If neither exists, it returns the abstract, original PDF link and `conversion_available`. Treat a temporary arXiv failure as retryable.
2. When the agent requests Markdown, check for usable HTML, cached Markdown or an existing job before queuing work. Deduplicate concurrent requests by paper version.
3. Download the versioned PDF from arXiv. Pass a local file to [MarkItDown](https://pypi.org/project/markitdown/) with its PDF extra. Paperzilla already uses this library as a fallback. Lite will use it as its sole PDF converter.
4. Pass files through a private work directory. Run one job at a time in a separate [memory-limited container](https://docs.docker.com/engine/containers/resource_constraints/). Its idle process loads no PDF libraries. Each conversion runs in a fresh subprocess that exits afterward. Disable network access for the converter and give it no credentials or database access.
5. Limit file size, pages, runtime and memory. Delete temporary PDFs after processing. Cache Markdown privately by paper and converter version for up to 30 days. Keep full text for the owner’s use under [arXiv’s terms](https://info.arxiv.org/help/api/tou.html).
6. Return `queued`, `running`, `ready` or `failed` through `read_paper`. Include a suggested retry interval while pending. Recover interrupted jobs on restart. If extraction fails or a scan has no usable text, return the abstract and PDF link. Leave OCR out of v0.1.

Treat all paper content as untrusted data. Accept known arXiv IDs only. Every full-text response identifies the version, source format and location so the agent can cite what it actually read.

## 7. Build and verify

Keep MCP tools in `tools.py`, OAuth in `auth.py`, SQLite access in `store.py`, collection in `arxiv.py`, classification in `matching.py`, scheduling in `worker.py`, full-text reading in `reader.py` and PDF conversion in `converter.py`.

| Step | Deliverable | Acceptance check |
| --- | --- | --- |
| 1. Connect | Independent repository, Docker Compose, SQLite, MCP and OAuth. | Two different clients connect through browser consent. Test denial, expiry, refresh after restart, revocation and insufficient permissions. |
| 2. Personalize | Conversational setup, profile tools and a sample feed. | A reader can adjust criteria using sample papers. A second client sees the same preferences. |
| 3. Monitor | arXiv collection, model adapter and dated lists. | Test two compatible providers, duplicate listings, revisions, quiet days, downtime and interrupted runs. Changing brief length makes zero classification calls. |
| 4. Read | HTML extraction, conversion queue and isolated MarkItDown worker. | HTML succeeds with zero PDF jobs. Two requests for the same missing-HTML paper produce one job. A timeout or memory failure leaves MCP responsive. |
| 5. Release | Installation, backup, upgrade and scheduling instructions. | Install on a small VPS, run a scheduled brief and repeat it on demand. Measure idle and peak memory, disk use, model usage and conversion time. |

Keep CI offline with synthetic metadata, HTML, PDFs and model responses. Run live arXiv, provider and client checks separately.

### Release test

Ask Lite to track evidence about coding agents maintaining real repositories over several weeks and exclude single-task leaderboard improvements. A longitudinal study using different terminology should qualify. A keyword-heavy benchmark paper should drop out. Ask for the strongest result, then all matches, then the evidence behind one claim. Verify the agent can cite that evidence through both the HTML and Markdown paths without repeating classification.

The release ends there. Leave out a research website, multi-user accounts, email, other sources, OCR, vector infrastructure and a separate REST API.
