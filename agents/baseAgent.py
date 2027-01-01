# ===============================
# BASE CHARACTER/AGENT (Direct Port)
# ===============================

import asyncio
import functools
import time
from contextlib import AsyncExitStack

from modules import bodies, operator_stop, upgrade
from modules.auto_backup import AutoBackup
from modules.briefing import Daily
from modules.mind import taste
from modules.routines.runner import Runner
from modules.daemon_log import cap_daemon_log
from modules.health import RuntimeHealth
from modules.inner_world import daemon as inner_world
from modules.retention import Retention
from modules.system import notifications
from modules.tools.executor import probe_tool_dispatch

from mainAgent import SarahStateMachine
from modules.watchdog import Watchdog
from modules.avatar import AVATAR_PORTS, DEFAULT_PORT, AvatarBridge, register_bridge
from modules.characterManager import CharacterManager
from modules.personalityModule import PersonalityModule
from modules.soul import Soul
from modules.soul import personality_growth
from modules.soul.persistence import save_mental_state

MENTAL_STATE_SAVE_INTERVAL_S = 30


def _reasoning_enabled(machine):
    scheduler = machine.reflection_scheduler
    return scheduler is None or scheduler.reflection_interval_s != float('inf')


def _home_outcome(agent, action, outcome):
    """What she managed to do in her simulated home shapes her; a failed try only changes what she likes."""
    taste.happened(agent.character_id, action['id'])
    if outcome["succeeded"] and action.get("shapes"):
        personality_growth.experience(
            agent.character_id, action["shapes"], f"Simulated home: {action['label']}.",
            f"home:{action['id']}")
        personality_growth.apply(agent)


def _scheduler_heartbeat(machine):
    status = getattr(machine, 'scheduler_status', None)
    fields = {'scheduler_status': status} if status in ('ok', 'failed') else {}
    if machine.reflection_scheduler is None:
        return fields
    try:
        diag = machine.reflection_scheduler.get_diagnostics()
        fields.update(perception_status=diag['perception_status'],
                      perception_in_flight=diag.get('perception_task_in_flight', False),
                      reflection_status=diag['reflection_status'],
                      reflection_in_flight=diag['reflection_task_in_flight'])
        if diag.get('quiet_held_back'):
            fields['quiet_held_back'] = diag['quiet_held_back']
        age = diag['reflection_seconds_since_last']
        if age < float('inf'):
            fields['reflection_age_s'] = round(age, 1)
        return fields
    except Exception:
        return {'scheduler_status': 'failed'}


async def _tick_body(agent):
    # Regeneration (equivalent to _physics_process)
    agent.character.Regeneration(0.1)

    # Needs/drives drift - keeps the chaos-mind explore/social/rest
    # drives (modules/soul/mental_state/mental_state.py) alive so
    # personality actually shifts internal state over time.
    agent.soul.mental_state.tick(0.1)

    # Her simulated home, in real elapsed seconds (no-op unless enabled).
    if getattr(agent, "inner_world", None) is not None:
        agent.inner_world.tick(agent.soul.mental_state)

    # Robotics body step (no-op when robotics is disabled).
    if getattr(agent, "robotics_runtime", None) is not None:
        await agent.robotics_runtime.tick(0.1)


async def _check_tool_dispatch(agent, health, tool_status, next_tool_check):
    try:
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
    except (OSError, OverflowError, ValueError):
        tool_status = 'failed'
    else:
        if now >= next_tool_check:
            tool_status = await probe_tool_dispatch()
            health.poll(reasoning=_reasoning_enabled(agent.stateMachine))
            next_tool_check = now + 60
    return tool_status, next_tool_check


def _watchdog_heartbeat(agent, health, tool_status):
    stopped = operator_stop.current()
    heartbeat = {
        "operator_stop": stopped["reason"] if stopped else False,
        "tool_dispatch_status": tool_status,
        "character": agent.character_id,
        "task": agent.currentTask,
    }
    heartbeat.update(_scheduler_heartbeat(agent.stateMachine))
    heartbeat.update(health.status)
    return heartbeat


