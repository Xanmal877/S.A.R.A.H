# ===============================
# CHARACTER RUNTIME
# ===============================
#
# Historically this module also defined the old Autumn's-Dungeoneering state
# machine: a ``StateMachine`` base plus ``IdleState`` / ``WorkState`` /
# ``ExploreState`` classes and the ``_probabilistic_decision`` fallback that
# picked between them at random.
#
# None of that is reachable from the live runtime. ``agents/baseAgent.Run()``
# drives ``StateMachineLogic()`` below, which does perception + reflection
# scheduling; the Idle/Work/Explore handlers were constructed in ``__init__``
# and then never invoked by any code path. They were dead weight that read like
# live behaviour - the exact class of defect this project keeps growing - so
# they were removed (along with ``stateMachine.py``).
#
# ``SarahStateMachine`` keeps only the parts the runtime actually uses, and no
# longer inherits from the deleted ``StateMachine`` base.

import asyncio
import functools
import logging
import os
from typing import Optional

from modules import quiet_hours, usage
from modules.context import bounded_text, contained
from modules.llmClient import LLMClient
from modules.observationModule import ObservationModule
from modules.perception import ScreenWatcher, screen_exclusions, screen_grant
from modules.evals.voice import style_prompt
from modules.personaMapper import PersonaMapper
from modules.redaction import redact
from modules.reflection import ReflectionScheduler, reasons
from modules.routines.tasks import Busy, Failed
from modules.soul.goals import cancel, events, roots, step_edits, step_rounds, wants
from modules.memory import local_mark
from modules.soul.goals.commitment import carried, shown_decision, choose_goal, forced_goal, let_go, spend
from modules.soul.goals.rounds import cancel_round, finish_round, focus_lines, late_tool, watch_results
from modules.soul.mental_state.mental_state import drive_event

ROUND_ON = {"goal": "a goal", "event": "what the computer just noticed", "due": "something due on his list",
            "said": "what he said or did", "free": "a free thought"}

logger = logging.getLogger("SarahStateMachine")
GOAL_FOCUS_CHARS = 3000


