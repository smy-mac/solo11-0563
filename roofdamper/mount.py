"""Suspension spring, constraint and tuning transitions."""
import roofdamper.frame as frame
from roofdamper.inputs import Rejected


def springs(kind, k):
    if kind == 'frame':
        return frame.SPRINGS
    if kind == 'mount':
        return ((1, 0, k),)
    return (*frame.SPRINGS, (2, 1, k))


def advance(kind, q, v, force, k, locked_r):
    if locked_r is None:
        return frame.midpoint(q, v, force, [1] * len(q), springs(kind, k))
    reduced_force = [*force[:-2], force[-2] + force[-1]]
    reduced_springs = frame.SPRINGS if kind == 'joint' else ()
    positions, speeds = frame.midpoint(q[:-1], v[:-1], reduced_force,
                                       [1] * (len(q) - 2) + [2], reduced_springs)
    return positions + [positions[-1] + locked_r], speeds + [speeds[-1]]


def constrain(q, v):
    r = q[-1] - q[-2]
    w = v[-1] - v[-2]
    average = (v[-2] + v[-1]) / 2
    return r, v[:-2] + [average, average], w*w / 4


def require_generation(state, event):
    if state['state'] != 'LOCKED':
        raise Rejected('BAD_STATE')
    if state['generation'] != event['expected_tune_generation']:
        raise Rejected('STALE_TUNE')


def tune(state, event):
    require_generation(state, event)
    old, new = state['k'], event['new_k']
    if old == new:
        raise Rejected('SAME_K')
    work = (new - old) * state['locked_r']**2 / 2
    state['k'] = new
    state['generation'] += 1
    return {'old_k': old, 'new_k': new, 'generation': state['generation'],
            'r': state['locked_r'], 'W_t': work}
