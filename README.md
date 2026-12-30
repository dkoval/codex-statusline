# Codex status line

This local Python script supplies the Codex CLI footer over MCP. It uses the displayed thread's snapshot and local Git commands. It needs no third-party packages, network requests, or separate sign-in.

![Left-aligned footers showing weekly usage and an active Git repository](preview.png)

The preview uses example data rendered by Codex CLI 0.180.0 at 96 columns. Both rows stay left-aligned. A thin `│` separates groups, while a dot pairs related values such as `10m in · 39k out`. Quota meters and reset times come before the thread totals. Groups wrap in narrow panes, where Codex can truncate the last fields.

## Reading the footer

- **State and model** show whether the agent is ready, working, thinking, or waiting, plus the active model, reasoning level and Fast mode when enabled. A red **! Full access** warns when Codex reports disabled sandboxing.
- **Project and branch** show the working directory and Git branch or detached commit. Long names keep both ends. Git data refreshes about every three seconds.
- **ctx** measures the current context window. The highlighted count shows tokens used and the muted count after the slash shows capacity. Codex's reported percentage takes precedence.
- **5h and 7d** show the share of each allowance **used**. The meter turns amber at 70% and red at 90%. The number can exceed 100%. The labels follow the actual window durations when supplied.
- **↻** marks the local reset time. A single quota window also gets a countdown. After the reset time passes, “pending” means Codex has yet to supply a new window.
- **in and out** count tokens across the whole thread. **cache** is the share of input tokens served from cache. These totals can exceed the current context window.
- **$ and cr** show Codex's reported thread cost and credit use. The provider does not estimate prices. Before usage arrives, it can show the access mode and automatic approval review.

Fields appear only when Codex supplies the necessary data. A fresh thread may have no context reading. Some accounts report only one quota window.

### Git symbols

| Example | Meaning |
| --- | --- |
| `↑2 ↓1` | Two commits ahead and one behind the locally known upstream |
| `+6 −2` | Six lines added and two deleted across tracked changes since HEAD, including staged edits |
| `?1` | One untracked entry. An entire new directory counts as one entry |
| `!1` | One unresolved conflict |
| `*` | Tracked changes with no line count, such as a binary edit |

## Install or update

You need Git, Python 3.9 or later, and the Codex CLI on your PATH. Clone the repository and run the installer.

```sh
git clone https://github.com/dkoval/codex-statusline.git
cd codex-statusline
./install.sh
```

For later updates, run `git pull --ff-only` and `./install.sh` from the checkout.

The installer stages the source and tests together, runs the test suite, and checks MCP discovery in isolated Python mode. If any check fails, the active script stays in place. A passing version replaces `~/.codex/statusline/statusline.py` atomically. This is a separate file, so edits or a broken checkout cannot affect the installed copy. If you have set `CODEX_HOME`, the installer uses that directory instead.

On the first install, the script registers the installed path with `codex mcp add`. It keeps the server and tool names, so your existing footer selection still works. Later installs leave the registration alone. Restart Codex to load the new process. Verify the registered path with `codex mcp get codex-statusline`.

If you have never enabled the provider, open `/statusline` and select **Choose a status line provider** → **Codex Statusline**. Choose **Default status line** to switch back.

### Roll back

Starting with the second distinct installation, the previous version is available alongside the active script. To restore it, run the following command and restart Codex.

```sh
cd "${CODEX_HOME:-$HOME/.codex}/statusline" && mv previous.py statusline.py
```

### Compact mode

Raw output mode automatically uses the short layout. For a narrow terminal or `codex --no-alt-screen`, append `"--compact"` to the server's `args` list in `~/.codex/config.toml` and restart Codex. Keep the absolute script path written by the installer. The compact layout keeps the project, short branch, model, reasoning, context percentage and quota percentages. Here `*` means any changes and `!` means conflicts.

```toml
[mcp_servers.codex-statusline]
command = "python3"
args = ["-I", "-u", "/absolute/path/to/.codex/statusline/statusline.py", "--compact"]
```

## Verification

Run `python3 -B -m unittest -v` in this directory. The tests exercise MCP discovery, switching threads, partial snapshots, usage calculations, compact mode and a temporary Git repository.

The provider follows the [Codex statusline protocol](https://github.com/openai/codex/blob/main/codex-rs/skills/src/assets/samples/create-statusline/SKILL.md) and its [snapshot and layout types](https://github.com/openai/codex/blob/main/codex-rs/skills/src/assets/samples/create-statusline/references/statusline.d.ts).
