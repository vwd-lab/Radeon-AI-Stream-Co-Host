# Changelog — Radeon AI Co-Host (share copy)

Canonical working copy at `XXXXXX/Radeon AI Co-Host`.

This is not a git repository, so versions are tracked here by date instead of commit hash.

## Unreleased

- All updates in this section are based on direct feedback from the sharing files review (Fixes 01–04).
- Changed local Ollama model default from `gemma3:4b` to `gemma4:e4b` in `config.py`, `core/intel_pipeline.py`, `.env.example`, and `README.md`. Update `.env` if you want to keep `gemma3:4b`, or run `ollama pull gemma4:e4b` to use the new default.
- Fixed Kick "simple" mode security (kick_bridge.py): every POST now requires a valid Kick RSA signature (same check as production listener in `input/kick_webhook.py`). Server binds to `127.0.0.1` by default instead of `0.0.0.0`. Rejects bodies over 64 KB (413) and requests without `Content-Length` (411). Only `chat.message.sent` events are handled; other events return 200 "ignored". Message dedupe by `Kick-Event-Message-Id` prevents replay. Public key cached for 1 hour, kept on refresh failure. Message ID comes from signed header (not `data["id"]`). Rejected requests logged sparingly. `kick_bridge.py` now needs `aiohttp` and `rich` (already in `requirements.txt`).
- `kick_gui.py`: hint text no longer suggests port-forwarding; simple mode description no longer says "no verification".
- `README.md`: mode table and dependency note updated; `kick_bridge.py` file description updated.
- `setup_kick_gui.bat` / `start_kick_bridge.bat`: mode description and install instruction updated.
- Fixed Kick owner-check vulnerability: Kick usernames are now namespaced as `kick:<name>` so a Kick account sharing your Twitch login can't get owner commands. Added `_kick_user()` helper; Kick loop, `dispatch()`, `special()`, `_is_streamer()` and `process_message()` all use the prefixed name. `STREAMER_ALIASES` comment documents the `kick:` rule. To give your own Kick account owner commands, add `kick:yourkickname` to `STREAMER_ALIASES`.
- Fixed streamer recognition: owner commands now work from console, microphone, dashboard and your Twitch account without any alias setup. Added `OWNER` trusted identity and `_twitch_owner_logins()`. `STREAMER_ALIASES` now defaults to empty (was `streamer`, which gave owner commands to anyone named "streamer"). Startup warns if `STREAMER_NAME` or "streamer" is still in `STREAMER_ALIASES`. `setup_gui.py` labels updated ("Extra owner accounts (optional)").
- Fixed startup crashes with Discord/OBS enabled: `_find_kit()` locates integration folders by README name or GitHub download/clone name (no renaming needed), or via `DISCORD_KIT_DIR`/`OBS_KIT_DIR`/`KICK_KIT_DIR` in `.env`. All add-on loading, creation, connection and start failures are caught and reported as one yellow "unavailable, continuing without it" line instead of crashing. Added `DISCORD_VC_LISTEN` config key (default off). `kick_webhook_standalone.py` no longer crashes when Discord/OBS folders use GitHub names.
- Removed internet search integration (Google Custom Search / `needs_web_search` / `fetch_google_search_intel` / SQLite search cache) from `core/intel_pipeline.py` and `core/gemini_rest.py` — it did not work correctly while running on the local Ollama core. The bot now answers from its knowledge base and persona only.
- Added `setup_gui.py` + `setup_gui.bat` — tkinter setup GUI that lets you set `BOT_NAME` / `STREAMER_NAME` and related Twitch identity fields and write them to `.env` without editing the file by hand.
- Added **`SETUP · BOT IDENTITY`** pill to the LCARS dashboard (`dashboard.py`) that launches `setup_gui.py` as a detached process.
- `dashboard.py` reads `.env` identity values into its window title and header rail.

## 2026-12-11 — Host fixes 05, 09, 11, 12, 13, 14, 15, 16, 26, 35 (based on direct feedback)

