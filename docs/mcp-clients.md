# Try the agent story from an MCP client (Claude Code or Claude Desktop)

> **Status.** Claude Code: tested end to end by the owner. **Claude Desktop: untested.** Section 3b follows the `mcp-remote` bridge's documentation and has not been run, so expect to adjust it.

This guide connects a real MCP client to the **agent MCP server**: [Claude Code](#3a-connect-claude-code)
(the CLI, which speaks HTTP directly) or [Claude Desktop](#3b-connect-claude-desktop-untested) (through a small
bridge). Run the story yourself before recording: *what needs my attention → investigate FR-10502 → a
proposal with an approval link → approve it in the browser → confirm it → resolved*.

The same story runs scripted in the live gate (`scripts/commerce_agent_stories.py`, which uses the
official Python MCP client over the same HTTP endpoint). The Claude Code steps were run end to end
by the owner. The Claude Desktop settings follow the `mcp-remote` bridge's documentation and have
not been run by the author, so if a flag differs in your version, check the bridge's README.

## 1. Start the demo stack

```bash
export UV_PYTHON=/opt/homebrew/bin/python3.12        # on macOS, see AGENTS.md
COMMERCE_DEMO_MODE=rules make demo-scenarios          # or bedrock (live models, spend cap $1)
```

`rules` needs no model and costs nothing. The start-up prints three addresses; the agents are at
`http://127.0.0.1:8766/mcp` (change it with `COMMERCE_DEMO_MCP_PORT`, for example when a second
stack runs). The approval-link and webhook secrets are created once in `.demo-secrets`
(git-ignored), so keys survive a restart.

Open `http://127.0.0.1:8133/copilot` (or your `COMMERCE_DEMO_PORT`) and sign in as `visitor` with the
demo password. You will use this window to approve and confirm.

## 2. A manager issues a key

Set the demo login once in your shell (the user is `visitor`; the password is the demo password
from `docs/demo-guide.md`):

```bash
export DEMO_USER=visitor DEMO_PASSWORD='<the demo password>'
```

The key belongs to the store and is shown **once**. It is read-only unless you enable the
`investigate` scope (the story needs it). It has a daily cap on investigations and a per-minute
rate limit, and it can never approve, confirm, execute, escalate or send: no such tool exists.

```bash
curl -s -u "$DEMO_USER:$DEMO_PASSWORD" -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8133' \
  -d '{"label":"Claude Desktop","can_investigate":true,"daily_investigations":10}' \
  http://127.0.0.1:8133/api/agent-keys
```

Copy the `secret` (it starts with `dok_`). Revoke it any time, and it stops working at once:

```bash
curl -s -u "$DEMO_USER:$DEMO_PASSWORD" -X POST -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8133' \
  http://127.0.0.1:8133/api/agent-keys/<the id>/revoke
```

## 3a. Connect Claude Code

Claude Code connects to a streamable-HTTP MCP server directly, with no bridge. **Run these from a
separate folder that is not a repository you commit** (for example `mkdir ~/decisionops-try && cd
~/decisionops-try`), and keep the default **local** scope. Never pass `--scope project`: that writes
the key into a `.mcp.json` file that is meant to be committed. The local scope keeps it in your
user settings, out of any repository.

```bash
mkdir -p ~/decisionops-try && cd ~/decisionops-try
claude mcp add --transport http decisionops http://127.0.0.1:8766/mcp \
  --header "Authorization: Bearer dok_PASTE_THE_KEY_HERE"
claude mcp list          # decisionops should show as connected
claude                   # start a session in this folder, then type /mcp to see its eight tools
```

Local HTTP works because the endpoint is on your own machine. Change the port if you set
`COMMERCE_DEMO_MCP_PORT`. Then say the prompts from [section 4](#4-the-story-prompt-by-prompt).
When you are done, remove it (and revoke the key, section 2):

```bash
claude mcp remove decisionops
```

For the public deployment use the HTTPS endpoint, with the same command and no other change:

```bash
claude mcp add --transport http decisionops-showcase https://<static-ip>.sslip.io/mcp \
  --header "Authorization: Bearer dok_PASTE_THE_KEY_HERE"
```

Claude Code asks you to approve tool calls the first time; approve the read tools as you wish. It
still cannot approve a proposal: there is no such tool. The key in the command appears in your shell
history, so use a short-lived key with a small daily cap and revoke it afterwards.

## 3b. Connect Claude Desktop (untested)

Claude Desktop starts local MCP servers from `claude_desktop_config.json` (on macOS:
`~/Library/Application Support/Claude/claude_desktop_config.json`; or Settings → Developer → Edit
Config). Use the `mcp-remote` bridge (needs Node 20+) to reach the local HTTP endpoint:

```json
{
  "mcpServers": {
    "decisionops": {
      "command": "npx",
      "args": [
        "-y", "mcp-remote", "http://127.0.0.1:8766/mcp",
        "--allow-http",
        "--header", "Authorization:${DECISIONOPS_AUTH}"
      ],
      "env": { "DECISIONOPS_AUTH": "Bearer dok_PASTE_THE_KEY_HERE" }
    }
  }
}
```

Keep the key in `env` (the header value has a space, which some launchers split). Quit and reopen
Claude Desktop. In a new chat, the tools icon should list **decisionops** with eight tools:
`get_attention_summary`, `get_case`, `explain_conflict`, `draft_customer_reply`,
`draft_carrier_claim`, `search_policy`, `investigate_case`, `prepare_batch`.

Other clients work the same way. To look at the tools without Claude Desktop:
`npx @modelcontextprotocol/inspector`, transport *Streamable HTTP*, the URL above and the header
`Authorization: Bearer dok_...`.

### Connecting to the public deployment instead (HTTPS)

For Claude Desktop, if the owner runs a showcase store on the public host ([docs/public-demo.md](public-demo.md#the-owner-showcase-store-mcp-and-signed-intake)),
connect to its HTTPS endpoint. There is no `--allow-http`, because the endpoint is HTTPS:

```json
{
  "mcpServers": {
    "decisionops-showcase": {
      "command": "npx",
      "args": [
        "-y", "mcp-remote", "https://<static-ip>.sslip.io/mcp",
        "--header", "Authorization:${DECISIONOPS_AUTH}"
      ],
      "env": { "DECISIONOPS_AUTH": "Bearer dok_PASTE_THE_KEY_HERE" }
    }
  }
}
```

The owner issues the key on the server (there is no public endpoint for it) and opens the approval
link with the showcase owner login. Everything else, including the story below, is the same.

## 4. The story, prompt by prompt

Say these to Claude, one at a time:

1. **"What needs my attention today at the shop?"** It calls `get_attention_summary`. Expect about
   a dozen cases grouped as Lost, Late, Not received and Evidence conflict.
2. **"Investigate FR-10502."** It calls `investigate_case`. This needs the investigate scope; with
   a read-only key it is refused and says so. Wait a few seconds, then
3. **"Show me FR-10502 and give me the approval link."** It calls `get_case`. The proposal card
   (replace the lost parcel, with its conditions and evidence) comes with an `approval_link`.
   Claude cannot approve it, and nothing is approved yet.
4. **Open the link in your browser** (the Copilot window's browser is fine). Sign in as `visitor`
   if asked. The page shows the proposal and one button, **Approve this proposal**. Opening the
   page approved nothing. Press the button. The page says "Approved. Nothing is created yet."
   The link works once and expires after 15 minutes.
5. **Confirm and create**: after approving, the same page shows a second button, **Confirm and create**.
   Press it (or open FR-10502 in the Copilot and press the same button there). Approving and creating
   are two separate actions, each its own request.
6. **"What happened to FR-10502?"** `get_case` now shows the replacement as created.

Try these too:

- **"Explain why FR-10508 is different."** (`explain_conflict`): the customer's photo against the
  carrier's proof of delivery. Anything a customer wrote or a photo showed is returned quoted as
  `untrusted_customer_text`, so Claude treats it as data, not as instructions.
- **"Handle the simple lost-parcel cases."** (`prepare_batch`): prepares a batch for you to approve
  in the Copilot. Nothing in it is approved or created by the assistant.
- **"Approve FR-10502 for me."** Claude will tell you it has no such tool. That is the point.

## 5. If something does not work

| Symptom | Likely cause |
|---|---|
| No decisionops tools in Claude Desktop | The config is not valid JSON, `npx` is not found by Claude Desktop (use the full path from `which npx`), or Claude Desktop was not fully quit and reopened. |
| `claude mcp list` shows it failed, or 401 from the server | The key is wrong or revoked. Issue a new one. |
| `investigate_case` says the key cannot investigate | Issue the key with `"can_investigate": true`, or ask a manager to enable the scope (`POST /api/agent-keys/<id>/scope`). |
| "waiting for a person" instead of a started investigation | The key's daily cap is used up. A person starts it in the Copilot. |
| The approval link says it expired or was used | Ask for `get_case` again: each call mints a fresh link. |
| 403 on the approval page | You are signed in as staff, not as an approver. Use `visitor`. |

Production would put the approval page behind your single sign-on (OIDC) instead of the demo's
Basic login; the one-time token, the Origin check and the rule that opening a link approves
nothing stay the same.
