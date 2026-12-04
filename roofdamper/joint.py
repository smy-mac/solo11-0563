"""One-event timeline shared by the independent benches and the joint exercise."""
from copy import deepcopy
from fractions import Fraction as Q
from roofdamper import frame, mount, buffer
from roofdamper.inputs import Rejected

FIXED_TEST = dict(a=Q(0), f1=Q(-3, 8), f2=Q(19, 8))
TERMS = ('W_external', 'W_t', 'D_h', 'D_proj', 'D_imp', 'D_l')


def initial(seed):
    kind = seed['kind']
    coordinates = {'frame': ('x1 x2', 'v1 v2'), 'joint': ('x1 x2 y', 'v1 v2 vy'),
                   'mount': ('x2 y', 'v2 vy'), 'buffer': ('', '')}
    x, v = coordinates[kind]
    state = dict(q=[seed[i] for i in x.split()], v=[seed[i] for i in v.split()],
                 k=seed.get('k', Q(0)), generation=1, state=seed.get('state', 'RUNNING'),
                 reasons=[], locked_r=None, oil=None, totals={term: Q(0) for term in TERMS})
    if state['state'] == 'LOCKED' and state['q']:
        state['locked_r'] = state['q'][-1] - state['q'][-2]
    if kind in ('buffer', 'joint'):
        state['oil'] = dict(T=seed['T'], L=Q(0), S=Q(0), B=Q(0))
    state['E'] = mechanical_energy(kind, state)
    state['E_initial'] = state['E']
    return state


def mechanical_energy(kind, state):
    if kind == 'buffer':
        return None
    return frame.energy(state['q'], state['v'], mount.springs(kind, state['k']))


def ensure(condition):
    if not condition:
        raise Rejected('INVARIANT')


def account(terms):
    return terms['W_external'] + terms['W_t'] - sum(terms[k] for k in TERMS[2:])


