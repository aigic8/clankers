# Clankers

Clankers reads open ClickUp tasks with `#AI` in the title and runs them on an Open Terminal ACP agent. It builds a Markdown prompt from the task title and description, creates the target directory, sends the prompt to the agent, and reports the run summary to Telegram.

## Features

- Fetches open tasks and subtasks from all ClickUp workspaces visible to the API token
- Matches case-insensitive `#AI` tokens in task titles
- Processes each task once using a persistent state file
- Parses per-task parameters from the leading lines of the ClickUp description
- Creates task directories through the Open Terminal files API
- Runs tasks through an ACP agent over the Open Terminal WebSocket relay
- Handles ACP model catalog updates, including servers that send one model first and the full list later
- Applies a default or per-task model and thinking level when advertised by the agent
- Sends a Telegram report after each run with success and failure counts
- Runs up to three tasks concurrently while serializing tasks that share a directory
- Supports one-shot runs and a built-in daily daemon scheduled at 02:00 UTC
- Emits JSON structured logs to stdout
- Includes Docker and Docker Compose support with dynamic config and state volumes

## How It Works

1. Load and validate configuration from `.env` using Pydantic
2. Fetch teams and open tasks from ClickUp
3. Skip closed tasks, tasks without a `#AI` title token, and already processed task ids
4. Parse the description header and build the Markdown prompt
5. Select the first available Open Terminal ACP agent
6. Create each task directory with the Open Terminal files API
7. Start an ACP session, wait for the full model catalog update, set model and thinking level, then send the prompt
8. Mark the task as processed only after a successful `end_turn` result
9. Send a Telegram summary with fetched, matched, successful, and failed counts

## Requirements

- Python 3.12 or newer
- `uv`
- A ClickUp API token
- An Open Terminal server with at least one available ACP agent
- A Telegram bot token and target user id

## Setup

```bash
cp example.env .env
# Edit .env with your API keys and settings
uv sync
```

Secrets belong only in `.env`, which is ignored by git. Do not commit real tokens.

## Configuration

All settings are validated with Pydantic.

| Variable | Description | Default |
| --- | --- | --- |
| `CLICKUP_API_KEY` | ClickUp personal API token | required |
| `OPEN_TERMINAL_API_KEY` | Open Terminal API key | required |
| `OPEN_TERMINAL_BASE_URL` | Open Terminal server URL | `https://maki.noon-sangak.com` |
| `BASE_DIR` | Base directory on the Open Terminal server | `/root/ws` |
| `DEFAULT_MODEL` | Default model id for ACP sessions | required |
| `DEFAULT_THINKING_LEVEL` | Default thinking level for ACP sessions | required |
| `CLICKUP_BASE_URL` | ClickUp API base URL | `https://api.clickup.com/api/v2` |
| `MAX_CONCURRENCY` | Maximum concurrent task runs | `3` |
| `TASK_TIMEOUT_SECONDS` | Timeout for one task run in seconds | `3600` |
| `ACP_CONFIG_SETTLE_SECONDS` | Time to wait for ACP config catalog updates | `2.0` |
| `SCHEDULE_TIME_UTC` | Daily daemon run time in UTC, format `HH:MM` | `02:00` |
| `STATE_FILE` | Processed task id state file | `data/state.json` |
| `LOG_LEVEL` | Logging level | `INFO` |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token | required |
| `TELEGRAM_USER_ID` | Telegram numeric user id for reports | required |
| `TELEGRAM_API_BASE_URL` | Telegram Bot API base URL | `https://api.telegram.org` |
| `CLANKERS_UID` | Compose only, host UID for bind-mounted files | `1000` |
| `CLANKERS_GID` | Compose only, host GID for bind-mounted files | `1000` |

## Description Parameters

Task parameters are read from consecutive lines at the start of the ClickUp description. A blank line, a non-matching line, or an unknown field ends the parameter block.

Supported fields are `dir`, `model`, and `thinking_level`.

```text
dir: test-app
model: opencode-go/glm-5.3
thinking_level: high

Create a file named hello.txt with the content Hello world.
```

Rules

- Keys are case-insensitive and values are whitespace-trimmed
- `dir` must be a safe relative POSIX path and is joined under `BASE_DIR`
- Paths with absolute roots, `..`, empty segments, or backslashes are rejected
- Missing `dir` falls back to a slugified title plus the task id
- `model` and `thinking_level` override the defaults for that task
- Unknown leading fields remain part of the task description body

## Prompt Format

The prompt sent to the ACP agent contains only the task title and description body, with parsed parameter lines removed.

```markdown
# Task title

## Description

Task description body
```

## Open Terminal and ACP Behavior

- Agent provider selection calls `/agents` and uses the first available agent
- Multiple available agents produce a warning and the first one is selected
- No available agents produce an error
- Directories are created with `/files/mkdir`, which succeeds when the directory already exists
- Sessions are created with `approval_mode` set to `full`
- The client waits for `config_option_update` before selecting a model, handling servers that initially return only the last-used model
- If the agent advertises a `thought_level` option, the requested thinking level is validated and applied
- If no `thought_level` option exists, a warning is logged and the run continues
- Sessions are deleted after completion or failure

## Telegram Reports

After each run Clankers sends a send-only Telegram message through the Bot API. No polling or webhooks are used.

The report includes fetched tasks, matching `#AI` tasks, successful runs, and failed runs. Telegram errors are logged and do not change the task run result.

## Running

Run once

```bash
uv run clankers run-once
```

Run the daily daemon at 02:00 UTC

```bash
uv run clankers daemon
```

Use a custom environment file

```bash
uv run clankers --env-file /path/to/.env run-once
```

Exit codes

- `0` means all matching tasks completed successfully or none needed to run
- `1` means a run error occurred or at least one task failed
- `2` means configuration or state validation failed

## Docker

Build and start the daemon

```bash
docker compose build
docker compose up -d
```

Run one cycle through Compose

```bash
docker compose run --rm clankers run-once
```

View logs

```bash
docker compose logs -f clankers
```

Compose uses these dynamic volumes

- `./.env` mounted at `/app/.env` read-only for configuration
- `./data` mounted at `/data` read-write for `state.json`

The container runs as non-root user `clankers`, keeps `STATE_FILE` at `/data/state.json`, uses restart policy `unless-stopped`, and rotates Docker logs.

## Development

Run type checking

```bash
uv run basedpyright
```

Run tests

```bash
uv run pytest -q
```

## Project Layout

```text
src/clankers/
  cli.py              CLI entry point and exit codes
  config.py           Pydantic configuration and validation
  clickup.py          ClickUp API client
  open_terminal.py    Open Terminal HTTP and ACP WebSocket client
  params.py           Description parsing, path validation, and prompt building
  runner.py           Task filtering, concurrency, execution, and reporting
  scheduler.py        Daily UTC scheduler
  state.py            Persistent processed task state
  telegram.py         Send-only Telegram client and report formatting
  logging_setup.py    JSON logging to stdout
tests/                Unit tests
```
