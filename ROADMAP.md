# S.A.R.A.H. development roadmap

**December 24, 2026 · Phase 1 is open. Phase 2 has not started.** The code passed 573 tests on December 24 (`ba86181`), but the service has not started after an operating-system reboot. A process restart is not a reboot. Owner ruling (#15): "Cloud is fine for chat and goals, screen stays local." The default cloud model may now reason; with it the screen is neither looked at nor sent.

**Next:** `ollama signin` on KDXDesktop (the first live chat on December 24 got HTTP 401: that Ollama is not signed in), then the live chat again, then the reboot test (#16). Meanwhile: the live check of the KWin window list (#17, written today), the consented-capture decisions (#14), episode/profile provenance, and retention rules plus forgetting journal copies (MEM-10).

This follows the December 19 master roadmap, §7. The [October roadmap](docs/roadmap-2026-10-05.md) is a historical snapshot with different phase numbers. For test conditions and deployment limits, see the [handoff](HANDOFF.md).

## Development order

| Phase | Status | Goal / key dependencies | Exit evidence |
|---|---|---|---|
| **0 — Reality inventory** | Inventory delivered | Read existing repo, architecture contracts, current goals/state stores, actual services, profiles, test suite, known failures, hardware and grants. Map backlog IDs to implemented/partially implemented/missing/unknown. | Saved implementation matrix, immutable baseline commit, runnable smoke commands, actual baseline PASS/FAIL log, no speculative code changes. |
| **1 — One Sarah and one reliable runtime** | Open — runtime acceptance pending | SOUL-01–05, MEM-01–03, AUTO-01–03, BRAIN-01/02/04, OPS-01–06, QA-01–05, SEC core. Repair first, do not create parallel state systems. | Hermes connected to canonical storage; two providers + two interfaces observe same Sarah; Saki/Tama independent; clean reboot, malformed tool handling, no duplicate goals, full single-use approval loop. |
| **2 — Self-directed digital life** | Not started | AUTO-04–14, SOUL-06–10, MEM-04/08/12, virtual body in simulator. | Sarah chooses and executes simulated affordance due to drive without prompt; personality affects decision; actual outcome changes world and knowledge; pause/reboot/resume retains state. |
| **3 — Valuable local assistant** | Planned | BRAIN-05–14, MEM essential, HIVE role/status, private tools, task UI and read-only workflows. | Offline routine conversation plus real authorized file/project search and task report; verified archival restore; model swap and resource cap; real worker receipt. |
| **4 — Eyes and controlled hands** | Planned | Follow prior Skydive audit P0–P4: inventory, consented screen, input canvas, MCP contracts, local reasoning. | Real CachyOS/KDE observation/control test, scale/monitor/focus/stop/grant tests, actual postconditions; no X11 workaround masquerading as native. |
| **5 — Ears and live learning** | Planned | Source-separated media; local speech; timed tutorial and verified recipe; optional Gemini/OpenAI live only after local/permission baseline. | Three tutorial fixture types, wake/interrupt/echo/consent tests, explicit cloud scope, measured latency/comprehension. |
| **6 — Work and useful skills** | Planned | DEV, BOOK, LIFE, HIVE; integrate actual owner workflows and current profile permissions. | Reproducible game verify-only job, current manuscript correction, scoped research brief, model/job dashboard, owner feedback. |
| **7 — Hivemind availability and cross-device presence** | Planned | Mini/Pi/Desktop tested lease/failover, private client/auth, GPU arbitration, backup and upgrades. | Reboot, host disconnect, stale lease, revoked-device and restore drills. One authoritative Soul remains consistent. |
| **8 — Extended life, avatar and robotics** | Planned | Mature world/drive system, virtual body, safe existing robot simulation, optional robot adapter with owner decision. | Reproducible virtual exploration, believable state trace; simulator safety; physical movement only in supervised approved conditions. |
| **9 — Long-term adaptation** | Planned | Learning evaluation, bounded personality evolution, skill promotions, long-run reliability and model independence. | Actual multi-day tests and skill outcomes, bounded state/compute, reviewable changes, regression and owner acceptance. |

## Current milestone: one Sarah and one reliable runtime

### Phase 1 evidence and remaining work

The December 19 build is on `dev` at `3fa2860`. The tested code is `519bc5e`; only the handoff changed between those revisions. The inventory baseline is `cbd58ec` (272 backlog entries, not 272 completed features). The [implementation matrix](docs/SARAH_Implementation_Matrix.csv) tracks every entry, last checked at `9719a88` on December 22; the rows changed on December 24 say so. Work is tracked as Gitea issues on `PurpleX/S.A.R.A.H` since December 24.

| Backlog | What worked | What this does not prove |
|---|---|---|
| SOUL-01, BRAIN-01 | **Live:** Sarah and the dedicated Hermes client read the same canonical identity, schema 1, revision 1. Hermes reported `ready`. | The live profile exposed status only and was deleted December 20, so no Hermes client is connected now. Recall and proposal tools were tested in a disposable profile. |
| `SOUL-02` | **Two providers:** llama.cpp with `smolswarm-9b` recalled six stored values. Ollama with `ornith-1.5:9b` recalled all six plus a new checkpoint on the next turn, without replaying the first. | The same orchestrator used a test transport and synthetic state, not an automatic production router. |
| SOUL-03, SOUL-04, MEM-03 | **Isolated:** concurrent Sarah, Saki and Tama writes remained separate after restart. A missing or cancelled caller did not inherit private recall. | No live gateway reset or complete project-partition audit. |
| SOUL-05, AUTO-01 | **Regression tested:** identity ownership, legacy records, concurrent goal writers and replay of 266 duplicate requests. | No live migration. Verify a sanitized upgrade, repeat run and rollback before migrating real data. |
| MEM-01, MEM-02 | **Isolated:** Hermes and Python retrieved the same linked episode and active fact beyond 3,500 stored characters. Private and superseded records stayed out. | Evidence links were checked on this path, not every memory source. |
| AUTO-02, SEC-03 | **Isolated:** a real tick led to a fixture observation and goal. A malformed decision was rejected. The valid proposal executed once after an exact test approval, with one persistent receipt. Early, altered, expired and replayed requests were rejected. | The decision was scripted; no live actuator or external message was used. |
| BRAIN-02, BRAIN-04 | **Regression tested:** typed arguments, broken registrations, malformed replies and the local-only inference boundary. **Live:** `ornith-1.5:9b` finished 36 of 45 unattended test turns correctly with disposable state. | Nine turns failed or gave a poor answer. This does not establish privacy for every external client or gateway. |
| AUTO-03, OPS-01, OPS-02, OPS-04 | **Partial:** on December 22 the unit ran under real user systemd on Mini with a disposable home. It skipped a missing environment, started once repaired, recovered from two kills with identity kept, gave up on the third and stayed stopped after a manual stop. Status now covers storage and the model route. | Not installed on KDXDesktop and no reboot. The Mini drill had no display or model. |
| OPS-03, OPS-05, OPS-06, security | **Open:** verify service-level SSH health, private listeners, authentication, profile and token separation, and remaining permission boundaries. | Do not infer these from the local test suite. |
| DESK-04, HIVE-04, SEC-18 | **Regression tested (Dec 24):** `sarah_ctl.py stop` halts perception, reflection, model calls, every tool call and the robot body, durably, without spending approvals. Tool calls are time-limited; a timeout is "outcome unknown", and a timed-out approved action is left for the operator to resolve. | Not exercised on a live daemon. A tool already running is not killed. |
| MEM-02, MEM-10 | **Regression tested (Dec 24):** facts and episodes record whether the user said them, Sarah inferred them, a tool showed them or she generated them; repeating a fact adds nothing; a wrong fact can be retracted with a reason, keeping history; the operator can list facts and episodes and forget one (text erased from the file, tombstone kept). | Person profiles keep a free-text source per entry, not a source kind. Forgetting does not reach journal, proposal or backup copies; no retention rules. |
| SOUL-02, SOUL-12 | **Regression tested (Dec 24):** a caller's last 24 hours of conversation (20 turns at most) are in their context and survive a restart; the state can be backed up with a hash manifest, verified and restored with the old state moved aside. | Restore not exercised on real state; backups unencrypted and never pruned; forgetting does not reach backups. |
| BRAIN-04, BRAIN-05 | **Regression tested (Dec 24, #15, #26):** a cloud model through this machine's Ollama reasons about chat and goals; images, the screen description, peers' screen descriptions, the window list, the clipboard and file/git tools reach only a local model, and with a cloud model the screen is not captured. Remote endpoints stay refused. | No per-message sensitivity labels: logs and approved shell output can reach the cloud model. |
| BRAIN-03 | **Regression tested (Dec 24):** a model capability registry drives requests and reports `model=unsupported`. | Only three evidenced models; no measured latency or reliability. |
| SEC-02, SEC-09, SEC-10, MEM-03 | **Regression tested (Dec 24):** unclassified tools need approval; memory databases are owner-only; the unattended loop cannot read the clipboard; secret-looking text is redacted from logs, the journal and stored outcomes; Discord cannot reach shared memory and the bot no longer installs or downloads anything itself. | No named-resource grants; capture masks unverified; redaction is pattern-based. |
| QA-01 through QA-05 | **Evidence recorded:** the merged suite caught a first-tick timing failure. The fix and regression passed with the full suite: 355 tests in 11.082 seconds. | No live screen capture or general hardware certification. |

### Before accepting Phase 1

- [ ] Confirm permission for a temporary service, a disposable state root and an owner-controlled reboot. Verify the unit points to the reviewed checkout and interpreter.
- [ ] Record the boot ID before and after. After login, verify one Sarah process, a fresh tick, a storage write/read, a registered read-only tool and an authorized local model response. Loading a model on KDXDesktop needs the owner's permission each time. Report disabled components separately from failures.
- [x] Exercise a missing dependency and recovery, bounded crash retries and a manual stop that stays stopped. Remove the temporary service and verify no test instance remains. *(Mini, December 22, `e29456f`)*
- [x] Owner decision (#15), December 24: cloud reasoning for chat and goals; the screen stays local. Built and regression tested; not yet run live.
- [ ] Resolve or explicitly record the outstanding migration, profile, network and permission checks above. Attach results and obtain owner acceptance before Phase 2.

### First Phase 2 demonstration — not started

In the simulator, an internal drive prompts Sarah to choose and perform an action without a user prompt. Personality affects the choice. The observed result must change the simulated world and Sarah’s knowledge, and both changes must survive pause, reboot and resume.
