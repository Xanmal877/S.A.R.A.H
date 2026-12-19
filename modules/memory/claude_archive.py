import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time


def add_archive_commands(subparsers):
    archive = subparsers.add_parser('archive', help='Read a local Claude conversation index without importing it')
    archive.add_argument('--index', type=Path, required=True, help='Path to the export’s index.db')
    commands = archive.add_subparsers(dest='archive_command', required=True)
    commands.add_parser('stats', help='Count indexed conversations and messages')
    search = commands.add_parser('search', help='Find a literal phrase in indexed messages')
    search.add_argument('phrase', type=_phrase)
    search.add_argument('--sender', choices=('human', 'assistant'))
    search.add_argument('--conversation', help='Exact conversation ID')
    search.add_argument('--limit', type=int, choices=range(1, 51), metavar='1–50', default=10)
    archive.set_defaults(func=_run)


def _phrase(value):
    value = value.strip()
    if not value or len(value) > 256 or '\x00' in value:
        raise argparse.ArgumentTypeError('expected a nonempty phrase of up to 256 characters')
    return '"' + value.replace('"', '""') + '"'


def _search(conn, args):
    where = ['msg MATCH ?']
    params = [args.phrase]
    if args.sender is not None:
        where.append('m.sender = ?')
        params.append(args.sender)
    if args.conversation is not None:
        where.append('c.uuid = ?')
        params.append(args.conversation)
    params.append(args.limit)
    rows = conn.execute(f'''
        SELECT c.uuid AS conversation_id, m.rowid AS message_rowid,
               substr(c.title, 1, 200) AS title, m.sender, m.created,
               substr(snippet(msg, 0, '[[', ']]', '…', 24), 1, 600) AS excerpt
        FROM msg JOIN m ON m.rowid = msg.rowid JOIN c ON c.uuid = m.conv
        WHERE {' AND '.join(where)} ORDER BY rank, m.rowid LIMIT ?
    ''', params)
    return [dict(row) for row in rows]


def _run(args):
    try:
        path = args.index.expanduser().resolve(strict=True)
        if not path.is_file() or any(path.with_name(path.name + s).exists() for s in ('-wal', '-shm', '-journal')):
            print('Archive requires a closed, standalone SQLite index file.', file=sys.stderr)
            return 1
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA trusted_schema=OFF')
            conn.execute('PRAGMA query_only=ON')
            deadline = time.monotonic() + 5
            conn.set_progress_handler(lambda: time.monotonic() >= deadline, 10_000)
            conn.execute('SELECT rowid FROM msg WHERE msg MATCH ? LIMIT 0', ('"archive"',))
            if args.archive_command == 'stats':
                result = dict(conn.execute('''SELECT (SELECT count(*) FROM c) AS conversations,
                                                     (SELECT count(*) FROM m) AS messages''').fetchone())
            else:
                result = _search(conn, args)
    except (OSError, sqlite3.Error, ValueError):
        print('Could not read the Claude archive index. Check the file, export schema, and query scope.', file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0
