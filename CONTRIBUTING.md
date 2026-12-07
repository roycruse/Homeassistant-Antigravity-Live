# Contributing to Home Assistant Antigravity Live

Contributions, bug reports, and feature ideas are very welcome!

## Development Workflow

1. Fork the repository and create a topic branch from `main`.
2. Keep integration changes inside `custom_components/agy_conversation/` and bridge changes inside `bridge/`.
3. Never hardcode personal URLs, API keys, tokens, IP addresses, or house-specific entity IDs.
4. Verify syntax before opening a pull request:
   ```bash
   python3 -m py_compile custom_components/agy_conversation/*.py bridge/server.py
   sh -n bridge/install.sh bridge/start.sh
   ```
5. Open a pull request describing what changed, why, and how you tested it on Home Assistant.

## Code Style

- Follow standard Home Assistant custom integration conventions (`manifest.json`, `strings.json` / `translations/en.json`, async non-blocking I/O).
- Avoid blocking filesystem or SQLite calls on Home Assistant's asyncio event loop — always offload them with `hass.async_add_executor_job(...)`.
