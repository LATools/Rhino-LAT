# Instructions for AI assistants

This repo holds the code of Rhino-LAT. The project's knowledge library (plans, issues, preferences, changelog)
is in the owner's private repo `LATools/Rhino-LAT-notes`. If you have access, read its KNOWLEDGE.md first and
update it with every change. Never copy notes into this public repo.

- Bump version strings when you change a file: release `RLAT-n` in tools.json, panel `RLATP-n`, start script
  `RLATS-n`, and each tool's own version constant.
- Tools are plain Python 3 scripts for Rhino 9 (`#! python 3`), one undo record per change.
