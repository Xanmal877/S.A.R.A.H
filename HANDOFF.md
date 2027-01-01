# S.A.R.A.H. handoff | 2027-01-01 MST

## Current work: independent desktop life

The owner approved the [cross-phase direction](ROADMAP.md#desktop-life-across-the-phases) and initial experiments. Keep Tama separate. #172 revises AUTO-18: permission is not willingness. The six new request tests exercise supplied decisions, including refusing without a second action attempt on an incorrect proposal claim. No live model evaluation, service install, personal state, live sensors or replacement identity.

Code `eb59221`: `scripts/run_tests.py -j 4 --file-timeout 330` in a disposable HOME, loopback only, TMPDIR under `~/XT/tmp`: 2,261 tests in 182.2 s, OK (6 skipped). The prior full run caught nine isolation failures: speech and model orchestration now live under `modules/reflection`, never imported by `inner_world`. No tests weakened. Use per-file isolation, not shared-process discovery: the untouched `e0e0bb6` also fails the latter. Hidden ancestors of TMPDIR invalidate folder-sharing fixtures. Earlier results below describe their own revisions.

- #173: [offline WebGL preview](prototypes/vrm/README.md). Chromium loaded a synthetic VRM0, checked contact, follow, release and expression without HTTP. Uvi supplied two MIT geometry adaptations, no assets or personality.
- #174–175: [private virtual KWin tests](prototypes/kde/README.md). Four protocol checks plus eight decision and disconnect checks. In `--life` the planner chose `window_seat`, the skeleton followed resize, support was lost on minimize and after disconnection the next activity was `nap`. In `--life-thirsty` only thirst differed: `make_tea` continued with zero rig commands. No timed emotion, speech or unearned rest.
- #175–176: [empty output](prototypes/kde/README.md#a-visit-without-a-window), real `LiveWorld` with disposable state, injected clock and synthetic VRM0. `--walk` painted 49 GTK frames over 4.1 s; `--walk-thirsty` made tea without starting the peer. Both restored the outcome, neither restored a body grant. `--render` painted a seated skeleton, followed a resize, released the seat and continued at home. Peer loss invalidates contact before rest can be earned. The prototype tests are separate: 33 activity checks plus 4 protocol checks. No real avatar or production host attachment yet.
- #177: opt-in `inner_world.enabled` and `inner_world.initiate_speech` together. `modules/reflection/initiative.py` ranks company and sharing a recent authored home story through the same mind. It records the attempt before asking for words, not a conversation receipt. 16 initiative tests, stub providers. The first simulated day had no story; a longer ranking-only run chose a picked-apple episode after 9,293 simulated minutes. Neither frequency nor content is a script.
- Follow-up `53bf8f5`: 2,277 tests in 190.4 s, OK (6 skipped). The previous candidate failed the entry-point locality check. Both CLI modes now assemble context with their own explicit model locality; no existing tests changed. 33 activity and 4 protocol checks passed; the private walk, seat and both tea controls still worked.
- #177: optional `inner_world.opening_reply: "owner_cli"` in addition to both speech settings. A completed player exit does not prove hearing. A short, redacted opening may reach one owner CLI prompt within five minutes on the same model locality. No microphone binding: that adapter assumes the same operator ID for every speaker. The exchange is withheld from shared recent turns and resume checkpoints. Expiry limits recall, not immediate physical deletion. See `tests/test_{tts_playback_receipt,owner_cli_opening,private_opening_cleanup}.py`. Fake providers only.
- #175: [gaze and supported turns](prototypes/vrm/FRAME-BODY.md) are available as explicit offline controls, not selected by the planner yet. 221 joint samples, 45 browser receipts including 23 distinct turn frames. No cursor access.
- Next: voluntary posture, authenticated voice replies, live delivery and cancellation, input, focus, scale and cost. The synchronous browser/PNG transport is a measurement fixture, not something to put on the normal daemon tick. No live desktop observation or installation implied.

## Evening sprint, December 30 (`task/sarah-sprint-1230`): read this first

The owner asked for a sprint until about 3 am. Everything below is built, reviewed by the lead and merged. **Her service is still not installed on KDXDesktop and her simulated home is off there; he said on December 30 "We arent even finishe dyet", so do not ask again before Phase 2 is done.** What is left, in plain words: `docs/what-is-left.md`. Phase 2 row by row: `docs/phase-2-acceptance.md`.

| Issue | What it is | Where |
|---|---|---|
| #94, #126 | Goals of her own: read-only, below his; from drives, trusted events and her home; ranked with lessons; budget and end | `modules/soul/goals/` |
| #95, #116 | Simulated home: outdoors, seasons, books, projects, 14 stories, content for half a year | `modules/inner_world/` |
| #96 | Lessons from checked results; never change what needs approval | `modules/soul/experience/lessons.py` |
| #97 | Quiet hours, focus switch, held notices, `digest` | `modules/quiet_hours.py`, `modules/digest.py` |
| #98, #117 | Memory by date, contradictions; follow-ups and corrections in a talk | `modules/memory/` |
| #99, #108 | Shared folders and git projects, read-only; cloud models see only folders marked `cloud` | `modules/files/`, `modules/projects/` |
| #100, #112 | Inbox, reminders, daily briefing (reminders and briefing off until he turns them on) | `modules/inbox/`, `modules/briefing.py` |
| #103, #109 | Local control panel, `sarah_ctl.py panel` | `modules/panel/` |
| #104, #111 | Checked automatic backups; a checked backup before newer code writes; old states load | `modules/auto_backup.py`, `modules/upgrade.py` |
| #105, #106 | Planted-instruction tests and fixes; hash-chained audit log | `tests/test_injection_channels.py`, `modules/audit_log.py` |
| #107, #118 | `doctor`; `service plan, install, update, back, remove` (never run for real) | `modules/doctor/`, `modules/setup/` |
| #110, #119, #123 | Soak (`scripts/soak.sh`), two years of data (`scripts/measure_speed.py`), parallel tests (`scripts/run_tests.py`) | `scripts/`, `tests/soak/` |
| #113 | Voice: confirms uncertain speech, can be interrupted, notes to the inbox, no approval by voice (fake audio only) | `modules/audio/` |
| #114 | Only the tools that fit are described in full: a cloud prompt fell from about 34,500 to 12,000 characters | `modules/tools/tool_groups.py` |
| #115 | What a local model made from local-only data is marked and withheld from cloud models | `modules/memory/local_mark.py` |
| #120, #121 | All 272 requirements checked; independent review | `docs/`, `tests/test_sprint_review.py` |
| #122 | One recovery table, fixed phrases without a model, `model use` and `model back` | `modules/recovery.py` |
| #124 | 81 packages locked with hashes and reviewed; lock again with `scripts/lock_requirements.py` | `docs/dependencies.md` |
| #125 | `remember_said`: his own sentence is saved without approval (his yes, December 30) | `modules/memory/remember.py` |
| #129 | A round asks a model only with a reason; repeated thoughts are not journaled (28 to 12 requests a simulated day) | `modules/reflection/reasons.py` |
| #130 | Goals with up to 12 checked steps; a round in flight can be cancelled; checkpoints | `modules/soul/goals/{steps,step_rounds,cancel}.py` |
| #131 | `snapshot export, show, import`: one checked file of who she is, not encrypted | `modules/snapshot/` |
| #132 | Plans tried in a copy of what she believes, confidence, `world ask`, "she would rather" | `modules/inner_world/{plan,asking}.py` |
| #133 | Four lines of typed observations in every request; model use and blocked work in the digest; long-run protocol | `modules/observation.py`, `scripts/long_run.py` |
| #134 | Episodes by project; `episodes source ID` shows the original passage | `modules/memory/episode_source.py` |
| #135 | Relationship events and familiarity (tone only); another person's records are on none of a caller's surfaces | `modules/soul/person_profiles/relationship.py`, `tests/test_household.py` |
| #136 | `skills`: what each tool needs, may do and how often it worked | `modules/tools/skill_catalogue.py` |
| #137 | One registry of her bodies, one owner each | `modules/bodies/` |
| #138 | Independent review of #129 to #132: about a dozen defects fixed | `tests/test_sprint_review2.py` |
| #139 | Why she likes something and who set it; stated preferences and consent are not overwritten; `mood`, `mood set` | `modules/soul/person_profiles/waiting.py`, `modules/soul/mental_state/owner.py` |
| #140 | Snapshot format 2: JSON with schemas; old unknown fields are left out and named. A new stored field needs its schema | `modules/snapshot/{form,schema}.py`, `modules/snapshot/schemas/` |
| #141 | Trouble in shared projects, near deadlines, returned resources; the most useful question first | `modules/soul/goals/{project_events,worth}.py` |
| #142 | Goals under goals; the surer of two close plans; where a tool comes from | `modules/soul/goals/family.py` |
| #144 | Beside every proposal: how the target is now, what should change, how often it worked; read only, nothing is run | `modules/soul/action_proposals/rehearsal.py` |
| #143 | Independent review of #133 to #142: eight groups of defects fixed. A first permission also waits for the owner unless the person said it plainly | `tests/test_sprint_review3.py` |
| #145 | Correct one note about a person; a stated name is protected; one boundary under two names; waiting profile changes in "Waiting for you" | `modules/soul/person_profiles/{notes,waiting}.py` |
| #147 | A goal the owner plainly asks for in chat is added at once, cut from his own sentence; anything else keeps its approval | `modules/soul/goals/asked.py` |
| #146 | Scenario weeks with people and trouble; the fakes of the soak work now | `scripts/scenario_run.py`, `scripts/scenarios/` |
| #148 | `check_machine`: clock, network, battery, temperatures, updates, uptime, folders; read only, no approval, usable as a step's check | `modules/system/check_machine.py` |
| #149 | After forgetting: what still holds the words and the command for each; `--everywhere`; `goals erase`, `inbox erase`, `snapshot kept` | `modules/memory/forget_left.py` |
| #150 | `goals done ID` and Done in the panel; the list, digest and briefing say when only that is left | `modules/soul/goals/controls.py` |
| #153 | A reply that says it proposed something when nothing was filed is sent back once, then corrected in the open; the CLI shows what really waits | `modules/soul/action_proposals/claims.py` |
| #151 | Third independent review: asked goals, forgetting, container and unit checks, and three things neither judge noticed | `tests/test_sprint_review4.py` |
| #152 | An outcome's project; run and error counts for tools without approval | `modules/tools/tool_counts.py`, `modules/soul/action_proposals/outcome_project.py` |
| #154 | Routines he makes: times, intervals, events; limits, retries, own stop; nothing that needs an approval | `modules/routines/` |
| #155 | Focus, game and meeting modes as data; the device and the place as typed records | `modules/focus_modes.json`, `modules/system/device.py`, `modules/place.py` |
| #156 | Why, who and from which event a preference changed; his own entries; revisions; `me` | `modules/me.py`, `modules/soul/person_profiles/{changes,owner}.py`, `modules/soul/goals/seen.py` |
| #157 | The words behind a memory are kept with it; every decided action is a memory; both travel in a snapshot | `modules/memory/passages.py`, `modules/soul/action_proposals/moments.py` |
| #158 | Tool fit and voice measured per model | `modules/evals/{fit,results,traits}.py`, `docs/voice-check.md` |
| #159 | Her own questions by the bits she expects to learn; closed answers read by the program; `goals why ID` | `modules/soul/goals/{worth,answers}.py` |
| #160 | Her view on a request, said once; time budgets from his words; how long tools take | `modules/soul/identity_state/her_say.py`, `modules/tools/time_budget.py` |
| #161 | Ways to do an action compared on a copy of a model; `try` runs a proposed command sealed off, on his word only | `modules/soul/action_proposals/{alternatives,tryout}.py` |
| #162 | Months with him and two visitors from habits as data, judged per week; a second year at home | `scripts/{months_world,months_judge,scenario_policies}.py`, `scripts/policies/months.json` |
| #163 | The final review of phase 2; the voice rule for random samples | `tests/test_sprint_review5.py`, `docs/voice-check.md` |
| #165 | A competence drive moved by checked events; confidence from checked outcomes; neither reaches a gate | `modules/soul/experience/sureness.py`, `modules/soul/goals/records.py` |
| #166 | Notes about him correctable, revisions for everything he edits, no silent overwrite | `modules/edits.py`, `modules/soul/identity_state/notes.py` |
| #167-#170 | Every drive that chooses goals follows events: one table of events, one of resting levels | `EVENT_STEPS` and `RESTS` in `modules/soul/mental_state/mental_state.py`, `tests/test_sprint_review{6,7,8,9}.py` |
| #127 | Opinions with a kind and source; he corrects them; a different one waits | `modules/soul/identity_state/` |

**Owner's rulings that evening:** she may save what he tells her himself without asking, only his own words, visible and deletable; two pinned backup tests may include the audit log; one correction of a tool mistake per request (five older test files changed: nested contract, registration drift, argument types, transport contract, model decisions).

**Evidence:** Gemma on KDXDesktop in throwaway homes (`~/XT/notes/sarah-1230/`): `eval-live.sh` 47 of 47 in talks, 37 of 38 in tasks (one garbled reply); `live-sprint.sh`: daemon, own goal, remember, a proposal rejected, hard kill, quiet time, stop and resume, brief, digest, audit chain; `live-forget.sh`: a forgotten fact is really gone. Real `~/.sarah` unchanged each time. The soak ran 14 simulated days without findings, before #122 to #127.

**Open:** her home still repeats itself (92% of its lines over half a year). At rest she writes about 3 MB an hour with years of data.

**Found live that evening and fixed:** an unattended round filed a rejected action again (now refused for a week, `tests/test_no_means_no.py`); goals he gave in chat belonged to him and no round worked on them (`goals.UNATTENDED`); one open goal would have asked a model 1440 times a day (rests after six rounds without a passed step).

**Known weak spots:** a paused container reads as running (`postconditions._container_argv` is pinned by tests/test_verified_outcomes.py); paraphrases of a forgotten fact survive outside the recent conversation; the "backup failed" goal cannot read the reason; finished goals and inbox items are kept forever; a statement he types in jest can be saved.

## Earlier on December 30

**Phase 1 is accepted by the owner (December 30). Phase 2 has started:** its first demonstration (#88, `modules/inner_world/`, off by default) is built and passes in the simulator; `ROADMAP.md` says what it does not prove. #89 (names starting with a dash reached `systemctl`/`pacman` as options) is fixed. Full suite with both: `Ran 833 tests` / `OK`. **Live test, December 30 (KDXDesktop, owner's permission, throwaway copy, `~/XT/notes/sarah-1230/live-phase2.sh`):** the daemon ran with the simulated home on; she chose an action by herself, progress survived a hard kill, the stated fact stood against her own guess, and his real `~/.sarah` was unchanged. **Every model request failed:** the Codex sign-in there expired on December 27, so no chat, recall or reflection was tested in that run. **Repeated the same evening through Hermes (#92, `live-hermes.sh`): passed.** She answered from the one low-importance fact among twelve others and named her own conflicting guess as unconfirmed, described her simulated home as simulated, ran four reflection rounds, and finishing a letter moved a trait by 0.01; no sign-in was found in her state or logs. The test also showed `world` lagging behind a stop (#91, fixed); stop and pause were then each watched for 40 s on a real daemon on the Mini and held (`mini-halt.sh`). The reboot test (#16) passed on December 25; its service, files and cron job are gone. His real `~/.sarah` is untouched and `sarah.service` is not installed on KDXDesktop. Known gaps carried out of Phase 1 are listed in `ROADMAP.md`.

## December 30 batch (`task/sarah-batch-1230`)

| Issue | Change |
|---|---|
| #80 | While the screen grant lasts, no capture is taken or described when an excluded application has a window that is not minimized (any virtual desktop), or when that cannot be checked. A second KWin script answers only yes or no, before and after each capture. `sarah_ctl.py screen exclude APP`, `allow APP`, `exclusions`. Perception reports `skipped`. The owner was shown the default list on December 30 and has not commented on it; he can edit it. |
| #81 | The user's message (or the selected goal's title in an autonomous round) decides which episodes and facts are recalled, by whole words; at most two general records follow, labelled. 500 characters per record, 3000 per section. `modules/memory/recall.py`. |
| #85 | An `inferred`/`generated` value from her tools never replaces a `user_stated`/`tool_evidence` fact; it is kept as an unconfirmed `hypothesis` until a statement or evidence settles it. The rule is the `keep_stated=True` argument on her two write tools (the only callers; a test enforces it), so direct store writes behave as before and `tests/test_fact_provenance.py` stayed untouched. |
| #84 | After an approved service, container or package action that reported no error, a fixed read-only check records `confirmed`, `contradicted` or nothing (not checked). Contradicted counts as a failure for the goal and mood. `modules/soul/experience/postconditions.py`. |
| #86 | `daemon.log` starts over at 10 MB and the watchdog files at 1 MB, each keeping one older copy; the reflection clock counts suspend. |
| #87 | Owner: "Yes, 90 days is fine." The daemon drops finished proposals and superseded or retracted fact revisions after 90 days, at start and daily. Episodes and unconfirmed hypotheses are NOT included (he was not asked about them). `modules/retention.py`. |
| #90 | Owner: "Yes, but keep it small." Lived experience shifts her traits by 0.01 a step, at most 0.5 a day and 5 in all, on top of the baseline in `agents/sarah.py`. A damaged file means baseline and frozen until the operator unfreezes. `modules/soul/personality_growth.py`, `sarah_ctl.py personality`. Suite with it: `Ran 863 tests` / `OK`. |
| #92 | Owner: "No, use Hermes." `"api_type": "hermes"`: `modules/hermes_sign_in.py` asks the Hermes installed on the machine for its current OpenAI sign-in (Hermes renews it), holds it in memory only and sends it only to OpenAI. No Hermes agent, tools or persona are involved. It calls a Hermes-internal function, so a Hermes update could break it; she then reports a named sign-in error. The older `openai-codex` setting still works. |
| #93 | Owner: "I can get you an Ollanma API key and you can use it to use Gemma 31B cloud." `"api_type": "ollama-cloud"`, `modules/ollama_key.py`, `sarah_ctl.py ollama-key`. The live test (`~/XT/notes/sarah-1230/live-gemma.sh`) passed on KDXDesktop: chat, recall, four reflection rounds, simulated home and growth; the key was found nowhere outside its own file. Suite: `Ran 882 tests` / `OK`. To go back to Luna, set `gpt-6-luna` and `hermes` in `hive_config.json`. |

**Evidence:** full suite at `1fccd6c`: `Ran 808 tests` / `OK` (Mini, disposable HOME, no network); the December 24 baseline was 737. No pre-existing test was edited. Each new file was shown failing on the old behaviour. Live: the KWin verdict on KDXDesktop with his permission (`~/XT/notes/sarah-1230/live-exclusions.sh`: right yes and no, only verdicts in the journal, no capture), and #84's questions against real `systemctl` and Docker on the Mini (`live-postconditions.sh`, 7 of 7). **Not run live:** the daemon with these changes, a chat, a capture under a grant, a minimized excluded window, `pacman` checks, an approved action from start to verdict.

**Known limits:** exclusions match part of a name (`signal` also hits unrelated apps) and do not see browser tabs; recall matches words, not meaning; she cannot retract a hypothesis herself (a new write or the operator's forget commands remove it); a service that exits by design and is not `oneshot` reads as contradicted after a start.

**Still open from the December 24 lists below:** no learning from verified outcomes yet (LR-1; #84 supplies the signal), episodes have no automatic retention. The sections below are the December 24 record; where they disagree with this one, this one is current.

Work is tracked as Gitea issues on `PurpleX/S.A.R.A.H` (started December 24). The capability matrix is `docs/SARAH_Implementation_Matrix.csv` (its rows were not re-checked on December 30); the phase plan and evidence are in `ROADMAP.md`; the desktop audit is `docs/desktop-integration.md`. The owner ruled on cloud reasoning on December 24 (#15): "Cloud is fine for chat and goals, screen stays local."

## Delivery

- This is the owner's personal Python repo: work lands on `dev` (owner-confirmed), never `master`. Commits are authored and committed by `Saki <saki@worldofxanrea.com>` and name their issue.
- December 24 batch: branch `task/sarah-batch-1224`, merging lanes `task/sarah-policy-1224`, `task/sarah-stop-timeouts-1224`, `task/sarah-memory-provenance-1224`, `task/sarah-capabilities-1224`, `task/sarah-retract-1224`, plus lead fixes. Later waves: `task/sarah-redaction-1224`, `task/sarah-forget-1224`, `task/sarah-kwin-windows-1224`, `task/sarah-status-1224`, `task/sarah-conversation-1224`, `task/sarah-backup-1224`, `task/sarah-long-functions-1224`, `task/sarah-episode-provenance-1224`, plus lead splits of three functions that had passed 100 lines or were close (tool registration, the autonomous turn, `sarah_ctl` main). Code tested at `dfad668` (later commits are documentation only).

## Evening of December 24: where things stand (stopped at 8 pm, owner's word)

**Landed on `dev` and unit-verified (full suite 736 OK at the final head; none run live):**

| Issue | Change |
|---|---|
| #78 (`c7d53e6`) | Journal provenance. An operator rejection becomes a `decision` entry ("never ran", with his note). An autonomous entry lists `refused` tools (tried, not run) next to the tools that ran. The `[RECENT EXPERIENCES]` header says what each kind is worth: a reflection is her inference, one without a tools list predates tool tracking (unverified), and an outcome's "succeeded" only means no error. `sarah_ctl.py journal` lists entries; `sarah_ctl.py dispute ID --note` appends an operator `correction`. The original stays on disk unchanged, no longer reaches her prompt, and up to 3 corrections stay in view while in the journal. |
| #79 (`9b2a26a`, `ebe8aad`) | Provenance assigned where model arguments enter, never taken from them (owner's ruling this evening), in `modules/memory/provenance.py`, applied at proposal filing and in the executor. She keeps `inferred`/`generated`. `user_stated` holds only when the caller's own words (this request or their stored turns) contain the text. `tool_evidence` and anything else become `inferred`, with a note. A free-text `source` naming the operator or the runtime is stored as hers. An autonomous round has no caller words. Her retractions and goal changes are recorded as `sarah (model)`, never as the operator. `retrieve_memory`/`get_recent_changes` say the text is her own earlier note. `tests/test_fact_retraction.py` (written today) had its two expected retraction actors updated to that rule. |
| #76 (`cd6df6c`, merged `7590dbb`) | Discord quota. A `ReplyBudget` at `GenerateResponse`, the single model entry point: per member 20 replies an hour, per server 100, at most 2 in flight (`SARAH_DISCORD_MEMBER_PER_HOUR`, `_SERVER_PER_HOUR`, `_CONCURRENT`). An over-limit member gets one fixed notice per window and no model call. Replies are sent with `AllowedMentions.none()`, so model text cannot ping anyone. Reviewed by the lead. `tests/test_discord_quota.py` fails 13 ways on the old code (one member got 50 model calls where the limit is 20). Full suite 731 OK. The per-member tables keep a key for every member who ever wrote, which is bounded by the server's size. |
| #77 (`decd70a`, merged `dd82e26`, timeout added by the lead) | `sarah_ctl.py verify-backup DIR --drill`: after the normal checks it restores the backup into a private scratch root (`<root>/backups/.drill-<time>`, always removed), loads every store with the real loaders in a child process (120 s limit), prints a count per store, and fails on a loader warning, an error or a file renamed `*.unreadable-*`. The live state is untouched. A failed `backup` now removes what it wrote. Strategy: `docs/backup-strategy.md` (a second copy on another disk with `--to`, a routine of backup + drill + prune, an example timer that is not installed). `tests/test_restore_drill.py` (5); on the old code they only fail because `scratch_restore` is missing, so the old-code proof is weak. Full suite 736 OK. Not run on his real state: he has no backup yet, and making one is his call. |
| #82 (`282370f`) | `sarah_ctl.py run` binds the proposal's own caller. Before, a memory filed in his CLI chat (`local:operator`) was stored as general memory that Discord members' conversations can recall. Probe: `visible to another Discord member: True` before the fix. |
| #83 | A fact consolidated through a tool call inherits its episode's kind again, but only when the episode's content holds the fact's words; other wording is `inferred`. Full suite 737 OK. |

**Built and pushed to their own branches, NOT reviewed or landed** (Atlas children, finished 19:25):
- (none left: #76 and #77 were reviewed and landed at the end of the evening)

**Open, not built yet:**
- #80 screen app exclusions. Design only: before each capture and again right after it, list windows through KWin. Skip the capture if an excluded app (password managers, private messengers; operator-editable `screen exclude|allow APP`) has a non-minimized window on the current desktop, or if the list cannot be read. The KWin script needs `minimized` and the current-desktop id (unverified KWin 6 property names; a failing script fails closed). The watcher gets a `privacy_check` like `consent`; perception reports `skipped`, not `failed` (a failure triggers backoff).
- #81 recall by the user's message, plus a character budget for recalled memories (MR-1/MR-2 in `~/XT/notes/sarah-1224/audit-memory-learning.md`).
- Old-code proof for `tests/test_memory_source_trust.py`: on the old code it only errors at import (the module is new). Needs a run with a stand-in module so each assertion is shown failing.
- Verified outcomes (owner's list: success, failure, attempted, rejected, *verified*): today "succeeded" means no error. Next: a small data table of read-only postcondition checks per tool (e.g. a service restart → `systemctl is-active`), whose result is journalled as verified or contradicted.
- Beliefs: how confidence, conflicting evidence and later observations change facts without blocking personality. Proposed rule, not built: an `inferred` write must not silently supersede an active `user_stated` or runtime fact on the same topic (it is kept as a conflicting hypothesis); a newer observation supersedes with history; opinions and interests stay hers to revise, citing facts.
- Long-run review (`~/XT/notes/sarah-1224/audit-longrun.md`): the proposal store keeps finished entries and scans them all on every access; `daemon.log` and watchdog dumps have no cap; the scheduler pauses across suspend. Memory review: personality traits are reset at every start and nothing develops them (PD-1); no verified learning loop (LR-1/LR-2).
- Live checks for tonight's work: none run. Next (throwaway home on KDXDesktop, no model needed): `reject`, `journal` and `dispute`, and `sarah_ctl run` keeping the caller.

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
1. **#16:** nothing to decide; the test runs by itself after his next reboot (see the top).
2. **Existing test change (#10 follow-up):** allow `tests/test_llm_privacy.py` to send its image to `gemma4:e4b`, so unlisted models can be refused images too.
3. **#14 screen consent:** built with the simplest choices (grant required, 1-24 h default 8, Spectacle, no deny list). He may still want the portal route or a deny list later.
4. **#80 exclusion defaults:** which apps block a capture by default (proposed: KeePassXC, Bitwarden, 1Password, KWallet, Seahorse, Signal, Telegram, Element, NeoChat). Browser tabs such as banking cannot be told apart without window titles.

## Live checks deferred (each needs the owner's permission; none is scheduled)

- The reboot test (#16): set up and waiting for his reboot (see the top); pre-reboot check `~/XT/notes/sarah-1224/reboot-test/report-pre.txt` passed: service active and enabled, one process, a fresh tick, storage, tool dispatch and scheduler ok, model status `disabled` (no autonomous rounds), and a Luna reply "ready".
- One spectacle capture under a screen grant plus a local `gemma4:e4b` description with a disposable home (loads his GPU).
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

0. Start with "Evening of December 24" above: #80 and #81. Old-code proofs are done (on `f68a3a0`): `test_memory_source_trust` 19 failures, `test_ctl_run_scope` 1, `test_restore_drill` 17 (15 are only the missing drill; 2 are the partial-backup bug). Full suite at `3435901`: `Ran 736 tests` / `OK`. `journal`, `dispute`, `backup` and `verify-backup --drill` ran on KDXDesktop in a throwaway home (`~/XT/notes/sarah-1224/live-journal-drill.sh`): drill PASS, real `~/.sarah` unchanged. Long-run findings not yet filed: `~/XT/notes/sarah-1224/audit-longrun.md` (LR-01 to LR-05: proposal and database retention, log rotation, watchdog files, clocks across suspend).
1. After his reboot the cron job reports #16. On PASS, record the result in `ROADMAP.md` "Before accepting Phase 1" and ask for Phase 1 acceptance; on FAIL, read `~/XT/notes/sarah-1224/reboot-test/report-post.txt`. Then remove the job (`baf99b5247e3`).
2. Without him: an automatic retention schedule would need his word (the `expire` command exists, #57). Window titles through KWin would need a D-Bus callback into Sarah (a new dependency). A per-app capture deny list could use the KWin list's active window (#14 follow-up).
3. Before resuming, check the remote heads and do not overwrite divergent work. His desktop checkout `~/Projects/repositories/S.A.R.A.H` is fast-forwarded to `dev` only when clean (`git merge --ff-only origin/dev`); never commit or reset there.

## How to test

On a Linux host with the repository dependencies and `requirements-soul-mcp.txt`, in a disposable home with no real sessions, display or external network: `python -B -m unittest discover -s tests`. The Mini wrapper `~/XT/notes/sarah-1222/suite.sh <checkout> [-p pattern]` does exactly this under `unshare -rn`; where user namespaces are unavailable, `~/XT/notes/sarah-1224/suite.sh` blocks non-loopback and model ports in-process instead. Check for skipped MCP tests.
