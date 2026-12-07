"""Command line interface."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from pathlib import Path

from . import __version__, report
from .cleanup import leftovers_of, orphans, stale_games
from .config import GB, Config, config_path, load_config
from .disks import default_disks
from .errors import SteamTetrisError
from .journal import CLEAN, Journal
from .model import Disk, Inventory, Plan
from .mover import FORWARD, Mover
from .planner import Planner
from .report import gb
from .scan import find_steam, scan
from .steam import Steam
from .tree import remove_tree


def gigabytes(text: str) -> int:
    try:
        value = float(text.lower().removesuffix("gb").strip().replace(",", "."))
        size = int(value * GB)
    except (ValueError, OverflowError):
        size = 0
    if size <= 0:
        raise argparse.ArgumentTypeError(f"ungültige Größe: {text!r} (Beispiel: 60)")
    return size


def day_count(text: str) -> int:
    if not text.isdecimal():
        raise argparse.ArgumentTypeError(f"ungültige Anzahl Tage: {text!r}")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="steam-tetris",
        description="Verteilt Steam-Spiele so auf mehrere Platten, dass freier Platz am Stück entsteht.",
        epilog="Ohne --apply wird nur angezeigt, nichts verändert.")
    parser.add_argument("--version", action="version", version=f"Steam Tetris {__version__}")
    parser.add_argument("--config", type=Path, metavar="DATEI", help="andere Konfigurationsdatei")
    commands = parser.add_subparsers(dest="command", required=True, metavar="BEFEHL")
    commands.add_parser("status", help="Platten und Spiele anzeigen")
    plan = commands.add_parser("plan", help="Platz für ein Spiel schaffen")
    plan.add_argument("size", type=gigabytes, metavar="GB", help="benötigter Platz in GB")
    plan.add_argument("--disk", metavar="PLATTE", help="Nummer oder Pfad der Platte, auf der Platz frei werden soll")
    optimize = commands.add_parser("optimize", help="freien Platz auf einer Platte zusammenfassen")
    cleanup = commands.add_parser("cleanup", help="lange nicht gespielte Spiele finden")
    cleanup.add_argument("--days", type=day_count, metavar="TAGE", help="nicht gespielt seit (Standard: 90)")
    for command in (plan, optimize, cleanup):
        command.add_argument("--apply", action="store_true", help="nach Rückfrage wirklich ausführen")
    recover = commands.add_parser("recover", help="unterbrochenes Verschieben zu Ende bringen oder rückgängig machen")
    recover.add_argument("--abandon", action="store_true",
                         help="Protokoll verwerfen und alle Dateien liegen lassen")
    return parser


def ask(question: str) -> str:
    try:
        return input(question).strip()
    except EOFError:
        print()
        return ""


def confirm(question: str) -> bool:
    return ask(f"{question} [j/N] ").lower() in ("j", "ja", "y", "yes")


def find_disk(inventory: Inventory, text: str) -> Disk:
    for disk in inventory.disks:
        if text == str(disk.number) or text == disk.label:
            return disk
    real = Path(os.path.realpath(os.path.expanduser(text)))
    for library in inventory.libraries:
        if real in (library.path, library.steamapps):
            return library.disk
    for disk in inventory.disks:
        if real == Path(disk.label):
            return disk
    choices = ", ".join(f"{d.number} ({d.label})" for d in inventory.disks)
    raise SteamTetrisError(f"Platte {text!r} nicht gefunden. Vorhanden: {choices}")


def show_progress(done: int, total: int) -> None:
    if sys.stdout.isatty():
        percent = 100 * done // total if total else 100
        print(f"\r    {percent:3d} %  {gb(done)} von {gb(total)}   ", end="", flush=True)


def parse_numbers(text: str, limit: int) -> list[int] | None:
    """"1,3-5" -> [1, 3, 4, 5]; None if invalid."""
    result: list[int] = []
    for piece in text.replace(",", " ").split():
        first, _, last = piece.partition("-")
        if not first.isdecimal() or not (last or first).isdecimal():
            return None
        low, high = int(first), int(last or first)
        if not 1 <= low <= high <= limit:
            return None
        result += range(low, high + 1)
    return list(dict.fromkeys(result))


def require_no_journal(journal: Journal) -> None:
    if journal.exists():
        raise SteamTetrisError("Ein früheres Verschieben wurde unterbrochen. "
                               "Bitte zuerst „steam-tetris recover“ ausführen.")


def apply_plan(plan: Plan, config: Config, steam: Steam, journal: Journal) -> int:
    with journal.lock():
        require_no_journal(journal)
        print()
        if not confirm("Jetzt verschieben? Steam wird dafür beendet."):
            print("Abgebrochen, nichts verändert.")
            return 1
        mover = Mover(config, journal, steam.is_running, show_progress)
        was_running = steam.is_running()
        try:
            if was_running:
                print("Steam wird beendet …")
            steam.shutdown()
            for number, move in enumerate(plan.moves, 1):
                print(f"[{number}/{len(plan.moves)}] {report.clean(move.game.name)} "
                      f"→ {report.clean(str(move.target.path))}")
                mover.move(move)
                print(("\r" if sys.stdout.isatty() else "") + "    fertig" + " " * 30)
        finally:
            restart(steam, journal, was_running)
    print("Alle Spiele sind verschoben.")
    return 0


def restart(steam: Steam, journal: Journal, was_running: bool) -> None:
    unsafe = False
    if journal.exists():
        try:
            unsafe = journal.read().phase != CLEAN
        except SteamTetrisError:
            unsafe = True
    if unsafe:
        print("\nEin Verschieben ist noch offen. Bitte Steam NICHT starten, sondern zuerst "
              "„steam-tetris recover“ ausführen.", file=sys.stderr)
    elif was_running and not steam.is_running():
        print("Steam wird gestartet …")
        steam.start()


def show_plan(plan: Plan, inventory: Inventory, args, config: Config) -> int:
    print(report.moves(plan, inventory))
    extra = report.skipped(plan)
    if extra:
        print(extra)
    if args.apply:
        return apply_plan(plan, config, Steam(inventory.steam_root, config), Journal())
    print("\nNur ein Vorschlag, nichts wurde verändert. Ausführen mit --apply.")
    return 0


def run_plan(args, config: Config, inventory: Inventory) -> int:
    disk = find_disk(inventory, args.disk) if args.disk else None
    plan = Planner(inventory, config).make_space(args.size, disk)
    if plan.missing:
        where = f"Auf Platte {plan.disk.number}" if plan.disk else "Auf keiner Platte"
        print(f"{gb(args.size)} lassen sich durch Verschieben nicht freimachen.")
        print(f"{where} wären höchstens etwa {gb(plan.possible)} nutzbar, es fehlen {gb(plan.missing)}.")
        print("Tipp: „steam-tetris cleanup“ zeigt Spiele, die du lange nicht gespielt hast.")
        extra = report.skipped(plan)
        if extra:
            print(extra)
        return 1
    if not plan.moves:
        print(f"Platte {plan.disk.number} ({report.clean(plan.disk.label)}) hat schon genug Platz: "
              f"{gb(plan.disk.room)} nutzbar, der Puffer ist schon abgezogen.")
        return 0
    print(f"Ziel: {gb(args.size)} nutzbar auf Platte {plan.disk.number} ({report.clean(plan.disk.label)})\n")
    return show_plan(plan, inventory, args, config)


def run_optimize(args, config: Config, inventory: Inventory) -> int:
    plan = Planner(inventory, config).optimize()
    if not plan.moves:
        print("Umräumen lohnt sich gerade nicht.")
        extra = report.skipped(plan)
        if extra:
            print(extra)
        return 0
    print(f"Ziel: möglichst viel freier Platz auf Platte {plan.disk.number} "
          f"({report.clean(plan.disk.label)})\n")
    return show_plan(plan, inventory, args, config)


def run_cleanup(args, config: Config, inventory: Inventory) -> int:
    days = config.cleanup_days if args.days is None else args.days
    old, unknown = stale_games(inventory, days, time.time())
    if old:
        print(f"Seit mehr als {days} Tagen nicht gespielt")
        print(report.game_list(old))
        print(f"\n  Zusammen: {gb(sum(g.size_on_disk for g in old))}")
    else:
        print(f"Kein Spiel wurde länger als {days} Tage nicht gespielt.")
    if unknown:
        print("\nNie gespielt oder unbekannt")
        print(report.game_list(unknown, len(old) + 1))
        print(f"\n  Zusammen: {gb(sum(g.size_on_disk for g in unknown))}")
    rest = orphans(inventory)
    if rest:
        print("\nReste nicht mehr installierter Spiele")
        print(report.leftover_list(rest))
        print("\n  Vorsicht: compatdata kann Spielstände enthalten.")
    games = old + unknown
    if not args.apply:
        if games:
            print("\nNichts wurde verändert. Spiele auswählen und deinstallieren mit --apply.")
        return 0
    if not games:
        return 0
    chosen = parse_numbers(ask("\nWelche deinstallieren? (z. B. 1,3-5, leer = keine) "), len(games))
    if chosen is None:
        raise SteamTetrisError("Ungültige Auswahl, nichts verändert.")
    if not chosen:
        print("Nichts verändert.")
        return 0
    selected = [games[number - 1] for number in chosen]
    print(", ".join(report.clean(g.name) for g in selected))
    if not confirm(f"{report.count(len(selected), 'Spiel', 'Spiele')} über Steam deinstallieren?"):
        print("Abgebrochen, nichts verändert.")
        return 1
    steam = Steam(inventory.steam_root, config)
    failed = 0
    journal = Journal()
    with journal.lock():
        require_no_journal(journal)
        for game in selected:
            name = report.clean(game.name)
            print(f"{name}: bitte im Steam-Fenster bestätigen …")
            if not steam.uninstall(game.appid, game.manifest):
                print(f"{name}: nicht deinstalliert (Zeit abgelaufen).")
                failed += 1
                continue
            print(f"{name}: deinstalliert.")
            offer_leftovers(game)
    return 1 if failed else 0


def offer_leftovers(game) -> None:
    for item in leftovers_of(game.library, game.appid):
        print(f"  Übrig: {report.clean(str(item.path))} ({gb(item.size)})")
        if item.kind == "compatdata":
            print("  Achtung: Der Ordner kann Spielstände enthalten, die sonst nirgends liegen!")
            agreed = ask("  Zum endgültigen Löschen „löschen“ eintippen (Enter = behalten): ").lower() == "löschen"
        else:
            agreed = confirm("  Diesen Cache löschen?")
        # Reinstalled in the meantime? Then it is in use again.
        if agreed and not game.manifest.exists() and not item.path.is_symlink():
            try:
                remove_tree(item.path)
                print("  Gelöscht.")
            except OSError as error:
                print(f"  Nicht vollständig gelöscht: {error}", file=sys.stderr)
        else:
            print("  Behalten.")


def run_recover(args, config: Config) -> int:
    journal = Journal()
    with journal.lock():
        if not journal.exists():
            print("Es ist nichts offen.")
            return 0
        if args.abandon:
            print(f"Das Protokoll {journal.path} wird verworfen. Alle Dateien bleiben liegen, "
                  "evtl. doppelt auf beiden Platten.")
            if not confirm("Wirklich verwerfen?"):
                return 1
            journal.clear()
            print("Verworfen.")
            return 0
        entry = journal.read()
        print(f"Unterbrochen: {report.clean(entry.name)}\n  von  {entry.source}\n  nach {entry.target}")
        if not confirm("Jetzt aufräumen? Steam wird dafür beendet."):
            print("Abgebrochen, nichts verändert.")
            return 1
        steam = Steam(find_steam(config), config)
        was_running = steam.is_running()
        try:
            steam.shutdown()
            outcome = Mover(config, journal, steam.is_running).recover()
        finally:
            restart(steam, journal, was_running)
        print(f"{report.clean(entry.name)}: " + (
            "fertig verschoben." if outcome == FORWARD else "liegt wieder vollständig am alten Platz."))
    return 0


def interrupt(*_) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupt)
    try:
        config = load_config(args.config or config_path(), required=args.config is not None)
        if args.command == "recover":
            return run_recover(args, config)
        inventory = scan(config, default_disks())
        text = report.notes(inventory)
        if text:
            print(text, file=sys.stderr)
        if args.command == "status":
            print(report.status(inventory))
            if Journal().exists():
                print("\nEin Verschieben ist noch offen: „steam-tetris recover“", file=sys.stderr)
            return 0
        return {"plan": run_plan, "optimize": run_optimize, "cleanup": run_cleanup}[args.command](
            args, config, inventory)
    except SteamTetrisError as error:
        print(f"\nFehler: {error}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1
    except KeyboardInterrupt:
        print("\nAbgebrochen.", file=sys.stderr)
        return 130
    except OSError as error:
        print(f"\nFehler: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
