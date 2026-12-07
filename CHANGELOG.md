# Changelog

## 0.1.1 – 2026-12-07

- Fix: a library on a disk that is mounted twice was counted twice, and its games could not be moved

## 0.1.0 – 2026-12-07

First release.

- `status`: show disks, libraries and games
- `plan`: find the cheapest moves that free a given amount of space
- `optimize`: gather free space on one disk
- `cleanup`: find games not played for a long time and uninstall them through Steam
- `recover`: finish or undo an interrupted move
- Moves include Proton prefixes (save games) and Workshop content
