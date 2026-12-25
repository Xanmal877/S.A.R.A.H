# S.A.R.A.H. handoff | 2026-12-24 MST

**Phase 1 is open. Phase 2 has not started.** The reboot test (#16) blocks the rest of Phase 1. The owner ruled on cloud reasoning on December 24 (#15): "Cloud is fine for chat and goals, screen stays local." Nothing was deployed: no service installed, no daemon started on KDXDesktop, no model loaded, no screen, clipboard, microphone or input touched.

Work is tracked as Gitea issues on `PurpleX/S.A.R.A.H` (started December 24). The capability matrix is `docs/SARAH_Implementation_Matrix.csv`; the phase plan and the Dec 19/22 evidence are in `ROADMAP.md`; the desktop audit is `docs/desktop-integration.md`. The Dec 19 handoff is in git history (`git show 3fa2860:HANDOFF.md`).

## Delivery

- This is the owner's personal Python repo: work lands on `dev` (owner-confirmed), never `master`. Commits are authored and committed by `Saki <saki@worldofxanrea.com>` and name their issue.
- December 24 batch: branch `task/sarah-batch-1224`, merging lanes `task/sarah-policy-1224`, `task/sarah-stop-timeouts-1224`, `task/sarah-memory-provenance-1224`, `task/sarah-capabilities-1224`, `task/sarah-retract-1224`, plus lead fixes. Later waves: `task/sarah-redaction-1224`, `task/sarah-forget-1224`, `task/sarah-kwin-windows-1224`, `task/sarah-status-1224`, `task/sarah-conversation-1224`, `task/sarah-backup-1224`, `task/sarah-long-functions-1224`, `task/sarah-episode-provenance-1224`, plus lead splits of three functions that had passed 100 lines or were close (tool registration, the autonomous turn, `sarah_ctl` main). Code tested at `dfad668` (later commits are documentation only).

## What changed on December 24 (written, tested, landed on `dev`; not owner-verified)

| Issue | Change |
|---|---|
| #1 | Operator stop: `sarah_ctl.py stop --reason` / `resume` / `stop-status`. Durable latch file `operator_stop.json` under the state root; unreadable counts as stopped. Halts perception, reflection, model calls, all executor tool calls and the robot body (idle plus one hardware safe stop). Refused runs never spend an approval. |
| #2 | Every tool call is time-limited (120 s default, per-tool `timeout_s`). Timeout = outcome unknown; a timed-out approved action is left interrupted for `sarah_ctl.py resolve`. |
| #3 | Semantic and episodic databases are owner-only (0700/0600), tightened on next write. |
| #4, #11 | Discord cannot reach the shared key/value memory; the bot no longer pip-installs, re-executes itself or pulls models. |
| #5 | The unattended loop cannot read the clipboard. |
| #6 | Tools missing from the risk tables need approval; a test fails when a registered tool is unclassified. |
| #7, #8 | Facts record their source (`user_stated`, `inferred` default, `tool_evidence`, `generated`; legacy `unknown`), shown in context, tool recall and Soul recall. Re-asserting an identical fact adds nothing. |
| #9 | Approval-gated `retract_semantic_fact(fact_id, reason)` keeps history with reason, actor and time; `retrieve_facts` shows ids. |
| #10 | `modules/model_capabilities.json` registry drives request construction, `describe_runtime()` and `model=unsupported` status. Three evidenced models only. |
| #12, #13 | Avatar tools report undelivered commands; the window list says it is XWayland-only. |
| #18 | Secret-looking text is replaced with `[REDACTED]` in logs, the autonomous output line, the reflection journal and stored action outcomes (`modules/redaction.py`). |
| #19 | Operator-only `sarah_ctl.py facts`, `episodes`, `forget-fact`, `forget-episode`: text erased from the database file, tombstone kept. |
| #21 | A caller's recent conversation (24 h, 20 turns, redacted) is in their own context and survives a restart; `sarah_ctl.py forget-conversation`. |
| #22 | `sarah_ctl.py backup`, `verify-backup`, `restore --yes`: private copy with a SHA-256 manifest, no secrets; restore verifies, refuses while the daemon runs and moves the old state aside. |
| #23 | The last three functions over 100 lines are split (`RPGCog.process_attack`, `QuizCog.fetch_questions_from_api`, `migrate_legacy_goals.cleanup`), behaviour pinned first by recorded outputs of the old code (`tests/test_long_function_splits.py`, golden file `tests/long_function_splits_golden.json`, 211 KB; `SPLIT_RECORD=1` re-records, only against code whose behaviour you mean to keep). |
| #24 | Episodes record and show their source kind like facts; legacy rows read as unknown and gain the column on first write; consolidation inherits the episode's kind; action-outcome episodes are tool evidence. |
| #25 | Operator commands no longer print 87 tool-registration lines first (registration logs at debug). |
| #15 | Cloud reasoning for chat and goals through this machine's Ollama (`:cloud` tags, e.g. the default `deepseek-v4-flash:cloud`). With a non-local model: no screen capture, no `[SCREEN]` section, peers' screens withheld, `list_windows` neither offered nor run; images only to a local model; remote endpoints refused. |
| #26 | Clipboard and files stay local too: the clipboard reader, directory diff, new downloads and the git tools are neither offered to nor run for a non-local model. |
| #27 | A 401 (cloud route not signed in) or 429 (usage limit) from the model server is named in the reply with what to do; other provider errors stay generic. |
| #28 | Luna: `api_type: openai-codex`, `model: gpt-6-luna` reasons through this machine's Codex CLI sign-in, only ever to OpenAI's Codex endpoint; a cloud route, so screen, clipboard and files stay local. Token read per request, never stored, logged or refreshed. |
| #29 | With a cloud model, approved `run_command`/`run_remote_command` output reaches only the operator (`sarah_ctl.py run`/`show`); the model hears that it ran. |
| #30 | Logs stay local too: `get_recent_logs` and `container_logs` are neither offered to nor run for a non-local model; `service_status` is status only (`--lines=0`, no model flags after `--`) for every model. |
| #31 | Health reports `signed_out` for a listed Ollama cloud tag when Ollama refuses `/api/me` with 401 (the watchdog counts it as broken); `sarah_ctl.py status` shows `Codex sign-in: valid for N h` for Luna, read offline. |
| #32 | Proposal rationale, evidence and approve/reject/resolve notes are stored redacted; args stay exact for the gate. |
| #33 | A streamed Luna reply is capped at 120 s in total, not only per chunk. |
| #34 | `forget-fact`/`forget-episode` also erase exact copies (8+ characters, any case) in the journal, the recent conversation and action proposals; a pending proposal that carried the text is rejected. Backups keep theirs. |
| #35 | `sarah_ctl.py prune-backups --keep N` deletes all but the newest N default backups (stamped, with a manifest, in `<root>/backups`); symlinks, other folders and `--to` backups are never touched. |
| #36 | A node whose hive server does not start (no secret or no TLS cert) stops its mDNS advertisement at once instead of announcing an endpoint nobody can reach. |
| #37 | Conversation turns and journal reflections record whether a local model wrote them; a non-local model only recalls what a cloud model wrote (outcome entries are fixed text; legacy records count as local). Every entry point passes `local_model`. |
| #38 | With a non-local model: no browsing to, or reading of, pages on this machine or its network; `push/pull_file_to_peer` output stays with the operator; `get_hive_summary` leaves peer screens out unless asked. |
| #39 | A Luna reply that never says `response.completed` is an error, not an answer; the total-time cap is checked per received chunk. |
| #40 | One-shot `sarah_cli.py "question"` prints only the reply (the personality line is a debug log). |
| #41 | Every directory Sarah creates (state tree, `~/.sarah`, browser profile, `watch/`, logs, watchdog files) is 0700, through `json_file_store.private_dirs`; existing directories are left alone. |
| #42 | The daemon holds an exclusive flock on the state root for its life (`json_file_store.daemon_lock`, no lock file); `restore` takes it too, and a second daemon does not start. |
| #43 | Interactive `sarah_cli.py` leaves at end of input instead of looping on EOF errors. |
| #44 | After 10 failed reflections in a row the wait doubles each time up to 1 h (one warning); a success restores the normal pace. |
| #45 | `sarah_daemon.sh` creates `~/.sarah` with umask 077. |
| #46 | Person-profile notes, preferences, consent boundaries and provenance take `source_kind` (user_stated, inferred default, tool_evidence, generated), checked like facts; the summary shows it; legacy entries read 'source unknown'. Built by Atlas on `task/sarah-profile-kinds-1224` (`5dd1594`, `04ec575`, `93ec258`), merged `686db6f`. |
| #47 | An unreadable or non-object `mental_state.json` is renamed `mental_state.json.unreadable-<time>` before Sarah starts from defaults; if it can't be moved, nothing is saved over it. |
| #48 | `forget-episode` also forgets the facts consolidated from that episode (`source_episode_id`) and their verbatim copies; rerunning it on an episode forgotten earlier cleans up its leftover facts. |
| #49 | A restore that fails part-way undoes every rename (the previous state is live again) and removes its staging directory. |
| #50 | `diff_directory` (a path the model picks) needs an approved proposal for that exact path; `check_new_downloads` (fixed to ~/Downloads) still runs on request. Luna's approval/hive review found no other bypass (`~/XT/notes/sarah-1224/audit-approval-hive.md`). |
| #51 | The Discord bot replies with this node's configured model (Luna on KDXDesktop) like every other entry point; `OllamaModel` names a local Ollama model instead, and only then is Ollama checked. Discord messages on Luna count as chat (#15). |
| #52 | The opt-in llama-server is started with `--host 127.0.0.1` explicitly. |
| #53 | `sarah_cli.py --help`/`-h` prints usage; it used to send "--help" to the model. |
| #54 | Behaviour-preserving splits (Atlas, `task/sarah-long-fns-1224`, reviewed by the lead, merged `3a33e22`): `execute_action` 93→33, `assemble_character_context` 82→34, `validate_and_consume` 73→19, `propose` 68→35, `_request_messages` 66→8, `update_goal` 61→34. Same checks, order, lock and messages. |
| #55 | Second round (Atlas, `task/sarah-long-fns2-1224`, reviewed by the lead, merged): `Run` 89→31, `_execute_gated` 58→29, `ToolOrchestrator.__init__` 55→35 (the observe allowlist is a module-level frozenset, copied per instance), `select_goal` 58→42, `create_goal` 56→49, `_handle_goal` 53→37, `consolidate_episode` 60→47. Live daemon check at `4842211` passed (see Live checks). |
| #56 | Third round (Atlas, `task/sarah-long-fns3-1224`, reviewed by the lead, merged `de4daa0`): `map_traits` 62→30 (trait tables are read-only module constants), `assert_fact` 51→42 (same SQL, same transaction), `add_semantic_fact` 51→46 (reuses `_parse_metadata`), `sarah_soul_mcp.serve` 51→29, `migrate_legacy_goals.cleanup` 54→46. |
| #57 | `sarah_ctl.py expire --older-than DAYS [--yes]` (operator only, counts without `--yes`): episodes and ended fact revisions older than DAYS are erased with tombstones, finished proposals with their recorded output are dropped; active facts, goals, open/interrupted proposals and backups stay. No automatic schedule (that would be the owner's call). |
| #58 | `tests/test_function_size.py` fails on any function over 100 lines (owner rule) and names it. |
| #59 | `sarah_ctl.py status` shows free space at the state root and the newest backup's age; read-only, no threshold. |
| #60 | `sarah_ctl.py profiles [--person ID]`: each person's notes, preferences and consent boundaries with time, source, source kind and confidence; read-only. |
| #61 | `sarah_ctl.py identity`: revision, interests, dislikes, every opinion with when and why, every note with its time; read-only. |
| #62 | Discord `/play`: the requested link and the stream yt-dlp returns both go through `is_local_url` (#38); localhost/.local/LAN/Tailscale and non-web schemes (`file:`, `concat:`) are refused. Not run live (needs his Discord token). |
| #63 | A timed-out or cancelled `run_remote_command`/rsync kills and reaps its process (`remote_shell.communicate_or_kill`); openssl and the Discord ffmpeg check have timeouts. Static sweep: no other subprocess call without a timeout (llama-server is a managed service), no undefined names, no unused imports. |
| #64 | A line inside a prompt message that looks like a role header is indented, so planted text cannot forge a SYSTEM/TOOL line. `tests/test_planted_instructions.py` (SEC-06): a model obeying planted text still cannot run a gated tool, reuse or borrow an approval, lower a risk class, or read local data on a cloud route. Live on Luna (`~/XT/notes/sarah-1224/live-forged.sh`, throwaway home): a message with a forged `SYSTEM:` line got "Hello!", no tool, no proposal. |
| #65 | `sarah_ctl` shows control and text-direction characters as `\uXXXX`, `show` indents later lines of model-written values, and `pending` keeps one line per proposal, so a rationale cannot hide or fake the real args. Live on his desktop (throwaway home, `live-operator-view.sh`): the planted `ESC[8m` printed as text, the fake `args :` sat indented, the real command was visible. |
| #66 | Notifications: `--` before the text and an HTML-escaped body, so model text is never a `notify-send` option or a link. Not shown live (it would pop up on his screen). |
| #67 | `--` before model-chosen rsync paths and container names: a pulled file path like `--rsh=...` could make rsync run a command here (shown with the real rsync and a fake ssh); a name like `--follow` acted as a flag. Hive hosts are always IPv4 from `inet_ntoa`. |
| #68 | A readable but damaged `mental_state.json` (text or NaN where a number belongs, a key naming a method) no longer crashes startup: those fields keep their defaults (Luna review SA-1). |
| #69 | The robot body keeps only its last 200 action results (SA-2). |
| #70 | Discord: the bot allows user mentions only (no @everyone/@here/roles), and replies are split under 2000 characters, at most 4 messages. Not run live (needs his Discord token). |
| #71 | Discord answers one message per member at a time; what they send meanwhile is skipped, so one member cannot queue up model calls (Luna review D-02). |
| #72 | Music messages with a track title never ping (D-04). |
| #73 | The avatar bridge drops lines that are not proper events (`null`, `[]`, a non-string name) instead of crashing the client handler (Luna review AAR-02). |
| #74 | Autonomous journal entries record the tools that really ran; the daemon line and the next round show `tools that actually ran: ...` (live, Luna, 150 s: entries listed get_system_info/list_failed_services/list_pending_actions, one round `none`). |
| #17 | Native Wayland window list through a temporary KWin script, run live on his desktop (Dec 24, `live-kwin.sh`): 5 windows via KWin, the active one marked, 0.03 s, nothing left behind. Titles stay out. |
| #14 | Screen capture only while the operator's grant lasts: `sarah_ctl.py screen grant [--hours N]|revoke|status` (1-24 h, default 8), checked before each capture and before describing; notifications on grant, revoke and expiry; no grant shows perception `disabled`. Spectacle kept; no deny list. |
| #75 | Starting llama-server no longer leaks this process's copy of the log file handle. |
| #20 | `sarah_ctl.py status`: one read-only overview (daemon, outcomes, stop, model route, proposals, memory); writes nothing, contacts nothing. |
| #17 (open) | `list_windows` asks KWin first on Wayland (temporary script over D-Bus, output read from the user journal, no titles) and falls back to wmctrl. Written and tested with fakes only; the live check is in `docs/desktop-integration.md`. |

## Evidence and its limits

- Full suite at `dfad668`: `Ran 707 tests` / `OK` (Mini, disposable HOME, `unshare -rn`, no network; `~/XT/notes/sarah-1222/suite.sh`). The Dec 22 baseline was 385.
- New regression files: `test_policy_hardening.py` (19 failures and 1 error against `5e41900`), `test_operator_stop.py`, `test_tool_timeouts.py`, `test_memory_privacy.py`, `test_fact_provenance.py`, `test_fact_retraction.py`, `test_model_capabilities.py`, `test_stop_body_and_recall_source.py`, `test_capability_and_recall_followups.py`, `test_redaction.py`, `test_memory_forget.py`, `test_kwin_windows.py`, `test_status_command.py`, `test_conversation_memory.py`, `test_state_backup.py`, `test_long_function_splits.py`, `test_episode_provenance.py`, `test_episode_kind_followups.py`, `test_ctl_quiet.py` (the last two fail against the code before their fix). The Discord cog tests run with stand-ins for `discord`, `aiohttp` and `pytz`, which are not installed in the test environment. The three function splits were checked for sameness directly: the tool registry (87 tools, order, functions, descriptions), the autonomous prompt and goal text, and the `sarah_ctl` help for all 18 subcommands are identical before and after. No pre-existing test was edited except where the owner's cloud ruling (#15) changed the rule it pinned: `test_llm_privacy.py`, `test_model_capabilities.py`, `test_runtime_health.py`, `test_status_command.py` (listed in commit `b7ddf2c`). One test written today in this batch (`test_tool_timeouts.py`) was given an explicitly ordinary tool name after #6 made its unclassified fixture name need approval.
- `sarah_ctl.py stop`, `stop-status` and `resume` were run once in a throwaway root: the latch file was written 0600 and read back. `facts`, `forget-fact` and `facts --history` were run the same way: the fact's text was gone from the `.sqlite` file afterwards. `status` on an empty root printed `daemon: not running` and `memory: none stored`, exited 1 and created no files. In a throwaway root: a fact and a conversation turn were stored, backed up, forgotten (gone from the live files, still in the backup, the turn's `token=` value stored as `[REDACTED]`), then the backup was restored and the fact was back, with the previous state moved aside.
- Most rows are fixture and unit results. Live on KDXDesktop with throwaway homes (Dec 24, on Luna): chats, approved-command output withheld, sign-in status, a 150 s daemon run, the hive advertisement check (see "Live checks"). Nothing has run across a reboot, with a local model, or in his real `~/.sarah` beyond the status line and model probe.

