#! python 3
# LAT ortho fix (LATOF-2) - Rhino 9
# Pins an imported orthophoto to world X/Y (WCS mapping on the photo's material), so the photo stays in place
# whatever happens to the terrain: moved triangles show the photo at their new X/Y, new or regraded terrain is
# always right, and texture seams no longer matter (Mesh cleanup can weld freely). The meshes are not changed.
# How: per photo, the flattest triangles (correct even when the import mapped the photo per triangle) give the
# projection from Top (rotation allowed, bad triangles and whole-tile shifts ignored). That georeference is set on
# every material that uses the photo (imports often have many copies). A top-view snapshot before/after checks the
# result; if the look changes, the material is restored and nothing is changed.
# Run: the Rhino-LAT panel, or type the alias orthofix
import os, math, random, time
import Rhino, System
import Rhino.Geometry as rg
import rhinoscriptsyntax as rs

VERSION = "LATOF-2"

def solve3(m, r):
    # solve 3x3 linear system m x = r (Cramer)
    def det(a):
        return (a[0][0]*(a[1][1]*a[2][2]-a[1][2]*a[2][1]) - a[0][1]*(a[1][0]*a[2][2]-a[1][2]*a[2][0])
                + a[0][2]*(a[1][0]*a[2][1]-a[1][1]*a[2][0]))
    d = det(m)
    if abs(d) < 1e-18: return None
    out = []
    for c in range(3):
        mc = [row[:] for row in m]
        for i in range(3): mc[i][c] = r[i]
        out.append(det(mc) / d)
    return out

def affine_from_tri(p, uv):
    """Exact affine u = a x + b y + c (and v) through 3 points. p: [(x,y)], uv: [(u,v)]."""
    m = [[p[i][0], p[i][1], 1.0] for i in range(3)]
    fu = solve3(m, [uv[i][0] for i in range(3)])
    fv = solve3(m, [uv[i][1] for i in range(3)])
    if fu is None or fv is None: return None
    return (fu, fv)

def apply(A, x, y):
    fu, fv = A
    return (fu[0]*x + fu[1]*y + fu[2], fv[0]*x + fv[1]*y + fv[2])

def tri_error(A, tri, px):
    """Max error in pixels over the 3 corners, allowing whole-tile shifts (texture repeat)."""
    p, uv = tri["p"], tri["uv"]
    pu = [apply(A, q[0], q[1]) for q in p]
    # one integer shift per triangle (same for its 3 corners)
    su = round(sum(uv[i][0] - pu[i][0] for i in range(3)) / 3.0)
    sv = round(sum(uv[i][1] - pu[i][1] for i in range(3)) / 3.0)
    e = 0.0
    for i in range(3):
        e = max(e, abs(uv[i][0] - su - pu[i][0]) * px[0], abs(uv[i][1] - sv - pu[i][1]) * px[1])
    return e, (su, sv)

def lsq(tris, shifts):
    """Area-weighted least squares affine over the given triangles (with their integer shifts)."""
    sxx = sxy = syy = sx = sy = sw = 0.0
    bu = [0.0, 0.0, 0.0]; bv = [0.0, 0.0, 0.0]
    for t, (su, sv) in zip(tris, shifts):
        w = t["area"]
        for (x, y), (u, v) in zip(t["p"], t["uv"]):
            u -= su; v -= sv
            sxx += w*x*x; sxy += w*x*y; syy += w*y*y; sx += w*x; sy += w*y; sw += w
            bu[0] += w*x*u; bu[1] += w*y*u; bu[2] += w*u
            bv[0] += w*x*v; bv[1] += w*y*v; bv[2] += w*v
    m = [[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, sw]]
    fu = solve3(m, bu); fv = solve3(m, bv)
    if fu is None or fv is None: return None
    return (fu, fv)

