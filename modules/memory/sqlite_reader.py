from contextlib import closing
import logging
from pathlib import Path
import sqlite3


def read_rows(storage_path, sql, params, *, strict=False):
    path = Path(storage_path).absolute()
    try:
        if path.is_symlink():
            raise ValueError('Aliased memory database')
        try:
            path.stat()
        except FileNotFoundError:
            return []
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(sql, params).fetchall()
    except (OSError, ValueError, sqlite3.Error) as exc:
        if strict:
            raise ValueError('Memory database unavailable') from None
        logging.getLogger(__name__).warning('Memory read failed: %s', type(exc).__name__)
        return []
