import asyncio
import logging

from modules.tools.tool_registry import argument_schema, registry, validate_arguments

logger = logging.getLogger("ToolExecutor")

class ToolExecutor:
    """
    Executes tools registered in the ToolRegistry.
    Handles both synchronous and asynchronous tools.
    """
    def __init__(self, agent=None):
        self.agent = agent

    async def execute(self, _tool_name, **kwargs):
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
        tool_name = _tool_name
        tool_info = registry.get_tool(tool_name)
        if not tool_info:
            return f"Error: Tool '{tool_name}' not found in registry."

        func = tool_info["func"]
        
        try:
            logger.info("Executing tool: %s", tool_name)
            if asyncio.iscoroutinefunction(func):
                result = await func(**kwargs)
            else:
                result = func(**kwargs)
            return result
        except Exception as e:
            logger.error("Tool %s raised %s", tool_name, type(e).__name__)
            return f"Error executing {tool_name}: {type(e).__name__}"

def tool_dispatch_check() -> bool:
    """Check core registrations without reading data or invoking an actuator."""
    for name in ('list_active_goals', 'list_pending_actions'):
        info = registry.get_tool(name)
        if not info or not callable(info.get('func')):
            return False
        try:
            if info.get('args_schema') != argument_schema(info['func']):
                return False
            validate_arguments(info, {})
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