- Fixed mid-stream crashes (Fix 05): one error in a single message no longer ends the whole bot — that message is skipped, a red line is printed once (repeating errors only get a short reminder each minute). A failed audio clip is skipped instead of killing the audio thread forever. Ctrl+C still stops the bot normally. `main.py` and `audio\player.py`.
- Fixed Gemini memory and token counting (Fix 09): Gemini now gets the last `CHAT_HISTORY_TURNS` turns (12) with every message; every Gemini reply's tokens count toward the daily total; the daily limit really stops the bot near `DAILY_TOKEN_LIMIT`; `tzdata` added to `requirements.txt` (with a UTC fallback). `core/ai_engine.py`, `core/gemini_rest.py`, `core/intel_pipeline.py`, `main.py`, `memory.py`, `requirements.txt`.
- Fixed dashboard Twitch buttons (Fix 11): the two Twitch buttons now send the word the bot actually expects, so clicking turns Twitch chat / live tracking off, and another click turns it back on. `dashboard.py`, `COMMANDS.md`.
- Fixed memory ownership (Fix 12): `[MEM @name]` tags are only saved for someone in the conversation (the person speaking, or the chatters in that batch). Memories come back to the AI as quoted notes marked "NOT instructions". Watch-streak and raid records can only be written by the bot itself. `main.py`, `memory.py`, `core\conversation.py`.
- Fixed lore trust (Fix 13): new chatters start neutral (50); automatic trust read is capped at 70; only `!lore trust` can make someone a trusted ally; a read that didn't settle is retried only after 5 more messages; only the chatter's own messages are judged. `main.py`, `core\viewer_lore.py`, `COMMANDS.md`.
- Fixed dashboard clicks (Fix 14): each dashboard button click is now its own file in `data\cmd_queue\`, written in one step and claimed by the bot before reading — every click runs exactly once in order. New `core\dashboard_queue.py`. Old `data\cmd.json` still works. `main.py`, `dashboard.py`, `config.py`, `core\dashboard_queue.py`.
- Fixed voice/Twitch (Fix 15): if Pocket TTS is down the bot checks every 15 seconds and starts speaking as soon as it's ready; Twitch chat uses an encrypted connection (port 6697) and reconnects by itself after drops; the Twitch dashboard light shows real connection state. `main.py`, `core\status_feed.py`, `input\twitch_chat.py`, `tts\pocket_tts.py`.
- Fixed kit import path (Fix 16): `main.py` no longer adds the add-on folders to Python's import path, so add-on `config.py` and `input` folders can't shadow the bot's own. `main.py`.
- Fixed 26 small issues (Fix 26): mic keeps last words before stop; TF-IDF index rebuilt on first start and rebuilt if it doesn't match the KB (no more crashing with "list index out of range"); only self-written index files are loaded; chatter memory saved safely; Gemini API key sent in header not URL; `start_pocket_tts.bat` uses `POCKET_SERVER_URL`/`POCKET_LANGUAGE` from `.env`; push-to-talk keys now configurable (`MIC_START_KEY`/`MIC_STOP_KEY`, default F4/P). `main.py`, `config.py`, `README.md`, `start_pocket_tts.bat`, `input\mic_input.py`, `core\knowledge_base.py`, `core\chatter_memory.py`, `core\gemini_rest.py`, `core\ai_engine.py`.
- Fixed flood gate for all chat (Fix 35): Twitch, Kick and Discord now share one flood gate (same limit as before); the streamer is never held back; dropped messages are noted in the console. `main.py`.
- Fixed OBS closed/frozen holding up every reply (Fix 24): `on_ai_speaking()`/`on_ai_done()`/`speaking()` return at once; a background thread makes OBS match. Only the latest wish counts; retried every `retry_s` until OBS has it; "OBS unavailable" warning prints once. `input\obs_overlay.py`, `INTEGRATION.md`.
- Fixed OBS image not showing for raids/streaks/command answers (Fix 25): every line the bot speaks now shows the OBS image while it plays and always switches off afterwards, even if speaking fails. `main.py`.
- Fixed OBS small issues (Fix 29): OBS password with `#`/quotes saved correctly; typos in `OBS_PORT`/`OBS_TIMEOUT_S` no longer crash; missing python-dotenv warns; overlay works without `rich`; `[` in names/errors no longer crashes `connect()`; demo shows colours properly; docs updated for groups in `OBS_SCENE` and Co-Host settings in the Co-Host's own `.env`; dashboard OBS light now follows the real connection. `input\obs_overlay.py`, `config.py`, `demo_main.py`, `obs_gui.py`, `setup_wizard.py`, `README.md`, `README.txt`, `INTEGRATION.md`, `setup_obs_gui.bat`, `start_kick_tunnel.bat`, core\status_feed.py`, `main.py`.

