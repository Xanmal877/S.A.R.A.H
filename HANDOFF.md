# S.A.R.A.H. handoff | 2027-01-02 MST

## Evidence and associative recall (#199, #200)

From `7acc1f2`: the private chat and idle paths now share bounded inference over existing facts and episodes. [Audit, supported rules, privacy and reproduction](docs/associative-memory.md). The old unrestricted conflict read was unsafe for cloud recall. The optional translator no longer supplies importance labels for saved experiences. A request for a favor gets the same daily choice regardless of punctuation or capitalization. No personality, Soul, personal state, service or desktop install changes. The offline model substitutions are not a live speech trial.

## Previous handoff · January 1

Stopped for cleanup on the owner's word. Phase 3 of 10 is **not finished**. The previous, longer handoff: `git show 60f9983:HANDOFF.md`.

## The owner's words that bind everything

- "her thinking SHOULD NOT BE USING AN LLM. the MODEL SI EHR VOICE. Not ehr THOUGHTS. whats the fuck!"
- "Sarah isn't an assistant with a personality. She's a character who happens to possess the capabilities of an assistant."
- "Stop asking whether Sarah is allowed to have autonomy. Autonomy is a foundational requirement of this project, not an optional feature."
- "Why are you so excited? What phase are we in?" She is **not** to be turned on for real, and he is not to be asked again until he brings it up.
- "Good. Keep going until Phase 3 is done." Then the cleanup.

## Where it stands

Code on `dev`: `60f9983`. On the Mini: 2,785 tests OK (6 skipped), the sandbox tests OK, scenarios week, eager, busy and months (90 days) PASS at seed 7.

| Piece | State | Issue |
|---|---|---|
| Her own mind: ears, mind, hands, voice, check | landed; alone she calls no model | #191 |
| Look-ups, his folders, workers | landed | #186, #187, #188 |
| Discord: same mind; he is known in private messages by `BotOwnerId` | landed, the bot was never run with it | #191 |
| Offline: files, projects, workers and reports by rule, printed under her line | landed; no real offline day yet | #193 |
| Forgetting survives a restore | landed, gaps below | #194 |
| Project scope, list of ways off the machine | landed | #195 |
| Look before repeating; no borrowed rights | landed | #196 |
| Scores for ears and voice, cut-off, usage | landed; no live model scored with it yet | #197 |
| Spare voice | landed, **not configured** on his PC | #189 |
| More to do at home | **not landed**, tag `archive/sarah-athome-0101` | #198 |

His PC was offline at the end: its checkout is at `cc29a2a`, clean when last seen.

## Resume first

1. His PC: `git merge --ff-only origin/dev` in his checkout when clean, then the real daemon beside a chat (`~/XT/notes/sarah-1230/live-phase2.sh 60f9983 230`). None of the five pieces that landed last has run there.
2. Spare voice, he said yes to a local model for when the internet is down: `Ornith-1.5-9B-uncensored.Q5_K_S.gguf` in `~/.hermes/models/`. It needs the CUDA folder in `LD_LIBRARY_PATH` (`~/XT/notes/sarah-1230/ornith.sh`), about 6 GB on the card, usually 0.6 s a reply. The router's ini names a folder that is gone. Then a real offline day, and a game that takes the card.
3. Score Gemma, Luna and the spare: `scripts/evaluate_model.py --mind`.
4. #198 from its tag: a story that never ends, objects unused in some seasons, 49 new things in one week (limit 40), no `tests/test_more_at_home.py`.
5. Then the exit test in [docs/phase-3.md](docs/phase-3.md) and the matrix rows named in `~/XT/notes/sarah-1230/phase3-audit.md`.

## Waiting for the owner

