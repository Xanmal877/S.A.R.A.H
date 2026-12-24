# S.A.R.A.H. handoff | 2026-12-24 MST

**Phase 1 is open. Phase 2 has not started.** Two owner decisions block the rest of Phase 1: whether Sarah may reason with a cloud model (#15), and the reboot test (#16). Nothing was deployed: no service installed, no daemon started on KDXDesktop, no model loaded, no screen, clipboard, microphone or input touched.

Work is tracked as Gitea issues on `PurpleX/S.A.R.A.H` (started December 24). The capability matrix is `docs/SARAH_Implementation_Matrix.csv`; the phase plan and the Dec 19/22 evidence are in `ROADMAP.md`; the desktop audit is `docs/desktop-integration.md`. The Dec 19 handoff is in git history (`git show 3fa2860:HANDOFF.md`).

## Delivery

- This is the owner's personal Python repo: work lands on `dev` (owner-confirmed), never `master`. Commits are authored and committed by `Saki <saki@worldofxanrea.com>` and name their issue.
- December 24 batch: branch `task/sarah-batch-1224`, merging lanes `task/sarah-policy-1224`, `task/sarah-stop-timeouts-1224`, `task/sarah-memory-provenance-1224`, `task/sarah-capabilities-1224`, `task/sarah-retract-1224`, plus lead fixes. Later waves: `task/sarah-redaction-1224`, `task/sarah-forget-1224`, `task/sarah-kwin-windows-1224`, `task/sarah-status-1224`, `task/sarah-conversation-1224`, `task/sarah-backup-1224`, plus lead splits of three functions that had passed 100 lines or were close (tool registration, the autonomous turn, `sarah_ctl` main). Code tested at `031fc39`; later commits are documentation only.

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
| #20 | `sarah_ctl.py status`: one read-only overview (daemon, outcomes, stop, model route, proposals, memory); writes nothing, contacts nothing. |
| #17 (open) | `list_windows` asks KWin first on Wayland (temporary script over D-Bus, output read from the user journal, no titles) and falls back to wmctrl. Written and tested with fakes only; the live check is in `docs/desktop-integration.md`. |

## Evidence and its limits

- Full suite at code `031fc39`: `Ran 530 tests` / `OK` (Mini, disposable HOME, `unshare -rn`, no network; `~/XT/notes/sarah-1222/suite.sh`). The Dec 22 baseline was 385.
- New regression files: `test_policy_hardening.py` (19 failures and 1 error against `5e41900`), `test_operator_stop.py`, `test_tool_timeouts.py`, `test_memory_privacy.py`, `test_fact_provenance.py`, `test_fact_retraction.py`, `test_model_capabilities.py`, `test_stop_body_and_recall_source.py`, `test_capability_and_recall_followups.py`, `test_redaction.py`, `test_memory_forget.py`, `test_kwin_windows.py`, `test_status_command.py`, `test_conversation_memory.py`, `test_state_backup.py`. The three function splits were checked for sameness directly: the tool registry (87 tools, order, functions, descriptions), the autonomous prompt and goal text, and the `sarah_ctl` help for all 18 subcommands are identical before and after. No pre-existing test was edited. One test written today in this batch (`test_tool_timeouts.py`) was given an explicitly ordinary tool name after #6 made its unclassified fixture name need approval.
- `sarah_ctl.py stop`, `stop-status` and `resume` were run once in a throwaway root: the latch file was written 0600 and read back. `facts`, `forget-fact` and `facts --history` were run the same way: the fact's text was gone from the `.sqlite` file afterwards. `status` on an empty root printed `daemon: not running` and `memory: none stored`, exited 1 and created no files. In a throwaway root: a fact and a conversation turn were stored, backed up, forgotten (gone from the live files, still in the backup, the turn's `token=` value stored as `[REDACTED]`), then the backup was restored and the fact was back, with the previous state moved aside.
- These are fixture and unit results. Nothing here was exercised on a live daemon, with a real model, on the desktop, or across a reboot.

## Known limits (recorded, not hidden)

