from contextlib import closing
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from roofdamper import buffer, frame, mount, replay, store
from roofdamper.exercises import FIXTURES, call, exercise
from roofdamper.inputs import Rejected, read_file
from roofdamper.verify import verify, verify_recovery


class PublishedExercises(unittest.TestCase):
    def test_three_vertical_paths_and_six_independent_benches(self):
        with TemporaryDirectory() as tmp:
            results = {path.name: exercise(Path(tmp) / (path.name + '.db'), path.name)
                       for path in sorted(FIXTURES.iterdir()) if path.is_dir()}
            verify(results)

    def test_interrupted_retest_reopen_lost_ack_and_two_writers(self):
        with TemporaryDirectory() as tmp:
            result = verify_recovery(Path(tmp) / 'recovery.db')
            self.assertEqual(result['retry']['retest'], 'PASS')

    def test_imports_resolve_to_workspace(self):
        expected = Path(__file__).resolve().parents[1] / 'roofdamper'
        for module in (frame, mount, buffer):
            path = Path(module.__file__).resolve()
            print(f'{module.__name__}.__file__ = {path}', flush=True)
            self.assertEqual(path.parent, expected)


class Boundaries(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.db = Path(tmp) / 'run.db'
        self.conn = self.enterContext(closing(store.connect(self.db)))
        store.initialize(self.conn)

    def seed(self, fixture, **overrides):
        config = dict(read_file(FIXTURES / fixture / '00-seed.json'), **overrides)
        store.seed_scene(self.conn, config)
        return config

    def step(self, config, version=0, tick=1, **changes):
        kind = config['kind']
        inputs = {'frame': dict(a=0, f1=0, f2=0), 'joint': dict(a=0, f1=0, f2=0),
                  'mount': dict(force=0), 'buffer': dict(w=0, ambient=20, candidate_r=0, candidate_w=0)}
        request = dict(scene=config['scene'], key=f'key{version}', expected_version=version,
                       op='step', tick=tick, **inputs[kind])
        request.update(changes)
        return store.submit(self.conn, kind, request)

    def view(self, config, version=None):
        return store.show(self.conn, config['scene'], version)

    def reject(self, reason, action, *args, **kwargs):
        with self.assertRaises(Rejected) as error:
            action(*args, **kwargs)
        self.assertEqual(error.exception.reason, reason)

    def test_exact_load_and_locked_constrained_midpoint(self):
        s = self.seed('joint-pass', y=1, v2=1, vy=1)
        self.step(s, a=1, f1=2, f2=4)
        view = self.view(s)
        load = view['records']['load_ledger']
        oil = view['records']['valve_ledger']
        self.assertEqual((load['wind'], load['ground'], load['F']), ([2, 4, 0], [-1]*3, [1, 3, -1]))
        self.assertEqual(oil['status'], 'OFF')
        self.assertEqual(view['records']['stop_ledger']['side'], 'NONE')
        self.assertEqual(view['snapshot']['q'], [Q(30, 53), Q(74, 53), Q(127, 53)])
        self.assertEqual(view['snapshot']['v'][1], view['snapshot']['v'][2])
        self.assertEqual(Q(load['work'][2]), -Q(74, 53))
        ledger = view['records']['energy_ledger']
        self.assertEqual(Q(ledger['E_end']) - Q(ledger['E_start']), Q(ledger['W_external']))

    def test_mount_free_motion_and_signed_revision_work(self):
        s = self.seed('mount-normal', vy=0, k=4)
        self.step(s, force=2)
        view = self.view(s)
        self.assertEqual(view['snapshot']['q'], [Q(4, 3), Q(2, 3)])
        self.assertEqual(view['snapshot']['v'], [Q(8, 3), Q(-2, 3)])
        self.step(s, version=1, tick=2, force=0)
        lock = dict(scene=s['scene'], key='lock', expected_version=2, op='lock')
        store.submit(self.conn, 'mount', lock)
        tune = dict(lock, key='tune', expected_version=3, op='tune', new_k=1, expected_tune_generation=1)
        store.submit(self.conn, 'mount', tune)
        view = self.view(s)
        self.assertLess(view['snapshot']['totals']['W_t'], 0)
        self.assertEqual(view['snapshot']['locked_r'], Q(-8, 9))

    def test_positive_negative_and_inward_contact_boundaries(self):
        s = self.seed('buffer-normal', R=2)
        cases = [(2, 2, 'POSITIVE', 2, -1, 0, '3/4'),
                 (-2, -2, 'NEGATIVE', -2, 1, 0, '3/4'),
                 (-2, 2, 'NONE', -2, 2, 0, 0),
                 (3, -2, 'POSITIVE', 2, -2, '5/2', 0),
                 (2, 0, 'NONE', 2, 0, 0, 0)]
        for version, (r, w, side, rf, wf, proj, imp) in enumerate(cases):
            self.step(s, version, version+1, candidate_r=r, candidate_w=w)
            record = self.view(s)['records']['stop_ledger']
            self.assertEqual([record[k] for k in ('side', 'r', 'w', 'D_proj', 'D_imp')], [side, rf, wf, proj, imp])

    def test_cold_warm_off_and_liquid_conservation(self):
        s = self.seed('buffer-normal')
        self.step(s, w=2)
        self.assertEqual(self.view(s)['records']['valve_ledger']['status'], 'OPEN')
        self.step(s, 1, 2, w=2, ambient=22)
        warm = self.view(s)['records']['valve_ledger']
        self.assertEqual((warm['c'], warm['w_after'], warm['T_new']), ('1/4', 1, '89/4'))
        self.step(s, 2, 3, w=8)
        self.assertEqual(self.view(s)['snapshot']['oil']['L'], Q(1, 4))
        self.step(s, 3, 4, w=8)
        self.assertEqual(self.view(s)['records']['valve_ledger']['status'], 'OFF')
        service = dict(scene=s['scene'], key='service', expected_version=4, op='service')
        store.submit(self.conn, 'buffer', service)
        self.reject('NO_LEAK', store.submit, self.conn, 'buffer', dict(service, key='again', expected_version=5))
        oil = self.view(s)['snapshot']['oil']
        self.assertEqual((oil['S'], oil['B'], oil['L']), (Q(1, 4), Q(1, 4), 0))

    def test_retest_preserves_impact_and_failure_reasons(self):
        s = self.seed('joint-pass', R='1/4', H='1/10')
        event = dict(scene=s['scene'], key='trial', expected_version=0, op='retest', tick=1,
                     expected_tune_generation=1)
        response = store.submit(self.conn, 'joint', event)
        self.assertEqual(response['reasons'], ['IMPACT', 'RETEST_FAILED'])
        self.assertEqual(response['retest'], 'RETEST_FAILED')
        self.assertEqual(len(self.view(s)['records']['lock_ledger']), 2)

    def test_version_order_key_normalization_and_wrong_scene(self):
        s = self.seed('frame-normal')
        self.reject('TICK_ORDER', self.step, s, tick=2)
        old = self.step(s, a='2/2')
        self.assertEqual(old, self.step(s, a=1))
        self.reject('KEY_CONFLICT', self.step, s, a=2)
        self.reject('VERSION_CONFLICT', self.step, s, key='new', tick=50)
        event = dict(scene=s['scene'], key='key0', expected_version=1, op='lock')
        self.reject('WRONG_KIND', store.submit, self.conn, 'mount', event)
        self.assertEqual(self.view(s, 0)['snapshot']['q'], [0, 0])
        self.assertEqual(store.seed_scene(self.conn, dict(s, limit1='6/8'))['version'], 0)
        self.reject('SEED_CONFLICT', store.seed_scene, self.conn, dict(s, limit1=1))

    def test_input_boundaries_and_schema(self):
        s = self.seed('frame-normal')
        for bad in (True, 1.25, '1', '0/0', '1/10001', 101, '1/-2'):
            self.reject('BAD_VALUE', self.step, s, f1=bad)
        self.reject('BAD_FIELDS', self.step, s, unexpected=1)
        self.reject('BAD_ID', self.step, s, key='试')
        self.reject('BAD_VALUE', store.seed_scene, self.conn, dict(s, scene='new', limit1=0))
        missing = dict(scene=s['scene'], key='key', expected_version=0, op='step', tick=1, a=0, f1=0)
        self.reject('BAD_FIELDS', store.submit, self.conn, 'frame', missing)
        self.step(s, a='-1000000/10000', f1=100)

    def test_limits_allow_idempotent_replays(self):
        f = self.seed('frame-normal')
        first = self.step(f)
        for version in range(1, 100):
            self.step(f, version, version+1)
        self.assertEqual(self.step(f), first)
        self.reject('TICK_LIMIT', self.step, f, 100, 101)
        s = self.seed('mount-normal', state='LOCKED', vy=0)
        for version in range(500):
            event = dict(scene=s['scene'], key=f't{version}', expected_version=version, op='tune',
                         new_k=2-version%2, expected_tune_generation=version+1)
            response = store.submit(self.conn, 'mount', event)
        self.assertEqual(store.submit(self.conn, 'mount', event), response)
        self.reject('EVENT_LIMIT', store.submit, self.conn, 'mount',
                    dict(event, key='next', expected_version=500, expected_tune_generation=501))
        self.assertEqual(replay.audit(self.conn, s['scene'])['checked_events'], 500)

    def test_audit_first_tamper_and_historical_prefix(self):
        s = self.seed('joint-wide')
        self.step(s)
        self.conn.execute("UPDATE load_ledger SET data=json_set(data,'$.F[1]',100) WHERE version=1")
        prefix = call(self.db, 'audit', s['scene'], '--version', '0')
        self.assertEqual(prefix['checked_events'], 0)
        mismatch = call(self.db, 'audit', s['scene'], reason='AUDIT_MISMATCH')
        self.assertEqual((mismatch['version'], mismatch['entity'], mismatch['field']), (1, 'load_ledger', 'F[1]'))
        self.assertEqual(self.view(s)['records']['load_ledger']['F'][1], 100)
        self.conn.execute('INSERT INTO load_ledger VALUES (?,0,?)', (s['scene'], 'null'))
        extra = replay.audit(self.conn, s['scene'])
        self.assertEqual((extra['version'], extra['entity'], extra['field']), (0, 'load_ledger', '$'))
