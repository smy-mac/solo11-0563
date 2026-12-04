"""SQLite journal, domain snapshots and consistent historical reads."""
from contextlib import contextmanager
from fractions import Fraction as Q
import json
import sqlite3

from roofdamper import inputs, joint
from roofdamper.inputs import Rejected, encode

SCHEMA_VERSION = 1
SNAPSHOTS = ('frame_snapshot', 'mount_snapshot', 'oil_snapshot', 'run_snapshot')
LEDGERS = dict(load='load_ledger', revision='tune_revision', hydraulic='valve_ledger',
               contact='stop_ledger', locks='lock_ledger', energy='energy_ledger',
               timeline='timeline_ledger', service='service_ledger')
SUCCESS = 'OK'


def connect(path, timeout=0.1, *, uri=False):
    conn = sqlite3.connect(path, timeout=timeout, isolation_level=None, uri=uri)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


@contextmanager
def transaction(conn, immediate=False):
    try:
        conn.execute('BEGIN IMMEDIATE' if immediate else 'BEGIN')
        yield
        conn.commit()
    except BaseException as exc:
        if conn.in_transaction:
            conn.rollback()
        if isinstance(exc, sqlite3.OperationalError) and (
                getattr(exc, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)):
            raise Rejected('DB_BUSY') from exc
        raise


def initialize(conn):
    with transaction(conn, immediate=True):
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version == SCHEMA_VERSION:
            return {'status': SUCCESS, 'schema_version': version}
        if version != 0:
            raise Rejected('SCHEMA_VERSION')
        conn.execute('''CREATE TABLE scene (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, seed TEXT NOT NULL,
            version INTEGER NOT NULL, tick INTEGER NOT NULL,
            FOREIGN KEY(id, version) REFERENCES event(scene, version) DEFERRABLE INITIALLY DEFERRED)''')
        conn.execute('''CREATE TABLE event (
            scene TEXT NOT NULL REFERENCES scene(id), version INTEGER NOT NULL,
            key TEXT, tick INTEGER NOT NULL, raw TEXT NOT NULL, canonical TEXT NOT NULL,
            receipt TEXT NOT NULL, PRIMARY KEY(scene, version), UNIQUE(scene, key))''')
        for table in (*SNAPSHOTS, *LEDGERS.values()):
            conn.execute(f'''CREATE TABLE {table} (
                scene TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(scene, version), FOREIGN KEY(scene, version) REFERENCES event(scene, version))''')
        conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
    return {'status': SUCCESS, 'schema_version': SCHEMA_VERSION}


def require_schema(conn):
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    if version != SCHEMA_VERSION:
        raise Rejected('SCHEMA_VERSION' if version else 'NOT_INITIALIZED')


def scene_row(conn, scene):
    row = conn.execute('SELECT * FROM scene WHERE id=?', (scene,)).fetchone()
    if row is None:
        raise Rejected('NO_SCENE')
    return row


def projection(kind, state, entries):
    s = dict(state)
    q, v, oil = (s.pop(name) for name in ('q', 'v', 'oil'))
    records = {'run_snapshot': s}
    if kind in ('frame', 'joint'):
        records['frame_snapshot'] = {'q': q[:2], 'v': v[:2]}
    if kind in ('mount', 'joint'):
        records['mount_snapshot'] = dict(q=q if kind == 'mount' else q[2:],
            v=v if kind == 'mount' else v[2:], k=s.pop('k'), generation=s.pop('generation'),
            locked_r=s.pop('locked_r'))
    if oil is not None:
        records['oil_snapshot'] = oil
    records.update({LEDGERS[name]: value for name, value in entries.items()})
    return records


def unpack_state(records):
    s = dict(records['run_snapshot'])
    q, v = [], []
    for table in ('frame_snapshot', 'mount_snapshot'):
        if table in records:
            domain = dict(records[table])
            q.extend(map(Q, domain.pop('q')))
            v.extend(map(Q, domain.pop('v')))
            s.update(domain)
    s.update(q=q, v=v, oil=records.get('oil_snapshot'))
    for field in ('k', 'locked_r', 'E', 'E_initial'):
        if s[field] is not None:
            s[field] = Q(s[field])
    s['totals'] = {k: Q(v) for k, v in s['totals'].items()}
    if s['oil'] is not None:
        s['oil'] = {k: Q(v) for k, v in s['oil'].items()}
    return s


def records_at(conn, scene, version, tables=(*SNAPSHOTS, *LEDGERS.values())):
    records = {}
    for table in tables:
        row = conn.execute(f'SELECT data FROM {table} WHERE scene=? AND version=?', (scene, version)).fetchone()
        if row is not None:
            records[table] = json.loads(row['data'])
    return records


