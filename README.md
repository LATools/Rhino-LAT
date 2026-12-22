# Rhino-LAT

Landscape architecture tools for Rhino 9 (Python scripts), with a small floating tool panel and one-click update.

## Install (once per PC)
1. Download `LAT_start.py` from this repo and save it anywhere.
2. In Rhino: Tools > Options > General > "Run these commands every time Rhino starts", add:
   `_-RunPythonScript "C:\path\to\LAT_start.py"`
3. Restart Rhino. The first start downloads the tools to `%APPDATA%\Rhino-LAT` and opens the LAT panel.

Type `lat` to bring the panel back. Each tool also gets an alias (see `tools.json`).
Press the update button in the panel to download the newest version of everything.

## Tools
- **Import & clean**: opens a bar with **Clean** (`meshclean`: cleans imported meshes, also inside blocks) and **Naked edges** (`latnaked`: toggles visible naked edges on selected meshes/blocks via the "LAT massing" display mode).
- **Ortho fix** (`orthofix`): pins an imported orthophoto to world X/Y, so the terrain can be edited and cleaned without moving the image.
- **Display** (`latdisplay`): window to switch Shaded / Concept and toggle silhouettes, creases and mesh wires; stays open until closed.
- **Plant scatter** (`scatter`): places random copies of selected plant blocks with random rotation and size.

## Adding a tool
Put the script in `tools/`, an SVG icon in `icons/`, and add an entry to `tools.json`.

