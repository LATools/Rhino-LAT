#! python 3
# Rhino-LAT panel (RLATP-3): floating tool bar for the Rhino-LAT tools, update from GitHub, aliases.
# Started by LAT_start.py (or Tools > Script > Run on this file). Runs from the folder it lives in.
import os, json, io, shutil, zipfile, tempfile, urllib.request, html, threading
import Rhino, System
import scriptcontext as sc
import Eto.Forms as ef, Eto.Drawing as ed

PANEL_VERSION = "RLATP-3"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = "rhino_lat_panel"
PLACE = os.path.join(ROOT, "cache", "panel_window.json")   # position/size, kept across updates and restarts

def say(msg):
    Rhino.RhinoApp.WriteLine("Rhino-LAT: " + msg)

def read_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)

def run_macro(path):
    return '_-RunPythonScript "%s"' % path

def set_aliases(tools):
    al = Rhino.ApplicationSettings.CommandAliasList
    n = 0
    for t in tools:
        a = t.get("alias")
        if not a: continue
        macro = run_macro(os.path.join(ROOT, t["file"]))
        old = al.GetMacro(a) if al.IsAlias(a) else None
        if old == macro: continue
        if old and "Rhino-LAT" not in old and "RunPythonScript" not in old:
            say("alias '%s' already used for something else, left alone" % a); continue
        if old: al.Delete(a)
        al.Add(a, macro); n += 1
    lat = run_macro(os.path.abspath(__file__))
    if not al.IsAlias("lat") or al.GetMacro("lat") != lat:
        if al.IsAlias("lat"): al.Delete("lat")
        al.Add("lat", lat); n += 1
    return n

def build_html():
    cfg = read_json(os.path.join(ROOT, "tools.json"))
    def icon(p):
        try:
            with open(os.path.join(ROOT, p), encoding="utf-8") as f: return f.read()
        except Exception: return "<b>?</b>"
    btns = []
    for t in cfg["tools"]:
        title = html.escape(t["name"] + ("  (" + t["alias"] + ")" if t.get("alias") else "") + "\n" + t.get("tip", ""), quote=True)
        btns.append('<div class="b" title="%s" onclick="send(\'run\',\'%s\')">%s</div>' % (title, t["id"], icon(t["icon"])))
    with open(os.path.join(ROOT, "loader", "panel.html"), encoding="utf-8") as f: page = f.read()
    page = page.replace("__BUTTONS__", "".join(btns)).replace("__UPDATE_ICON__", icon("icons/update.svg"))
    page = page.replace("__VERSION__", html.escape(cfg.get("version", "")))
    os.makedirs(os.path.join(ROOT, "cache"), exist_ok=True)
    out = os.path.join(ROOT, "cache", "panel_built.html")
    with open(out, "w", encoding="utf-8") as f: f.write(page)
    return out, cfg

def download_update():
    cfg = read_json(os.path.join(ROOT, "loader", "config.json"))
    url = "https://codeload.github.com/%s/zip/refs/heads/%s" % (cfg["repo"], cfg.get("branch", "main"))
    data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Rhino-LAT"}), timeout=30).read()
    z = zipfile.ZipFile(io.BytesIO(data))
    tmp = tempfile.mkdtemp(prefix="rhino_lat_")
    z.extractall(tmp)
    top = [d for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d))][0]
    src = os.path.join(tmp, top)
    if not os.path.exists(os.path.join(src, "tools.json")):
        raise Exception("downloaded files look wrong (no tools.json)")
    shutil.copytree(src, ROOT, dirs_exist_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)
    return read_json(os.path.join(ROOT, "tools.json")).get("version", "?")