class SarahStateMachine:
    """The character runtime's autonomous driver.

    Two responsibilities, both live:

    1. Own the per-character cognitive services (LLM client, persona mapper,
       observation module, local screen watcher).
    2. ``StateMachineLogic()`` - called once per 1s tick by
       ``BaseCharacter.Run()`` - tick the reflection scheduler, which gates
       perception (short interval) and reflection (longer interval) and runs
       reflection in the background (at most one in flight).

    The attribute name ``stateMachine`` on ``BaseCharacter`` is what the rest of
    the runtime resolves this object by (see ``agents/baseAgent.py``), so it
    stays even though the class is no longer a state machine in the old sense.
    """

    def __init__(self, agent=None):
        self.agent = agent
        self.currentState = None
        self.isProcessingState = False

        self.observe_events = events.observe
        self.find_reason = reasons.decide

        # LLM Integration Modules
        self.llm_client = LLMClient.from_node_config()
        self.persona_mapper = PersonaMapper()
        self.observation_module = ObservationModule(agent)

        # Continuous screen awareness. A LOCAL vision model does the actual
        # looking and redaction - it never leaves this machine (see
        # LLMClient.is_local / ScreenWatcher). Owner ruling 2026-12-24 (#15):
        # "screen stays local", so the description only reaches a local
        # self.llm_client; with a cloud one the screen is not looked at.
        # The registry gives this model an explicit num_ctx: with no value the
        # request inherits the daemon's OLLAMA_CONTEXT_LENGTH (65536 on this
        # machine), and describing one screenshot needs a fraction of that
        # (~1 GiB of context buffers, measured).
        #
        # keep_alive=0 is the load-bearing one. This is a 3.3 GiB vision model
        # on a 12 GB card that Xanmal also renders on, and ANY nonzero
        # keep_alive that a 7s tick refills leaves it resident indefinitely -
        # measured at 5.3 GiB held 24/7 before this. Unloading as soon as the
        # response lands means the card is borrowed for the ~14s a look takes
        # and free in between, including the whole time nothing is changing.
        #
        # interval=60 (was 7): the description feeds a reflection loop that runs
        # every 60s, so looking 8x a minute bought nothing but residency. The
        # change gate in ScreenWatcher makes an unchanged screen free; this is
        # what bounds a busy one. A look measured ~14s.
        #
        # CPU (options num_gpu=0) was measured as the zero-VRAM alternative and
        # rejected: 161s per describe.
        self.vision_client = LLMClient(
            model="gemma4:e4b", api_type="ollama", keep_alive=0,
        )
        self.screen_watcher = ScreenWatcher(vision_client=self.vision_client, interval=60.0,
                                            consent=screen_grant.active,
                                            privacy_check=screen_exclusions.blocked)

        # Set by BaseCharacter._start_hive() only on role="core" nodes.
        self.hive_core = None

        # Reflection scheduler: coordinates perception and reflection intervals
        # Will be created in _setup_scheduler() after agent is initialized
        self.reflection_scheduler: Optional[ReflectionScheduler] = None
        self.scheduler_status = 'unknown'
        self.orchestrator_timeout_s = 120.0  # configurable timeout for LLM processing

    def _setup_scheduler(self):
        """Initialize the reflection scheduler after agent is ready."""
        if self.reflection_scheduler is not None:
            return  # already set up

        async def perception_fn():
            await self.screen_watcher.maybe_capture()
            # Without the operator's screen grant (#14) nothing is captured: disabled, not failed.
            if not self.screen_watcher.granted:
                return 'disabled'
            # An excluded application is open, or that cannot be checked (#80): skipped, not failed.
            if isinstance(getattr(self.screen_watcher, 'skipped', None), str):
                return 'skipped'
            return self.screen_watcher.last_capture_ok

        async def reflection_fn():
            return await self._do_reflection()

        raw = os.environ.get('SARAH_AUTONOMOUS_ROUNDS_PER_HOUR')
        try:
            rounds = min(60, int(raw)) if raw is not None else 60
        except ValueError:
            rounds = 0
        if rounds <= 0:
            logger.warning('Autonomous perception and reflection disabled by round budget')
        interval = 3600.0 / rounds if rounds > 0 else float('inf')
        look = interval if raw is not None else 1.0
        llm = getattr(self, "llm_client", None)
        if isinstance(llm, LLMClient) and llm.route != "local":
            logger.info("Screen perception off: the reasoning model is not local, and the screen stays local")
            look = float('inf')
        self.reflection_scheduler = ReflectionScheduler(
            perception_fn=perception_fn,
            reflection_fn=reflection_fn,
            perception_interval_s=look,
            reflection_interval_s=interval,
            suggestion_cache_size=50,
            quiet_fn=quiet_hours.quiet,
        )

    async def StateMachineLogic(self, scheduler: Optional[ReflectionScheduler] = None):
        """
        Main state machine logic. Optionally accepts a scheduler for testing.
        If no scheduler provided, uses self.reflection_scheduler (created on first call).

        Do NOT call screen_watcher.maybe_capture directly - the scheduler handles that.
        """
        if self.agent is not None and getattr(self.agent, "isProcessingState", False):
            return

        try:
            # Set up scheduler on first call if not injected
            if scheduler is None:
                if self.reflection_scheduler is None:
                    self._setup_scheduler()
                scheduler = self.reflection_scheduler

            # Perception is gated by the scheduler; this returns immediately
            # if the interval hasn't elapsed (default 1s)
            await scheduler.maybe_perceive()

            # Reflection runs in background on its own interval (default 60s)
            # if no task is already in flight. This returns immediately if gated.
            await scheduler.maybe_reflect()
            self.scheduler_status = 'ok'

        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.scheduler_status = 'failed'
            # Never kill the daemon on a background-loop error, but do surface
            # it in the logs so a recurring failure is visible and debuggable
            # rather than silently swallowed.
            logger.exception("Error in autonomous StateMachineLogic: %s", e)

    async def round_on(self, goal_id: str) -> dict:
        """One unattended round on his goal, for a routine; never beside her own round."""
        scheduler = self.reflection_scheduler
        if scheduler is None or (self.agent is not None and getattr(self.agent, "isProcessingState", False)):
            raise Busy()
        if scheduler.reflection_interval_s == float("inf"):
            raise Failed("unattended rounds are turned off")
        task = scheduler.run_now(lambda: self._do_reflection(goal_id))
        if task is None:
            raise Busy()
        self._tools_run = []
        if not await task:
            raise Failed(f"no round on {goal_id}: it cannot be worked on now, or the model did not answer")
        return {"result": f"round on {goal_id}; tools that ran: {', '.join(sorted(set(self._tools_run))) or 'none'}"}

    async def _do_reflection(self, forced: str = None) -> bool | None:
        """Report a usable reasoning result, independent of journal persistence."""
        if self._held_by_usage():
            return None
        try:
            if not forced and getattr(self.agent, "inner_world", None) is not None:
                from modules.reflection import initiative
                intent = initiative.choose(self.agent, self._company_outpulls)
                if intent:
                    self._count_round(intent)
                    return await initiative.express(self.agent, intent, self.llm_client, self.orchestrator_timeout_s)
            goal_dec, goal_focus = self._goal_focus(forced) if forced else self._goal_focus()
            if forced and not (goal_dec or {}).get("selected"):
                return False
            character_id = getattr(self.agent, "character_id", "sarah")
            find = None if forced else getattr(self, "find_reason", None)  # injected, like observe_events
            reason = find(character_id, goal_dec, self.screen_allowed) if find else None
            if find:
                self._count_round(reason.kind if reason else reasons.SAVED)
                if reason is None:
                    return self._nothing_to_think_about()
            selected = (goal_dec or {}).get("selected")
            if selected and reason and reason.kind != "goal" and reason.about != selected["goal_id"]:
                let_go(character_id)
            if reason and reason.kind != "goal" and (not selected or reason.about != selected["goal_id"]):
                goal_dec, goal_focus, selected = None, "", None
            if selected:
                goal_dec["step"] = self._begin_step(selected.get("goal_id", ""))
            world_state = self._autonomous_world_state(selected["title"] if selected else None)
            world_state = carried(getattr(self.agent, "character_id", "sarah"), goal_dec,
                                  world_state, self.screen_allowed)

            # observe_only=True restricts her to a read-only observe
            # allowlist (policy, see ToolOrchestrator) - she may never act.
            from modules.tools.tool_orchestrator import ToolOrchestrator
            orchestrator = ToolOrchestrator(
                self.llm_client, agent=self.agent, observe_only=True,
            )
            succeeded = watch_results(orchestrator)
            response_text = await self._guarded_round(orchestrator, goal_dec, world_state, goal_focus, reason)
            if not forced:
                self._spend(succeeded.requests)
            if response_text is None:
                return None

            if (not isinstance(response_text, str) or not response_text.strip()
                    or response_text.lstrip().startswith(('Error:', 'Stopped by operator: '))):
                if self._held_by_usage():
                    return None
                logger.warning('Autonomous reasoning returned no usable answer')
                return False
            self._worked()
            ran = getattr(orchestrator, "tools_run", None)
            self._tools_run = list(ran) if isinstance(ran, list) else []
            refused = getattr(orchestrator, "tools_refused", None)
            self._tools_refused = list(refused) if isinstance(refused, list) else []
            self._reason = reason
            with local_mark.after(orchestrator):
                self._report_reflection(step_edits.without_proposal(response_text), goal_dec)
                self._finish_goal_round(goal_dec, response_text, succeeded)
            self._thought_about(reason, goal_dec)
            return True
        except asyncio.TimeoutError:
            logger.warning(f"Reflection timeout after {self.orchestrator_timeout_s}s")
        except Exception as e:
            logger.exception("Error in reflection task: %s", e)
        return False

    def _nothing_to_think_about(self) -> None:
        """No reason, no request: healthy, and neither a success nor a failure."""
        if self.reflection_scheduler is not None:
            self.reflection_scheduler._reflection_status = reasons.NOTHING

    def _company_outpulls(self, intent: str) -> bool:
        mind = self.agent.soul.mental_state
        kind = "story" if intent == "share_story" else "company"
        return reasons.outpulls(self.agent.character_id, wants.thing(kind, intent, intent, mind),
                                mind.drives, mind, self.screen_allowed)

    def _spend(self, requests: int) -> None:
        try:
            spend(getattr(self.agent, "character_id", "sarah"), requests)
        except (OSError, ValueError) as e:
            logger.warning("Could not count the round: %s", e)

    def _count_round(self, name: str) -> None:
        try:
            reasons.note(getattr(self.agent, "character_id", "sarah"), name)
        except (OSError, ValueError) as e:
            logger.warning("Could not count the round: %s", e)

    def _repeated(self, response_text: str, goal_dec=None) -> bool:
        """A thought she already had is counted, not journaled, and its reason rests unless a step passed."""
        character_id = getattr(self.agent, "character_id", "sarah")
        if not (self.reflection_scheduler.is_duplicate_suggestion(response_text)
                or reasons.said_before(character_id, response_text)):
            return False
        self._count_round(reasons.REPEATED)
        reason = getattr(self, "_reason", None)
        try:
            if reason and not self._moved(goal_dec):
                reasons.rest(character_id, reason)
        except (OSError, ValueError) as e:
            logger.warning("Could not rest the reason: %s", e)
        logger.debug("Suppressed a repeated reflection: %s...", response_text[:80])
        return True

    @staticmethod
    def _moved(goal_dec) -> bool:
        """Whether this round's step passed its check."""
        return bool(((goal_dec or {}).get("verdict") or (None, False))[1])

    def _thought_about(self, reason, goal_dec=None) -> None:
        if reason is None:
            return
        try:
            reasons.thought(getattr(self.agent, "character_id", "sarah"), reason,
                            goal_id=((goal_dec or {}).get("selected") or {}).get("goal_id", ""),
                            moved=self._moved(goal_dec))
        except (OSError, ValueError) as e:
            logger.warning("Could not note the round: %s", e)

    def _begin_step(self, goal_id: str):
        try:
            return step_rounds.begin(getattr(self.agent, "character_id", "sarah"), goal_id)
        except Exception as e:  # noqa: BLE001 - a step must never break the loop
            logger.warning("Could not begin the goal step: %s", e)
            return None

    async def _check_step(self, goal_dec):
        try:
            return await step_rounds.check(getattr(self.agent, "character_id", "sarah"), goal_dec, self.screen_allowed)
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not check the goal step: %s", e)
            return None

    async def _guarded_round(self, orchestrator, goal_dec, world_state, goal_focus, reason=None):
        """The model's answer and the step's check; None when the round was cancelled."""
        character_id = getattr(self.agent, "character_id", "sarah")
        guard = orchestrator.guard = cancel.Guard(character_id, goal_dec, getattr(self, "observe_events", None))
        try:
            with usage.purpose("autonomous"):
                response = await asyncio.wait_for(
                    orchestrator.process_request(self._autonomous_prompt(world_state, goal_focus, reason),
                                                 system_context=world_state),
                    timeout=self.orchestrator_timeout_s)
            guard.check()
            if goal_dec and goal_dec.get("selected"):
                goal_dec["verdict"] = await self._check_step(goal_dec)
                guard.check()
            return response
        except cancel.RoundCancelled as e:
            logger.info("Autonomous round cancelled: %s", e)
            self._keep_place(orchestrator, goal_dec, guard, str(e))
            return None
        except (asyncio.CancelledError, asyncio.TimeoutError):
            self._keep_place(orchestrator, goal_dec, guard, guard.reason() or "it was interrupted")
            raise

    def _worked(self) -> None:
        try:
            drive_event(self.agent.soul.mental_state, "worked")
        except Exception as e:  # noqa: BLE001 - her mood must never fail a usable round
            logger.warning("Could not count a round of work: %s", e)

    def _keep_place(self, orchestrator, goal_dec, guard, why: str) -> None:
        if not (goal_dec and goal_dec.get("selected")):
            return
        character_id, goal_id = guard.character_id, goal_dec["selected"]["goal_id"]
        try:
            with local_mark.after(orchestrator):
                cancel_round(character_id, goal_dec, why, guard.finished, guard.running, self.screen_allowed)
            guard.on_late = lambda tool: late_tool(character_id, goal_id, tool)
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not keep the round's place: %s", e)

    def _finish_goal_round(self, goal_dec, response_text, succeeded) -> None:
        """Best-effort: goal bookkeeping must never fail a usable round."""
        if not (goal_dec and goal_dec.get("selected")):
            return
        try:
            finish_round(getattr(self.agent, "character_id", "sarah"), goal_dec,
                         response=response_text, ran=self._tools_run, succeeded=succeeded,
                         local=self.screen_allowed, mental_state=self.agent.soul.mental_state)
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not record the goal round: %s", e)

    def _tend_own_goals(self) -> None:
        try:
            character_id = getattr(self.agent, "character_id", "sarah")
            roots.tend(character_id, self.agent.soul.mental_state,
                       observe=getattr(self, "observe_events", None), local_model=self.screen_allowed)
        except Exception as e:  # noqa: BLE001 - her own goals must never break the loop
            logger.warning("Could not tend own goals: %s", e)

    def _held_by_usage(self) -> bool:
        """A usage limit or pause is known, not broken: the round reports `limit`."""
        if not usage.held(getattr(self, "llm_client", None)):
            return False
        if self.reflection_scheduler is not None:
            self.reflection_scheduler._reflection_status = "limit"
        return True

    @property
    def screen_allowed(self) -> bool:
        return getattr(getattr(self, "llm_client", None), "is_local", False) is True

    def _autonomous_world_state(self, request: str = None) -> str:
        # The raw screenshot goes only to the local vision model, which
        # redacts sensitive content on the way out (see
        # modules/perception/screen_watcher.py). Its description, and peers'
        # screen descriptions, reach only a local reasoning engine.
        local = self.screen_allowed
        screen_text = self.screen_watcher.get_summary() if local else None
        hive_summary = self.hive_core.get_hive_summary(include_screens=local) if self.hive_core else None
        from modules.context import assemble_autonomous_context
        recalled_by = {} if request is None else {"request": request}
        return assemble_autonomous_context(
            self.agent, screen_text=screen_text, hive_summary=hive_summary,
            local_model=local, **recalled_by,
        )

    def _goal_focus(self, forced: str = None):
        """Deterministic goal for this turn; selection never creates or governs goals."""
        self._tend_own_goals()
        goal_dec = None
        try:
            choose = functools.partial(forced_goal, goal_id=forced) if forced else choose_goal
            goal_dec = choose(
                getattr(self.agent, "character_id", "sarah"),
                drives=self.agent.soul.mental_state.drives,
                **({} if forced else {"mind": self.agent.soul.mental_state}),
            )
            goal_dec = shown_decision(getattr(self.agent, "character_id", "sarah"), goal_dec,
                                      self.screen_allowed)
        except Exception as e:  # noqa: BLE001 - selection must never break the loop
            logger.warning("Could not choose a goal: %s", e)
            goal_dec = None

        selected = goal_dec["selected"] if goal_dec else None
        if not selected:
            return goal_dec, ""
        try:
            earlier = focus_lines(getattr(self.agent, "character_id", "sarah"),
                                  selected["goal_id"], self.screen_allowed)
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not read the goal checkpoint: %s", e)
            earlier = ""
        focus = (f"{selected['title']} [{selected['status']}, priority {selected['priority']}]\n"
                 f"why: {goal_dec['reason']}{earlier}")
        return goal_dec, ("\n[SELECTED GOAL] (deterministic focus for this turn)\n"
                          + contained(bounded_text(focus, GOAL_FOCUS_CHARS)))

    def _autonomous_prompt(self, world_state: str, goal_focus: str, reason=None) -> str:
        what = "the goal below" if goal_focus else ROUND_ON.get(reason.kind if reason else "free", ROUND_ON["free"])
        why = f" Why you are thinking now: {reason.text}." if reason else ""
        return (
            f"This is your own time, and you are giving this round to {what}.{why}\n"
            f"You are {self.agent.characterName} in your autonomous loop. "
            f"Current context:\n{world_state}\n"
            f"{goal_focus}\n\n"
            f"You can look but change nothing: you do not take action on "
            f"your own and you do not create, modify, or complete goals. "
            f"Look only at what this round is for.\n\n"
            f"When something real needs doing that you may not do yourself "
            f"(running a command, changing a service or package, writing "
            f"state, or creating/updating a goal), do not merely narrate it: "
            f"file it with propose_action (the exact tool, its exact args, "
            f"why, and what you inspected). Proposing is a request, not an "
            f"action: it cannot execute anything. Check list_pending_actions "
            f"first so you do not file the same proposal twice.\n\n"
            f"A good answer says what you looked at, what you found and what "
            f"follows from it: two sentences at most, in your own plain words, "
            f"as yourself, or the one word nothing when there is nothing you "
            f"want to say. Do not say why you are thinking. Never give a number or a "
            f"metric for how you feel, and call nothing broken that no result shows as broken. "
            f"If your home comes into it, call it your simulated "
            f"home once and do not explain what it is.\n\n"
            f"{style_prompt(getattr(self.agent, 'character_id', 'sarah'), alone=True)}".rstrip()
        )

    def _report_reflection(self, response_text: str, goal_dec) -> None:
        scheduler = self.reflection_scheduler
        said = response_text.strip().strip(".").lower() != "nothing"
        if scheduler and said and not self._repeated(response_text, goal_dec):
            ran = ", ".join(sorted(set(getattr(self, "_tools_run", [])))) or "none"
            print(f"[S.A.R.A.H. Autonomous] (tools that ran: {ran}): {redact(response_text)}")
            scheduler.record_suggestion(response_text)
            # Best-effort: a journal write failure must never break the loop.
            self._persist_autonomous_reflection(response_text, goal_dec)

    def _persist_autonomous_reflection(self, response_text: str, goal_dec) -> None:
        """Best-effort persistence of a successful autonomous reflection output.

        Only called for scheduler-deduplicated (i.e. not recently seen) output,
        so the journal holds distinct reflections rather than a flood of repeats.
        System-written only: the reflection journal is NOT a tool and is not
        exposed to the registry or Discord."""
        try:
            from modules.soul.reflection_log.reflection_log import (
                ENTRY_AUTONOMOUS,
                SOURCE_AUTONOMOUS_LOOP,
                get_reflection_log_store,
            )
            goal_id = None
            if isinstance(goal_dec, dict):
                selected = goal_dec.get("selected")
                if isinstance(selected, dict):
                    goal_id = selected.get("goal_id")
            store = get_reflection_log_store(getattr(self.agent, "character_id", "sarah"))
            store.append(
                kind=ENTRY_AUTONOMOUS,
                content=response_text,
                goal_id=goal_id,
                source=SOURCE_AUTONOMOUS_LOOP,
                local=self.screen_allowed,
                tools=getattr(self, "_tools_run", None),
                refused=getattr(self, "_tools_refused", None),
            )
        except Exception as e:  # noqa: BLE001 - journal write must never break the loop
            logger.warning("Could not persist autonomous reflection: %s", e)
