# Paperzilla Lite

Get a personal arXiv brief in your AI agent. An always-on computer collects and screens new papers. Your agent uses them to write the brief and discuss the evidence with you.

Use an MCP client with Streamable HTTP and OAuth for the default setup. **No plugin or skill is required.** The optional [skill](docs/server.md#optional-skill) adds the `$paperzilla-lite` shortcut and instructions for writing a brief.

Already running Lite? [Connect your agent](#2-connect-your-agent), [ask for your first brief](#3-describe-your-interests) or [subscribe in a feed reader](#optional-atom-or-rss).

## 1. Start the server once

Use a VPS, home server or another always-on computer with Docker and Docker Compose v2. Have your model ID and provider API key ready. A subscription to your agent is separate. [Local models work too.](docs/server.md#model-settings)

For **automatic HTTPS**, point a hostname you control at your server and make TCP ports 80 and 443 available from the internet. Lite will set up the reverse proxy and handle certificate renewal. For **private access**, you can skip the domain and keep those ports closed.

On the **server**, open a terminal in the folder where you want to keep Lite and run

```sh
git clone https://github.com/pors/paperzilla-lite.git
cd paperzilla-lite
./setup
```

Without Git, [download the ZIP](https://github.com/pors/paperzilla-lite/archive/refs/heads/main.zip), extract it on the server and run `./setup` inside `paperzilla-lite-main`.

1. **Hostname** — Enter your hostname alone, such as `papers.example.org`, to publish Lite over HTTPS. Press Enter to stay private.
2. **Model** — Press Enter for OpenAI or enter your provider’s base URL. Supply the model ID and API key. The key stays on the server.
3. **Owner password** — Choose at least 14 characters and save it for browser sign-in.
4. **Connection** — Wait for **Paperzilla Lite is running** and copy the MCP URL ending in `/mcp`. Leave Docker running. To see the address again, run `./setup --connect`.

The first build downloads a small embedding model. It runs locally on the CPU and needs no API key. For classification, choose [OpenAI, Claude, Gemini, OpenRouter or a compatible server](docs/server.md#model-settings). Setup sends one small model request. Saving your interests starts regular screening. Your provider may charge for both. Keep your key and password out of chat.

[HTTPS requirements and existing installations](docs/server.md#https) · [Connection help](docs/server.md#connection-help)

## 2. Connect your agent

On the computer where you use your agent, **sign in with OAuth**. Have the MCP URL and your Lite owner password ready. If your server is private and runs on another computer, [open a tunnel](docs/server.md#private-tunnel) first. Leave that terminal open while you use the agent.

1. Open your agent’s MCP settings and add a server named `paperzilla-lite`.
2. Choose **Streamable HTTP**, paste the URL and select **OAuth**. A public URL looks like `https://papers.example.org/mcp`. On the same computer or through a tunnel, the default is `http://127.0.0.1:8765/mcp`.
3. Save and choose **Authenticate** if prompted. In the browser, check the domain, agent name and return address. Allow reading papers and changing preferences for onboarding. PDF conversion is optional.
4. Enter your **Lite owner password** and select **Connect agent**. Return to your agent and check that Lite is connected.

If your agent uses an `mcpServers` JSON file, you can [print the settings](docs/server.md#connect-a-client) from the project folder on the agent computer. Substitute your own URL and merge the result into your existing configuration.

```sh
./connect-agent --url https://papers.example.org/mcp
```

### Alternative for private servers

If you already use passwordless SSH and have Docker access on the server, you can [connect directly over SSH](docs/server.md#direct-ssh) instead. This gives the agent full Lite access. To print settings for an agent that supports stdio, replace `user@host` with your SSH destination.

```sh
./connect-agent --ssh user@host
```

## 3. Describe your interests

Start a new chat and say

> Use the paperzilla-lite MCP server to set up my interests and show my first brief.

Try “I want to know whether coding agents help teams maintain real projects. Skip leaderboard results.” Choose how many papers, how much detail and what time. Confirm the summary to start screening.

Lite ranks papers locally by meaning and keywords. Your classifier sees the shortlisted abstracts. When an abstract leaves a requirement unclear, Lite checks passages from the full paper, using arXiv HTML first and converting that PDF if needed. [How papers are selected](docs/server.md#how-papers-are-selected)

If you see saved interests, say “Keep these and show me my brief” or describe what to change. The first preview uses the latest day with papers from the last week. If it’s still preparing, try again in a minute.

## 4. Come back tomorrow

Say **“Give me my Paperzilla Lite brief.”** Then try **“Read the second paper. What did they measure?”**

The saved time sets the cutoff for new papers. To open a chat automatically, ask your agent to schedule the same prompt each morning at your chosen time and time zone. Check that the schedule was created. If your agent lacks scheduling, you can ask for the brief whenever you like.

## Optional Atom or RSS

Read matching papers in a feed reader. Your agent still writes the shorter morning brief in chat. After setting up your interests, run this once in the Lite folder **on the server**.

```sh
docker compose exec lite paperzilla-lite feed create
```

In your reader, choose **Add feed** and paste the complete **Atom** link. Use **RSS** if your reader prefers it. Both show the same papers. No password or plugin is needed.

**Keep the link private.** Anyone with it can read your matches. If it starts with `http://127.0.0.1`, use a reader on that computer or [open a private tunnel](docs/server.md#private-tunnel) on the reader’s computer. [Replace a lost link or turn off the feed](docs/server.md#private-atom-and-rss-feeds).

[Server settings and privacy](docs/server.md) · [Example brief](TEST_NOTES.md#sample-brief) · [MIT license](LICENSE)