class Transition:
    def __init__(self, seed, previous):
        self.config = seed
        self.kind = seed['kind']
        self.state = deepcopy(previous)
        self.start = previous
        self.entries = {}
        self.terms = {term: Q(0) for term in TERMS}
        self.phases = [previous['state']]
        self.verdict = None

    def phase(self, state):
        if self.phases[-1] != state:
            self.phases.append(state)
        self.state['state'] = state

    def lock(self, reason, relative=None):
        s = self.state
        loss = Q(0)
        before = s['v'][-2:]
        if s['state'] != 'LOCKED':
            if self.kind == 'buffer':
                loss = relative**2 / 4
            else:
                s['locked_r'], s['v'], loss = mount.constrain(s['q'], s['v'])
                ensure(sum(before) == sum(s['v'][-2:]))
        self.phase('LOCKED')
        s['reasons'].append(reason)
        self.terms['D_l'] += loss
        self.entries.setdefault('locks', []).append(dict(reason=reason, D_l=loss,
            r=s['locked_r'], v_before=before, v_after=s['v'][-2:], relative=relative))

    def hydraulics(self, w, ambient):
        s = self.state
        oil = s['oil']
        h = buffer.valve(w, oil['T'], self.config['C'], s['state'] == 'LOCKED')
        self.entries['hydraulic'] = h
        self.terms['D_h'] = h['D_h']
        if self.kind == 'joint':
            before = s['v']
            s['v'] = buffer.apply_difference(before, h['w_after'])
            ensure(sum(before[-2:]) == sum(s['v'][-2:]))
        if buffer.leak(oil, h):
            self.lock('LEAK', h['w_after'] if self.kind == 'buffer' else None)
        h['ambient'] = ambient
        ensure(h['D_h'] == (w*w - h['w_after']**2) / 4)

    def contact(self, r, w, enabled):
        s, cfg = self.state, self.config
        record = buffer.contact(r, w, cfg['R'], cfg['e'], s['k'], cfg['H'], enabled)
        self.entries['contact'] = record
        for term in ('D_proj', 'D_imp'):
            self.terms[term] = record[term]
        if self.kind == 'joint':
            before = s['v']
            s['v'] = buffer.apply_difference(before, record['w'])
            s['q'][-1] = s['q'][-2] + record['r']
            ensure(sum(before[-2:]) == sum(s['v'][-2:]))
        ensure(record['D_proj'] == s['k'] * (r*r - record['r']**2) / 2)
        ensure(record['D_imp'] == (w*w - record['w']**2) / 4)
        if record['shutdown']:
            self.lock('IMPACT', record['w'] if self.kind == 'buffer' else None)

    def elastic(self, event):
        s = self.state
        if self.kind == 'mount':
            load = {'F': [event['force'], Q(0)]}
        else:
            load = frame.loads(event, self.kind == 'joint')
        q, v = s['q'], s['v']
        springs = mount.springs(self.kind, s['k'])
        s['q'], s['v'] = mount.advance(self.kind, q, v, load['F'], s['k'], s['locked_r'])
        work = [f * (end - start) for f, start, end in zip(load['F'], q, s['q'])]
        self.terms['W_external'] = sum(work, Q(0))
        ensure(frame.energy(s['q'], s['v'], springs) - frame.energy(q, v, springs) == sum(work))
        load.update(q_start=q, v_start=v, q_candidate=list(s['q']), v_candidate=list(s['v']), work=work)
        if self.kind in ('joint', 'mount'):
            r_mid = ((q[-1] - q[-2]) + (s['q'][-1] - s['q'][-2])) / 2
            load['spring_force'] = [s['k'] * r_mid, -s['k'] * r_mid]
        self.entries['load'] = load

    def step(self, event, retest=False):
        s = self.state
        if self.kind == 'buffer':
            enabled = s['state'] != 'LOCKED'
            self.hydraulics(event['w'], event['ambient'])
            self.contact(event['candidate_r'], event['candidate_w'], enabled)
        else:
            if self.kind == 'joint':
                self.hydraulics(s['v'][-1] - s['v'][-2], self.config['ambient'])
            self.elastic(FIXED_TEST if retest else event)
            if self.kind == 'joint':
                self.contact(s['q'][-1] - s['q'][-2], s['v'][-1] - s['v'][-2],
                             s['state'] != 'LOCKED')
            if self.kind in ('frame', 'joint'):
                flags = frame.floor_flags(s['q'], self.config)
                self.entries['load']['flags'] = flags
                if retest:
                    good = (s['state'] == 'TESTING' and 'OVER' not in flags and
                            self.entries['contact']['side'] == 'NONE' and
                            self.entries['hydraulic']['status'] != 'CAPPED')
                    self.verdict = 'PASS' if good else 'RETEST_FAILED'
                    if good:
                        self.phase('RUNNING')
                    else:
                        self.lock('RETEST_FAILED')
        if 'hydraulic' in self.entries:
            hydraulic = self.entries['hydraulic']
            buffer.heat(s['oil'], hydraulic['ambient'], hydraulic)
            ensure(s['oil']['T'] == (self.start['oil']['T'] + hydraulic['ambient']) / 2
                   + self.terms['D_h'])

    def finish(self):
        s = self.state
        ensure(all(self.terms[k] >= 0 for k in TERMS[2:]))
        if s['state'] == 'LOCKED' and s['q']:
            ensure(s['v'][-1] == s['v'][-2] and s['q'][-1] - s['q'][-2] == s['locked_r'])
        if s['oil'] is not None:
            oil = s['oil']
            ensure(oil['L'] == oil['S'] - oil['B'] >= 0)
        for term in TERMS:
            s['totals'][term] += self.terms[term]
        s['E'] = mechanical_energy(self.kind, s)
        if s['E'] is not None:
            ensure(s['E'] - self.start['E'] == account(self.terms))
            ensure(s['E'] - s['E_initial'] == account(s['totals']))
        self.entries['energy'] = dict(self.terms, E_start=self.start['E'], E_end=s['E'],
                                      scope='separate_stages' if self.kind == 'buffer' else 'mechanical')
        self.entries['timeline'] = {'phases': self.phases, 'verdict': self.verdict}
        return s, self.entries


def apply(seed, previous, event):
    tx = Transition(seed, previous)
    s, op = tx.state, event['op']
    if op == 'step':
        tx.step(event)
    elif op == 'lock':
        if s['state'] != 'RUNNING':
            raise Rejected('BAD_STATE')
        tx.lock('MANUAL')
    elif op == 'tune':
        tx.entries['revision'] = mount.tune(s, event)
        tx.terms['W_t'] = tx.entries['revision']['W_t']
    elif op == 'service':
        tx.entries['service'] = buffer.service(s['oil'], s['state'])
    elif op == 'retest':
        mount.require_generation(s, event)
        if s['oil']['L']:
            raise Rejected('NEEDS_SERVICE')
        tx.phase('TESTING')
        s.update(locked_r=None, reasons=[])
        tx.step(event, retest=True)
    return tx.finish()
