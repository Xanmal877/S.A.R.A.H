# Phase 2 acceptance

Checked December 30, 2026 against the code at `cdd4c39` (#120). Evidence per row is in [the matrix](SARAH_Implementation_Matrix.csv). "Met" means the row's own acceptance text is met; it does not accept the phase, which is the owner's decision after the live checks below. Rows built after that check were checked again for #138 against its own code.

Exit evidence from the roadmap: a drive makes her act without a prompt, personality affects the choice, the outcome changes the world and what she knows, and pause, reboot and resume keep the state.

## Criteria

- Demonstration: **met in the simulator** (`scripts/inner_world_demo.py`, nine PASS; live for a short run with a hard kill, `live-gemma.out`). A machine reboot with the home on has not been tried.
- AUTO-04: **built after this check (#133), to be re-checked** - time, computer, body, task and possible actions are typed records with age and confidence (`tests/test_observation.py`).
- AUTO-05: **met** - `test_inner_world.py`, `test_own_goals.py`; she chose by drive live.
- AUTO-06: **met** - an outcome has a salience and moves the mood, a changed mood changes a later choice, and no gate changes. Shown in tests, not live. `tests/test_goal_roots.py::test_the_mood_after_an_outcome_changes_a_later_choice`, `tests/test_goal_roots.py::test_only_a_routine_success_is_not_worth_a_line`, `tests/test_lessons.py::test_two_failures_are_noted_and_change_no_gate` (#138).
- AUTO-07: **met** - something new or changed in her simulated home starts a goal with a wanted outcome and an action that reaches it. Simulator only, not run live. `tests/test_goal_roots.py::test_something_new_there_becomes_a_simulated_goal_without_tools`, `tests/test_goal_roots.py::test_doing_it_there_completes_it_once_a_day` (#138).
- AUTO-08: **met** - status, priority, drive, expected outcome, rest periods, deadlines and staying with a goal rank it, the same state chooses the same goal and the reason says why. `tests/test_goal_roots.py::test_a_goal_whose_usual_action_keeps_failing_goes_down_and_says_why`, `tests/test_goal_roots.py::test_the_same_clock_and_state_choose_the_same_goals`, `tests/test_goal_commitment.py::test_six_rounds_then_six_hours_rest` (#138).
- AUTO-09: **partly met** - steps have dependencies, blocked reasons, a checkpoint and a checked or ticked postcondition. Missing: parent and child goals (steps are not goals); a check that reads local data is never asked in a cloud model's round, so such a step waits for the owner. `tests/test_goal_steps.py::test_circle_unknown_and_too_many_are_refused`, `tests/test_goal_steps.py::test_saying_done_is_not_done_and_two_failures_block`, `tests/test_goal_steps.py::test_a_passed_check_finishes_the_step` (#138).
- AUTO-10: **met** - a round in flight is cancelled at the model call and before the next tool, a dropped goal's approvals are void, and pause and resume keep the place. A tool that had started runs to its end by design. Shown in tests, not live. `tests/test_goal_steps.py::test_every_reason_cancels_at_the_model_call`, `tests/test_goal_steps.py::test_started_tool_ends_is_recorded_and_no_further_call_follows`, `tests/test_goal_commitment.py::test_paused_goal_holds_its_approval_unspent` (#138).
- AUTO-11: **met** - `test_autonomous_policy.py`; live rounds ran read-only tools.
- AUTO-12: **not needed here** - general routines belong to Hermes cron.
- AUTO-13: **not met** - see a held summary delivered on the desktop; decide whether game and meeting modes are wanted.
- AUTO-14: **met** - `test_inner_world.py`, `test_inner_world_sixty_days.py`; live (#116 adds content).
- AUTO-15: **partly met** - a failed service, low disk, failed backup or contradicted action starts a read-only goal from trusted results. Missing: a new repository failure, a scheduled release and an available resource. `tests/test_goal_roots.py::test_a_failed_service_starts_one_read_only_goal_with_its_cause`, `tests/test_goal_roots.py::test_event_tools_are_read_only_and_cloud_safe` (#138).
- AUTO-16: **partly met** - a question states the unknown and ends on an answer or its budget. Missing: choosing what to ask by expected information gain. `tests/test_goal_roots.py::test_it_states_the_unknown_and_its_budget`, `tests/test_goal_roots.py::test_it_is_given_up_with_the_reason_when_either_budget_ends` (#138).
- AUTO-17: **met** - `test_lessons.py`, `test_inner_world_renewal.py`.
- AUTO-18: **partly met** - in her simulated home, and in the goals listing, she says what she would rather do and still does what is asked first. Missing: the same for a request in conversation or about real work, and a time budget. `tests/test_foresight.py::test_she_does_it_at_once_says_what_she_would_rather_and_does_that_after`, `tests/test_foresight.py::test_hers_is_shown_beside_his_and_his_still_comes_first` (#138).
- AUTO-19: **built after this check (#133), to be re-checked** - the digest shows model requests and tokens by purpose and what blocked work waits for (`tests/test_digest_spend.py`).
- AUTO-20: **partly met** - short plans for her simulated home are tried in a copy of what she believes before she acts. Missing: any lab for actions outside the home, and a comparison of the uncertainty of the outcomes (plans compare one score). `tests/test_foresight.py::test_planning_touches_nothing_and_is_the_same_twice`, `tests/test_foresight.py::test_a_weaker_step_that_opens_something_better_beats_the_greedy_choice` (#138).
- AUTO-21: **built after this check (#133), to be re-checked** - `docs/long-run-protocol.md` and `scripts/long_run.py`; 180 days pass on seeds 7 and 23 (`tests/test_long_run.py`).
- SOUL-06: **met** - `test_inner_world.py::test_personality_changes_the_choice`.
- SOUL-07: **met** - each opinion is a fact, view, taste or unsure with what it rests on, a fact needs a source the runtime can find, and a model's opinion, interest or dislike needs approval. `tests/test_opinions.py::test_a_fact_needs_a_source_the_runtime_can_find`, `tests/test_opinions.py::test_an_unknown_kind_and_an_old_record_are_unsure`, `tests/test_policy_hardening.py::test_every_registered_tool_has_one_explicit_class` (#138).
- SOUL-08: **built after this check (#135), to be re-checked** - relationship events and familiarity by the runtime, and two people kept apart on every surface (`tests/test_relationships.py`, `tests/test_household.py`).
- SOUL-09: **partly met** - the owner can correct, remove, accept and decline in the command line and the panel, and the panel says which entries are his. Missing: `identity` does not say which interests and dislikes are his; they keep no reason or source event; mood cannot be corrected. `tests/test_opinions.py::test_interests_and_dislikes`, `tests/test_opinions.py::test_the_command_line`, `tests/test_opinions.py::test_waiting_first_and_the_four_buttons` (#138).
- SOUL-10: **not met** - run the voice tasks on a second model and compare.
- SOUL-11: **met** - `test_personality_growth.py`; one live shift with its reason.
- SOUL-12: **partly met** - one checked file with hashes is exported and imported into a clean installation. Missing: facts and episodes travel as SQLite files, not portable JSON, and the file carries no schema. `tests/test_snapshot.py::test_after_the_move_into_a_clean_installation`, `tests/test_snapshot.py::test_into_a_clean_root_with_her_own_goals_paused` (#138).
- SOUL-13: **partly met** - a different opinion waits beside the present one. Missing: the same for other identity values; a person's preference is still replaced without a conflict shown. `tests/test_opinions.py::test_a_different_opinion_waits_and_the_present_one_stays`, `tests/test_opinions.py::test_two_processes_lose_nothing` (#138).
- SOUL-14: **built after this check (#137), to be re-checked** - one registry of her bodies with one owner each; goals and the talk survive a change (`tests/test_bodies.py`); no mobile body.
- MEM-04: **built after this check (#134), to be re-checked** - episodes by project, date and person, and the original passage for the operator (`tests/test_episode_sources.py`).
- MEM-08: **met** - a cancelled or stopped round or talk keeps a bounded checkpoint that is offered on resume without the transcript. A killed process leaves no talk checkpoint. Shown in tests, not live. `tests/test_goal_steps.py::test_offered_once`, `tests/test_goal_steps.py::test_gone_after_a_day_forgettable_and_kept_from_a_cloud_model`, `tests/test_sprint_review2.py::test_a_failed_request_does_not_use_up_where_we_were` (#138).
- MEM-12: **built after this check (#136), to be re-checked** - one derived catalogue with needs, permission, version and measured success (`tests/test_skill_catalogue.py`); no provenance or model fit yet.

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
