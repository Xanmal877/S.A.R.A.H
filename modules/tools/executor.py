import asyncio
import logging

from modules import operator_stop
from modules.memory import provenance
from modules.tools import time_budget, tool_counts
from modules.tools.tool_registry import registry, validate_arguments

logger = logging.getLogger("ToolExecutor")

DEFAULT_TIMEOUT_S = 120.0


class ToolTimeout(TimeoutError):
    """The tool's outcome is unknown: a sync tool's thread cannot be killed."""
    def __init__(self, tool, seconds):
        super().__init__(f"Error: {tool} did not finish within {seconds:g} s; "
                         f"its outcome is unknown and it may still be running.")
        self.tool = tool
        self.seconds = seconds

class ToolExecutor:
    """
    Executes tools registered in the ToolRegistry.
    Handles both synchronous and asynchronous tools.
    """
    def __init__(self, agent=None):
        self.agent = agent

    async def execute(self, _tool_name, *, timeout_s=None, **kwargs):
        """
        Executes a tool by name with the provided arguments.
        Returns the result of the execution.

        The parameter is deliberately named ``_tool_name`` rather than
        ``tool_name``: the tool + args come straight from the model, so an
        argument literally named ``tool_name`` used to collide with the
        executor's own parameter and destroy the whole reasoning turn
        ("ToolExecutor.execute() got multiple values for argument 'tool_name'").
        With the underscore, such an argument is simply forwarded to the tool as
        a normal kwarg - where an unexpected one produces the tool's own clear
        error instead of taking down the loop.
        """
        try:
            result = await self._run(_tool_name, timeout_s, kwargs)
        except ToolTimeout:
            tool_counts.note(_tool_name, raised=True)
            raise
        tool_counts.note(_tool_name, result)
        return result

    async def _run(self, tool_name, timeout_s, kwargs):
        if tool_name != 'tool_dispatch_check' and (refused := operator_stop.refusal()):
            return refused
        tool_info = registry.get_tool(tool_name)
        if not tool_info:
            return f"Error: Tool '{tool_name}' not found in registry."

        func = tool_info["func"]
        # Every call here carries model-chosen arguments: provenance is assigned, not taken from them (#79).
        kwargs, notes = provenance.model_args(tool_info["args_schema"]["properties"], kwargs)
        if timeout_s is None:
            timeout_s = tool_info.get("timeout_s", DEFAULT_TIMEOUT_S)
        deadline = asyncio.timeout(timeout_s)

        started = time_budget.clock()
        try:
            logger.info("Executing tool: %s", tool_name)
            async with deadline:
                if asyncio.iscoroutinefunction(func):
                    result = await func(**kwargs)
                else:
                    result = await asyncio.to_thread(func, **kwargs)
        except Exception as e:
            if deadline.expired():
                logger.error("Tool %s timed out", tool_name)
                raise ToolTimeout(tool_name, timeout_s) from e
            logger.error("Tool %s raised %s", tool_name, type(e).__name__)
            return f"Error executing {tool_name}: {type(e).__name__}"
        finally:
            tool_counts.took(tool_name, time_budget.clock() - started)
        if notes and isinstance(result, str):
            result += " (" + " ".join(notes) + ")"
        return provenance.label_result(tool_name, result)

def tool_dispatch_check() -> bool:
    """Check core registrations without reading data or invoking an actuator."""
    for name in ('list_active_goals', 'list_pending_actions'):
        try:
            validate_arguments(registry.get_tool(name), {})
        except (TypeError, ValueError):
            return False
    return True


async def probe_tool_dispatch() -> str:
    try:
        info = registry.get_tool('tool_dispatch_check')
        if not info or info.get('func') is not tool_dispatch_check:
            return 'failed'
        async with asyncio.timeout(1):
            result = await asyncio.create_task(executor.execute('tool_dispatch_check'))
        return 'ok' if result is True else 'failed'
    except asyncio.CancelledError:
        caller = asyncio.current_task()
        if caller is None or caller.cancelling():
            raise
        return 'failed'
    except Exception:
        return 'failed'


# Global executor instance (will be linked to agent later)
executor = ToolExecutor()
