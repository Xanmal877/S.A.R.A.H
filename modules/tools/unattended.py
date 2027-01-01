"""Her hands when nobody asked: one read-only tool at a time, under the checks of an unattended round."""
import logging

from modules import audit_log, operator_stop
from modules.context import character_scope
from modules.memory import local_mark, provenance, remember
from modules.soul.action_proposals.action_proposals import get_risk_category
from modules.soul.goals.commitment import pot_empty, spend
from modules.soul.goals.rounds import Results
from modules.tools import time_budget
from modules.tools.executor import ToolTimeout, executor
from modules.tools.tool_registry import registry, validate_arguments

logger = logging.getLogger("Unattended")
USED_UP = "the day's tool runs are used up"


class Hands:
    def __init__(self, character_id: str, local: bool, guard=None, must: bool = False):
        self.character_id, self.local, self.guard, self.must = character_id, local, guard, must
        self.ran = Results()  # the calls that succeeded, for the question's reader
        self.tools_run, self.tools_refused = [], []
        self.read_local_only = False

    def _refusal(self, tool: str, args: dict):
        """(why it is audited, why this call must not run), or None."""
        # The rules are the gate's own; imported here so her mind loads no model code.
        from modules.tools import tool_orchestrator as gate
        from modules.files import search as shared_search, shared as shared_folders
        from modules.system import check_machine
        if refused := operator_stop.refusal():
            return "operator stop", refused
        if tool not in gate._OBSERVE_ALLOWLIST:
            return "not permitted here", "requires operator approval"
        if not self.local and tool in gate.LOCAL_ONLY_TOOLS:
            allowed = tool in gate.SHARED_FILE_TOOLS and shared_folders.any_cloud_folder() and (
                tool != "read_shared_file" or shared_search.cloud_may_read(str(args.get("path", ""))))
            if not allowed:
                return "local only", gate.local_only_refusal(tool)
        if check_machine.private(tool, args):
            return "local only", gate.PRIVATE_TOPIC_REFUSAL
        if not self.local and gate.opens_local_page(tool, args):
            return "local page", gate.LOCAL_PAGE_REFUSAL
        try:
            validate_arguments(registry.get_tool(tool), args)
        except (TypeError, ValueError):
            return "invalid arguments", f"invalid arguments: {tool} {args}"
        if not self.must and pot_empty(self.character_id):
            return "tool limit", USED_UP
        return None

    async def __call__(self, tool: str, args: dict = None):
        """The tool's result, or None when it was refused. A started tool is never cancelled."""
        args = dict(args or {})
        if self.guard:
            self.guard.check()
        if not registry.get_tool(tool):
            audit_log.note("tool.refused", audit_log.known_tool(tool), "unregistered")
            return None
        if refused := self._refusal(tool, args):
            logger.warning("Blocked an unattended tool call: %s", refused[1])
            audit_log.note("tool.refused", audit_log.known_tool(tool), refused[0])
            self.tools_refused.append(tool)
            return None
        self._count()
        self.tools_run.append(tool)
        call = self._run(tool, args)
        result = await (self.guard.tool(tool, call) if self.guard else call)
        if not str(result).startswith(("Error", "Refused", operator_stop.PREFIX)):
            self.ran.append(tool)
            self.ran.calls.append((tool, args))
            self.ran.results.append(result)
        return result

    def _count(self) -> None:
        self.ran.requests += 1
        try:
            spend(self.character_id, 1)
        except (OSError, ValueError) as e:
            logger.warning("Could not count a tool run: %s", e)

    async def _run(self, tool: str, args: dict):
        from modules.files.tools import local_caller
        from modules.tools.tool_orchestrator import reads_local_data
        context = ((provenance.caller_words, ()), (audit_log.acting, "autonomous"),
                   (remember.request, None), (time_budget.current, None), (local_caller, self.local))
        tokens = [(variable, variable.set(value)) for variable, value in context]
        try:
            with character_scope(self.character_id, None), local_mark.scope(self.local) as scope:
                try:
                    return await executor.execute(tool, **args)
                except ToolTimeout as e:
                    return str(e)
                finally:
                    if reads_local_data(tool, args):
                        local_mark.turn_on()
                    self.read_local_only = self.read_local_only or scope.marked
        finally:
            for variable, token in reversed(tokens):
                variable.reset(token)
