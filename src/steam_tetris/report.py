"""Turning results into German text."""

from __future__ import annotations

import time

from .cleanup import Leftover
from .config import GB
from .model import Game, Inventory, Plan, Reason

REASONS = {
    Reason.EXCLUDED: "in der Konfiguration ausgenommen",
    Reason.STATE: "nicht fertig installiert oder Update steht aus",
    Reason.BAD_INSTALLDIR: "ungültiger Ordnername im Manifest",
    Reason.MISSING_FILES: "Spielordner fehlt",
    Reason.SHARED_INSTALLDIR: "teilt sich den Ordner mit einem anderen Spiel",
    Reason.DUPLICATE: "in mehreren Bibliotheken eingetragen",
    Reason.LINKED: "Ordner ist ein Link oder liegt woanders",
    Reason.UNREADABLE: "Dateien nicht lesbar oder besondere Dateien enthalten",
    Reason.LIBRARY: "Bibliothek nicht nutzbar",
    Reason.TARGET_NO_SYMLINKS: "braucht Symlinks (z. B. für Proton), die das Dateisystem dort nicht kann",
    Reason.TARGET_COMPATDATA: "dort liegen noch alte Proton-Daten, evtl. mit Spielständen",
    Reason.TARGET_EXISTS: "dort liegen schon Dateien dieses Spiels",
}


def clean(text: str) -> str:
    """Names come from files; keep control characters off the terminal."""
    return "".join(c if c.isprintable() else "?" for c in text)


def gb(size: int) -> str:
    return f"{size / GB:.1f}".replace(".", ",").replace("-0,0", "0,0") + " GB"


def table(head: list[str], rows: list[list[str]], right: set[int], indent: str = "  ") -> str:
    widths = [max(len(row[i]) for row in [head, *rows]) for i in range(len(head))]
    lines = []
    for row in [head, ["─" * width for width in widths], *rows]:
        cells = [c.rjust(w) if i in right else c.ljust(w)
                 for i, (c, w) in enumerate(zip(row, widths))]
        lines.append((indent + "  ".join(cells)).rstrip())
    return "\n".join(lines)


def count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def played(game: Game) -> str:
    if not game.last_played:
        return "nie/unbekannt"
    return time.strftime("%d.%m.%Y", time.localtime(game.last_played))


def disk_name(disk) -> str:
    return clean(disk.label) + (" (System)" if disk.info.system else "")


def status(inventory: Inventory) -> str:
    rows = []
    for disk in inventory.disks:
        games = [g for lib in disk.libraries for g in lib.games if not g.is_tool]
        rows.append([str(disk.number), disk_name(disk), gb(disk.total), gb(disk.free),
                     gb(disk.buffer), gb(max(0, disk.room)), str(len(games))])
    out = ["Platten", table(["Nr", "Platte", "Größe", "Frei", "Puffer", "Nutzbar", "Spiele"],
                            rows, {0, 2, 3, 4, 5, 6})]
    for library in inventory.libraries:
        note = f" – {library.problem}" if library.problem else ""
        out.append(f"\nPlatte {library.disk.number}: {clean(str(library.path))}{note}")
        games = sorted((g for g in library.games if not g.is_tool),
                       key=lambda g: (-g.size_on_disk, g.appid))
        if games:
            out.append(table(["Spiel", "App-ID", "Größe", "Zuletzt gespielt"],
                             [[clean(g.name), str(g.appid), gb(g.size_on_disk), played(g)]
                              for g in games], {1, 2}))
        else:
            out.append("  keine Spiele")
    return "\n".join(out)


def notes(inventory: Inventory) -> str:
    lines = [f"Hinweis: Bibliothek nicht erreichbar, übersprungen: {clean(path)}"
             for path in inventory.missing_libraries]
    lines += [f"Hinweis: {clean(text)}" for text in inventory.warnings]
    return "\n".join(lines)


def skipped(plan: Plan) -> str:
    groups: dict[str, list[str]] = {}
    for game, library, reason in plan.skipped:
        where = f" → Platte {library.disk.number}" if library else ""
        groups.setdefault(REASONS.get(reason, reason.value), []).append(clean(game.name) + where)
    if not groups:
        return ""
    return "\nNicht eingeplant:\n" + "\n".join(
        f"  {reason}: {', '.join(dict.fromkeys(names))}" for reason, names in groups.items())


def moves(plan: Plan, inventory: Inventory) -> str:
    rows = [[f"{i}.", clean(m.game.name), gb(m.game.move_bytes),
             f"Platte {m.source.disk.number} → {m.target.disk.number}"]
            for i, m in enumerate(plan.moves, 1)]
    amount = count(len(plan.moves), "Verschiebung", "Verschiebungen")
    out = [f"Plan: {amount}, {gb(plan.copy_bytes)} zu kopieren",
           table(["", "Spiel", "Größe", "Weg"], rows, {0, 2}), "", "Freier Platz",
           table(["Nr", "Platte", "Vorher", "Nachher", "Puffer"],
                 [[str(d.number), disk_name(d), gb(d.free), gb(plan.free_after[d.number]),
                   gb(d.buffer)] for d in inventory.disks], {0, 2, 3, 4})]
    if not plan.proven:
        out.append("\nDie Suche wurde begrenzt, evtl. gibt es einen noch besseren Plan.")
    return "\n".join(out)


def game_list(games: list[Game], numbers: int = 1) -> str:
    return table(["", "Spiel", "Größe", "Zuletzt gespielt", "Platte"],
                 [[f"{i}.", clean(g.name), gb(g.size_on_disk), played(g),
                   str(g.library.disk.number)] for i, g in enumerate(games, numbers)], {0, 2, 4})


def leftover_list(items: list[Leftover]) -> str:
    return table(["Art", "Größe", "Ordner"],
                 [[i.kind, gb(i.size), clean(str(i.path))] for i in items], {1})
