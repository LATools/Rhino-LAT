#! python 3
# Rhino-LAT Display (LATD-3): small window to change how the model looks in the active viewport.
# Shaded <-> Concept switch; Concept: silhouettes / creases on-off; Shaded: mesh wires on-off; a gear opens
# Rhino Options at that display mode. Stays open until its X is clicked. Running it again brings it to the front.
# LATD-3: explicit window size (LATD-2's auto size collapsed the window). LATD-2: native Rhino-style icon buttons (LATD-1 used a web page; clicks there only applied after closing).
# Settings belong to the display mode (every viewport using it, kept after restart), like Rhino's own Options.
import os, re
import Rhino, System
import scriptcontext as sc
import Eto.Forms as ef, Eto.Drawing as ed

VERSION = "LATD-3"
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
    d = Rhino.RhinoDoc.ActiveDoc
    v = d.Views.ActiveView if d else None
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
    Rhino.RhinoDoc.ActiveDoc.Views.Redraw()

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
            Rhino.RhinoDoc.ActiveDoc.Views.Redraw()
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

# ---- icons, drawn in code (20 px), colours match the panel icon ----
C = lambda h: ed.Color.FromArgb(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
YEL, RED, BLU, INK, PALE = C("f2c14e"), C("e07a5f"), C("4f9dd6"), C("3a3a3a"), C("c8cac4")
P = lambda *xy: [ed.PointF(xy[i], xy[i + 1]) for i in range(0, len(xy), 2)]
TOP, LEFT, RIGHT = P(10, 2, 17, 6, 10, 10, 3, 6), P(3, 6, 10, 10, 10, 18, 3, 14), P(17, 6, 10, 10, 10, 18, 17, 14)
OUTLINE = P(10, 2, 17, 6, 17, 14, 10, 18, 3, 14, 3, 6)
INNER = [P(3, 6, 10, 10), P(17, 6, 10, 10), P(10, 10, 10, 18)]

def icon(draw):
    b = ed.Bitmap(20, 20, ed.PixelFormat.Format32bppRgba)
    g = ed.Graphics(b)
    g.AntiAlias = True
    draw(g)
    g.Dispose()
    return b

def poly(g, pts, fill=None, line=None, w=1.0):
    if fill is not None: g.FillPolygon(fill, pts)
    if line is not None: g.DrawPolygon(ed.Pen(line, w), pts)

def lines(g, segs, col, w):
    pen = ed.Pen(col, w)
    for s in segs: g.DrawLine(pen, s[0], s[1])

def d_shaded(g):
    poly(g, TOP, YEL, INK); poly(g, LEFT, RED, INK); poly(g, RIGHT, BLU, INK)
def d_concept(g):
    poly(g, OUTLINE, ed.Colors.White, INK, 1.4); lines(g, INNER, INK, 1.0)
def d_sil(g):
    poly(g, OUTLINE, ed.Colors.White); lines(g, INNER, PALE, 1.0); poly(g, OUTLINE, None, INK, 2.2)
def d_crease(g):
    poly(g, OUTLINE, ed.Colors.White, PALE, 1.0); lines(g, INNER, INK, 2.2)
def d_wires(g):
    g.FillRectangle(ed.Colors.White, 2, 2, 16, 16)
    pen = ed.Pen(BLU, 1.0)
    for i in (2, 7.3, 12.6, 18):
        g.DrawLine(pen, 2, i, 18, i); g.DrawLine(pen, i, 2, i, 18)
    for a, b in ((2, 7.3), (7.3, 12.6), (12.6, 18)):
        for c, d in ((2, 7.3), (7.3, 12.6), (12.6, 18)): g.DrawLine(pen, a, d, b, c)
def d_gear(g):
    import math
    pts = []
    for i in range(32):
        a = i * math.pi / 16; r = 8.5 if (i // 2) % 2 == 0 else 6.2
        pts.append(ed.PointF(10 + r * math.cos(a), 10 + r * math.sin(a)))
    poly(g, pts, C("8a8d86"), INK, 1.0)
    g.FillEllipse(ed.Colors.White, 7, 7, 6, 6)

ON_BG = C("cfe0c3")

class Window:
    def __init__(self):
        f = ef.Form()
        f.Title = "LAT display"
        f.WindowStyle = ef.WindowStyle.Utility
        f.Resizable = False
        f.Minimizable = False
        f.Maximizable = False
        f.ShowInTaskbar = False
        f.Owner = Rhino.UI.RhinoEtoApp.MainWindow
        self.form = f
        self.b = {}
        def btn(key, draw, tip, action):
            b = ef.Button()
            b.Image = icon(draw); b.ToolTip = tip
            b.Size = ed.Size(28, 28); b.MinimumSize = ed.Size(28, 28)
            b.Click += lambda s, e: self.do(action)
            self.b[key] = b
            return b
        row = ef.StackLayout()
        row.Orientation = ef.Orientation.Horizontal
        row.Spacing = 2; row.Padding = ed.Padding(3)
        for b in (btn("shaded", d_shaded, "Shaded", lambda: set_mode("shaded")),
                  btn("concept", d_concept, "Concept", lambda: set_mode("concept"))):
            row.Items.Add(ef.StackLayoutItem(b))
        gap = ef.Panel(); gap.Size = ed.Size(6, 1); row.Items.Add(ef.StackLayoutItem(gap))
        for b in (btn("sil", d_sil, "Silhouettes on/off", lambda: toggle("sil")),
                  btn("crease", d_crease, "Creases on/off", lambda: toggle("crease")),
                  btn("wires", d_wires, "Mesh wires on/off", lambda: toggle("wires")),
                  btn("options", d_gear, "Rhino Options for this display mode", open_options)):
            row.Items.Add(ef.StackLayoutItem(b))
        f.Content = row
        f.Closed += self.on_closed
        self.default_bg = self.b["shaded"].BackgroundColor
        self.last = None
        self.mode = None
        self.refresh()
        # keep the buttons in step with changes made elsewhere (other viewport, Rhino Options, ...)
        self.timer = ef.UITimer()
        self.timer.Interval = 0.5
        self.timer.Elapsed += lambda s, e: self.refresh()
        self.timer.Start()

    def do(self, action):
        try:
            action()
        except Exception as ex:
            say("failed: %s" % ex)
        self.last = None
        self.refresh()

    def refresh(self):
        try:
            s = state()
        except Exception:
            s = {"mode": "none"}
        key = repr(sorted(s.items()))
        if key == self.last: return
        self.last = key
        m = s.get("mode")
        def mark(k, on, visible=True, enabled=True):
            b = self.b[k]
            b.Visible = visible; b.Enabled = enabled
            b.BackgroundColor = ON_BG if on else self.default_bg
        mark("shaded", m == "shaded")
        mark("concept", m == "concept")
        mark("sil", bool(s.get("sil")), m == "concept", s.get("sil") is not None)
        mark("crease", bool(s.get("crease")), m == "concept", s.get("crease") is not None)
        mark("wires", bool(s.get("wires")), m == "shaded")
        mark("options", False, m in ("shaded", "concept"))
        if m != self.mode:      # buttons shown/hidden: let the window shrink or grow to fit
            self.mode = m
            n = sum(1 for b in self.b.values() if b.Visible)
            # explicit size: 28 px buttons, 2 px spacing, 3 px padding, 6 px gap (+2 spacing) after the mode buttons
            self.form.ClientSize = ed.Size(6 + n * 28 + (n - 1) * 2 + (8 if n > 2 else 0), 34)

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