async def _tick_loop(agent, health):
    seconds_since_save = 0.0
    next_tool_check = 0.0
    tool_status = 'unknown'
    retention = Retention(agent.character_id)
    auto_backup = AutoBackup()
    daily = Daily(agent.character_id)
    routines = Runner(agent.character_id, getattr(agent.stateMachine, "round_on", None),
                      personality_growth.shift_history)
    while True:
        # 1s tick cycle: regeneration, mental state, robotics, and perception scheduling
        # (perception capture, not reflection reasoning)
        await _tick_body(agent)
        tool_status, next_tool_check = await _check_tool_dispatch(agent, health, tool_status,
                                                                  next_tool_check)

        # State machine logic: handles perception and reflection scheduling
        # Perception happens on 1s intervals (via scheduler gate)
        # Reflection happens on 60s intervals in background (via scheduler gate)
        # Do NOT call screen_watcher.maybe_capture directly - scheduler handles it
        await agent.stateMachine.StateMachineLogic()
        if notifications.holding():
            await asyncio.to_thread(notifications.deliver_held)

        # Persist mood/needs/drives periodically, not every tick -
        # this is state, not a hot loop write. See modules/soul/persistence.py.
        seconds_since_save += 1.0
        if seconds_since_save >= MENTAL_STATE_SAVE_INTERVAL_S:
            personality_growth.apply(agent)
            save_mental_state(agent.soul.mental_state, agent.character_id)
            if getattr(agent, "inner_world", None) is not None:
                agent.inner_world.save()
            cap_daemon_log()
            retention.poll()
            seconds_since_save = 0.0

        # Proof of life for the watchdog, plus the on-disk heartbeat an
        # external monitor reads (~/.sarah/heartbeat.json). The write is
        # rate-limited inside kick() (default every 15s) - this is not a
        # filesystem write per second.
        auto_backup.poll(health.status)
        daily.poll()
        routines.poll()
        agent.watchdog.kick(_watchdog_heartbeat(agent, health, tool_status))

        # Wait before next cycle
        await asyncio.sleep(1.0)


