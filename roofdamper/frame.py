"""Two-floor load and exact linear elastic midpoint integration."""
from fractions import Fraction as Q

SPRINGS = ((0, None, Q(1)), (1, 0, Q(1)))


def loads(event, suspended=False):
    wind = [event['f1'], event['f2']] + ([0] if suspended else [])
    ground = [-event['a']] * len(wind)
    return {'wind': wind, 'ground': ground,
            'F': [f + g for f, g in zip(wind, ground)]}


def solve(matrix, rhs):
    system = [list(row) + [b] for row, b in zip(matrix, rhs)]
    for i, row in enumerate(system):
        pivot = row[i]
        row[:] = [x / pivot for x in row]
        for j, other in enumerate(system):
            if j != i:
                scale = other[i]
                other[:] = [x - scale * y for x, y in zip(other, row)]
    return [row[-1] for row in system]


def midpoint(q, v, force, masses, springs):
    n = len(q)
    stiffness = [[Q(0) for _ in q] for _ in q]
    for i, j, k in springs:
        stiffness[i][i] += k
        if j is not None:
            stiffness[j][j] += k
            stiffness[i][j] -= k
            stiffness[j][i] -= k
    matrix = [[k / 4 + (masses[i] if i == j else 0) for j, k in enumerate(row)]
              for i, row in enumerate(stiffness)]
    rhs = [m * speed + f / 2 - sum(k * x for k, x in zip(row, q)) / 2
           for m, speed, f, row in zip(masses, v, force, stiffness)]
    displacement = solve(matrix, rhs)
    return ([x + d for x, d in zip(q, displacement)],
            [2 * d - speed for d, speed in zip(displacement, v)])


def energy(q, v, springs):
    return (sum(Q(speed)**2 for speed in v) +
            sum(k * (q[i] - (0 if j is None else q[j]))**2 for i, j, k in springs)) / 2


def floor_flags(q, config):
    return ['OVER' if abs(x) > config[f'limit{i}'] else 'WITHIN'
            for i, x in enumerate(q[:2], 1)]
