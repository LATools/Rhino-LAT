#! python 3
# LAT ortho fix (LATOF-3) - Rhino 9
# Pins an imported orthophoto to world X/Y (WCS mapping on the photo's material), so the photo stays in place
# whatever happens to the terrain: moved triangles show the photo at their new X/Y, new or regraded terrain is
# always right, and texture seams no longer matter (Mesh cleanup can weld freely). The meshes are not changed.
# How: per photo, the flattest triangles (correct even when the import mapped the photo per triangle) give the
# projection from Top (rotation allowed, bad triangles and whole-tile shifts ignored). That georeference is set on
# every material that uses the photo (imports often have many copies), using the formula calibrated in Rhino
# (uv = Repeat * Rotation * (world - Offset)); Rhino's resulting transform is read back and checked against the fit.
# Undo does not cover material changes: run again and choose the Restore option to put the materials back.
# Run: the Rhino-LAT panel, or type the alias orthofix
import os, math, random, time, json
import Rhino, System
import Rhino.Geometry as rg

VERSION = "LATOF-3"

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

# ---- settings snapshot / restore of a render texture (originals kept in the document, so Restore works later)
STORE = "LAT_orthofix_original"

def save_rt(rt):
    s = {}
    for k, g in (("pm", rt.GetProjectionMode), ("ch", rt.GetMappingChannel), ("rep", rt.GetRepeat), ("off", rt.GetOffset), ("rot", rt.GetRotation)):
        try:
            v = g()
            s[k] = int(v) if k in ("pm", "ch") else [v.X, v.Y, v.Z]
        except Exception: pass
    return s

def restore_rt(rt, s):
    rt.BeginChange(CC)
    try:
        if "pm" in s: rt.SetProjectionMode(System.Enum.ToObject(rr.TextureProjectionMode, s["pm"]), CC)
        if "ch" in s: rt.SetMappingChannel(s["ch"], CC)
        if "rep" in s: rt.SetRepeat(rg.Vector3d(*s["rep"]), CC)
        if "off" in s: rt.SetOffset(rg.Vector3d(*s["off"]), CC)
        if "rot" in s: rt.SetRotation(rg.Vector3d(*s["rot"]), CC)
    finally: rt.EndChange()

def remember(rm, rt):
    key = str(rm.Id)
    if not doc.Strings.GetValue(STORE, key):   # keep the very first original
        doc.Strings.SetString(STORE, key, json.dumps(save_rt(rt)))

def wcs_settings(A):
    """Rhino (calibrated 2026-12-22): uv = Repeat * Rotation(ccw, about origin) * (world - Offset).
    Returns (repeat_x, repeat_y, rotation_deg, (offset_x, offset_y))."""
    (a, b, c), (d, e, f) = A
    th = math.atan2(-b, a)
    sx = math.hypot(a, b)
    sy = d * math.sin(th) + e * math.cos(th)      # negative = mirrored photo
    det = a * e - b * d
    ox = -(e * c - b * f) / det
    oy = -(-d * c + a * f) / det
    return sx, sy, math.degrees(th), (ox, oy)

def apply_wcs(rt, st):
    sx, sy, deg, off = st
    rt.BeginChange(CC)
    try:
        rt.SetProjectionMode(rr.TextureProjectionMode.Wcs, CC)
        rt.SetRepeat(rg.Vector3d(sx, sy, 1.0), CC)
        rt.SetOffset(rg.Vector3d(off[0], off[1], 0.0), CC)
        rt.SetRotation(rg.Vector3d(0.0, 0.0, deg), CC)
    finally: rt.EndChange()

def check_px(rt, A, bb, px):
    """Largest difference in pixels between Rhino's actual transform and the fit, over the terrain's corners."""
    M = rt.LocalMappingTransform
    worst = 0.0
    for x in (bb.Min.X, bb.Max.X):
        for y in (bb.Min.Y, bb.Max.Y):
            u = M[0, 0] * x + M[0, 1] * y + M[0, 3]; v = M[1, 0] * x + M[1, 1] * y + M[1, 3]
            fu, fv = apply(A, x, y)
            worst = max(worst, abs(u - fu) * px[0], abs(v - fv) * px[1])
    return worst

def restore_all():
    keys = doc.Strings.GetEntryNames(STORE) or []
    n = 0
    for rm in doc.RenderMaterials:
        js = doc.Strings.GetValue(STORE, str(rm.Id))
        if not js: continue
        rt = diffuse(rm)
        if rt is None: continue
        restore_rt(rt, json.loads(js)); doc.Strings.Delete(STORE, str(rm.Id)); n += 1
    doc.Views.Redraw()
    print("LAT ortho fix %s: %d material(s) restored to how they were before Ortho fix." % (VERSION, n))

def pick():
    go = Rhino.Input.Custom.GetObject()
    go.SetCommandPrompt("Select terrain meshes (or blocks) with an orthophoto (LAT ortho fix)")
    go.GeometryFilter = Rhino.DocObjects.ObjectType.Mesh | Rhino.DocObjects.ObjectType.InstanceReference
    go.EnablePreSelect(True, True)
    opt = go.AddOption("Restore")
    while True:
        r = go.GetMultiple(1, 0)
        if r == Rhino.Input.GetResult.Option and go.OptionIndex() == opt: return "restore"
        if r != Rhino.Input.GetResult.Object: return None
        return [go.Object(i).ObjectId for i in range(go.ObjectCount)]

def run():
    ids = pick()
    if ids == "restore": restore_all(); return
    if not ids: return
    t0 = time.time()
    by_photo = {}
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
    rts = {}
    for rm in doc.RenderMaterials:
        rt = diffuse(rm)
        if rt is None: continue
        f = rt_file(rt)
        if f: rts.setdefault(os.path.basename(f).lower(), []).append((rm, rt))
    lines = []; changed = 0
    for key, g in by_photo.items():
        size = image_size(g["path"]) or (1000.0, 1000.0)
        targets = rts.get(key, [])
        # if the material is already in world mapping (earlier run), the mesh UVs are still the import's: fit works the same
        A, rep = fit(g["tris"], size)
        if A is None:
            lines.append("  %s: NOT changed - %s (%d triangles, %d flat)." % (key, rep.get("error"), rep["triangles"], rep.get("flat_used", 0))); continue
        if not targets:
            lines.append("  %s: fit OK but no material found that uses this image; NOT changed." % key); continue
        st = wcs_settings(A)
        worst = 0.0
        for rm, rt in targets:
            remember(rm, rt)
            apply_wcs(rt, st)
            worst = max(worst, check_px(rt, A, g["bb"], size))
        if worst > 2.0:
            for rm, rt in targets:
                js = doc.Strings.GetValue(STORE, str(rm.Id))
                if js: restore_rt(rt, json.loads(js))
            lines.append("  %s: NOT changed - Rhino's mapping would be %.1f px off the fit (photo sheared?). Material restored." % (key, worst)); continue
        changed += len(targets)
        lines.append("  %s: pinned to world X/Y on %d material(s). Fit: %d%% of flat area, median %s px, %s px/m; rotation %.2f deg%s; mapping check %.2f px."
                     % (key, len(targets), round(100 * rep["inlier_share"]), rep["median_px"], rep["px_per_m"], st[2], ", mirrored" if st[1] < 0 else "", worst))
    doc.Views.Redraw()
    print("LAT ortho fix %s: %d photo(s), %d material(s) set to world mapping, %.1f s. (Undo does not cover material changes: use the Restore option.)"
          % (VERSION, len(by_photo), changed, time.time() - t0))
    for l in lines: print(l)

run()
