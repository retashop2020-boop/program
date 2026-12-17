# Ilan Bootstrap

Ilan Bootstrap is a local Python agent workspace. It connects an agent loop to one of three model providers (Ollama, OpenRouter, or Gemini) and exposes a small set of workspace tools for listing and reading files, proposing patches, and running a registered test profile.

This snapshot includes the Relay session manager, HTTP server, and lifecycle components with unit and integration tests. On Windows, `windows/IlanOrchestrator.ps1` is the supported launcher: it verifies Ollama and the target model, starts and authenticates the Windows Relay, then runs the WSL `main.py` process. When Ilan exits, the orchestrator stops only the Relay process it started; a Relay that was already running is left untouched. Running `main.py` directly does not start or supervise the Windows Relay.


## Requirements

- Python 3.10 or newer.
- `igor-input-handler` 1.0.0rc2, installed from `../igor-input-handler/igor-input-handler-v1.0rc2`.
- `pytest` to run the project test suite.
- Docker Engine is needed only when using Ilan's Docker-backed test-execution tool. The default test image is `ilan-test:0.1`.
- A model provider and its corresponding local service or API credentials are needed to run interactive model conversations.

Runtime dependencies are listed in `requirements.txt`. Development dependencies are listed in `requirements-dev.txt`.

## Install and run tests

From the repository root:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

To install development dependencies and run tests:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```


## Configure a model provider

Select the provider with `ILAN_MODEL_PROVIDER` (`ollama`, `openrouter`, or `gemini`). The default is `ollama`.

### Ollama

- `ILAN_OLLAMA_URL` — base URL; defaults to `http://172.24.32.1:18765`.
- `ILAN_RELAY_TOKEN` — authentication token for the Windows Relay.
- `ILAN_OLLAMA_MODEL` — model name; defaults to `gpt-oss-20b-local:latest`.
- `ILAN_OLLAMA_TIMEOUT` — request timeout in seconds; defaults to `2000`.
- `ILAN_THINKING_MODE` — `auto`, `on`, or `off`; defaults to `auto`.

### OpenRouter

- `OPENROUTER_API_KEY` — required API key.
- `OPENROUTER_MODEL` — required model identifier.
- `OPENROUTER_SITE_URL` — optional HTTP Referer metadata.

### Gemini

- `GEMINI_API_KEY` — required API key.
- `GEMINI_MODEL` — optional model identifier; defaults to the value in `model/gemini.py`.

Set credentials through your shell environment or a secret manager. Do not commit API keys, tokens, or `.env` files.

## Igor approval channel

The supported Windows orchestrator shares the Watcher SQLite database with WSL Ilan through `ILAN_APPROVAL_DB`. Operations requiring approval pause and appear in the Firefox extension's **Igor approvals** panel; Ilan also sends a request-bound Telegram notice to Igor's configured group. Igor can reply to that exact notice with an explicit `/ilan_approve@IlanForChatBot` or `/ilan_reject@IlanForChatBot` command containing the request ID and SHA-256 digest. The extension's Native Messaging Host consumes Telegram decisions from the shared SQLite inbox, independently of ChatGPT trigger delivery. The user retains the existing Firefox Approve/Reject controls. Both routes use the same atomic first-valid-decision rule; free-form text is never authorization. Telegram Bot-to-Bot Communication Mode must be enabled for both bots in BotFather. Missing notification, invalid command, rejection, or expiry never authorizes an operation. See `windows/TelegramReplyWatcher/README.md` for setup and limits.

### Isolated NO-OP Telegram approval transport test

When the main Ilan Runtime is stopped, Tower intake is stopped, Firefox reports **Native host: connected**, and no other approval is pending, run this from PowerShell:

```powershell
.\windows\run_telegram_approval_noop_test.ps1
```

The launcher retrieves the existing Telegram credential and invokes a dedicated one-shot test process. It sends a fixed `approval_transport_test` request whose details state that no project files or operational commands are involved. The process runs only the Telegram poller; it does not construct an AgentLoop or a Worker. Accepted ordinary Igor messages are still committed to the durable Telegram SQLite queue and remain unclaimed. The Firefox extension's Native Host consumes the matching explicit Telegram decision from the shared approval inbox. Only approval and inbound-event records are persisted in SQLite; no project/workspace files are changed. The test stops after approval, rejection, or timeout. Igor must reply to the final command-prompt message with one of the exact request-bound commands. Do not run this test while the main Telegram Runtime or another poller is active.

## Workspace and tools

- `ILAN_WORKSPACE` sets the workspace directory. The default is `~/ilan-lab/ilan-workbench/workspace`.
- Registered tools include `list_files`, `read_file`, `apply_patch`, and `run_tests`.
- Patch application and administrative operations require an explicit request-bound approval from Igor through Telegram or from the user through the Firefox extension. If no valid approval channel responds, gated operations fail closed.
- The test execution tool uses Docker with the image `ilan-test:0.1`; `Dockerfile.test` defines that image. Build it from the repository root with:

```bash
docker build -f Dockerfile.test -t ilan-test:0.1 .
```

The configured Docker command currently uses `sudo -n docker` on Linux. Adjusting that policy is an environment/deployment decision, not an automatic setup step.

## Relay status and limitations

The Relay session manager, HTTP server, and lifecycle components are implemented. The Windows orchestrator owns the Windows Relay process lifecycle and starts the WSL Ilan process only after Relay authentication succeeds. It records the PID returned by its own Relay start operation and requests shutdown only for that PID. A Relay that was already running before the orchestrator started is not stopped when Ilan exits. Ollama is started or reused by the orchestrator and is intentionally left running because this snapshot does not yet define an Ollama stop policy.

The session manager generates and validates session, owner, and recovery credentials. A successful recovery reconnect rotates the owner and recovery tokens. The current session manager keeps this state in memory and does not provide filesystem persistence.

The following areas are not yet verified as complete:

- End-to-end Windows PowerShell orchestration on the target machine.
- Live end-to-end Telegram-to-AgentLoop processing and restart/recovery behavior on the target Windows/WSL installation.
- Secure persistence and transfer of recovery credentials across application or WSL restarts.
- End-to-end communication through the Relay to the Windows Ollama service.
- Deployment-specific firewall behavior and network exposure restrictions.
- Full WSL shutdown/reboot recovery and multi-process stress testing.

Relay `/api/chat` requests require the configured `ILAN_RELAY_TOKEN`. The Windows orchestrator retrieves the Telegram bot token from the `IlanTelegramReceiver` / `ILAN_BOT_TOKEN` Windows credential and forwards it to WSL for the Ilan process lifetime. Do not expose the Relay beyond its trusted interface or treat this snapshot as a production-ready deployment. No firewall rules are changed automatically by this project.

## Project layout

- `agent/` — agent loop.
- `core/` — authorization, workspace boundary, test execution, and Relay components.
- `model/` — Ollama, OpenRouter, and Gemini clients.
- `tools/` — tool registration and dispatch.
- `tests/` — unit and local integration tests.
- `Dockerfile.test` — isolated pytest execution image.

## Safety notes

Review workspace paths and proposed patches before approval. Keep credentials outside the repository. Do not expose the Relay listener beyond its intended trusted interface, and do not use this snapshot as a production Relay deployment without completing the remaining deployment and security work above.
