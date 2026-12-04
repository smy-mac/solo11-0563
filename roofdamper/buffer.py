"""Separated hydraulic impulse, oil ledger and unilateral contact."""
from fractions import Fraction as Q
from roofdamper.inputs import Rejected

LEAK_PER_CAP = Q(1, 4)


def sign(x):
    return (x > 0) - (x < 0)


def valve(w, T, C, off=False):
    c = Q(1) if T < 21 else Q(1, 4)
    demand = Q(0) if off else min(c * abs(w), abs(w) / 2)
    J = min(demand, C)
    after = w - 2 * sign(w) * J
    status = 'OFF' if off else 'IDLE' if not w else 'CAPPED' if demand > C else 'OPEN'
    return {'status': status, 'c': c, 'U': demand, 'J': J, 'w': w,
            'w_after': after, 'D_h': (w*w - after*after) / 4}


def apply_difference(v, difference):
    total = v[-2] + v[-1]
    return v[:-2] + [(total - difference) / 2, (total + difference) / 2]


def leak(oil, hydraulic):
    amount = LEAK_PER_CAP if hydraulic['status'] == 'CAPPED' else Q(0)
    oil['S'] += amount
    oil['L'] += amount
    return oil['L'] >= LEAK_PER_CAP and amount > 0


def heat(oil, ambient, hydraulic):
    new = (oil['T'] + ambient) / 2 + hydraulic['D_h']
    hydraulic.update(T_old=oil['T'], ambient=ambient, T_new=new)
    oil['T'] = new


def service(oil, state):
    if state != 'LOCKED':
        raise Rejected('BAD_STATE')
    if not oil['L']:
        raise Rejected('NO_LEAK')
    amount = oil['L']
    oil['B'] += amount
    oil['L'] = Q(0)
    return {'added': amount}


def contact(r, w, R, e, k, H, enabled=True):
    s = sign(r)
    hit = enabled and (abs(r) > R or (abs(r) == R and r*w > 0))
    final_r = s * R if hit else r
    final_w = -e * w if hit and s*w > 0 else w
    projection = k * (r*r - final_r*final_r) / 2
    impulse = (w*w - final_w*final_w) / 4
    side = ('POSITIVE' if s > 0 else 'NEGATIVE') if hit else 'NONE'
    return {'side': side, 'candidate_r': r, 'candidate_w': w, 'r': final_r,
            'w': final_w, 'D_proj': projection, 'D_imp': impulse,
            'shutdown': hit and projection + impulse >= H}
