#! python 3
# LAT ortho fix (LATOF-1) - Rhino 9
# Makes the orthophoto on imported terrain (SketchUp, 3D Clip & Ship...) a clean straight-down projection.
# Per photo: takes the flattest triangles (they are mapped correctly even when the import mapped the photo per
# triangle), finds the one projection from Top that fits them (rotation allowed, bad triangles and whole-tile
# shifts ignored), and if at least half the flat area agrees, rewrites the texture coordinates of every mesh
# using that photo. On flat ground it looks the same; steep faces show the projected (stretched) photo.
# Afterwards the photo no longer needs texture seams, so LAT mesh cleanup can weld the terrain completely.
# Works on meshes and inside blocks. One undo step. If the photo does not fit, nothing is changed.
# Run: the Rhino-LAT panel, or type the alias orthofix
import os, math, random, time
import Rhino, System
import Rhino.Geometry as rg
import rhinoscriptsyntax as rs
from System.Collections.Generic import List

VERSION = "LATOF-1"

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
doc = Rhino.RhinoDoc.ActiveDoc

def material_of(a):
    src = int(a.MaterialSource)
    mi = a.MaterialIndex
    if src == 0:  # by layer
        try: mi = doc.Layers[a.LayerIndex].RenderMaterialIndex
        except Exception: mi = -1
    if mi is None or mi < 0: return None
    try: return doc.Materials[mi]
    except Exception: return None

def photo_of(a):
    """(key, path or None) of the bitmap texture on the object's material, or None if it has none."""
    m = material_of(a)
    if m is None: return None
    tex = None
    try: tex = m.GetBitmapTexture()
    except Exception: pass
    if tex is None: return None
    path = None
    try: path = tex.FileReference.FullPath
    except Exception: pass
    if not path:
        try: path = tex.FileName
        except Exception: pass
    if not path: return None
    return (os.path.basename(path).lower(), path)

_size_cache = {}
def image_size(path):
    if path in _size_cache: return _size_cache[path]
    size = None
    try:
        import System.IO, System.Drawing
        fs = System.IO.File.OpenRead(path)
        try:
            img = System.Drawing.Image.FromStream(fs, False, False)   # reads the header only
            size = (img.Width, img.Height); img.Dispose()
        finally:
            fs.Close()
    except Exception:
        size = None
    _size_cache[path] = size
    return size

def mesh_tris(m):
    if m.TextureCoordinates.Count != m.Vertices.Count or m.Vertices.Count == 0: return []
    V = m.Vertices; T = m.TextureCoordinates
    out = []
    for f in m.Faces:
        idx = [(f.A, f.B, f.C)] + ([(f.A, f.C, f.D)] if f.IsQuad else [])
        for a, b, c in idx:
            out.append({"p": [(V[i].X, V[i].Y, V[i].Z) for i in (a, b, c)],
                        "uv": [(T[i].X, T[i].Y) for i in (a, b, c)]})
    return out

def reproject(m, A):
    m2 = m.DuplicateMesh()
    for i in range(m2.Vertices.Count):
        p = m2.Vertices[i]
        u, v = apply(A, p.X, p.Y)
        m2.TextureCoordinates.SetTextureCoordinate(i, u, v)
    return m2

def run():
    ids = rs.GetObjects("Select terrain meshes (or blocks) with an orthophoto (LAT ortho fix)", filter=32 | 4096, preselect=True)
    if not ids: return
    t0 = time.time()
    # collect every mesh: (where, geometry, attributes) where = ("top", id) or ("def", idef index, position)
    items = []
    defs = {}
    def add_def(idef):
        if idef is None or idef.Index in defs: return
        objs = list(idef.GetObjects()); defs[idef.Index] = objs
        for k, o in enumerate(objs):
            g = o.Geometry
            if isinstance(g, rg.Mesh): items.append((("def", idef.Index, k), g, o.Attributes))
            elif isinstance(g, rg.InstanceReferenceGeometry): add_def(doc.InstanceDefinitions.FindId(g.ParentIdefId))
    for i in ids:
        o = doc.Objects.FindId(i)
        if o is None: continue
        g = o.Geometry
        if isinstance(g, rg.Mesh): items.append((("top", o.Id), g, o.Attributes))
        elif isinstance(g, rg.InstanceReferenceGeometry): add_def(doc.InstanceDefinitions.FindId(g.ParentIdefId))
    # group by photo
    groups = {}
    skipped = 0
    for it in items:
        ph = photo_of(it[2])
        if ph is None or it[1].TextureCoordinates.Count != it[1].Vertices.Count: skipped += 1; continue
        groups.setdefault(ph[0], {"path": ph[1], "items": []})["items"].append(it)
    if not groups:
        print("LAT ortho fix: no selected mesh has a photo texture with texture coordinates."); return
    new_geo = {}   # where -> new mesh
    lines = []
    for key, g in groups.items():
        size = image_size(g["path"])
        px = size if size else (1000.0, 1000.0)
        tris = []
        for it in g["items"]: tris += mesh_tris(it[1])
        A, rep = fit(tris, px)
        note = "" if size else " (image file not found: pixel numbers assume 1000 px)"
        if A is None:
            lines.append("  %s: NOT changed - %s. %d triangles, %d flat used.%s" % (key, rep.get("error"), rep["triangles"], rep.get("flat_used", 0), note))
            continue
        for it in g["items"]: new_geo[it[0]] = reproject(it[1], A)
        lines.append("  %s: %d meshes reprojected from Top. %d%% of flat area fits (median %s px, max %s px), %s px/m, flat <= %d deg.%s"
                     % (key, len(g["items"]), round(100 * rep["inlier_share"]), rep["median_px"], rep["max_inlier_px"], rep["px_per_m"], rep["flat_limit_deg"], note))
    rec = doc.BeginUndoRecord("LAT ortho fix")
    try:
        for where, m in new_geo.items():
            if where[0] == "top": doc.Objects.Replace(where[1], m)
        for idx, objs in defs.items():
            if not any(w[0] == "def" and w[1] == idx for w in new_geo): continue
            geo = List[rg.GeometryBase](); att = List[Rhino.DocObjects.ObjectAttributes]()
            for k, o in enumerate(objs):
                m = new_geo.get(("def", idx, k))
                geo.Add(m if m is not None else o.Geometry.Duplicate()); att.Add(o.Attributes.Duplicate())
            if not doc.InstanceDefinitions.ModifyGeometry(idx, geo, att):
                lines.append("  could not update block '%s'" % doc.InstanceDefinitions[idx].Name)
    finally:
        doc.EndUndoRecord(rec)
    doc.Views.Redraw()
    print("LAT ortho fix %s: %d photo(s), %d meshes changed, %d without a photo skipped, %.1f s" % (VERSION, len(groups), len(new_geo), skipped, time.time() - t0))
    for l in lines: print(l)

run()
