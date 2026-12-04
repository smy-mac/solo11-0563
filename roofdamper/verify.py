"""Independent Fraction reference and executable SQLite recovery exercise."""
from contextlib import closing
from fractions import Fraction as Q
from itertools import permutations
from pathlib import Path


def determinant(matrix):
    result = Q(0)
    for p in permutations(range(len(matrix))):
        inversions = sum(p[i] > p[j] for i in range(len(p)) for j in range(i+1, len(p)))
        product = Q((-1)**inversions)
        for i, j in enumerate(p):
            product *= matrix[i][j]
        result += product
    return result


def stationary_response(f1, f2, k):
    # Starting from rest, (4I+K)q=2F. Use Cramer's rule independently of the CLI solver.
    matrix = [[6, -1, 0], [-1, 5+k, -k], [0, -k, 4+k]]
    rhs = [2*f1, 2*f2, 0]
    det = determinant(matrix)
    q = [determinant([[rhs[i] if j == col else matrix[i][j] for j in range(3)]
                      for i in range(3)]) / det for col in range(3)]
    return q, [2*x for x in q], f1*q[0] + f2*q[1]


def verify(results):
    def at(group, index=0):
        step = results[group]['steps'][index]
        if step['response']['status'] == 'OK':
            assert step['response'] == step['actual']['receipt']
        return step['actual']

    def snapshot(group, index=0):
        return at(group, index)['snapshot']

    def record(group, name, index=0):
        return at(group, index)['records'][name]

    assert snapshot('frame-normal')['q'] == [0, 0]
    assert record('frame-over', 'load_ledger')['flags'] == ['WITHIN', 'OVER']
    assert snapshot('frame-over')['state'] == 'RUNNING'
    m = snapshot('mount-normal', 1)
    assert (m['locked_r'], m['k'], m['generation'], Q(m['totals']['W_t'])) == (1, 2, 2, Q(1, 2))
    assert snapshot('mount-stale', 1) == snapshot('mount-stale', 2) == m
    assert record('buffer-normal', 'valve_ledger')['D_h'] == 1
    assert snapshot('buffer-normal')['oil'] == dict(T=21, L=0, S=0, B=0)
    assert record('buffer-capped', 'stop_ledger')['side'] == 'POSITIVE'
    assert snapshot('buffer-capped')['reasons'] == ['LEAK']
    assert snapshot('buffer-capped')['oil']['L'] == '1/4'

    q, v, work = stationary_response(Q(-5, 2), Q(29, 2), 1)
    assert (q, v, work) == ([0, 5, 1], [0, 10, 2], Q(145, 2))
    wide = snapshot('joint-wide')
    assert (wide['q'], wide['v'], Q(wide['E'])) == (q, v, work)
    assert record('joint-wide', 'load_ledger')['flags'] == ['WITHIN', 'OVER']
    assert wide['state'] == 'RUNNING'
    assert at('joint-wide')['records']['load_ledger']['q_candidate'] == at('joint-narrow')['records']['load_ledger']['q_candidate']
    r, w = q[-1] - q[-2], v[-1] - v[-2]
    reflected = -w / 2
    proj, impact, lock = (r*r-4)/2, (w*w-reflected*reflected)/4, reflected*reflected/4
    assert (proj, impact, lock) == (6, 12, 4)
    narrow = snapshot('joint-narrow')
    assert (narrow['q'], narrow['v'], Q(narrow['E']), narrow['reasons']) == (
        [0, 5, 3], [0, 6, 6], work-proj-impact-lock, ['IMPACT'])
    assert Q(narrow['E']) == Q(101, 2)
    assert record('joint-narrow', 'lock_ledger')[0]['v_before'] == [4, 8]
    assert tuple(record('joint-narrow', 'energy_ledger')[k] for k in ('D_proj', 'D_imp', 'D_l')) == (6, 12, 4)
    revision = record('joint-narrow', 'tune_revision', 1)
    assert revision['W_t'] == (-2)**2 / Q(2) and revision['r'] == -2
    assert snapshot('joint-narrow', 1) == snapshot('joint-narrow', 2)
    assert at('joint-narrow', 1)['receipt']['tick'] == 1

    for group, cap, state in (('joint-open', Q(1), 'RUNNING'), ('joint-capped', Q(1, 2), 'LOCKED')):
        loss = (4 - (2 - 2*cap)**2) / 4
        oil = snapshot(group)['oil']
        assert (Q(oil['T']), Q(oil['L'])) == (20 + loss, Q(1, 4) if cap < 1 else 0)
        valve = record(group, 'valve_ledger')
        assert (Q(valve['J']), Q(valve['D_h'])) == (cap, loss)
        assert Q(record(group, 'energy_ledger')['D_l']) == 1-loss
        s = snapshot(group)
        assert (s['q'], s['v'], s['state'], s['E']) == ([0]*3, [0]*3, state, 0)
    assert snapshot('joint-capped', 1) == snapshot('joint-capped')
    assert snapshot('joint-capped', 2)['oil'] == dict(T='83/4', L=0, S='1/4', B='1/4')
    assert at('joint-capped', 2)['receipt']['tick'] == 1 and snapshot('joint-capped', 2)['state'] == 'LOCKED'

    for group, k, index in (('joint-pass', 2, 2), ('joint-fail', 1, 0), ('joint-capped', 2, 4)):
        q, v, work = stationary_response(Q(-3, 8), Q(19, 8), k)
        s = snapshot(group, index)
        result = at(group, index)['receipt']
        assert [Q(x) for x in s['q']] == q
        assert [Q(x) for x in record(group, 'load_ledger', index)['v_candidate']] == v
        assert Q(record(group, 'energy_ledger', index)['W_external']) == work
        if k == 2:
            assert (q, v, work) == ([0, Q(3, 4), Q(1, 4)], [0, Q(3, 2), Q(1, 2)], Q(57, 32))
            assert list(map(Q, s['v'])) == v and Q(s['E']) == work
            assert (result['retest'], result['phases']) == ('PASS', ['LOCKED', 'TESTING', 'RUNNING'])
        else:
            loss = (v[-1]-v[-2])**2/4
            assert (q[1], loss) == (Q(555, 676), Q(12321, 28561))
            assert Q(record(group, 'energy_ledger', index)['D_l']) == loss
            assert (result['retest'], result['phases']) == ('RETEST_FAILED', ['LOCKED', 'TESTING', 'LOCKED'])
    assert all(result['audit']['status'] == 'OK' for result in results.values())


