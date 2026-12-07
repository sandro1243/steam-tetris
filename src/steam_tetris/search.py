"""Pure search over moves; knows nothing about Steam or file systems.

A state is the set of moves done so far. Every move must fit into the room of
its target at the moment it happens, so each state found comes with a valid
order. A beam search yields a good solution quickly, a best-first search then
proves or improves it. Work is limited by a number of states instead of by
time, which keeps results deterministic.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

BEAM_WIDTH = 30


@dataclass(frozen=True)
class Item:
    size: int
    disk: int
    targets: tuple[int, ...]


@dataclass(frozen=True)
class Problem:
    room: tuple[int, ...]  # per disk: free space minus buffer, may be negative
    items: tuple[Item, ...]


Step = tuple[int, int]  # (item index, target disk)


@dataclass(frozen=True)
class Node:
    steps: tuple[Step, ...]
    room: tuple[int, ...]
    cost: int
    key: frozenset


@dataclass(frozen=True)
class Result:
    steps: tuple[Step, ...] | None
    proven: bool
    disk: int = -1
    cost: int = 0


def _start(problem: Problem) -> Node:
    return Node((), problem.room, 0, frozenset())


def _children(problem: Problem, node: Node, penalty: int, only_from: int | None = None):
    moved = {index for index, _ in node.steps}
    for index, item in enumerate(problem.items):
        if index in moved or (only_from is not None and item.disk != only_from):
            continue
        for target in item.targets:
            if node.room[target] < item.size:
                continue
            step = (index, target)
            key = node.key | {step}
            room = list(node.room)
            room[item.disk] += item.size
            room[target] -= item.size
            yield Node(node.steps + (step,), tuple(room), node.cost + item.size + penalty, key)


def _rest(problem: Problem, node: Node, disk: int) -> list[int]:
    """Sizes of unmoved items that could still leave the disk, largest first."""
    moved = {index for index, _ in node.steps}
    return sorted(
        (item.size for index, item in enumerate(problem.items)
         if item.disk == disk and item.targets and index not in moved),
        reverse=True)


def _beam(problem, penalty, score, visit, only_from, budget):
    """Breadth-first with a limited front. `score` may return None to drop a node."""
    front = [_start(problem)]
    while front and budget > 0:
        found: dict[frozenset, tuple] = {}
        for node in front:
            for child in _children(problem, node, penalty, only_from):
                budget -= 1
                if child.key in found:
                    continue
                visit(child)
                value = score(child)
                if value is not None:
                    found[child.key] = (value, child.steps, child)
        front = [entry[2] for entry in heapq.nsmallest(
            BEAM_WIDTH, found.values(), key=lambda entry: entry[:2])]


def free_space(problem: Problem, disk: int, need: int, penalty: int, max_nodes: int,
               limit: int | None = None) -> Result:
    """Cheapest steps so that `disk` has at least `need` room.

    `limit`: only solutions cheaper than this are of interest.
    """
    start = _start(problem)
    if start.room[disk] >= need:
        return Result((), True, disk, 0)
    others = sum(max(0, room) for index, room in enumerate(start.room) if index != disk)
    if start.room[disk] + others < need:
        return Result(None, True, disk)

    best: Node | None = None

    def bound() -> int | None:
        return best.cost if best else limit

    def estimate(node: Node) -> int | None:
        """Lower bound for the remaining cost; None: impossible."""
        missing = need - node.room[disk]
        if missing <= 0:
            return 0
        total = 0
        for count, size in enumerate(_rest(problem, node, disk), 1):
            total += size
            if total >= missing:
                return missing + penalty * count
        return None

    def visit(node: Node) -> None:
        nonlocal best
        if node.room[disk] >= need and (bound() is None or node.cost < bound()):
            best = node

    def score(node: Node):
        rest = estimate(node)
        if not rest or (bound() is not None and node.cost + rest >= bound()):
            return None
        return (node.cost + rest, rest)

    _beam(problem, penalty, score, visit, disk, max_nodes)
    if best is None:
        _beam(problem, penalty, score, visit, None, max_nodes)

    heap = [(0, 0, (), start)]
    seen = {start.key}
    count = 0
    while heap:
        total, _, _, node = heapq.heappop(heap)
        if bound() is not None and total >= bound():
            break
        for child in _children(problem, node, penalty):
            count += 1
            if child.key in seen:
                continue
            seen.add(child.key)
            visit(child)
            value = score(child)
            if value is not None:
                heapq.heappush(heap, (value[0], value[1], child.steps, child))
        if count >= max_nodes:
            return Result(best.steps if best else None, False, disk, best.cost if best else 0)
    return Result(best.steps if best else None, True, disk, best.cost if best else 0)


def consolidate(problem: Problem, penalty: int, percent: int, min_gain: int, max_nodes: int,
                only_disk: int | None = None) -> Result:
    """Make the largest room of any disk as large as is worthwhile.

    Maximises  gain - percent/100 * (bytes copied + penalty per move).
    Plans that gain less than `min_gain` are ignored.
    """
    start = _start(problem)
    disks = range(len(problem.room)) if only_disk is None else [only_disk]
    base = max((max(0, problem.room[d]) for d in disks), default=0)
    best_value, best_cost = 100 * base, 0
    best: Node | None = None
    best_disk = -1
    proven = True

    for disk in disks:
        def value(node: Node) -> int:
            return 100 * max(0, node.room[disk]) - percent * node.cost

        def visit(node: Node) -> None:
            nonlocal best, best_value, best_cost, best_disk
            gain = max(0, node.room[disk]) - base
            if gain <= 0 or gain < min_gain:
                return
            worth = value(node)
            if worth > best_value or (best and worth == best_value and node.cost < best_cost):
                best, best_value, best_cost, best_disk = node, worth, node.cost, disk

        def upper(node: Node) -> int:
            others = sum(max(0, room) for index, room in enumerate(node.room) if index != disk)
            gains = (100 * size - percent * (size + penalty) for size in _rest(problem, node, disk))
            return value(node) + min(sum(g for g in gains if g > 0), (100 - percent) * others)

        _beam(problem, penalty, lambda node: -value(node), visit, disk, max_nodes)
        heap = [(-upper(start), (), start)]
        seen = {start.key}
        count = 0
        while heap:
            negative, _, node = heapq.heappop(heap)
            if -negative <= best_value:
                break
            for child in _children(problem, node, penalty):
                count += 1
                if child.key in seen:
                    continue
                seen.add(child.key)
                visit(child)
                ceiling = upper(child)
                if ceiling > best_value:
                    heapq.heappush(heap, (-ceiling, child.steps, child))
            if count >= max_nodes:
                proven = False
                break
    if best is None:
        return Result((), proven, max(disks, key=lambda d: problem.room[d], default=-1))
    return Result(best.steps, proven, best_disk, best.cost)