class BaseCharacter:
    def __init__(self, name: str = "Agent", character_id: str = None):
        self.characterName = name
        self.character_id = character_id or name.lower()
        upgrade.refuse_newer()  # before anything here can set a file aside or save over it

        # Core Soul Data (from Autumn's Dungeoneering)
        self.soul = Soul(character_id=self.character_id)
        self.soul.soul_name = name
        
        # Modules (direct port of your modular system)
        self.character = CharacterManager(self)
        self.personalityModule = PersonalityModule(self)
        self.stateMachine = SarahStateMachine(self)
        
        # State tracking
        self.isProcessingState = False
        self.currentTask = ""

        # Liveness guard for the autonomous loop (modules/watchdog.py). Armed in
        # Run() once every subsystem is up, kicked once per completed tick, and
        # disarmed on the way out. This is what turns a silent in-process wedge
        # (live PID, dead loop, systemd satisfied) into a systemd restart
        # instead of a daemon that simply stops existing.
        self.watchdog = Watchdog()
        
        # Initialize
        self.SetupCharacter()
        self.SetupPersonality()
        self.personality_baseline = {trait: getattr(self.personalityModule, trait)
                                     for trait in personality_growth.TRAITS}
        self.personality_shifts = {}
        personality_growth.apply(self)

    def SetupCharacter(self):
        self.character.charName = self.characterName
        self.character.description = "A digital agent"
        self.character.level = 1
        self.character.UpdateStats()

    def SetupPersonality(self):
        # Default ENFP-T personality (like Tama from your code)
        self.personalityModule.energy = 85      # Extraverted 
        self.personalityModule.mind = 80        # Intuitive
        self.personalityModule.nature = 75      # Feeling
        self.personalityModule.tactics = 85     # Prospecting
        self.personalityModule.identity = 25    # Turbulent

        self.personalityModule.DeterminePersonalityType()
        self.personalityModule.CalculateDecisionWeights()

    async def _start_hive(self, resources: AsyncExitStack):
        """
        Starts this node's hive presence: mDNS discovery (every node) plus
        a read-only HiveServer (every node), and - only for nodes
        configured with role="core" in ~/.sarah/hive_config.json - the
        HiveCore poller that aggregates other peers' info. See
        modules/hive/ and the [HIVE] section of ObservationModule.
        """
        from modules.hive import HiveCore, HiveDiscovery, HiveServer, load_config

        hive_cfg = load_config()
        screen_watcher = getattr(self.stateMachine, "screen_watcher", None)

        discovery = HiveDiscovery(hive_cfg["node_name"], hive_cfg["port"])
        resources.push_async_callback(discovery.stop)
        await discovery.start()

        server = HiveServer(hive_cfg["node_name"], hive_cfg["port"], screen_watcher=screen_watcher)
        resources.push_async_callback(server.stop)
        await server.start()
        if not server.serving:
            # No secret or TLS cert: never advertise a node nobody can reach.
            await discovery.stop()

        if hive_cfg.get("role") == "core":
            hive_core = HiveCore(poll_interval=hive_cfg.get("poll_interval", 20.0))
            resources.push_async_callback(hive_core.stop)
            await hive_core.start()
            self.stateMachine.hive_core = hive_core
            resources.callback(setattr, self.stateMachine, 'hive_core', None)

    async def _start_llm_server(self):
        """
        Auto-starts a local llama-server for this node if configured to
        (~/.sarah/hive_config.json: "auto_start_llama_server", "api_type",
        "base_url", "llama_model_path", "llama_port") - only relevant for
        nodes running a local GGUF model (see llama.cpp/bin, models/) rather
        than Ollama. No-op (fast) if a server is already up on that port,
        or if this node isn't configured to use one at all.
        """
        from modules.hive.config import load_config
        from modules.llm_server import llama_manager

        cfg = load_config()
        if not cfg.get("auto_start_llama_server"):
            return
        if cfg.get("api_type") != "openai":
            return
        base_url = cfg.get("base_url") or ""
        if "127.0.0.1" not in base_url and "localhost" not in base_url:
            return  # only auto-manage a genuinely local server

        await asyncio.to_thread(
            llama_manager.ensure_running,
            cfg["llama_model_path"],
            cfg.get("llama_port", 8090),
        )

    async def _start_avatar_bridge(self, resources: AsyncExitStack):
        """
        Starts this character's desktop-avatar IPC (modules/avatar/) so the
        avatar_move_to/avatar_say/avatar_play tools have something to talk
        to. Listens whether or not a Godot avatar process ever connects -
        see AvatarBridge's own docstring for why "no avatar" is a normal,
        not an error, state.
        """
        port = AVATAR_PORTS.get(self.character_id, DEFAULT_PORT)
        self.avatar_bridge = AvatarBridge(character_id=self.character_id, port=port, on_event=self._on_avatar_event)
        resources.push_async_callback(self.avatar_bridge.stop)
        await self.avatar_bridge.start()
        register_bridge(self.character_id, self.avatar_bridge)

    def _on_avatar_event(self, name: str, args: dict) -> None:
        # Just observability for now - no reaction logic invented here.
        print(f"[{self.characterName}] Avatar event: {name} {args}")

    async def _start_robotics(self):
        """
        Starts this character's robotics runtime (modules/robotics/) if the
        node's config opts in (~/.sarah/hive_config.json -> "robotics").
        Disabled by default: when robotics is off this is a fast no-op and
        existing behavior is unchanged. Mirrors _start_avatar_bridge: the
        runtime is registered per character_id so tools and the observation
        module can resolve "whose body" the same way avatar tools do.
        """
        try:
            from modules.robotics import RoboticsRuntime, register_runtime
        except Exception:  # noqa: BLE001 - robotics is optional
            self.robotics_runtime = None
            return
        runtime = self.robotics_runtime = RoboticsRuntime(character_id=self.character_id)
        try:
            await runtime.start()
        except Exception:
            await self._stop_robotics()
            return
        register_runtime(self.character_id, runtime)

    async def _stop_robotics(self):
        """Safe-stop and release this character's robotics runtime, if any."""
        runtime = getattr(self, "robotics_runtime", None)
        if runtime is not None:
            self.robotics_runtime = None
            await runtime.close()

    async def Run(self):
        """Main agent loop - equivalent to your _process function"""
        print(f"Starting {self.characterName} with personality: {self.personalityModule.get_debug_summary()}")
        upgrade.prepare()

        bodies.start(self.character_id)
        async with AsyncExitStack() as resources:
            await self._start_llm_server()
            await self._start_hive(resources)
            await self._start_avatar_bridge(resources)
            started = False

            def checkpoint():
                if started:
                    save_mental_state(self.soul.mental_state, self.character_id)
                    if self.inner_world is not None:
                        self.inner_world.save()

            async def stop_scheduler():
                scheduler = self.stateMachine.reflection_scheduler
                if scheduler is not None:
                    self.stateMachine.reflection_scheduler = None
                    await scheduler.shutdown()

            resources.callback(checkpoint)
            resources.push_async_callback(stop_scheduler)
            resources.push_async_callback(self._stop_robotics)
            await self._start_robotics()
            self.inner_world = inner_world.start(
                self.character_id, on_outcome=functools.partial(_home_outcome, self))
            self.stateMachine._setup_scheduler()
            resources.callback(self.watchdog.disarm)
            self.watchdog.arm()
            started = True
            health = RuntimeHealth(getattr(self.stateMachine, 'llm_client', None), self.character_id)
            resources.push_async_callback(health.stop)
            await _tick_loop(self, health)

async def StateMachineLogic(self):
    """Override this in subclasses"""
