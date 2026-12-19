import inspect
import logging
from types import UnionType
from typing import Union, get_args, get_origin, get_type_hints


_JSON_TYPES = {str: 'string', int: 'integer', float: 'number', bool: 'boolean',
               list: 'array', dict: 'object', type(None): 'null'}


def argument_schema(func):
    """Describe keyword arguments without serializing Python default values."""
    signature = inspect.signature(func)
    try:
        hints = get_type_hints(func)
    except (NameError, TypeError):
        hints = {}
    properties = {}
    required = []
    extra = False
    for name, param in signature.parameters.items():
        if param.kind == param.VAR_KEYWORD:
            extra = True
            continue
        if param.kind not in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY):
            continue
        if param.default is param.empty:
            required.append(name)
        hint = hints.get(name, param.annotation)
        variants = get_args(hint) if get_origin(hint) in (Union, UnionType) else (hint,)
        types = [_JSON_TYPES.get(get_origin(t) or t) for t in variants]
        properties[name] = {}
        if types and all(types):
            if param.default is None and 'null' not in types:
                types.append('null')
            properties[name]['type'] = types[0] if len(types) == 1 else types
    return {'type': 'object', 'properties': properties, 'required': required,
            'additionalProperties': extra}


def validate_arguments(info, args):
    if 'self' in args or '_tool_name' in args:
        raise TypeError('Reserved executor argument')
    inspect.signature(info['func']).bind(**args)
    # JSON accepts escaped lone surrogates that cannot cross a UTF-8 boundary.
    pending = [args]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            item.encode('utf-8')
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    properties = info['args_schema']['properties']
    for name, value in args.items():
        expected = properties.get(name, {}).get('type')
        if not expected:
            continue
        allowed = expected if isinstance(expected, list) else [expected]
        actual = _JSON_TYPES.get(type(value))
        if actual not in allowed and not (actual == 'integer' and 'number' in allowed):
            raise TypeError('Invalid tool argument type')


logger = logging.getLogger("ToolRegistry")

class ToolRegistry:
    """
    Central registry for Sarah's system tools.
    Allows dynamic registration and retrieval of tool functions.
    """
    def __init__(self):
        self._tools = {}

    def register(self, name, func, description=""):
        """Registers a tool function."""
        self._tools[name] = {
            "func": func,
            "args_schema": argument_schema(func),
            "description": description
        }
        logger.info(f"Registered tool: {name}")

    def get_tool(self, name):
        """Retrieves a tool by name."""
        return self._tools.get(name)

    def list_tools(self):
        """Returns a list of all registered tools and their descriptions."""
        return {name: info["description"] for name, info in self._tools.items()}

    def get_all_tools(self):
        """Returns all tool definitions."""
        return self._tools

# Global registry instance
registry = ToolRegistry()