class Panel:
    # a plain wrapper (no .NET subclass), so the script can be run again in the same Rhino session
    def __init__(self):
        f = ef.Form()
        f.Title = "LAT"
        f.WindowStyle = ef.WindowStyle.Utility   # small title bar, can be made one button wide
        f.MinimumSize = ed.Size(44, 120)
        f.Resizable = True
        f.Minimizable = False
        f.Maximizable = False
        f.ShowInTaskbar = False
        f.Owner = Rhino.UI.RhinoEtoApp.MainWindow
        f.ClientSize = ed.Size(52, 360)
        self.wv = ef.WebView()
        self.wv.DocumentLoading += self.on_nav
        f.Content = self.wv
        f.Closed += self.on_closed
        self.form = f
        self.restore_place()
        f.LocationChanged += self.save_place
        f.SizeChanged += self.save_place
        self.reload()

    def restore_place(self):
        try:
            p = read_json(PLACE)
            x, y, w, h = int(p["x"]), int(p["y"]), int(p["w"]), int(p["h"])
        except Exception:
            return
        # only if the title bar is still on a screen (monitor setups change)
        on = any(s.WorkingArea.Contains(ed.PointF(x + 20, y + 10)) for s in ef.Screen.Screens)
        if not on: return
        self.form.ClientSize = ed.Size(max(w, 44), max(h, 120))
        self.form.Location = ed.Point(x, y)

    def save_place(self, s=None, e=None):
        try:
            f = self.form
            if f.WindowState != ef.WindowState.Normal: return
            os.makedirs(os.path.dirname(PLACE), exist_ok=True)
            with open(PLACE, "w", encoding="utf-8") as fh:
                json.dump({"x": f.Location.X, "y": f.Location.Y, "w": f.ClientSize.Width, "h": f.ClientSize.Height}, fh)
        except Exception:
            pass

    def reload(self):
        page, self.cfg = build_html()
        self.tools = {t["id"]: t for t in self.cfg["tools"]}
        self.wv.Url = System.Uri(page)

    def on_nav(self, s, e):
        u = str(e.Uri)
        if not u.startswith("latmsg:"): return
        e.Cancel = True
        parts = u.split("://", 1)[1].strip("/").split("/", 1)
        cmd = parts[0]; arg = System.Uri.UnescapeDataString(parts[1]) if len(parts) > 1 else ""
        # run after the navigation event has finished
        Rhino.RhinoApp.InvokeOnUiThread(System.Action(lambda: self.handle(cmd, arg)))

    def handle(self, cmd, arg):
        try:
            if cmd == "run":
                t = self.tools.get(arg)
                if t: Rhino.RhinoApp.RunScript(run_macro(os.path.join(ROOT, t["file"])), False)
            elif cmd == "update":
                self.update()
        except Exception as ex:
            say("%s failed: %s" % (cmd, ex))

    def update(self):
        say("updating from GitHub...")
        def work():
            try:
                v = download_update(); res = (True, v)
            except Exception as ex:
                res = (False, str(ex))
            Rhino.RhinoApp.InvokeOnUiThread(System.Action(lambda: self.update_done(*res)))
        threading.Thread(target=work, daemon=True).start()

    def update_done(self, ok, info):
        if not ok:
            say("update failed: %s" % info)
            try: self.wv.ExecuteScript("LAT.done(false, %s)" % json.dumps("Update failed: " + info))
            except Exception: pass
            return
        say("updated to %s, restarting the panel" % info)
        me = os.path.abspath(__file__)
        self.save_place()
        self.form.Close()
        Rhino.RhinoApp.RunScript(run_macro(me), False)

    def on_closed(self, s, e):
        sc.sticky.pop(KEY, None)

def main():
    p = sc.sticky.get(KEY)
    if p is not None:
        try:
            p.form.BringToFront(); return
        except Exception:
            sc.sticky.pop(KEY, None)
    try:
        cfg = read_json(os.path.join(ROOT, "tools.json"))
        n = set_aliases(cfg["tools"])
        if n: say("%d alias(es) set: %s" % (n, ", ".join(["lat"] + [t["alias"] for t in cfg["tools"] if t.get("alias")])))
    except Exception as ex:
        say("aliases not set: %s" % ex)
    p = Panel()
    sc.sticky[KEY] = p
    p.form.Show()

main()