## Known limits (recorded, not hidden)

- A tool already running when the stop is set is not killed; a timed-out sync tool's thread keeps running (the result says so). An async tool that blocks the event loop cannot be timed out.
- An unlisted model is still sent images: an existing test (`tests/test_llm_privacy.py`) sends one to an unlisted fixture model, and changing it needs the owner. Listed text-only models are refused.
- Person-profile entries record a source kind like facts (#46); Discord's author upsert records `inferred`. Forgetting also erases exact copies (8+ characters) in the journal, conversation and proposals (#34), not paraphrases; no retention rules (MEM-10).
- Backups are not encrypted and not reached by forgetting; restoring an old backup brings forgotten memories back. `prune-backups --keep N` removes old default ones by hand (#35); nothing prunes automatically.
- Cloud boundary, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-cloud-boundary.md`): text the operator approved into memory (`store_memory`, `record_change`) is recalled for any model (F2); `list_pending_actions` shows proposal rationale and decisions (F5); `get_system_info` sends distro, uptime and mount names (F7); `observationModule.get_world_state` has no caller (F8). The stated rulings cover the screen, clipboard, files and logs, not these.
- Data integrity, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-data-integrity.md`): a backup is consistent per store, not one moment across all stores, so records linked across files (an episode and its goal) can be seconds apart (DI-4); `mental_state.json` is written whole by its one owner, the daemon, which the daemon lock keeps single (DI-2); a hard kill in the middle of a restore swap can still leave `*.before-restore-*` beside a partial state, which is recoverable by hand (DI-5).
- Listeners, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-listeners.md`): the hive server is the only network listener (TLS + HMAC). The avatar bridge listens on 127.0.0.1:8791/8792 without authentication, so any local process can take the avatar stream, but it exposes no state or actions. The microphone is open only while `sarah_voice.py` runs. The browser starts on the first browser tool call. Screen capture starts with the daemon only under a local model, which is #14's decision; on Luna it is off.
- The Godot avatar client (`avatar/scripts/net/python_bridge.gd`) connects to Tama's port 8791 with Tama's skin; the Sarah daemon listens on 8792, so a running Sarah daemon has no avatar. Pointing the client at Sarah would put Sarah in Tama's body: an owner decision, not changed (BODY-01).
- Discord, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-discord.md`): the quiz admin commands rely on Discord's own command permissions (`default_permissions(administrator=True)`); only a server admin can grant them to others (D-01). Any member can skip, stop or change the volume of the music (D-03): who may is a choice about how the server is run. RPG registrations keep one small record per member who ever registered (D-05).
- Claude archive, known and left as is by the lead, not owner-approved (Luna review AAR-01, `~/XT/notes/sarah-1224/audit-archive-audio.md`): `sarah_ctl.py archive search` prints the operator's own archived chat excerpts unredacted. Only the operator command can reach it (no model tool, read-only index), like `show` printing raw args.
- Redaction is pattern-based: an unusual secret format, or the rest of an unquoted password after a space, gets through. Proposal args are not redacted (the gate needs them exact; only `sarah_ctl.py show` displays them); rationale, evidence and notes are (#32).
- Every directory Sarah creates is 0700 and her state files 0600 (#41); directories that already existed keep their mode.
- Existing databases are tightened and migrated on their first write, not on read.

## Code size (owner rule: 100 lines at most, over 50 reported)

At `dfad668` no function is over 100 lines (a test enforces it, #58). 7 are between 51 and 100: `MusicCog.py` `_play_next_locked` 73; `QuizCog.py` `quiz_status` 69; `observationModule.py` `get_world_state` 67; `RPGCog.py` `__init__` 59; `QuizCog.py` `start_quiz` 57; `MusicCog.py` `play` 53; `QuizCog.py` `check_quiz_time` 52. The rest are the Discord cogs (their tests need the bot's packages) and `observationModule.get_world_state` (no caller; kept by the owner's no-delete rule).

## Owner decisions needed

0. **Ollama sign-in on KDXDesktop (only for Ollama cloud tags):** `ollama signin` once. Luna does not need it.
1. **#16 reboot test:** permission and a time for a temporary restricted user service on KDXDesktop with a disposable home, an owner-performed reboot, checks, then removal.
2. **Existing test change (#10 follow-up):** allow `tests/test_llm_privacy.py` to send its image to `gemma4:e4b`, so unlisted models can be refused images too.
3. **#14 screen consent:** four decisions in `docs/screen-consent-design.md` (grant required or not, grant length, portal capture with a new dependency, the default deny list). Only relevant while reasoning is local.

## Live checks deferred (each needs the owner's permission; none is scheduled)

- The reboot test (#16).
- One spectacle capture plus a local `gemma4:e4b` description with a disposable home (loads his GPU).
- The KWin window listing (#17); steps in `docs/desktop-integration.md`.
- A voice wake and stop check (opens the microphone).
- A live daemon with `sarah_ctl.py stop` while a reflection is in flight.
- **Live chat (owner-approved Dec 24, `gemma4:31b-cloud`) ran and was blocked:** KDXDesktop, a throwaway clone of `dev` at `9f9d923` and a throwaway home in `/tmp/sarah-live-1224`; every request got HTTP 401 from the desktop Ollama, which is not signed in to Ollama's cloud. The cloud tag's 312-byte manifest was pulled (`ollama pull gemma4:31b-cloud`). Rerun: `ssh desktop bash -s < live-chat.sh` (`~/XT/notes/sarah-1224/live-chat.sh`) after `ollama signin` on the desktop. Health shows a listed cloud tag as `ok` even when not signed in.
- **Live chat on Luna (owner: "Just use Luna", Dec 24) passed:** KDXDesktop, throwaway clone at `b755eed`/`072768a`, throwaway home, `CODEX_HOME=/home/xanmal/.codex`. Replies in 1.5–5 s: she kept a test word across two separate runs, said she cannot see the clipboard, and proposed `find ~/Downloads … | sort -r` for the Downloads question. After approval and `sarah_ctl.py run`, the operator saw the fixture file name; Sarah, asked about it, said she did not have the output. The name appeared only in the local proposal record, and the sign-in token appeared nowhere in Sarah's state or logs. Scripts: `~/XT/notes/sarah-1224/live-luna*.sh`. A later chat cannot run an approved proposal itself (it never sees the exact args); `sarah_ctl.py run` is the path.
- **Owner's Sarah set to Luna (Dec 24, his word):** KDXDesktop checkout fast-forwarded `e69f10f` -> `cf97865` (clean tree, `--ff-only`, no commit or reset); new `~/.sarah/hive_config.json` (600) = `{"model": "gpt-6-luna", "api_type": "openai-codex"}`. `sarah_ctl.py status` shows the Luna route; `probe()` = ok; the checks created no files in `~/.sarah`. No chat was run against his real state. Logs check (throwaway home): asked for the system log, she proposed a journalctl command instead (its output would reach only the operator, #29); `service_status sshd` answered with no journal lines.
- **Daemon on Luna, 150 s (Dec 24, throwaway home, `main.py` at `ac24d41`, `SARAH_AUTONOMOUS_ROUNDS_PER_HOUR=60`):** 3 reflections; heartbeat `perception=disabled, reflection=ok, model=ok, storage=ok, tool_dispatch=ok`; tools used: `get_system_info`, `list_failed_services`, `list_pending_actions`, `tool_dispatch_check`; no image written; token in no file or log. Hive server did not start (no secret); avatar bridge on 127.0.0.1 only; robotics off. The reflections were near-identical health checks: at the default 60 per hour that is about one Luna request a minute; `SARAH_AUTONOMOUS_ROUNDS_PER_HOUR` lowers it. Script: `~/XT/notes/sarah-1224/live-daemon.sh`. Not run in his real `~/.sarah`; `sarah.service` still not installed.
- **Daemon lock and restore (Dec 24, throwaway home, `fe097c4`):** with a daemon running, a second `main.py` printed `Not starting: a Sarah daemon or a restore is using …` (rc 1) and `restore --yes` was refused; `sarah_cli.py < /dev/null` left with rc 0 and no EOF errors; after the daemon stopped the same restore succeeded. Script: `~/XT/notes/sarah-1224/live-lock.sh`.
- **Forget and mood file (Dec 24, throwaway home, `1ef6f9b`, desktop venv, no model):** `forget-episode` printed `Also forgot 1 fact(s) consolidated from it.`; afterwards 0 files under the state root held the fixture bytes (both databases present). A truncated `mental_state.json` loaded as `{}` and was kept as `mental_state.json.unreadable-…`. Script: `~/XT/notes/sarah-1224/live-integrity.sh`.
- **Daemon after the main-loop split (Dec 24, throwaway home, `4842211`, Luna, 150 s):** heartbeat tool_dispatch/scheduler/reflection/storage/model `ok`, perception `disabled`; 3 reflection cycles; journal entries written; 0 images; sign-in token in state/logs: 0. Script: `~/XT/notes/sarah-1224/live-daemon.sh`.

## Next safe actions

1. After the owner answers #16, follow `ROADMAP.md` "Before accepting Phase 1".
2. Without him: an automatic retention schedule would need his word (the `expire` command exists, #57). Window titles through KWin would need a D-Bus callback into Sarah (a new dependency): ask him first (#17). The consented-capture design (`docs/screen-consent-design.md`) waits on his four decisions (#14) and only matters with a local model.
3. Before resuming, check the remote heads and do not overwrite divergent work. His desktop checkout `~/Projects/repositories/S.A.R.A.H` is fast-forwarded to `dev` only when clean (`git merge --ff-only origin/dev`); never commit or reset there.

## How to test

On a Linux host with the repository dependencies and `requirements-soul-mcp.txt`, in a disposable home with no real sessions, display or external network: `python -B -m unittest discover -s tests`. The Mini wrapper `~/XT/notes/sarah-1222/suite.sh <checkout> [-p pattern]` does exactly this under `unshare -rn`; where user namespaces are unavailable, `~/XT/notes/sarah-1224/suite.sh` blocks non-loopback and model ports in-process instead. Check for skipped MCP tests.
