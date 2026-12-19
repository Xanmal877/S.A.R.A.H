import argparse
import asyncio
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, ToolAnnotations

from modules.soul.identity_state import IdentityState


async def serve(root: Path):
    identity = IdentityState(storage_path=str(root / 'state' / 'sarah' / 'identity_state.json'))
    server = Server('sarah-soul')

    @server.list_tools()
    async def list_tools():
        return [Tool(
            name='soul_status',
            description='Read Sarah’s committed identity schema and revision, not her private state. Ready means only that the identity file is readable.',
            inputSchema={'type': 'object', 'properties': {}, 'additionalProperties': False},
            annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
        )]

    @server.call_tool()
    async def call_tool(name, arguments):
        if name != 'soul_status' or arguments:
            raise ValueError('Only soul_status without arguments is supported')
        result = {'character_id': 'sarah', 'status': 'missing', 'schema_version': None, 'revision': None}
        try:
            state = identity.to_dict(require_persisted=True)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            result['status'] = 'unavailable'
        else:
            result.update(status='ready', schema_version=state['schema_version'], revision=state['revision'])
        return result

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser(description='Sarah-only, read-only MCP identity status over stdio')
    parser.add_argument('--state-root', required=True, type=Path)
    root = parser.parse_args().state_root.expanduser()
    if not root.is_absolute():
        parser.error('--state-root must be an absolute path')
    asyncio.run(serve(root))


if __name__ == '__main__':
    main()