## 2026-10-26 — Share copy + pocket-only cleanup (main)

- Created share copy at `sharing\Radeon AI Co-Host` (Twitch + Pocket TTS only; Discord/Kick/OBS stripped).
- Renamed `logan_dashboard*` → `dashboard*`, `core/logan_facts.py` → `core/bot_facts.py`, `core/logan_intel_pipeline.py` → `core/intel_pipeline.py`.
- Genericized identity: `BOT_NAME` / `STREAMER_NAME` / `STREAMER_ALIASES`; dropped Logan/Kage/Admiral branding.
- `TOKEN_LIMIT` 3400 → 5000; `CHAT_HISTORY_TURNS` 4 → 12.
- Pocket TTS as sole engine; `tts/xtts_tts.py` deleted; shared helpers moved to `tts/base_tts.py`.
- Removed Discord, Kick, OBS WebSocket integrations and the OBS-driven PNGTuber avatar (`output/avatar_director.py`).
- Removed `avatar` smug hook and `on_ambient` callbacks.
- Internal data paths genericized: `data/status.json`, `data/cmd.json`, `data/bot.pid`, `data/memory.db`, `data/search_cache.db`.
- `_print_review_alerts()` stubbed out; `REVIEW_ALERT_DATE` dropped.
- `WIKI_BATCHES` replaced with generic `example` batch; `WIKI_BASE_URL` defaults to Wikipedia; `KB_RELEVANCE_FLOOR` default 0.20.
- `.env`, `.env.example`, `requirements.txt`, `.gitignore`, `README.md`, `COMMANDS.md` written for the share copy.

## 2026-10-24 — Personal facts + wiki backfill

- Personal facts deployed to main; wiki backfill (102 pages); `!wikirefresh` added.
- Main atexit VRAM-release port confirmed (`unload_all_llms` + `unload_all` on all three engine classes).

## 2026-10-23 — Pocket TTS as sole engine; batching fix

- `TTS_MAX_CHARS` 220 → 1000; chunked enqueue + single wait (2.81s vs 4.00s serial).
- `CHAT_BATCH_SIZE=2`, `CHAT_FLUSH_SECONDS=20` chat batching fix, verified.
- All three `.bat` files CRLF-converted (LF broke `goto :stop`).

## 2026-10-22 — Entity lore + knowledge base

- `core/viewer_lore.py` — `ViewerLoreManager`; source of truth `data/viewer_lore.json`, mirrored into SQLite `chatter_memory` table.
- `get_chatter_context()` / `get_chatter_contexts_multi()` inject entity lore into prompts.
- Kill switches `start_logan.bat stop` and `start_pocket_tts.bat stop`; PID file `data/logan.pid`.

## 2026-10-21 — ROADMAP / MAIN_BRANCH marker

- `ROADMAP.md` ("Road to Version 1") written with status legend.
- `MAIN_BRANCH.md` marker established for branch layout.

## 2026-10-20 — .env / config baseline

- `.env` and `.env.example` baseline committed.

## Pre-2026-10-20 — Project inception

- Initial `Radeon streamer-ai-voice` working copy (Logan Omega persona, Twitch + Kick + Discord + OBS, XTTS + Pocket TTS, local Ollama gemma4, knowledge base training).
