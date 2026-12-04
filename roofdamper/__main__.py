import argparse
from contextlib import closing
import sqlite3

from roofdamper import inputs, replay, store
from roofdamper.inputs import Rejected, encode


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Rejected('CLI_USAGE')


def main(argv=None):
    parser = Parser(description='离线楼顶摆台')
    parser.add_argument('--db')
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('init', 'demo'):
        commands.add_parser(command)
    for command in ('seed', *inputs.ACTIONS):
        commands.add_parser(command).add_argument('file')
    for command in ('show', 'audit'):
        sub = commands.add_parser(command)
        sub.add_argument('scene')
        sub.add_argument('--version', type=int)
    try:
        args = parser.parse_args(argv)
        command = args.command
        if command == 'demo':
            from roofdamper.exercises import demo
            result = demo()
        else:
            if not args.db:
                raise Rejected('CLI_USAGE')
            path = args.db
            read_only = command in ('show', 'audit')
            if command != 'init':
                from pathlib import Path
                path = Path(path).resolve().as_uri() + ('?mode=ro' if read_only else '?mode=rw')
            with closing(store.connect(path, uri=command != 'init')) as conn:
                if command == 'init':
                    result = store.initialize(conn)
                elif read_only:
                    result = (store.show if command == 'show' else replay.audit)(conn, args.scene, args.version)
                else:
                    raw = inputs.read_file(args.file)
                    result = store.seed_scene(conn, raw) if command == 'seed' else store.submit(conn, command, raw)
    except Rejected as exc:
        result = dict(status='ERROR', reason=exc.reason)
    except (OSError, ValueError):
        result = dict(status='ERROR', reason='BAD_FILE')
    except sqlite3.DatabaseError as exc:
        busy = getattr(exc, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        result = dict(status='ERROR', reason='DB_BUSY' if busy else 'DB_ERROR')
    print(encode(result))
    return 0 if result['status'] == 'OK' else 1


if __name__ == '__main__':
    raise SystemExit(main())
