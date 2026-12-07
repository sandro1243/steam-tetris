import itertools
import random

import pytest

from steam_tetris.search import Item, Problem, consolidate, free_space

PENALTY = 3


def random_problem(rng):
    disks = rng.choice([2, 3])
    items = []
    for _ in range(rng.randint(1, 5)):
        disk = rng.randrange(disks)
        targets = tuple(d for d in range(disks) if d != disk and rng.random() < 0.9)
        items.append(Item(rng.randint(1, 30), disk, targets))
    return Problem(tuple(rng.randint(-10, 35) for _ in range(disks)), tuple(items))


def all_states(problem):
    """Every reachable (room, cost) by trying all orders."""
    seen = {}
    stack = [(problem.room, frozenset(), 0)]
    while stack:
        room, done, cost = stack.pop()
        if (done) in seen:
            continue
        seen[done] = (room, cost)
        moved = {i for i, _ in done}
        for i, item in enumerate(problem.items):
            if i in moved:
                continue
            for t in item.targets:
                if room[t] >= item.size:
                    new = list(room)
                    new[t] -= item.size
                    new[item.disk] += item.size
                    stack.append((tuple(new), done | {(i, t)}, cost + item.size + PENALTY))
    return list(seen.values())


def replay(problem, steps):
    room = list(problem.room)
    cost = 0
    assert len({i for i, _ in steps}) == len(steps)
    for i, t in steps:
        item = problem.items[i]
        assert t in item.targets and room[t] >= item.size
        room[t] -= item.size
        room[item.disk] += item.size
        cost += item.size + PENALTY
    return room, cost


@pytest.mark.parametrize("seed", range(250))
def test_free_space_matches_brute_force(seed):
    rng = random.Random(seed)
    problem = random_problem(rng)
    states = all_states(problem)
    for disk in range(len(problem.room)):
        need = rng.randint(1, 60)
        costs = [cost for room, cost in states if room[disk] >= need]
        result = free_space(problem, disk, need, PENALTY, 100_000)
        assert result.proven
        if not costs:
            assert result.steps is None
            continue
        room, cost = replay(problem, result.steps)
        assert room[disk] >= need
        assert cost == result.cost == min(costs)


@pytest.mark.parametrize("seed", range(250))
def test_consolidate_matches_brute_force(seed):
    rng = random.Random(1000 + seed)
    problem = random_problem(rng)
    percent, min_gain = rng.choice([(0, 0), (50, 0), (50, 10), (100, 5)])
    base = max(0, *problem.room)
    best = 100 * base
    for room, cost in all_states(problem):
        if max(room) - base > 0 and max(room) - base >= min_gain:
            best = max(best, 100 * max(room) - percent * cost)
    result = consolidate(problem, PENALTY, percent, min_gain, 100_000)
    assert result.proven
    room, cost = replay(problem, result.steps)
    if result.steps:
        assert 100 * max(room) - percent * cost == best
    else:
        assert best == 100 * base


def test_large_instance_is_limited_and_deterministic():
    rng = random.Random(7)
    items = tuple(Item(rng.randint(1, 120), d := rng.randrange(4), tuple(t for t in range(4) if t != d))
                  for _ in range(150))
    problem = Problem((30, 45, 20, 60), items)
    for call in (lambda: free_space(problem, 0, 100, PENALTY, 5000),
                 lambda: consolidate(problem, PENALTY, 50, 10, 5000)):
        first = call()
        assert first.steps
        replay(problem, first.steps)
        assert call() == first