def receipt(scene, key, version, tick, state, records, entries):
    verdict = entries.get('timeline', {}).get('verdict')
    return dict(status=SUCCESS, reason='RETEST_FAILED' if verdict == 'RETEST_FAILED' else None,
                scene=scene, key=key, version=version, tick=tick, generation=state['generation'],
                state=state['state'], reasons=state['reasons'], retest=verdict,
                phases=entries.get('timeline', {}).get('phases', [state['state']]),
                entries={name: [scene, version] for name in sorted(records)})


def insert(conn, scene, key, version, tick, raw, canonical, response, records, after_load=None):
    conn.execute('INSERT INTO event VALUES (?,?,?,?,?,?,?)',
                 (scene, version, key, tick, encode(raw), encode(canonical), encode(response)))
    order = ('frame_snapshot', 'load_ledger', 'mount_snapshot', 'oil_snapshot', 'run_snapshot',
             *(table for table in LEDGERS.values() if table != 'load_ledger'))
    for table in order:
        if table in records:
            conn.execute(f'INSERT INTO {table} VALUES (?,?,?)', (scene, version, encode(records[table])))
            if table == 'load_ledger' and after_load is not None:
                after_load()


def seed_scene(conn, raw):
    config = inputs.seed(raw)
    scene, kind = config['scene'], config['kind']
    with transaction(conn, immediate=True):
        require_schema(conn)
        existing = conn.execute('SELECT seed FROM scene WHERE id=?', (scene,)).fetchone()
        if existing is not None:
            if existing['seed'] != encode(config):
                raise Rejected('SEED_CONFLICT')
            return json.loads(event_at(conn, scene, 0)['receipt'])
        s = joint.initial(config)
        records = projection(kind, s, {})
        response = receipt(scene, None, 0, 0, s, records, {})
        conn.execute('INSERT INTO scene VALUES (?,?,?,0,0)', (scene, kind, encode(config)))
        insert(conn, scene, None, 0, 0, raw, config, response, records)
        return response


def event_position(event, version, tick):
    if event['expected_version'] != version:
        raise Rejected('VERSION_CONFLICT')
    if 'tick' in event and event['tick'] != tick + 1:
        raise Rejected('TICK_ORDER')
    if version >= 500:
        raise Rejected('EVENT_LIMIT')
    if 'tick' in event and tick >= 100:
        raise Rejected('TICK_LIMIT')
    return version + 1, event.get('tick', tick)


def submit(conn, kind, raw, *, after_load=None):
    if not isinstance(raw, dict) or 'scene' not in raw or 'key' not in raw:
        raise Rejected('BAD_FIELDS')
    scene = inputs.identifier(raw['scene'])
    key = inputs.identifier(raw['key'])
    with transaction(conn, immediate=True):
        require_schema(conn)
        row = scene_row(conn, scene)
        if row['kind'] != kind:
            raise Rejected('WRONG_KIND')
        old = conn.execute('SELECT canonical,receipt FROM event WHERE scene=? AND key=?',
                           (scene, key)).fetchone()
        try:
            event = inputs.event(kind, raw)
        except Rejected:
            if old is not None:
                raise Rejected('KEY_CONFLICT') from None
            raise
        if old is not None:
            if old['canonical'] != encode(event):
                raise Rejected('KEY_CONFLICT')
            return json.loads(old['receipt'])
        version, tick = event_position(event, row['version'], row['tick'])
        config = inputs.seed(json.loads(row['seed']))
        previous = unpack_state(records_at(conn, scene, row['version'], SNAPSHOTS))
        state, entries = joint.apply(config, previous, event)
        records = projection(kind, state, entries)
        response = receipt(scene, key, version, tick, state, records, entries)
        insert(conn, scene, key, version, tick, raw, event, response, records, after_load)
        conn.execute('UPDATE scene SET version=?,tick=? WHERE id=?', (version, tick, scene))
        return response


def event_at(conn, scene, version):
    return conn.execute('SELECT * FROM event WHERE scene=? AND version=?', (scene, version)).fetchone()


def read_position(conn, scene, version):
    require_schema(conn)
    row = scene_row(conn, inputs.identifier(scene))
    if version is None:
        version = row['version']
    if not 0 <= version <= row['version']:
        raise Rejected('NO_VERSION')
    return row, version


def show(conn, scene, version=None):
    with transaction(conn):
        row, version = read_position(conn, scene, version)
        event = event_at(conn, scene, version)
        records = records_at(conn, scene, version)
        return dict(status=SUCCESS, kind=row['kind'], seed=json.loads(row['seed']),
                    receipt=json.loads(event['receipt']), snapshot=unpack_state(records), records=records)
