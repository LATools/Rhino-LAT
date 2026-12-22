#! python 3
# Rhino-LAT start (RLATS-1). Put this ONE file anywhere, and add to Rhino's startup commands
# (Tools > Options > General > "Run these commands every time Rhino starts"):
#     _-RunPythonScript "<path to this file>"
# First run downloads the tools from GitHub into %APPDATA%\Rhino-LAT; after that it only opens the panel.
# Updates happen only when you press Update in the panel.
import os, io, zipfile, shutil, tempfile, urllib.request
import Rhino

REPO = "LATools/Rhino-LAT"
BRANCH = "main"
ROOT = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Rhino-LAT")
PANEL = os.path.join(ROOT, "loader", "LAT_panel.py")

if not os.path.exists(PANEL):
    Rhino.RhinoApp.WriteLine("Rhino-LAT: first start, downloading tools...")
    try:
        url = "https://codeload.github.com/%s/zip/refs/heads/%s" % (REPO, BRANCH)
        data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Rhino-LAT"}), timeout=30).read()
        tmp = tempfile.mkdtemp(prefix="rhino_lat_")
        zipfile.ZipFile(io.BytesIO(data)).extractall(tmp)
        top = [d for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d))][0]
        shutil.copytree(os.path.join(tmp, top), ROOT, dirs_exist_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
    except Exception as ex:
        Rhino.RhinoApp.WriteLine("Rhino-LAT: download failed: %s" % ex)
if os.path.exists(PANEL):
    Rhino.RhinoApp.RunScript('_-RunPythonScript "%s"' % PANEL, False)