- A tool already running when the stop is set is not killed; a timed-out sync tool's thread keeps running (the result says so). An async tool that blocks the event loop cannot be timed out.
- An unlisted model is still sent images: an existing test (`tests/test_llm_privacy.py`) sends one to an unlisted fixture model, and changing it needs the owner. Listed text-only models are refused.
- Episodes and person profiles carry no source kind yet. Forgetting covers the fact and episode databases, not copies in the reflection journal or proposal records; no retention rules (MEM-10).
- Backups are not encrypted, never pruned, and not reached by forgetting; restoring an old backup brings forgotten memories back.
- Redaction is pattern-based: an unusual secret format, or the rest of an unquoted password after a space, gets through. Proposal rationale, evidence and args are not redacted.
- The `state/` directory above each character's store keeps its old mode (0775 on a fresh tree); the store directory and files are 0700/0600.
- Existing databases are tightened and migrated on their first write, not on read; directories above the store are not tightened.

## Code size (owner rule: 100 lines at most, over 50 reported)

At `031fc39`, three functions are still over 100 lines (#23): `discord/Cogs/RPGCog.py` `process_attack` 124, `discord/Cogs/QuizCog.py` `fetch_questions_from_api` 113, `scripts/migrate_legacy_goals.py` `cleanup` 113. Between 51 and 100: `modules/robotics/hardware.py` `execute_action` 93, `agents/baseAgent.py` `Run` 89, `modules/context.py` `assemble_character_context` 81, `action_proposals.py` `validate_and_consume` 73 and `propose` 68, `MusicCog._play_next_locked` 73, `QuizCog.quiz_status` 69, `observationModule.get_world_state` 67, `tool_orchestrator.py` `_request_messages` 66, `_execute_gated` 56 and `__init__` 52, `personaMapper.map_traits` 62, `goals.py` `update_goal` 61 and `create_goal` 56, `RPGCog.__init__` 59, `goal_selection.select_goal` 58, `QuizCog.start_quiz` 57 and `check_quiz_time` 52, `semantic_tools.py` `consolidate_episode` 56 and `add_semantic_fact` 51, `outcome_interpreter._handle_goal` 53, `MusicCog.play` 53, `semantic_memory.assert_fact` 52, `sarah_soul_mcp.serve` 51.

## Owner decisions needed

1. **#15 cloud reasoning:** may Sarah reason with a cloud model, and with which data (Dec 22 proposal: chat and goals yes, screen content stays local)? Today she cannot reason with the default configuration.
2. **#16 reboot test:** permission and a time for a temporary restricted user service on KDXDesktop with a disposable home, an owner-performed reboot, checks, then removal.
3. **Existing test change (#10 follow-up):** allow `tests/test_llm_privacy.py` to send its image to `gemma4:e4b`, so unlisted models can be refused images too.
4. **#14 screen consent:** four decisions in `docs/screen-consent-design.md` (grant required or not, grant length, portal capture with a new dependency, the default deny list).

## Live checks deferred (each needs the owner's permission; none is scheduled)

- The reboot test (#16).
- One spectacle capture plus a local `gemma4:e4b` description with a disposable home (loads his GPU).
- The KWin window listing (#17); steps in `docs/desktop-integration.md`.
- A voice wake and stop check (opens the microphone).
- A live daemon with `sarah_ctl.py stop` while a reflection is in flight.

## Next safe actions

1. After the owner answers #15 and #16, follow `ROADMAP.md` "Before accepting Phase 1".
2. Without him: #23 (three long functions), provenance for episodes and profiles, retention rules and forgetting journal, proposal and backup copies (MEM-10), backup pruning. Window titles through KWin would need a D-Bus callback into Sarah (a new dependency): ask him first (#17). The consented-capture design is written (`docs/screen-consent-design.md`) and waits on his four decisions (#14).
3. Before resuming, check the remote heads and do not overwrite divergent work. The desktop checkout `~/Projects/repositories/S.A.R.A.H` was clean on `dev` at `5e41900` this morning; `git pull` there brings this batch.

## How to test

On a Linux host with the repository dependencies and `requirements-soul-mcp.txt`, in a disposable home with no real sessions, display or external network: `python -B -m unittest discover -s tests`. The Mini wrapper `~/XT/notes/sarah-1222/suite.sh <checkout> [-p pattern]` does exactly this under `unshare -rn`; where user namespaces are unavailable, `~/XT/notes/sarah-1224/suite.sh` blocks non-loopback and model ports in-process instead. Check for skipped MCP tests.