def verify_recovery(db):
    from roofdamper import store
    from roofdamper.exercises import FIXTURES, call
    from roofdamper.inputs import encode, read_file

    path = FIXTURES / 'joint-pass'
    call(db, 'init')
    call(db, 'seed', path / '00-seed.json')
    original = call(db, 'joint', path / '01-tune.json')
    call(db, 'joint', path / '02-retest.json', reason='STALE_TUNE')
    event_path = path / '03-retest.json'
    rival_path = db.with_suffix('.json')
    rival_path.write_text(encode(dict(read_file(event_path), key='rival')), encoding='utf-8')
    with closing(store.connect(db)) as conn:
        # The trigger aborts after the floor ledger has been inserted, at the next oil snapshot write.
        conn.execute('''CREATE TRIGGER cut_oil_write BEFORE INSERT ON oil_snapshot
            WHEN NEW.version=2 AND EXISTS (SELECT 1 FROM load_ledger
                 WHERE scene=NEW.scene AND version=NEW.version)
            BEGIN SELECT RAISE(ABORT,'synthetic interruption'); END''')
    call(db, 'joint', event_path, reason='DB_ERROR')
    reopened = call(db, 'show', 'joint-pass')
    assert reopened['receipt'] == original and reopened['snapshot']['q'] == [0, 0, 0]
    with closing(store.connect(db)) as conn:
        for table in ('event', *store.SNAPSHOTS, *store.LEDGERS.values()):
            assert conn.execute(f'SELECT COUNT(*) FROM {table} WHERE version=2').fetchone()[0] == 0
        conn.execute('DROP TRIGGER cut_oil_write')
        # The rival reads the same expected version and attempts to write while the winner
        # is midway through its transaction. The winner's reply is intentionally discarded.
        store.submit(conn, 'joint', read_file(event_path),
                     after_load=lambda: call(db, 'joint', rival_path, reason='DB_BUSY'))
    success = call(db, 'joint', event_path)
    call(db, 'joint', rival_path, reason='VERSION_CONFLICT')
    assert call(db, 'joint', event_path) == success
    final = call(db, 'show', 'joint-pass')
    q, v, work = stationary_response(Q(-3, 8), Q(19, 8), 2)
    assert list(map(Q, final['snapshot']['q'])) == q and list(map(Q, final['snapshot']['v'])) == v
    assert Q(final['snapshot']['E']) == work
    audit = call(db, 'audit', 'joint-pass')
    assert (audit['checked_events'], audit['tick']) == (2, 1)
    return dict(rollback_version=original['version'], retry=success, rival='VERSION_CONFLICT', audit=audit)


if __name__ == '__main__':
    from tempfile import TemporaryDirectory
    from roofdamper.exercises import FIXTURES, exercise
    from roofdamper.inputs import encode
    with TemporaryDirectory(prefix='roofdamper-verify-') as directory:
        results = {path.name: exercise(Path(directory) / (path.name + '.db'), path.name)
                   for path in sorted(FIXTURES.iterdir()) if path.is_dir()}
        verify(results)
        recovery = verify_recovery(Path(directory) / 'recovery.db')
    print(encode(dict(status='OK', verified=sorted(results), recovery=recovery)))
