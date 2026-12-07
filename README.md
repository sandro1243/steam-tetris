<p align="center">
  <img src="assets/icon.svg" width="140" alt="">
</p>

<h1 align="center">Steam Tetris</h1>

<p align="center">
  Räumt deine Steam-Spiele so auf mehrere Platten um, dass der freie Platz am Stück liegt.
</p>

<p align="center">
  <a href="https://github.com/sandro1243/steam-tetris/releases/latest"><b>Herunterladen</b></a>
</p>

Auf jeder Platte ist noch ein bisschen frei, aber das neue Spiel passt auf keine? Steam Tetris rechnet aus, welche Spiele wohin müssen, und verschiebt sie auf Wunsch.

```console
$ steam-tetris plan 60
Ziel: 60,0 GB nutzbar auf Platte 3 (/mnt/hdd)

Plan: 2 Verschiebungen, 44,5 GB zu kopieren
      Spiel          Größe  Weg
  ──  ───────────  ───────  ────────────
  1.  Sternenfarm  11,5 GB  Platte 1 → 2
  2.  Waldläufer   33,0 GB  Platte 3 → 1

Freier Platz
  Nr  Platte               Vorher  Nachher   Puffer
  ──  ──────────────────  ───────  ───────  ───────
   1  /var/home (System)  62,0 GB  40,5 GB  40,0 GB
   2  /mnt/ssd            48,0 GB  36,5 GB  20,0 GB
   3  /mnt/hdd            55,0 GB  88,0 GB  20,0 GB

Nur ein Vorschlag, nichts wurde verändert. Ausführen mit --apply.
```

## Befehle

| Befehl | Was er macht |
|---|---|
| `steam-tetris status` | zeigt Platten, Spiele und freien Platz |
| `steam-tetris plan 60` | plant, wie 60 GB frei werden |
| `steam-tetris plan 60 --disk 2` | dasselbe für eine bestimmte Platte |
| `steam-tetris optimize` | sammelt den freien Platz auf einer Platte |
| `steam-tetris cleanup` | listet Spiele, die du seit 90 Tagen nicht gespielt hast |
| `steam-tetris recover` | räumt nach einem abgebrochenen Verschieben auf |

`plan`, `optimize` und `cleanup` zeigen nur an. Erst mit `--apply` und deiner Bestätigung passiert etwas.

Größen sind wie in Steam gerechnet: 1 GB = 1024³ Bytes.

## Installation

### Linux (z. B. Bazzite)

`steam-tetris-linux` von der [Release-Seite](https://github.com/sandro1243/steam-tetris/releases/latest) laden, dann:

```bash
mkdir -p ~/.local/bin
install -m 755 ~/Downloads/steam-tetris-linux ~/.local/bin/steam-tetris
steam-tetris status
```

Auf Bazzite zum Verschieben bitte den Desktop-Modus nutzen: Der Gaming-Modus startet Steam sofort wieder.

### Windows

`steam-tetris-windows.exe` laden und im Download-Ordner ein Terminal öffnen:

```powershell
.\steam-tetris-windows.exe status
```

Die Datei ist nicht signiert, deshalb kann SmartScreen warnen. Wer das nicht möchte, nimmt die Python-ZIP.

### Mit Python (Linux und Windows)

`steam-tetris-python.zip` laden, entpacken, starten. Nötig ist nur Python ab 3.11, alles andere liegt bei.

```bash
python3 steam-tetris.py status
```

Unter Windows heißt der Befehl `py` statt `python3`.

## Was beim Verschieben passiert

1. Steam wird beendet. Läuft noch ein Spiel, bricht Steam Tetris ab.
2. Das Spiel wird kopiert, samt Workshop-Inhalten und Proton-Daten mit deinen Spielständen.
3. Anzahl und Größe der kopierten Dateien werden geprüft. Erst danach wird das Original gelöscht.
4. Steam startet wieder.

Bricht etwas ab, liegt jedes Spiel trotzdem noch vollständig auf einer der Platten. `steam-tetris recover` bringt den Rest in Ordnung.

Deinstalliert wird nur über Steam selbst. Übrig gebliebene Proton-Daten (`compatdata`) löscht Steam Tetris nur, wenn du es ausdrücklich eintippst.

Nicht verschoben werden Proton und andere Steam-Werkzeuge, unfertige Downloads und Spiele mit ausstehendem Update. Unter Linux bleiben Proton-Spiele außerdem von NTFS- und exFAT-Platten weg.

> **Noch jung:** Getestet ist Steam Tetris bisher nur mit nachgebauten Bibliotheken, nicht mit einem echten Steam. Probier es zuerst mit einem kleinen Spiel aus.

## Konfiguration

Alles ist optional. Die Datei liegt unter `~/.config/steam-tetris/config.toml`, unter Windows in `%APPDATA%\steam-tetris\config.toml`. Das sind die Standardwerte:

```toml
[buffer]               # bleibt auf jeder Platte frei
percent = 10           # Anteil der Plattengröße …
max_gb = 20            # … aber höchstens so viel
system_percent = 15    # dasselbe für die Systemplatte
system_max_gb = 40

[planner]
move_penalty_gb = 5    # eine Verschiebung zählt so viel wie 5 GB Kopieren
exclude_appids = []    # diese Spiele nie verschieben

[optimize]
min_gain_gb = 10       # für weniger Gewinn nicht umräumen
min_gain_percent = 50  # pro kopiertem GB soll mindestens 0,5 GB Platz entstehen

[cleanup]
days = 90

[steam]
path = ""              # leer = automatisch suchen
command = []           # z. B. ["/usr/bin/steam"]
```
