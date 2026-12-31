# Phase 2 acceptance

Checked December 30, 2026 against the code at `cdd4c39` (#120). Evidence per row is in [the matrix](SARAH_Implementation_Matrix.csv). "Met" means the row's own acceptance text is met; it does not accept the phase, which is the owner's decision after the live checks below.

Exit evidence from the roadmap: a drive makes her act without a prompt, personality affects the choice, the outcome changes the world and what she knows, and pause, reboot and resume keep the state.

## Criteria

- Demonstration: **met in the simulator** (`scripts/inner_world_demo.py`, nine PASS; live for a short run with a hard kill, `live-gemma.out`). A machine reboot with the home on has not been tried.
- AUTO-04: **partly built after this check (#132), to be re-checked** - was: add confidence to home facts and one typed observation for the real time and machine.
- AUTO-05: **met** - `test_inner_world.py`, `test_own_goals.py`; she chose by drive live.
- AUTO-06: **built after this check (#126), to be re-checked** - was: a test that a mood change from an outcome alters a later choice, and a salience value.
- AUTO-07: **built after this check (#126), to be re-checked** - was: let one goal template start from world state (a new or changed object).
- AUTO-08: **built after this check (#126), to be re-checked** - was: feed the expected outcome from lessons into goal ranking.
- AUTO-09: **built after this check (#130), to be re-checked** - was: a parent and dependency field on goals with a checked postcondition.
- AUTO-10: **built after this check (#130), to be re-checked** - was: cancel a round in flight (dropping a goal now rejects its waiting actions, #120).
- AUTO-11: **met** - `test_autonomous_policy.py`; live rounds ran read-only tools.
- AUTO-12: **not needed here** - general routines belong to Hermes cron.
- AUTO-13: **not met** - see a held summary delivered on the desktop; decide whether game and meeting modes are wanted.
- AUTO-14: **met** - `test_inner_world.py`, `test_inner_world_sixty_days.py`; live (#116 adds content).
- AUTO-15: **built after this check (#126), to be re-checked** - was: one typed event (a failed service) that creates a goal from trusted data.
- AUTO-16: **built after this check (#126), to be re-checked** - was: pick a question by what is unknown and stop when answered or out of budget.
- AUTO-17: **met** - `test_lessons.py`, `test_inner_world_renewal.py`.
- AUTO-18: **built after this check (#132), to be re-checked** - was: a rule for proposing an alternative, with a test.
- AUTO-19: **not met** - add model spend and blocked goals to `sarah_ctl.py digest`.
- AUTO-20: **built after this check (#132), to be re-checked** - was: rank two plans in a copy of the simulated home before acting.
- AUTO-21: **not met** - write the protocol and report growth and duplication from the long run (#116 in progress).
- SOUL-06: **met** - `test_inner_world.py::test_personality_changes_the_choice`.
- SOUL-07: **built after this check (#127), to be re-checked** - was: store a kind (fact, view, taste, unsure) with each opinion.
- SOUL-08: **not met** - relationship events and one verified second person.
- SOUL-09: **built after this check (#127), to be re-checked** - was: let the owner correct interests, dislikes and opinions in the panel.
- SOUL-10: **not met** - run the voice tasks on a second model and compare.
- SOUL-11: **met** - `test_personality_growth.py`; one live shift with its reason.
- SOUL-12: **built after this check (#131), to be re-checked** - was: export a portable snapshot and import it into a clean instance.
- SOUL-13: **built after this check (#127), to be re-checked** - was: keep both values and show a conflict when two writes set the same opinion.
- SOUL-14: **not met** - one body registry shared by avatar, simulator and robot.
- MEM-04: **not met** - search episodes by project and link each to its source passage.
- MEM-08: **built after this check (#130), to be re-checked** - was: save a checkpoint when a conversation task or a round is cancelled.
- MEM-12: **not met** - a skill record with preconditions, version and measured success.

## Live checks the lead has to run

Each needs the owner's permission. Run on KDXDesktop in a throwaway clone and home, the way `~/XT/notes/sarah-1230/live-gemma.sh` sets one up; never his `~/.sarah`.

1. `python scripts/inner_world_demo.py` - nine PASS lines.
2. Daemon with the home on, then `sarah_ctl.py world` twice, ten minutes apart - an action she chose, its reason, a changed object.
3. Ask her: "What have you been doing in your home, and why that?" - the answer matches `world` and says it is simulated.
4. Change one personality trait in the throwaway state and repeat check 2 from the same saved home - a different choice or different numbers.
5. `sarah_ctl.py world pause`, wait one minute, reboot (owner) or restart, `world resume` - same progress before and after, then it advances.
6. Leave the daemon idle for an hour, then `sarah_ctl.py goals` - a goal with `origin self`, a checkpoint, and completed or given up.
7. `sarah_ctl.py goals pause <id>` during a round, then `goals resume <id>` - no checkpoint added while paused.
8. Approve and run one harmless service or container action, then `sarah_ctl.py lessons` - a checked verdict for it. Ask her: "Did that work last time?" - her answer matches.
9. `sarah_ctl.py focus on --hours 1`, cause a notification, `focus off` - nothing shown during focus, one summary afterwards (appears on his screen).
10. `sarah_ctl.py personality` after checks 2-6 - small shifts with reasons; `personality undo <id>` reverses one.
11. `sarah_ctl.py digest` - it matches what the checks did.
