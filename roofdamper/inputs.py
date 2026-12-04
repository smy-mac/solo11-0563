"""Strict request schemas and canonical JSON encoding."""
import json
import re
from fractions import Fraction as Q


class Rejected(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def encode(value):
    def fraction(q):
        if not isinstance(q, Q):
            raise TypeError(type(q))
        return q.numerator if q.denominator == 1 else str(q)
    return json.dumps(value, default=fraction, sort_keys=True, separators=(',', ':'))


def read_file(path):
    def object_pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise Rejected('BAD_FIELDS')
        return result
    with open(path, encoding='utf-8') as stream:
        return json.load(stream, object_pairs_hook=object_pairs)


def physical(value, lo=-100, hi=100, *, positive=False):
    if type(value) is int:
        q = Q(value)
    elif isinstance(value, str) and re.fullmatch(r'[+-]?[0-9]+/[0-9]+', value):
        n, d = map(int, value.split('/'))
        if not 1 <= d <= 10000:
            raise Rejected('BAD_VALUE')
        q = Q(n, d)
    else:
        raise Rejected('BAD_VALUE')
    if not lo <= q <= hi or (positive and q <= 0):
        raise Rejected('BAD_VALUE')
    return q


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
        raise Rejected('BAD_ID')
    return value


def integer(value, minimum=0):
    if type(value) is not int or value < minimum or value > 2**63 - 1:
        raise Rejected('BAD_VALUE')
    return value


def fields(obj, names):
    if not isinstance(obj, dict) or obj.keys() != set(names.split()):
        raise Rejected('BAD_FIELDS')


FRAME = 'x1 x2 v1 v2 limit1 limit2'
MOUNT = 'x2 v2 y vy k R state'
BUFFER = 'k R e C H T ambient state'
SEEDS = {
    'frame': FRAME,
    'mount': MOUNT,
    'buffer': BUFFER,
    'joint': ' '.join(dict.fromkeys((FRAME + ' ' + MOUNT + ' ' + BUFFER).split())),
}
STEPS = {'frame': 'a f1 f2', 'mount': 'force',
         'buffer': 'w ambient candidate_r candidate_w', 'joint': 'a f1 f2'}
ACTIONS = {'frame': ('step',), 'mount': ('step', 'lock', 'tune'),
           'buffer': ('step', 'service'), 'joint': ('step', 'lock', 'tune', 'service', 'retest')}


def seed(raw):
    kind = raw.get('kind') if isinstance(raw, dict) else None
    if not isinstance(kind, str) or kind not in SEEDS:
        raise Rejected('BAD_KIND')
    fields(raw, 'scene kind ' + SEEDS[kind])
    result = {'kind': kind, 'scene': identifier(raw['scene'])}
    for name in SEEDS[kind].split():
        value = raw[name]
        if name == 'state':
            if value not in ('RUNNING', 'LOCKED'):
                raise Rejected('BAD_STATE')
        elif name == 'k':
            value = physical(value, 1, 4)
        elif name == 'e':
            value = physical(value, 0, 1)
        elif name in ('T', 'ambient'):
            value = physical(value, 0)
        else:
            value = physical(value, positive=name in ('R', 'C', 'H', 'limit1', 'limit2'))
        result[name] = value
    if kind in ('mount', 'joint'):
        if abs(result['y'] - result['x2']) > result['R']:
            raise Rejected('BAD_VALUE')
        if result['state'] == 'LOCKED' and result['vy'] != result['v2']:
            raise Rejected('BAD_STATE')
    return result


def event(kind, raw):
    op = raw.get('op') if isinstance(raw, dict) else None
    if op not in ACTIONS[kind]:
        raise Rejected('BAD_OP')
    extra = {'step': 'tick ' + STEPS[kind], 'lock': '', 'service': '',
             'tune': 'expected_tune_generation new_k', 'retest': 'tick expected_tune_generation'}[op]
    fields(raw, 'scene key expected_version op ' + extra)
    result = dict(raw, scene=identifier(raw['scene']), key=identifier(raw['key']),
                  expected_version=integer(raw['expected_version']))
    for name in extra.split():
        value = raw[name]
        if name in ('tick', 'expected_tune_generation'):
            value = integer(value, 1)
        elif name == 'new_k':
            value = physical(value, 1, 4)
        else:
            value = physical(value, 0 if name == 'ambient' else -100)
        result[name] = value
    return result
