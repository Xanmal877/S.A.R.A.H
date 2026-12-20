# S.A.R.A.H. | Phase 1 handoff | 2026-12-19 MST

**Stop for the night. No Phase 2.** The owner superseded the 10 PM continuation with a Phase 1 closeout, handoff and requested `dev` push. Both SARAH schedules were paused and the in-flight job cancelled. Do not resume them automatically.

**Acceptance: open.** A clean operating-system reboot into an installed, healthy user service has not been demonstrated. This is not a deployment. `sarah.service` was not installed or enabled, and no desktop restart or live screen capture was authorized. No live external messages, avatar controls or profile resets were exercised.

## Revision and delivery

- Base `dev`: `0fec586584819679bf21b875257dcec648849d9d`. Reviewed code: `519bc5e09bc67d7992238e49df20a221fadff4f5` on `task/sarah-evening-1219`. The handoff commit follows that code revision. No unreviewed continuation branch required.
- This is the personal Python repository, not a Godot milestone. Owner requested `dev`, not `master`. Saki authenticates to Gitea, but reads of the private project return 404 and the bot has no project access. Do not use saved owner credentials, force a branch, or change permissions. Recheck the remote and permissions before delivery. Keep unrelated avatar workspace changes out.

## Evidence from this revision

- KDXDesktop: 355 tests passed in 11.082 s with the MCP SDK installed, in a new disposable home with external networking disabled. An earlier combined run failed the first heartbeat assertion: the tool probe yielded after scheduling reflection. Running the probe first fixed it. A new subprocess regression imports real daemon registrations; existing assertions were retained.
- Real `main.py` ran twice without capture or reflection. Both processes published a current tick with scheduler and registered tool dispatch OK, saved state and exited on SIGTERM with status 0. The old tick was rejected after exit. Needs advanced and the identity checkpoint survived. `systemd-analyze --user verify ./sarah.service` passed. User manager: `LoadState=not-found`, `ActiveState=inactive`. Unit now checks the executable and package imports and limits failures to three starts per 120 seconds. Process restarts are not an OS reboot.
- Native Hermes `sarah-soul` against the approved `~/.sarah` returned `sarah`, `ready`, schema 1, revision 1. Live profile is pinned and **status-only**. No personal history seeded. Opt-in general recall and proposal writes were only exercised with synthetic state. Fresh Hermes and Python clients saw the same linked episode and fact, without another caller or character. Sarah, Saki and Tama isolation was tested with disposable data, not live gateways.
- One ToolOrchestrator changed providers between turns through a test transport, not a deployed auto-router. llama.cpp `smolswarm-9b` returned all six synthetic values. Ollama `ornith-1.5:9b` returned the same six plus the new checkpoint without turn-one replay. The Library lease returned valid, no invalidations. An earlier ambiguous two-model prompt failed; the explicit extraction prompt passed. No private data or cloud inference.
- A live isolated Sarah loop supplied a heartbeat. The fixture recorded it and created a linked goal. Scripted malformed model output was rejected, then a valid proposal went through the actual tool and CLI. Premature, altered and replayed execution were denied. Approval did not mutate identity; exact execution did so once. The running and restarted readers saw the linked event and outcome and one journal receipt. Duplicate-goal, expiry and concurrent-consumption regressions passed. No live legacy migration.

## Resume first, only when requested

1. Obtain Saki collaborator write access for this private repository and verify that the requested target is still correct. Compare the remote tip with the base; do not overwrite divergent work.
2. Obtain explicit approval for a temporary restricted user-service installation and coordinate an owner-controlled reboot. Use a disposable home, no capture or actuators. Verify the exact checkout and venv (the checked-in unit targets the original checkout), a new boot ID, startup, storage round trip, fresh tick, tool and model health, recovery after a dependency failure, and a manual stop that stays stopped. Remove the temporary unit. No silent production rollout.
3. Review outstanding deployment-only profile separation, private listener and permission checks and get owner acceptance before advancing. The original Phase 0 inventory is a historical baseline, not a live pass list.

For a repeatable suite, use a disposable Linux home with the repository dependencies and `requirements-soul-mcp.txt`, no real sessions, display or external network. Run `python -B -m unittest discover -s tests`. Check for skipped MCP tests. The desktop operator has the full evidence report; the Python test fixtures contain no production state.
