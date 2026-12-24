import inspect
import logging
from types import UnionType
from typing import Union, get_args, get_origin, get_type_hints


_JSON_TYPES = {str: 'string', int: 'integer', float: 'number', bool: 'boolean',
               list: 'array', dict: 'object', type(None): 'null'}


def _value_schema(hint, nullable=False):
    variants = get_args(hint) if get_origin(hint) in (Union, UnionType) else (hint,)
    if nullable and type(None) not in variants:
        variants += (type(None),)
    schema = {}
    types = []
    for variant in variants:
        kind = _JSON_TYPES.get(get_origin(variant) or variant)
        if not kind:
            return {}
        if kind in types:
            return {'anyOf': [_value_schema(t) for t in variants]}
        types.append(kind)
        params = get_args(variant)
        if kind == 'array' and params:
            schema['items'] = _value_schema(params[0])
        elif kind == 'object' and len(params) == 2:
            schema['additionalProperties'] = _value_schema(params[1])
    schema['type'] = types[0] if len(types) == 1 else types
    return schema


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
        hint = hints.get(name, param.annotation)
        if param.kind == param.VAR_KEYWORD:
            extra = _value_schema(hint) or True
            continue
        if param.kind not in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY):
            continue
        if param.default is param.empty:
            required.append(name)
        properties[name] = _value_schema(hint, nullable=param.default is None)
    return {'type': 'object', 'properties': properties, 'required': required,
            'additionalProperties': extra}


def _matches(value, schema):
    if isinstance(schema, bool):
        return schema
    if not schema:
        return True
    if 'anyOf' in schema:
        return any(_matches(value, option) for option in schema['anyOf'])
    expected = schema['type']
    allowed = expected if isinstance(expected, list) else [expected]
    actual = _JSON_TYPES.get(type(value))
    if actual not in allowed and not (actual == 'integer' and 'number' in allowed):
        return False
    if actual == 'array' and 'items' in schema:
        return all(_matches(item, schema['items']) for item in value)
    if actual == 'object':
        props = schema.get('properties', {})
        extra = schema.get('additionalProperties', True)
        return all(_matches(item, props.get(key, extra)) for key, item in value.items())
    return True


def _valid_registration(info):
    if not isinstance(info, dict) or not callable(info.get('func')):
        return False
    if not isinstance(info.get('description'), str):
        return False
    try:
        return info.get('args_schema') == argument_schema(info['func'])
    except (TypeError, ValueError):
        return False


def validate_arguments(info, args):
    if not _valid_registration(info):
        raise TypeError('Invalid tool registration')
    if not {'self', '_tool_name', 'timeout_s'}.isdisjoint(args):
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
    if not _matches(args, info['args_schema']):
        raise TypeError('Invalid tool argument type')


logger = logging.getLogger("ToolRegistry")

class ToolRegistry:
    """
    Central registry for Sarah's system tools.
    Allows dynamic registration and retrieval of tool functions.
    """
    def __init__(self):
        self._tools = {}

    def register(self, name, func, description="", timeout_s=None):
        """Registers a tool function."""
        self._tools[name] = {
            "func": func,
            "args_schema": argument_schema(func),
            "description": description
        }
        if timeout_s is not None:
            self._tools[name]["timeout_s"] = timeout_s
        logger.debug("Registered tool: %s", name)

    def get_tool(self, name):
        """Retrieves a tool by name."""
        return self._tools.get(name)

    def list_tools(self):
        """Returns a list of all registered tools and their descriptions."""
        return {name: info["description"] for name, info in self._tools.items()
                if _valid_registration(info)}

    def get_all_tools(self):
        """Returns all tool definitions."""
        return self._tools

# Global registry instance
registry = ToolRegistry()
