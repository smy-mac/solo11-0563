"""Verify journal evidence without updating the source database."""
import json

from roofdamper import inputs, joint, store
from roofdamper.inputs import Rejected, encode


def first_field(expected, actual, prefix=''):
    if type(expected) != type(actual):
        return prefix or '$'
    if isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            path = f'{prefix}.{key}' if prefix else key
            if key not in expected or key not in actual:
                return path
            result = first_field(expected[key], actual[key], path)
            if result is not None:
                return result
    elif isinstance(expected, list):
        for i, (left, right) in enumerate(zip(expected, actual)):
            result = first_field(left, right, f'{prefix}[{i}]')
            if result is not None:
                return result
        if len(expected) != len(actual):
            return f'{prefix}.length'
    elif expected != actual:
        return prefix or '$'
    return None


def difference(version, entity, field):
    return dict(status='ERROR', reason='AUDIT_MISMATCH', version=version, entity=entity, field=field)


def audit(conn, scene, version=None):
    with store.transaction(conn):
        row, until = store.read_position(conn, scene, version)
        tick = 0
        for version in range(until + 1):
            event_row = store.event_at(conn, scene, version)
            if event_row is None:
                return difference(version, 'event', 'version')
            try:
                raw = json.loads(event_row['raw'])
                if version == 0:
                    config = inputs.seed(raw)
                    diff = first_field(json.loads(encode(config)), json.loads(row['seed']))
                    if diff:
                        return difference(version, 'scene', 'seed.' + diff)
                    if config['scene'] != scene or config['kind'] != row['kind']:
                        return difference(version, 'scene', 'identity')
                    state, entries, request, key = joint.initial(config), {}, config, None
                else:
                    request = inputs.event(config['kind'], raw)
                    if request['scene'] != scene:
                        return difference(version, 'event', 'raw.scene')
                    _, tick = store.event_position(request, version - 1, tick)
                    key = request['key']
                    state, entries = joint.apply(config, state, request)
            except (Rejected, ValueError, TypeError, KeyError) as exc:
                return difference(version, 'event', getattr(exc, 'reason', 'raw'))
            for field, expected in (('key', key), ('tick', tick), ('canonical', encode(request))):
                if event_row[field] != expected:
                    return difference(version, 'event', field)
            expected = store.projection(config['kind'], state, entries)
            reply = store.receipt(scene, key, version, tick, state, expected, entries)
            try:
                result = first_field(reply, json.loads(event_row['receipt']))
            except (ValueError, TypeError):
                result = '$'
            if result:
                return difference(version, 'receipt', result)
            for table in (*store.SNAPSHOTS, *store.LEDGERS.values()):
                try:
                    actual = store.records_at(conn, scene, version, (table,))
                    if (table in expected) != (table in actual):
                        return difference(version, table, '$')
                    if table not in expected:
                        continue
                    result = first_field(json.loads(encode(expected[table])), actual[table])
                except (ValueError, TypeError):
                    result = '$'
                if result:
                    return difference(version, table, result)
        if until == row['version']:
            if tick != row['tick']:
                return difference(until, 'scene', 'tick')
            extra = conn.execute('SELECT MIN(version) FROM event WHERE scene=? AND version>?',
                                 (scene, until)).fetchone()[0]
            if extra is not None:
                return difference(extra, 'scene', 'version')
        return dict(status='OK', scene=scene, version=until, tick=tick, checked_events=until)
