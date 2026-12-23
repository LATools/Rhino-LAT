# LAT Plan for Rhino - the plan window and its messages (LPH-1)
# The SketchUp plan window (LAT_plan.html, unchanged) runs in an Eto WebView. A small script injected at the top of
# the page plays SketchUp's `sketchup` object: every `sketchup.name(args)` call becomes a message to Python, either
# through WebView2's postMessage (fast, any size) or, if that is not available, URL navigations in chunks.
# Python answers like SketchUp's execute_script: LATPLAN.xxx(json).
import os, json, time, base64, traceback
import Rhino, System
import scriptcontext as sc
import Eto.Forms as ef, Eto.Drawing as ed

VERSION = "LPH-5"   # LPH-5: Import modifier lines/surfaces, snapshot
KEY = "rhino_lat_plan_window"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
EXPORT = os.path.join(os.environ.get("USERPROFILE", ""), "Downloads", "LAT Rhino tests", "LAT plan export")
UI_FILE = os.path.join(ROOT, "cache", "latplan_ui.json")

BRIDGE = r"""<script>
(function(){
  var q = [], cur = null, busy = false, seq = 0, CH = 400000;
  var B = window.LATBRIDGE = { mode: 'url', ack: function(){ busy = false; pump(); } };
  function pm(){ return B.mode === 'pm' && window.chrome && window.chrome.webview; }
  function pump(){
    if (busy) return;
    if (!cur){ cur = q.shift(); if (!cur) return; cur.i = 0; }
    var s = cur.s, n = Math.max(1, Math.ceil(s.length / CH));
    var part = s.substr(cur.i * CH, CH), head = cur.id + '/' + cur.i + '/' + n + '/';
    cur.i++; if (cur.i >= n) cur = null;
    busy = true;
    location.href = 'latmsg://m/' + head + encodeURIComponent(part);
  }
  function send(name, args){
    var s = JSON.stringify({ n: name, a: args });
    if (pm()){ window.chrome.webview.postMessage(s); return; }
    if (name === 'autosave' || name === 'lat_ui') q = q.filter(function(m){ return m.name !== name; });  // only the newest matters
    q.push({ id: ++seq, s: s, name: name }); pump();
  }
  window.sketchup = new Proxy({}, { get: function(t, name){ return function(){ send(String(name), Array.prototype.slice.call(arguments)); }; } });
})();
</script>"""

LOG = os.path.join(ROOT, "cache", "latplan_log.txt")

def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception: pass

def say(msg):
    log(msg)
    Rhino.RhinoApp.WriteLine("LAT Plan: " + msg)

def load_ui():
    try:
        with open(UI_FILE, encoding="utf-8") as f: return json.load(f)
    except Exception: return {}