def fit(tris, px, tol_px=2.0, flat_deg=5.0, seed=1):
    """tris: dicts with p [(x,y,z)]*3, uv [(u,v)]*3. px: image (width, height) in pixels.
    Returns (A, report) or (None, report)."""
    rep = {"triangles": len(tris)}
    T = []
    for t in tris:
        a, b, c = t["p"]
        ux, uy, uz = b[0]-a[0], b[1]-a[1], b[2]-a[2]
        vx, vy, vz = c[0]-a[0], c[1]-a[1], c[2]-a[2]
        nx, ny, nz = uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx
        n = math.sqrt(nx*nx+ny*ny+nz*nz)
        if n < 1e-12: continue
        slope = math.degrees(math.acos(min(1.0, abs(nz)/n)))
        T.append({"p": [(q[0], q[1]) for q in t["p"]], "uv": t["uv"], "area": abs(nz)/2, "slope": slope})
    flat = []
    for lim in (flat_deg, 10.0, 20.0):
        flat = [t for t in T if t["slope"] <= lim and t["area"] > 0]
        if len(flat) >= 10: break
    rep["flat_used"] = len(flat); rep["flat_limit_deg"] = lim
    if len(flat) < 3:
        rep["error"] = "not enough flat triangles"; return None, rep
    rnd = random.Random(seed)
    cand = sorted(flat, key=lambda t: -t["area"])[:150] + rnd.sample(flat, min(150, len(flat)))
    best = None; best_score = -1
    tot_area = sum(t["area"] for t in flat)
    probe = flat if len(flat) <= 2000 else rnd.sample(flat, 2000)   # scoring sample keeps big terrains fast
    for c in cand:
        A = affine_from_tri(c["p"], c["uv"])
        if A is None: continue
        score = 0.0
        for t in probe:
            if tri_error(A, t, px)[0] <= tol_px * 2: score += t["area"]
        if score > best_score: best_score, best = score, A
    if best is None:
        rep["error"] = "no usable triangle"; return None, rep
    A = best
    for _ in range(4):  # refine on inliers
        errs = [tri_error(A, t, px) for t in flat]
        inl = [(t, e[1]) for t, e in zip(flat, errs) if e[0] <= tol_px * 2]
        if len(inl) < 3: break
        A2 = lsq([t for t, _ in inl], [s for _, s in inl])
        if A2 is None: break
        A = A2
    errs = [tri_error(A, t, px)[0] for t in flat]
    inl_area = sum(t["area"] for t, e in zip(flat, errs) if e <= tol_px)
    good = sorted(e for e in errs if e <= tol_px)
    rep["inlier_share"] = round(inl_area / tot_area, 3) if tot_area else 0
    rep["median_px"] = round(good[len(good)//2], 2) if good else None
    rep["max_inlier_px"] = round(good[-1], 2) if good else None
    det = A[0][0]*A[1][1] - A[0][1]*A[1][0]
    rep["px_per_m"] = round(math.sqrt(abs(det) * px[0] * px[1]), 2)
    ok = rep["inlier_share"] >= 0.5
    if not ok: rep["error"] = "the flat triangles do not agree on one projection (only %d%% fit)" % round(100*rep["inlier_share"])
    return (A if ok else None), rep

# ---------------------------------------------------------------- Rhino side
import Rhino.Render as rr
doc = Rhino.RhinoDoc.ActiveDoc
CC = rr.RenderContent.ChangeContexts.Program

def material_of(a):
    src = int(a.MaterialSource); mi = a.MaterialIndex
    if src == 0:
        try: mi = doc.Layers[a.LayerIndex].RenderMaterialIndex
        except Exception: mi = -1
    if mi is None or mi < 0: return None
    try: return doc.Materials[mi]
    except Exception: return None

def legacy_photo(a):
    m = material_of(a)
    if m is None: return None
    try: tex = m.GetBitmapTexture()
    except Exception: tex = None
    if tex is None: return None
    path = None
    try: path = tex.FileReference.FullPath
    except Exception: pass
    if not path:
        try: path = tex.FileName
        except Exception: pass
    return path or None

def rt_file(rt):
    for get in (lambda: rt.SimulatedTexture(rr.RenderTexture.TextureGeneration.Disallow).Filename,
                lambda: str(rt.GetParameter("filename"))):
        try:
            f = get()
            if f: return f
        except Exception: pass
    return None

def diffuse(rm):
    try: return rm.GetTextureFromUsage(rr.RenderMaterial.StandardChildSlots.Diffuse)
    except Exception: return None

_size_cache = {}
def image_size(path):
    if path in _size_cache: return _size_cache[path]
    size = None
    try:
        import System.IO, System.Drawing
        fs = System.IO.File.OpenRead(path)
        try:
            img = System.Drawing.Image.FromStream(fs, False, False); size = (img.Width, img.Height); img.Dispose()
        finally: fs.Close()
    except Exception: size = None
    _size_cache[path] = size
    return size

def mesh_tris(m, xf):
    if m.TextureCoordinates.Count != m.Vertices.Count or m.Vertices.Count == 0: return []
    V = m.Vertices; T = m.TextureCoordinates; out = []
    def w(i):
        p = rg.Point3d(V[i]); p.Transform(xf); return (p.X, p.Y, p.Z)
    for f in m.Faces:
        for a, b, c in [(f.A, f.B, f.C)] + ([(f.A, f.C, f.D)] if f.IsQuad else []):
            out.append({"p": [w(i) for i in (a, b, c)], "uv": [(T[i].X, T[i].Y) for i in (a, b, c)]})
    return out

# ---- settings snapshot / restore of a render texture
def save_rt(rt):
    s = {}
    for k, g in (("pm", rt.GetProjectionMode), ("ch", rt.GetMappingChannel), ("rep", rt.GetRepeat), ("off", rt.GetOffset), ("rot", rt.GetRotation)):
        try: s[k] = g()
        except Exception: pass
    return s

def restore_rt(rt, s):
    rt.BeginChange(CC)
    try:
        if "pm" in s: rt.SetProjectionMode(s["pm"], CC)
        if "ch" in s: rt.SetMappingChannel(s["ch"], CC)
        if "rep" in s: rt.SetRepeat(s["rep"], CC)
        if "off" in s: rt.SetOffset(s["off"], CC)
        if "rot" in s: rt.SetRotation(s["rot"], CC)
    finally: rt.EndChange()

def variants(A):
    """Candidate (repeat, offset, rotation_deg) settings for u = a x + b y + c, v = d x + e y + f.
    Rhino's internal order of repeat/rotation/offset is not documented, so several conventions are tried."""
    (a, b, c), (d, e, f) = A
    sx = math.hypot(a, b); sy = math.hypot(d, e)
    th = math.degrees(math.atan2(b, a))
    out = []
    for rot in (th, -th):
        for off_mode in ("plain", "scaled", "rotated"):
            if off_mode == "plain": off = (c, f)
            elif off_mode == "scaled": off = (c / sx if sx else 0, f / sy if sy else 0)
            else:
                r = math.radians(rot); off = (c * math.cos(r) - f * math.sin(r), c * math.sin(r) + f * math.cos(r))
            out.append(("rot%+.1f/%s" % (rot, off_mode), (sx, sy), off, rot))
    return out

def apply_variant(rt, var):
    _, rep, off, rot = var
    rt.BeginChange(CC)
    try:
        rt.SetProjectionMode(rr.TextureProjectionMode.Wcs, CC)
        rt.SetRepeat(rg.Vector3d(rep[0], rep[1], 1.0), CC)
        rt.SetOffset(rg.Vector3d(off[0], off[1], 0.0), CC)
        rt.SetRotation(rg.Vector3d(0.0, 0.0, rot), CC)
    finally: rt.EndChange()

# ---- visual check: top view capture of the terrain before/after
class Checker:
    def __init__(self, bb):
        self.view = None
        try:
            rect = System.Drawing.Rectangle(80, 80, 640, 640)
            self.view = doc.Views.Add("LAT ortho check", Rhino.Display.DefinedViewportProjection.Top, rect, True)
            vp = self.view.ActiveViewport
            for dm in Rhino.Display.DisplayModeDescription.GetDisplayModes():
                if dm.EnglishName.lower() in ("rendered", "shaded"):
                    vp.DisplayMode = dm
                    if dm.EnglishName.lower() == "rendered": break
            vp.ZoomBoundingBox(bb)
        except Exception as ex:
            print("  (visual check unavailable: %s)" % ex); self.view = None

    def grab(self):
        if self.view is None: return None
        self.view.Redraw()
        vc = Rhino.Display.ViewCapture(); vc.Width = 400; vc.Height = 400; vc.ScaleScreenItems = False; vc.DrawGrid = False; vc.DrawAxes = False
        bmp = vc.CaptureToBitmap(self.view)
        px = []
        for j in range(10, 390, 6):
            for i in range(10, 390, 6):
                c = bmp.GetPixel(i, j); px.append((c.R, c.G, c.B))
        bmp.Dispose()
        return px

    @staticmethod
    def diff(a, b):
        if a is None or b is None: return None
        return sum(abs(p[0]-q[0]) + abs(p[1]-q[1]) + abs(p[2]-q[2]) for p, q in zip(a, b)) / (3.0 * len(a))

    def close(self):
        try:
            if self.view: self.view.Close()
        except Exception: pass

def run():
    ids = rs.GetObjects("Select terrain meshes (or blocks) with an orthophoto (LAT ortho fix)", filter=32 | 4096, preselect=True)
    if not ids: return
    t0 = time.time()
    by_photo = {}   # file key -> {"path", "tris", "bb"}
    def add(m, a, xf):
        path = legacy_photo(a)
        if not path: return
        key = os.path.basename(path).lower()
        g = by_photo.setdefault(key, {"path": path, "tris": [], "bb": rg.BoundingBox.Empty})
        g["tris"] += mesh_tris(m, xf)
        b = m.GetBoundingBox(True); b.Transform(xf); g["bb"].Union(b)
    def walk(o, xf, depth=0):
        g = o.Geometry
        if isinstance(g, rg.Mesh): add(g, o.Attributes, xf)
        elif isinstance(g, rg.InstanceReferenceGeometry) and depth < 20:
            idef = doc.InstanceDefinitions.FindId(g.ParentIdefId)
            if idef:
                for c in idef.GetObjects(): walk(c, xf * g.Xform, depth + 1)
    for i in ids:
        o = doc.Objects.FindId(i)
        if o: walk(o, rg.Transform.Identity)
    if not by_photo:
        print("LAT ortho fix: no selected mesh has a photo texture with texture coordinates."); return
    # render materials (incl. duplicate copies) per photo file
    rts = {}
    for rm in doc.RenderMaterials:
        rt = diffuse(rm)
        if rt is None: continue
        f = rt_file(rt)
        if f: rts.setdefault(os.path.basename(f).lower(), []).append(rt)
    lines = []
    changed = 0
    for key, g in by_photo.items():
        size = image_size(g["path"]) or (1000.0, 1000.0)
        A, rep = fit(g["tris"], size)
        targets = rts.get(key, [])
        if A is None:
            lines.append("  %s: NOT changed - %s (%d triangles, %d flat)." % (key, rep.get("error"), rep["triangles"], rep.get("flat_used", 0))); continue
        if not targets:
            lines.append("  %s: fit OK but no render material found that uses this image; NOT changed." % key); continue
        saved = [save_rt(rt) for rt in targets]
        chk = Checker(g["bb"])
        before = chk.grab()
        best = None
        for var in variants(A):
            for rt in targets: apply_variant(rt, var)
            d = Checker.diff(before, chk.grab())
            if d is not None and (best is None or d < best[0]): best = (d, var)
            if d is not None and d < 2.0: break
        ok = best is not None and best[0] < 8.0   # mean colour difference (0-255) on the top view
        if ok:
            for rt in targets: apply_variant(rt, best[1])
            changed += len(targets)
            lines.append("  %s: pinned to world X/Y (%d material(s)). Fit: %d%% of flat area, median %s px, %s px/m. Top-view difference %.1f (%s)."
                         % (key, len(targets), round(100 * rep["inlier_share"]), rep["median_px"], rep["px_per_m"], best[0], best[1][0]))
        else:
            for rt, s in zip(targets, saved): restore_rt(rt, s)
            lines.append("  %s: NOT changed - no setting reproduced the current look (best difference %s). Material restored."
                         % (key, "n/a" if best is None else "%.1f" % best[0]))
        chk.close()
    doc.Views.Redraw()
    print("LAT ortho fix %s: %d photo(s), %d material(s) set to world mapping, %.1f s" % (VERSION, len(by_photo), changed, time.time() - t0))
    for l in lines: print(l)

run()