- Paired computers can ask for a description of his screen (`modules/hive/server.py`). He said the screen stays local; asked January 1 whether to block it.
- Older, still open: screen exclusion defaults (#80), and one test line that lets unlisted models receive an image (`tests/test_llm_privacy.py`).

## Known gaps of what landed last

- A project's own name can stay on other memories after "forget"; the command says that it is still there, and cannot remove it.
- `profiles unset`, `lessons forget` and the daily retention sweep are not recorded, so an old backup can bring those back. Notes, opinions and dislikes are replayed without a test of their own.
- A kill in the middle of a restore can leave a new state beside a few old top-level files.
- An action without a proposal that times out (media, clipboard, a file written on request) leaves no record to check.
- The mark that stops a worker from approving for him is not a sandbox: it runs as him and inherits the daemon's environment.
- Peers that are down are not named as such. Tama and Saki on Discord share Sarah's plain lines.
- `ToolOrchestrator.process_request`, where a model picks tools, is used only by the old evaluations and the scenario world; 62 test files still name it.
- #192: one unexplained error in a 90-day run on `26472c8`, not seen since. Every run keeps its report in `~/XT/notes/sarah-1230/scen-*.txt`.

## Branches

All work branches of this sprint are merged and removed. Left on purpose: `dev`, `master`, `tracker-backup` (an empty tracker backup of December 20, not ours), and the clone `~/XT/work/sarah-presence-0101` of another session.

## How to test

- One file: `bash ~/XT/notes/sarah-1230/fast.sh CHECKOUT -p FILE`; everything: without `-p`. Success is `rc=0`.
- Landing: `bash ~/XT/notes/sarah-1230/land-mind-all.sh` runs the four scenarios, the suite and the sandbox tests, and pushes `dev` only when all are green.
- Decisions against a lying voice: `promise.py`; live talk: `hear-mind.sh`, both in the same folder. The live scripts clone a branch by name: set `BRANCH=dev`.

## Phase 2: independent desktop life — stopped after both reports, January 1

Owner: “She should be able to appear and walk around or talk to me whenever she wants. When she wants to talk to me. She activates the LLM and has it speak for her.” The same mind chooses what to do. Neither the model nor the renderer owns that decision.

**Landed on dev:** `5db414ae7f8c92644770aafe566ef769905bed48`, including the separate voice work at `71c1d60`. On Mini, disposable HOME, loopback only and visible TMPDIR under `~/XT/tmp`: `python -B scripts/run_tests.py -j 4 --file-timeout 330` ran 2,294 tests in 302.6 s, OK (6 skipped). Separate `unittest discover -s prototypes/kde` ran 61 tests, OK; 4 offline protocol tests OK. No live provider, microphone, personal state, desktop or installation in this batch.

- #175/#177 `0b54e89`: `prototypes/kde/test_one_life.py` uses a shared MentalState, LiveWorld and actual reflection slot. Same offers, different needs: a complete walk with no model or TTS; a persisted company decision then one voice handoff without a user turn or body command; withdrawing speech while wording is pending leaves the home clock and motion offers intact. Fake transport and providers. Removing step 48 and ignoring speech opt-in each broke the expected case in a disposable copy.
- #175: separate private KWin trial on `c7735c5` with one peer: tea, stretch (49 draws, 4.146 s), time at home, then walk (49 draws, 4.147 s). Restart retained outcomes, not grants. Home intervals accelerated. Not a timetable or production attachment.
- #181 `49371e2`: owner CLI intake withdraws a reserved opening even before a silent reply. Recheck before TTS and while playback is pending. The test-only revision `b8538ac` produced 8 failures; all 9 tests passed after the fix. The 200 ms check cannot undo played sound or retract an already submitted request. Unbound speech is unchanged.

**Cleanup decision:** “AFTER the sub agents finish up and you get their responses”. Both reports received. All 22 subordinate branches and the presence batch were contained in dev; no archive tags needed. Other sessions’ #164 and #180 work is separate.

**Resume first:** (1) coordinate home continuity and Phase 2 learning with #164 and the voice work below; (2) define a trustworthy reply route before extending private context to voice; (3) check input delivery, focus, mixed scale, cost and real mesh contact before selecting a production host. Keep desktop and speech opt-ins independent. No logged-in desktop tests, real models or installation without owner permission.

### Prior evidence by revision

The owner approved the [cross-phase direction](ROADMAP.md#desktop-life-across-the-phases) and initial experiments. Keep Tama separate. #172 revises AUTO-18: permission is not willingness. The six new request tests exercise supplied decisions, including refusing without a second action attempt on an incorrect proposal claim. No live model evaluation, service install, personal state, live sensors or replacement identity.

Code `eb59221`: `scripts/run_tests.py -j 4 --file-timeout 330` in a disposable HOME, loopback only, TMPDIR under `~/XT/tmp`: 2,261 tests in 182.2 s, OK (6 skipped). The prior full run caught nine isolation failures: speech and model orchestration now live under `modules/reflection`, never imported by `inner_world`. No tests weakened. Use per-file isolation, not shared-process discovery: the untouched `e0e0bb6` also fails the latter. Hidden ancestors of TMPDIR invalidate folder-sharing fixtures. Earlier results below describe their own revisions.

- #173: [offline WebGL preview](prototypes/vrm/README.md). Chromium loaded a synthetic VRM0, checked contact, follow, release and expression without HTTP. Uvi supplied two MIT geometry adaptations, no assets or personality.
- #174–175: [private virtual KWin tests](prototypes/kde/README.md). Four protocol checks plus eight decision and disconnect checks. In `--life` the planner chose `window_seat`, the skeleton followed resize, support was lost on minimize and after disconnection the next activity was `nap`. In `--life-thirsty` only thirst differed: `make_tea` continued with zero rig commands. No timed emotion, speech or unearned rest.
- #175–176: [empty output](prototypes/kde/README.md#a-visit-without-a-window), real `LiveWorld` with disposable state, injected clock and synthetic VRM0. `--walk` painted 49 GTK frames over 4.1 s; `--walk-thirsty` made tea without starting the peer. Both restored the outcome, neither restored a body grant. `--render` painted a seated skeleton, followed a resize, released the seat and continued at home. Peer loss invalidates contact before rest can be earned. The prototype tests are separate: 33 activity checks plus 4 protocol checks. No real avatar or production host attachment yet.
- #177: opt-in `inner_world.enabled` and `inner_world.initiate_speech` together. `modules/reflection/initiative.py` ranks company and sharing a recent authored home story through the same mind. It records the attempt before asking for words, not a conversation receipt. 16 initiative tests, stub providers. The first simulated day had no story; a longer ranking-only run chose a picked-apple episode after 9,293 simulated minutes. Neither frequency nor content is a script.
- Follow-up `53bf8f5`: 2,277 tests in 190.4 s, OK (6 skipped). The previous candidate failed the entry-point locality check. Both CLI modes now assemble context with their own explicit model locality; no existing tests changed. 33 activity and 4 protocol checks passed; the private walk, seat and both tea controls still worked.
- #177: optional `inner_world.opening_reply: "owner_cli"` in addition to both speech settings. A completed player exit does not prove hearing. A short, redacted opening may reach one owner CLI prompt within five minutes on the same model locality. No microphone binding: that adapter assumes the same operator ID for every speaker. The exchange is withheld from shared recent turns and resume checkpoints. Expiry limits recall, not immediate physical deletion. See `tests/test_{tts_playback_receipt,owner_cli_opening,private_opening_cleanup}.py`. Fake providers only.
- #175: [gaze and supported turns](prototypes/vrm/FRAME-BODY.md) are available as explicit offline controls, not selected by the planner yet. 221 joint samples, 45 browser receipts including 23 distinct turn frames. No cursor access.
- #175 `f67276b`: [two motion offers](prototypes/kde/README.md#two-available-motions-one-choice) plus the complete home. Private KWin painted 49 stretch frames in 4.104 s or 49 walk frames in 4.105 s. Tea started no renderer. One outcome restored, grants absent. The offline browser also rendered 25 reclining samples and the reverse; this last control isn't selected by the planner. 41 activity checks, 4 protocol checks, separate browser checks and the same isolated full suite: 2,277 in 177.1 s, OK (6 skipped).
- #175 `a3a88de`: [paced private visits](prototypes/kde/README.md#one-life-tick-per-second). At 1 Hz the old path sent only 6 of 50 requests in 5 s. In private KWin the new path painted 49 frames per visit, first draw to hide in 4.165 s walking and 4.147 s stretching, recording one outcome after 6 life ticks from selection in each case. The tea control never started a peer. Revocation after 7 paints and a stall after 8 hid the surface with no outcome. Restart restored no grant. 49 activity and 4 protocol checks; isolated suite ran 2,277 in 175.0 s, OK (6 skipped).
- #175 `3d82cc5`: [voluntary sustained rest](prototypes/kde/README.md#a-rest-with-no-extra-frames). With the same three offers, controlled needs led to walk, stretch, rest or tea. On the private output: 49 GTK draws over 16.164 s from first draw to hide, a 12.087 s gap after step 24, 12 life checks during the hold and one outcome. Withdrawal during the hold hid immediately at 25 draws with no relief or outcome. Neither path restored a grant. 55 activity tests and 4 protocol checks, separate from the main suite.
- #175 `882d56c`: two accelerated 86,400-tick days with default needs, Sarah's MBTI and the same home seed. `MentalState.tick(.1)` then `PacedMotionSession.tick(1)` each second, no user input. No offers: 47 home outcomes and zero sends. Three offers granted once: 50 outcomes, including 3 walks, 4 stretches and 6 rests, all successful (650 simulated transport calls). These are observations, not a schedule. `InnerLife` with the `test_rest.Peer` double, not a running daemon, real-time playback or a prediction of daily frequency.
- #177 `882d56c`: `test_initiative_route.py` exposed 6 stale handoffs and 3 uncancelled playbacks before the fix. The three tests now pass with gated fake providers. An observed change of live client locality before handoff discards pending words; during playback the existing guard cancels unfinished TTS. A config edit does not rebuild a running client. Polling cannot retract a submitted request, undo played sound, or detect a switch back between checks. Isolated main suite: 2,280 tests in 173.0 s, OK (6 skipped).
- #178 `cd8db11`: restart now recovers missing activity scores from retained, validated successes. Five failures before; all three regression tests pass, including exact score continuity for walking, stretching, resting and window seating. No permissions, repeat visits or extra relief on reload.
- #179 `376d332`: GTK lost the marker's input mask on a second show. Reapply each layer's own mask on every map. [Private Wayland checks](prototypes/kde/README.md#native-input-regions) found one bad commit before and zero after (two marker surfaces, three buffered commits; one rendered surface, two buffered commits). One keyboard enter on the fixture in each run, none on the layer. No pointer input tested. 58 activity and 4 offline checks passed separately; isolated main suite at `376d332`: 2,280 tests in 260.4 s, OK (6 skipped).
- Next: authenticated voice replies, live delivery and cancellation, input, focus, scale and cost. Both browser/PNG transports are measurement fixtures. Neither is attached in the production daemon. No live desktop observation or installation implied.

## Known limits (recorded, not hidden)

- A tool already running when the stop is set is not killed; a timed-out sync tool's thread keeps running (the result says so). An async tool that blocks the event loop cannot be timed out.
- An unlisted model is still sent images: an existing test (`tests/test_llm_privacy.py`) sends one to an unlisted fixture model, and changing it needs the owner. Listed text-only models are refused.
- Person-profile entries record a source kind like facts (#46); Discord's author upsert records `inferred`. Forgetting also erases exact copies (8+ characters) in the journal, conversation and proposals (#34), not paraphrases; no retention rules (MEM-10).
- Backups are not encrypted, and old ones still hold forgotten words; a restore applies every recorded forgetting (#194). `prune-backups --keep N` removes old default ones by hand (#35); nothing prunes automatically.
- Cloud boundary, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-cloud-boundary.md`): text the operator approved into memory (`store_memory`, `record_change`) is recalled for any model (F2); `list_pending_actions` shows proposal rationale and decisions (F5); `get_system_info` sends distro, uptime and mount names (F7); `observationModule.get_world_state` has no caller (F8). The stated rulings cover the screen, clipboard, files and logs, not these.
- Data integrity, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-data-integrity.md`): a backup is consistent per store, not one moment across all stores, so records linked across files (an episode and its goal) can be seconds apart (DI-4); `mental_state.json` is written whole by its one owner, the daemon, which the daemon lock keeps single (DI-2); a hard kill in the middle of a restore swap can still leave `*.before-restore-*` beside a partial state, which is recoverable by hand (DI-5).
- Listeners, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-listeners.md`): the hive server is the only network listener (TLS + HMAC). The avatar bridge listens on 127.0.0.1:8791/8792 without authentication, so any local process can take the avatar stream, but it exposes no state or actions. The microphone is open only while `sarah_voice.py` runs. The browser starts on the first browser tool call. Screen capture starts with the daemon only under a local model, which is #14's decision; on Luna it is off.
- The Godot avatar client (`avatar/scripts/net/python_bridge.gd`) connects to Tama's port 8791 with Tama's skin; the Sarah daemon listens on 8792, so a running Sarah daemon has no avatar. Pointing the client at Sarah would put Sarah in Tama's body: an owner decision, not changed (BODY-01).
- Discord, known and left as is by the lead, not owner-approved (Luna review, `~/XT/notes/sarah-1224/audit-discord.md`): the quiz admin commands rely on Discord's own command permissions (`default_permissions(administrator=True)`); only a server admin can grant them to others (D-01). Any member can skip, stop or change the volume of the music (D-03): who may is a choice about how the server is run. RPG registrations keep one small record per member who ever registered (D-05).
- Claude archive, known and left as is by the lead, not owner-approved (Luna review AAR-01, `~/XT/notes/sarah-1224/audit-archive-audio.md`): `sarah_ctl.py archive search` prints the operator's own archived chat excerpts unredacted. Only the operator command can reach it (no model tool, read-only index), like `show` printing raw args.
- Redaction is pattern-based: an unusual secret format, or the rest of an unquoted password after a space, gets through. Proposal args are not redacted (the gate needs them exact; only `sarah_ctl.py show` displays them); rationale, evidence and notes are (#32).
- Every directory Sarah creates is 0700 and her state files 0600 (#41); directories that already existed keep their mode.
- Existing databases are tightened and migrated on their first write, not on read.
