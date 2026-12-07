"""Turns an inventory into plans."""

from __future__ import annotations

from .config import GB, Config
from .errors import SteamTetrisError
from .model import Disk, Game, Inventory, Library, Move, Plan, Reason
from .scan import measure, target_reason
from .search import Item, Problem, Result, consolidate, free_space


class Planner:
    def __init__(self, inventory: Inventory, config: Config):
        self.inventory = inventory
        self.config = config
        self.penalty = int(config.move_penalty_gb * GB)
        self.skipped: list[tuple[Game, Library | None, Reason]] = []
        self.games: list[Game] = []
        self.targets: list[dict[int, Library]] = []  # per game: disk index -> library
        items = []
        for game in inventory.games:
            measure(game)
            if game.blocked:
                if game.blocked is not Reason.TOOL:
                    self.skipped.append((game, None, game.blocked))
                continue
            targets: dict[int, Library] = {}
            for index, disk in enumerate(inventory.disks):
                if disk is game.library.disk:
                    continue
                for library in disk.libraries:
                    reason = target_reason(game, library)
                    if reason is None:
                        targets.setdefault(index, library)
                    elif reason is not Reason.LIBRARY:
                        self.skipped.append((game, library, reason))
            self.games.append(game)
            self.targets.append(targets)
            items.append(Item(game.move_bytes, inventory.disks.index(game.library.disk),
                              tuple(sorted(targets))))
        self.problem = Problem(tuple(disk.room for disk in inventory.disks), tuple(items))

    def _plan(self, result: Result) -> Plan:
        free = {disk.number: disk.free for disk in self.inventory.disks}
        moves = []
        for index, target in result.steps or ():
            game = self.games[index]
            library = self.targets[index][target]
            moves.append(Move(game, library))
            free[game.library.disk.number] += game.move_bytes
            free[library.disk.number] -= game.move_bytes
        disk = self.inventory.disks[result.disk] if result.disk >= 0 else None
        return Plan(moves, disk, free, result.proven, skipped=self.skipped)

    def make_space(self, need: int, disk: Disk | None = None) -> Plan:
        """Plan for `need` bytes on top of the buffer, on `disk` or anywhere."""
        disks = self.inventory.disks
        candidates = [disks.index(disk)] if disk else list(range(len(disks)))
        if not candidates:
            raise SteamTetrisError("Keine Bibliothek gefunden.")
        best: Result | None = None
        proven = True
        # Start where the least is missing, so the cost limit bites early.
        for index in sorted(candidates, key=lambda i: -self.problem.room[i]):
            result = free_space(self.problem, index, need, self.penalty, self.config.max_nodes,
                                best.cost if best else None)
            proven &= result.proven
            if result.steps is not None:
                best = result
                if not result.steps:
                    break
        if best:
            plan = self._plan(best)
            plan.proven = proven
            return plan
        # Not possible: find out how close we can get.
        top, where, exact = None, candidates[0], True
        for index in candidates:
            result = consolidate(self.problem, 0, 0, 0, self.config.max_nodes, index)
            room = self.problem.room[index]
            for item, target in result.steps or ():
                size = self.problem.items[item].size
                room += size if self.problem.items[item].disk == index else 0
                room -= size if target == index else 0
            exact &= result.proven
            if top is None or room > top:
                top, where = room, index
        plan = self._plan(Result(None, proven and exact, where))
        plan.possible = max(0, top)
        plan.missing = max(1, need - top)
        return plan

    def optimize(self) -> Plan:
        return self._plan(consolidate(
            self.problem, self.penalty, self.config.min_gain_percent,
            int(self.config.min_gain_gb * GB), self.config.max_nodes))
