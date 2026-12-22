#! python 3
# Rhino-LAT Display (LATD-1): small window to change how the model looks in the active viewport.
# Shaded <-> Concept switch; Concept: silhouettes / creases on-off; Shaded: mesh wires on-off; a gear opens
# Rhino Options at that display mode. Stays open until its X is clicked. Running it again brings it to the front.
# Settings belong to the display mode (every viewport using it, kept after restart), like Rhino's own Options.
import os, re, json, html
import Rhino, System
import scriptcontext as sc
import Eto.Forms as ef, Eto.Drawing as ed

VERSION = "LATD-1"
KEY = "rhino_lat_display"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DM = Rhino.Display.DisplayModeDescription
SIL_BIT = 4                  # silhouettes in 'TechnicalMask' of the display mode ini (found by probe 2026-12-20)
MODES = {"shaded": "Shaded", "concept": "Concept"}

def say(msg):
    Rhino.RhinoApp.WriteLine("LAT display: " + msg)

def find_mode(english):
    for m in DM.GetDisplayModes():
        if m.EnglishName == english: return m
    return None

def active_vp():
    v = sc.doc.Views.ActiveView if sc.doc else None
    return (v, v.ActiveViewport) if v else (None, None)

# ---- silhouettes / creases: Rhino 9 properties, with the ini file as fallback for silhouettes ----
SIL_NAMES = ("ShowSilhouettes", "ShowSilhouttes")   # the API page spells it ShowSilhouttes

def get_prop(attrs, names):
    for n in names:
        if hasattr(attrs, n): return n, bool(getattr(attrs, n))
    return None, None

def sil_ini(m, toggle=False):
    f = os.path.join(os.environ.get("TEMP", "."), "lat_display.ini")
    DM.ExportToFile(m, f)
    t = open(f, encoding="utf-8-sig").read()
    cur = re.search(r"(?m)^TechnicalMask=(\d+)", t)
    if not cur: return None
    val = int(cur.group(1))
    if toggle:
        val ^= SIL_BIT
        t = re.sub(r"(?m)^TechnicalMask=.*$", "TechnicalMask=%d" % val, t)
        open(f, "w", encoding="utf-8-sig").write(t)
        DM.ImportFromFile(f)
    return bool(val & SIL_BIT)

def state():
    v, vp = active_vp()
    if vp is None: return {"mode": "none"}
    m = DM.GetDisplayMode(vp.DisplayMode.Id)
    s = {"mode": "other", "name": m.LocalName}
    for k, eng in MODES.items():
        if m.EnglishName == eng: s["mode"] = k
    a = m.DisplayAttributes
    if s["mode"] == "concept":
        n, val = get_prop(a, SIL_NAMES)
        s["sil"] = val if n else sil_ini(m)
        n, val = get_prop(a, ("ShowCreases",))
        s["crease"] = val
    elif s["mode"] == "shaded":
        s["wires"] = bool(a.MeshSpecificAttributes.ShowMeshWires)
    return s

def commit(m):
    DM.UpdateDisplayMode(m)
    v, vp = active_vp()
    if vp is not None and vp.DisplayMode.Id == m.Id:
        vp.DisplayMode = DM.GetDisplayMode(m.Id)
    sc.doc.Views.Redraw()

def toggle(what):
    v, vp = active_vp()
    if vp is None: return
    m = DM.GetDisplayMode(vp.DisplayMode.Id)
    a = m.DisplayAttributes
    if what == "wires":
        ms = a.MeshSpecificAttributes
        ms.ShowMeshWires = not ms.ShowMeshWires
        commit(m)
    elif what == "sil":
        n, val = get_prop(a, SIL_NAMES)
        if n:
            setattr(a, n, not val); commit(m)
        elif sil_ini(m, toggle=True) is None:
            say("this display mode has no silhouette setting"); return
        else:
            sc.doc.Views.Redraw()
    elif what == "crease":
        n, val = get_prop(a, ("ShowCreases",))
        if not n: say("this Rhino has no crease setting for scripts"); return
        setattr(a, n, not val); commit(m)

def set_mode(key):
    v, vp = active_vp()
    m = find_mode(MODES.get(key, ""))
    if vp is None or m is None:
        say("display mode '%s' not found" % MODES.get(key, key)); return
    vp.DisplayMode = m
    v.Redraw()

def open_options():
    v, vp = active_vp()
    name = DM.GetDisplayMode(vp.DisplayMode.Id).EnglishName if vp else "Shaded"
    # OptionsPage opens Rhino Options at a page; a display mode's own page is tried by its name (unverified)
    Rhino.RhinoApp.RunScript('!_-OptionsPage "%s"' % name, False)

PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html,body{margin:0;background:#f3f3f1;color:#333;font:12px "Segoe UI",sans-serif;user-select:none;overflow:hidden}
#w{padding:8px;display:flex;flex-direction:column;gap:8px}
.seg{display:flex;border:1px solid #c9ccc4;border-radius:6px;overflow:hidden}
.seg div{flex:1;text-align:center;padding:6px 0;cursor:pointer}
.seg div.on{background:#5d7a4e;color:#fff}
.row{display:flex;align-items:center;gap:6px}
.t{flex:1;display:flex;align-items:center;justify-content:space-between;padding:5px 8px;border-radius:6px;background:#e7e9e2;cursor:pointer}
.t:hover{background:#dde2d6}
.sw{width:26px;height:14px;border-radius:7px;background:#b8bbb3;position:relative;flex:none}
.sw::after{content:"";position:absolute;top:2px;left:2px;width:10px;height:10px;border-radius:5px;background:#fff;transition:left .1s}
.t.on .sw{background:#5d7a4e}.t.on .sw::after{left:14px}
.t.na{opacity:.45;cursor:default}
.g{width:26px;height:26px;border-radius:6px;display:flex;align-items:center;justify-content:center;cursor:pointer;font-size:15px;color:#555}
.g:hover{background:#e2e6dc}
#opts{display:flex;flex-direction:column;gap:5px}
#note{color:#888;font-size:11px}
#ver{color:#aaa;font-size:9px;text-align:right}
</style></head><body><div id="w">
<div class="seg"><div id="m_shaded" onclick="send('mode','shaded')">Shaded</div><div id="m_concept" onclick="send('mode','concept')">Concept</div></div>
<div id="opts"></div><div id="note"></div><div id="ver">__VER__</div></div>
<script>
function send(c,a){location.href='latmsg://'+c+'/'+encodeURIComponent(a||'');}
function tog(id,label,v){var na=(v===null||v===undefined);return '<div class="t'+(v?' on':'')+(na?' na':'')+'" '+(na?'title="Not available in this Rhino"':'onclick="send(\'toggle\',\''+id+'\')"')+'><span>'+label+'</span><span class="sw"></span></div>';}
var gear='<div class="g" title="Open Rhino Options for this display mode" onclick="send(\'options\')">&#9881;</div>';
var LAT={set:function(s){
 document.getElementById('m_shaded').className=s.mode=='shaded'?'on':'';
 document.getElementById('m_concept').className=s.mode=='concept'?'on':'';
 var o='',n='';
 if(s.mode=='concept'){o='<div class="row">'+tog('sil','Silhouettes',s.sil)+'</div><div class="row">'+tog('crease','Creases',s.crease)+gear+'</div>';}
 else if(s.mode=='shaded'){o='<div class="row">'+tog('wires','Mesh wires',s.wires)+gear+'</div>';}
 else if(s.mode=='other'){n='Viewport is in '+s.name+'.';}
 document.getElementById('opts').innerHTML=o;document.getElementById('note').textContent=n;}};
</script></body></html>"""

class Window:
    def __init__(self):
        f = ef.Form()
        f.Title = "LAT display"
        f.WindowStyle = ef.WindowStyle.Utility
        f.Resizable = True
        f.Minimizable = False
        f.Maximizable = False
        f.ShowInTaskbar = False
        f.Owner = Rhino.UI.RhinoEtoApp.MainWindow
        f.ClientSize = ed.Size(190, 150)
        f.MinimumSize = ed.Size(150, 110)
        self.wv = ef.WebView()
        self.wv.DocumentLoading += self.on_nav
        self.wv.DocumentLoaded += self.on_loaded
        f.Content = self.wv
        f.Closed += self.on_closed
        self.form = f
        self.loaded = False
        self.last = None
        os.makedirs(os.path.join(ROOT, "cache"), exist_ok=True)
        page = os.path.join(ROOT, "cache", "display_built.html")
        with open(page, "w", encoding="utf-8") as fh: fh.write(PAGE.replace("__VER__", VERSION))
        self.wv.Url = System.Uri(page)
        # keep the switches in step with changes made elsewhere (other viewport, Rhino Options, ...)
        self.timer = ef.UITimer()
        self.timer.Interval = 0.5
        self.timer.Elapsed += self.tick
        self.timer.Start()

    def on_loaded(self, s, e):
        self.loaded = True; self.last = None

    def tick(self, s, e):
        if not self.loaded: return
        try:
            st = json.dumps(state())
        except Exception as ex:
            st = json.dumps({"mode": "none"})
        if st != self.last:
            self.last = st
            try: self.wv.ExecuteScript("LAT.set(%s)" % st)
            except Exception: pass

    def on_nav(self, s, e):
        u = str(e.Uri)
        if not u.startswith("latmsg:"): return
        e.Cancel = True
        parts = u.split("://", 1)[1].strip("/").split("/", 1)
        cmd = parts[0]; arg = System.Uri.UnescapeDataString(parts[1]) if len(parts) > 1 else ""
        Rhino.RhinoApp.InvokeOnUiThread(System.Action(lambda: self.handle(cmd, arg)))

    def handle(self, cmd, arg):
        try:
            if cmd == "mode": set_mode(arg)
            elif cmd == "toggle": toggle(arg)
            elif cmd == "options": open_options()
            self.last = None; self.tick(None, None)
        except Exception as ex:
            say("%s failed: %s" % (cmd, ex))

    def on_closed(self, s, e):
        try: self.timer.Stop()
        except Exception: pass
        sc.sticky.pop(KEY, None)

def main():
    w = sc.sticky.get(KEY)
    if w is not None:
        try:
            w.form.BringToFront(); return
        except Exception:
            sc.sticky.pop(KEY, None)
    w = Window()
    sc.sticky[KEY] = w
    w.form.Show()

main()