class PlanWindow:
    def __init__(self, R, D=None):
        self.R = R                       # lp_rhino module
        self.D = D                       # lp_drape module (Update terrain)
        self.grade_clean = False
        self.parts = {}; self.last_plan = None; self.ter = None; self.ter_ver = 0; self.mat_ver = 0; self.tz = None
        self.ui = load_ui(); self.loaded = False; self.core = None
        f = ef.Form()
        f.Title = "LAT Plan (Rhino, %s)" % VERSION
        f.ClientSize = ed.Size(1400, 900); f.MinimumSize = ed.Size(800, 500)
        f.Owner = Rhino.UI.RhinoEtoApp.MainWindow
        self.wv = ef.WebView()
        self.wv.DocumentLoading += self.on_nav
        self.wv.DocumentLoaded += self.on_loaded
        f.Content = self.wv
        f.Closed += self.on_closed
        self.form = f
        page = os.path.join(ROOT, "cache", "LAT_plan_rhino.html")
        os.makedirs(os.path.dirname(page), exist_ok=True)
        with open(os.path.join(HERE, "LAT_plan.html"), encoding="utf-8") as fh: html = fh.read()
        html = html.replace("<head>", "<head>\n" + BRIDGE, 1)
        with open(page, "w", encoding="utf-8") as fh: fh.write(html)
        self.wv.Url = System.Uri(page)
        self.t_open = time.time()

    # ------------------------------------------------------------ transport
    def on_loaded(self, s, e):
        if self.loaded: return
        self.loaded = True
        try:
            co = self.wv.ControlObject
            core = getattr(co, "CoreWebView2", None)
            if core is not None:
                core.WebMessageReceived += self.on_pm
                self.core = core
                self.wv.ExecuteScript("LATBRIDGE.mode='pm'")
                say("window messages: postMessage")
        except Exception as ex:
            say("window messages: URL chunks (%s)" % ex)

    def on_pm(self, s, e):
        try: txt = e.TryGetWebMessageAsString()
        except Exception: txt = None
        if txt: Rhino.RhinoApp.InvokeOnUiThread(System.Action(lambda: self.dispatch(txt)))

    def on_nav(self, s, e):
        u = str(e.Uri)
        if not u.startswith("latmsg:"): return
        e.Cancel = True
        try:
            rest = u.split("://m/", 1)[1]
            mid, i, n, data = rest.split("/", 3)
            part = System.Uri.UnescapeDataString(data)
            buf = self.parts.setdefault(mid, [None] * int(n)); buf[int(i)] = part
            done = all(p is not None for p in buf)
            txt = "".join(buf) if done else None
            if done: self.parts.pop(mid, None)
        except Exception as ex:
            say("bad message: %s" % ex); txt = None
        def after():
            if txt: self.dispatch(txt)
            self.js("LATBRIDGE.ack()")
        Rhino.RhinoApp.InvokeOnUiThread(System.Action(after))

    def js(self, code):
        # never Eto's synchronous ExecuteScript: it waits for the page and froze Rhino with big payloads (LPH-2)
        if len(code) > 200: log("-> %s... (%d chars)" % (code[:60], len(code)))
        try:
            core = self.core
            if core is None:
                try: core = self.wv.ControlObject.CoreWebView2
                except Exception: core = None
            if core is not None: core.ExecuteScriptAsync(code); return
            if hasattr(self.wv, "ExecuteScriptAsync"): self.wv.ExecuteScriptAsync(code); return
            self.wv.ExecuteScript(code)
        except Exception as ex:
            say("script to window failed: %s" % ex)

    def call(self, fn, obj):
        self.js("LATPLAN.%s && LATPLAN.%s(%s)" % (fn, fn, json.dumps(obj, separators=(",", ":"))))

    def flash(self, msg):
        self.js("LATPLAN.flash && LATPLAN.flash(%s)" % json.dumps(msg))

    def dispatch(self, txt):
        try:
            m = json.loads(txt); name = m.get("n"); args = m.get("a") or []
        except Exception as ex:
            say("message not readable: %s" % ex); return
        log("<- %s (%d chars)" % (name, len(txt)))
        h = getattr(self, "cb_" + name, None)
        if h is None:
            say("'%s' is not available in the Rhino version yet" % name)
            if name.startswith("lat_") and name not in ("lat_log", "lat_fill_log"): self.flash("Not in the Rhino version yet: " + name)
            if name in ("lat_update", "lat_grade_prep"): self.js("LATPLAN.updateDone && LATPLAN.updateDone()")
            return
        try:
            h(*args)
        except Exception as ex:
            say("%s failed: %s\n%s" % (name, ex, traceback.format_exc()))
            self.flash("%s failed in Rhino: %s" % (name, ex))

    # ------------------------------------------------------------ callbacks (same names as in LAT_plan.rb)
    def cb_ready(self, *a):
        t0 = time.time(); R = self.R
        if R.get("data") is None and os.path.exists(os.path.join(EXPORT, "plan.json")):
            R.import_export_folder(EXPORT)
            say("plan imported from the SketchUp export: %s" % EXPORT)
        raw = R.get("data")
        try: plan = json.loads(raw) if raw else None
        except Exception: plan = None
        log("ready: plan %d chars" % len(raw or ""))
        segs = R.underlay_segs()
        ms = int((time.time() - t0) * 1000)
        log("ready: underlay %d segments in %d ms" % (len(segs) // 4, ms))
        view = R.camera_view() or (self.ui.get("views") or {}).get(self.model_key())
        ters = R.find_terrains()
        self.call("init", {"plan": plan, "underlay": segs, "underlayInner": 0, "view": view, "ui": self.ui.get("ui"), "ms": ms})
        say("init: %d underlay lines in %d ms, terrain: %s, plan %s" % (len(segs) // 4, ms,
            ", ".join("'%s' (layer %s)" % (o.Attributes.Name or "", R.layer_name(o)) for o in ters) or "none found",
            "loaded" if plan else "empty"))

    def model_key(self):
        d = Rhino.RhinoDoc.ActiveDoc
        return d.Path or ("unsaved-%s" % d.RuntimeSerialNumber)

    def cb_autosave(self, js=None, *a):
        self.last_plan = js

    def cb_save(self, js=None, *a):
        self.last_plan = js
        if js: self.R.put("data", js)

    def cb_lat_ui(self, js=None, *a):
        try: d = json.loads(js)
        except Exception: return
        if d.get("ui"): self.ui["ui"] = d["ui"]
        if d.get("view"): self.ui.setdefault("views", {})[self.model_key()] = d["view"]

    def cb_lat_log(self, level="INFO", msg="", *a):
        say("JS %s: %s" % (level, msg))

    def cb_lat_fill_log(self, msg="", js=None, *a):
        say("JS fill: %s" % msg)

    def cb_png_begin(self, *a): pass
    def cb_png_chunk(self, *a): pass
    def cb_png_end(self, *a): pass

    def cb_show3d(self, *a):
        try: Rhino.UI.RhinoEtoApp.MainWindow.BringToFront()
        except Exception: pass

    def cb_lat_terrain(self, js=None, *a):
        try: req = json.loads(js) if js else {}
        except Exception: req = {}
        t0 = time.time()
        if self.ter is None or req.get("force"):
            self.ter = self.R.build_terrain_import(); self.ter_ver += 1; self.ter["ver"] = self.ter_ver
        c = self.ter
        out = {"ver": c["ver"], "grade": self.R.grade_part(c)}
        if req.get("ver") != c["ver"]:
            out.update(v=c["v"], t=c["t"], ranges=c["ranges"], photo=c["photo"], photoTris=c["photo_runs"], note=c["note"])
        self.call("terrain", out)
        say("terrain to window: %d triangles, %d points in %d ms; photo: %s" % (len(c["t"]) // 3, len(c["v"]) // 3, int((time.time() - t0) * 1000), c["note"]))

    def cb_lat_photo_data(self, *a):
        p = self.ter and self.ter.get("photo_path")
        if not p or not os.path.exists(p): return say("photo data: no photo file")
        mime = "image/png" if p.lower().endswith(".png") else "image/jpeg"
        with open(p, "rb") as f: data = base64.b64encode(f.read()).decode()
        self.call("photoData", {"url": "data:%s;base64,%s" % (mime, data)})

    def cb_lat_materials(self, js=None, *a):
        try: req = json.loads(js) if js else {}
        except Exception: req = {}
        if getattr(self, "mats", None) and not req.get("force") and req.get("ver") == self.mats["ver"]:
            return self.call("materials", {"same": True, "ver": self.mats["ver"]})
        t0 = time.time()
        pm = None
        try:
            if self.ter and self.ter.get("photo"):
                for m in Rhino.RhinoDoc.ActiveDoc.Materials:
                    if m.Name == self.ter["photo"]["name"]: pm = m.Index; break
        except Exception: pass
        cols, flat, n = self.R.coloured_faces(pm)
        self.mat_ver += 1
        self.mats = {"ver": self.mat_ver, "cols": cols, "f": flat, "n": n}
        self.call("materials", self.mats)
        say("materials: %d faces, %d colours in %d ms" % (n, len(cols), int((time.time() - t0) * 1000)))

    def cb_lat_underlay_check(self, js=None, *a):
        try: req = json.loads(js) if js else {}
        except Exception: req = {}
        if not req.get("force"): return
        segs = self.R.underlay_segs()
        self.call("underlay", {"underlay": segs, "underlayInner": 0, "ms": 0})

    def cb_lat_terrain_z(self, js=None, *a):
        pts = (json.loads(js) or {}).get("pts") or []
        if self.tz is None: self.tz = self.R.TerrainZ()
        self.call("terrainZ", {"z": [self.tz.z(float(x), float(y)) for x, y in pts]})

    def cb_lat_reload(self, *a):
        def again():
            try: self.form.Close()
            except Exception: pass
            Rhino.RhinoApp.RunScript('_-RunPythonScript "%s"' % os.path.join(os.path.dirname(HERE), "LAT_plan.py"), False)
        Rhino.RhinoApp.InvokeOnUiThread(System.Action(again))

    # ------------------------------------------------------------ Update terrain (port of grade_prep / update_terrain)
    def cb_lat_grade_prep(self, js=None, *a):
        t0 = time.time(); R = self.R
        try:
            req = json.loads(js) if js else {}
            boxes = [[float(v) for v in b] for b in (req.get("boxes") or [])]
            if self.grade_clean and req.get("sig") and req.get("sig") == R.get("grade_sig") and R.get("grade"):
                say("grade prep: heights unchanged, grading reused")
                self.js("LATPLAN.gradeKeep()"); return
            out = []; n = 0
            for o, tris in R.terrain_triangles():
                lst = []
                for w, _ in tris:
                    xs = (w[0][0], w[1][0], w[2][0]); ys = (w[0][1], w[1][1], w[2][1])
                    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
                    if not any(x1 >= b[0] and x0 <= b[2] and y1 >= b[1] and y0 <= b[3] for b in boxes): continue
                    lst.append([[round(c, 6) for p in w for c in p], R.tri_key(w)])
                n += len(lst)
                out.append({"id": str(o.Id), "tris": lst})
            if not out: self.flash('No terrain found: its name or layer must contain "ter".')
            say("grade prep: %d boxes, %d terrain triangles sent in %d ms" % (len(boxes), n, int((time.time() - t0) * 1000)))
            self.call("gradeTerrain", {"terrains": out})
        except Exception as ex:
            say("grade prep failed: %s\n%s" % (ex, traceback.format_exc()))
            self.flash("Reading the terrain failed: %s" % ex)
            self.js("LATPLAN.updateDone && LATPLAN.updateDone()")

    def cb_lat_update(self, js=None, js_ms=None, *a):
        t0 = time.time(); R = self.R; D = self.D
        d = Rhino.RhinoDoc.ActiveDoc
        rec = None
        try:
            data = json.loads(js)
            regions = data.get("regions") or []
            try:
                with open(os.path.join(ROOT, "cache", "latplan_last_update.json"), "w", encoding="utf-8") as fh: fh.write(js)
            except Exception: pass
            if not R.find_terrains():
                self.flash('No terrain found: its name or layer must contain "ter".'); return
            R.put("regions", json.dumps(regions, separators=(",", ":")))
            tol = (data.get("settings") or {}).get("tol") or {}
            if float(tol.get("d3") or 0) > 0: R.put("tol3d_cm", str(float(tol["d3"])))
            if data.get("plan"): R.put("data", json.dumps(data["plan"], separators=(",", ":")))
            if "grade" in data:
                gr = data.get("grade") or {}
                R.put("grade", json.dumps(gr, separators=(",", ":")) if gr else None)
                R.put("grade_sig", str(data.get("grade_sig") or ""))
                self.grade_clean = True
                grade = gr
            else:
                raw = R.get("grade")
                grade = json.loads(raw) if raw else {}
            rec = d.BeginUndoRecord("LAT Plan update terrain")
            results, stats, secs = D.drape(R, regions, grade)
            n = D.write(results)
            d.EndUndoRecord(rec); rec = None
            d.Views.Redraw()
            total = time.time() - t0
            say("update: %d regions, JS %s ms, %s; %d meshes written, total %.2f s" % (len(regions), js_ms, stats, n, total))
            for w in D.WRITE_LOG: say("update: " + w)
            self.flash("Terrain updated in %.2f s (%d meshes, one per material)." % (total, n))
        except Exception as ex:
            if rec is not None: d.EndUndoRecord(rec)
            say("update failed: %s\n%s" % (ex, traceback.format_exc()))
            self.flash("Update failed: %s" % ex)
        finally:
            self.js("LATPLAN.updateDone && LATPLAN.updateDone()")

    def cb_lat_import_modifiers(self, *a):
        t0 = time.time(); segs = self.R.modifier_segs()
        say("import modifiers: %d edges in %d ms" % (len(segs), int((time.time() - t0) * 1000)))
        self.call("importModifiers", {"segs": segs})

    def cb_lat_import_surfaces(self, *a):
        t0 = time.time(); tris = self.R.modifier_tris()
        say("import surfaces: %d triangles in %d ms" % (len(tris) // 9, int((time.time() - t0) * 1000)))
        self.call("importSurfaces", {"tris": tris})

    def cb_lat_snapshot(self, js=None, *a):
        try:
            req = json.loads(js) if js else {}
            out = self.R.snapshot(req)
            say("snapshot %s: %d px wide, %d kB" % (req.get("mode"), out["w"], len(out["url"]) // 1024))
            self.call("snapshot", out)
        except Exception as ex:
            log(traceback.format_exc()); say("snapshot failed: %s" % ex)
            self.call("snapshot", {"error": str(ex)})

    def cb_lat_restore(self, *a):
        d = Rhino.RhinoDoc.ActiveDoc
        rec = d.BeginUndoRecord("LAT Plan restore terrain")
        try: n = self.D.restore()
        finally: d.EndUndoRecord(rec)
        d.Views.Redraw()
        self.flash("Restored the original terrain (%d result meshes removed)." % n if n else "Nothing to restore.")

    # ------------------------------------------------------------ closing
    def on_closed(self, s, e):
        try:
            if self.last_plan and self.last_plan != self.R.get("data"): self.R.put("data", self.last_plan)
        except Exception as ex: say("plan not saved: %s" % ex)
        try:
            os.makedirs(os.path.dirname(UI_FILE), exist_ok=True)
            with open(UI_FILE, "w", encoding="utf-8") as f: json.dump(self.ui, f)
        except Exception: pass
        sc.sticky.pop(KEY, None)

def open_window(R, D=None):
    w = sc.sticky.get(KEY)
    if w is not None:
        try:
            w.form.BringToFront(); return w
        except Exception:
            sc.sticky.pop(KEY, None)
    w = PlanWindow(R, D)
    sc.sticky[KEY] = w
    w.form.Show()
    return w
