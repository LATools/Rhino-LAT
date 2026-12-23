# LAT Plan for Rhino - reading the Rhino model (LPR-5)
# LPR-5: snapshot puts the user's view back exactly (Push/PopViewProjection left it Top/parallel); no grid/axes.
# LPR-4: modifier lines/surfaces (Import buttons) and the top-view snapshot (textures view without a photo).
# LPR-3: the photo goes to the window as a data URL: a file URL tainted the canvas, so the 3D view (WebGL) failed.
# Port of the model-reading parts of LAT_plan.rb (SketchUp, LATPLAN-R31). Everything returned to the plan window is
# in world metres, like the SketchUp version.
import os, re, json, math, hashlib, base64
import Rhino, System
import Rhino.Geometry as rg
import Rhino.Render as rr

STORE = "LAT_Plan"          # doc.Strings section = SketchUp's attribute dictionary LAT_Plan
MOD_RE = re.compile("modifier", re.I)
TER_RES = [re.compile("terreng|terrain", re.I), re.compile(r"(?<![^\W\d_])ter|terr", re.I), re.compile("ter", re.I)]
MAX_UNDERLAY_SEGMENTS = 500000
MAX_MAT_FACES = 400000

def doc():
    return Rhino.RhinoDoc.ActiveDoc

def to_m():
    return Rhino.RhinoMath.UnitScale(doc().ModelUnitSystem, Rhino.UnitSystem.Meters)

# ---------------------------------------------------------------- plan storage (document strings)
def get(key):
    v = doc().Strings.GetValue(STORE, key)
    return v if v else None

def put(key, value):
    if value is None: doc().Strings.Delete(STORE, key)
    else: doc().Strings.SetString(STORE, key, value)

def import_export_folder(folder):
    """One-time: copy the SketchUp export (plan.json = the LAT_Plan attributes) into this document."""
    p = os.path.join(folder, "plan.json")
    if not os.path.exists(p): return False
    with open(p, encoding="utf-8") as f: attrs = json.load(f)
    for k, v in attrs.items():
        put(k, v if isinstance(v, str) else json.dumps(v, separators=(",", ":")))
    return True

# ---------------------------------------------------------------- objects
def layer_name(o):
    try: return doc().Layers[o.Attributes.LayerIndex].FullPath
    except Exception: return ""

def layer_visible(idx):
    try:
        l = doc().Layers[idx]
        return l.IsVisible
    except Exception:
        return True

def names(o):
    # like SketchUp's top-level instance name + tag: only the top layer of the path counts (imports put nested
    # groups' tags under it, e.g. "00 omgivelser bygg::...::Eksisterende terreng" is not a terrain object)
    return [o.Attributes.Name or "", layer_name(o).split("::")[0]]

def find_terrains():
    """Top-level objects (blocks or meshes) whose name or layer says terrain; same priority as SketchUp."""
    cands = []
    es = Rhino.DocObjects.ObjectEnumeratorSettings(); es.HiddenObjects = True
    for o in doc().Objects.GetObjectList(es):
        if o.IsDeleted: continue
        if o.IsHidden and not o.Attributes.GetUserString("LAT_plan_hidden"): continue   # hidden by Update terrain = still the terrain
        if o.Attributes.GetUserString("LAT_plan_output"): continue
        if not isinstance(o.Geometry, (rg.InstanceReferenceGeometry, rg.Mesh)): continue
        if any(MOD_RE.search(s) for s in names(o)): continue
        cands.append(o)
    for rx in TER_RES:
        hit = [o for o in cands if any(rx.search(s) for s in names(o))]
        if hit: return hit
    return []

def walk_meshes(o, xf=None, depth=0):
    """(mesh, transform, attributes, owner object) for every mesh in a top-level object (blocks nested)."""
    xf = xf if xf is not None else rg.Transform.Identity
    g = o.Geometry
    if isinstance(g, rg.Mesh):
        yield g, xf, o.Attributes
    elif isinstance(g, rg.InstanceReferenceGeometry) and depth < 40:
        d = doc().InstanceDefinitions.FindId(g.ParentIdefId)
        if d is None: return
        x2 = xf * g.Xform
        for c in d.GetObjects():
            for r in walk_meshes(c, x2, depth + 1): yield r

def material_of(a):
    src = int(a.MaterialSource); mi = a.MaterialIndex
    if src == 0:
        try: mi = doc().Layers[a.LayerIndex].RenderMaterialIndex
        except Exception: mi = -1
    if mi is None or mi < 0: return None
    try: return doc().Materials[mi]
    except Exception: return None

def tri_key(w):
    """Stable key of a terrain triangle (world metres, mm grid), like SketchUp's tri_key (MD5, 14 chars)."""
    s = "|".join(sorted("%d,%d,%d" % (round(p[0] * 1000), round(p[1] * 1000), round(p[2] * 1000)) for p in w))
    return hashlib.md5(s.encode()).hexdigest()[:14]

def terrain_triangles():
    """[(terrain object, [[(x,y,z)*3, material], ...])] in world metres (original terrain = the object itself)."""
    s = to_m(); out = []
    for o in find_terrains():
        tris = []
        for m, xf, a in walk_meshes(o):
            mat = material_of(a)
            V = m.Vertices
            pts = []
            for i in range(V.Count):
                p = rg.Point3d(V[i]); p.Transform(xf); pts.append((p.X * s, p.Y * s, p.Z * s))
            for f in m.Faces:
                for t in ((f.A, f.B, f.C), (f.A, f.C, f.D)) if f.IsQuad else ((f.A, f.B, f.C),):
                    tris.append(([pts[t[0]], pts[t[1]], pts[t[2]]], mat))
        out.append((o, tris))
    return out

# ---------------------------------------------------------------- orthophoto (Ortho fix: WCS mapping on the material)
def photo_of(mat):
    """(image path, W, H, M) when the material's diffuse texture is mapped in world coordinates (Ortho fix)."""
    if mat is None: return None
    try: rm = mat.RenderMaterial
    except Exception: rm = None
    if rm is None: return None
    try: rt = rm.GetTextureFromUsage(rr.RenderMaterial.StandardChildSlots.Diffuse)
    except Exception: rt = None
    if rt is None: return None
    try:
        if rt.GetProjectionMode() != rr.TextureProjectionMode.Wcs: return None
    except Exception: return None
    path = None
    for get_ in (lambda: rt.SimulatedTexture(rr.RenderTexture.TextureGeneration.Disallow).Filename, lambda: str(rt.GetParameter("filename"))):
        try:
            path = get_()
            if path: break
        except Exception: pass
    if not path or not os.path.exists(path): return None
    try:
        import System.Drawing
        img = System.Drawing.Image.FromFile(path); W, H = img.Width, img.Height; img.Dispose()
    except Exception:
        return None
    return path, W, H, rt.LocalMappingTransform

def data_url(path):
    mime = "image/png" if path.lower().endswith(".png") else "image/jpeg"
    with open(path, "rb") as f: return "data:%s;base64,%s" % (mime, base64.b64encode(f.read()).decode())

def file_url(path):
    return System.Uri(path).AbsoluteUri

def photo_map(W, H, M, s, cx, cy):
    """pixel = (u*W, (1-v)*H) with uv = M * world (model units); map from plan metres. Shifted by whole tiles so the
    terrain centre lands inside the image (the WCS fit may be off by whole repeats)."""
    k = 1.0 / s   # metres -> model units
    a, b, c = M.M00 * k, M.M01 * k, M.M03
    d, e, f = M.M10 * k, M.M11 * k, M.M13
    u0 = a * cx + b * cy + c; v0 = d * cx + e * cy + f
    c -= math.floor(u0); f -= math.floor(v0)
    return [a * W, b * W, c * W, -d * H, -e * H, (1 - f) * H]

def build_terrain_import():
    vmap = {}; v = []; t = []; ranges = []; keys = []; per_photo = {}
    s = to_m()
    for o, tris in terrain_triangles():
        frm = len(t) // 3
        for w, mat in tris:
            a2 = (w[1][0] - w[0][0]) * (w[2][1] - w[0][1]) - (w[1][1] - w[0][1]) * (w[2][0] - w[0][0])
            if abs(a2) < 1e-10: continue
            ids = []
            for p in w:
                k = (round(p[0] * 1000), round(p[1] * 1000), round(p[2] * 1000))
                if k not in vmap:
                    v.extend((round(p[0], 3), round(p[1], 3), round(p[2], 3))); vmap[k] = len(v) // 3 - 1
                ids.append(vmap[k])
            ti = len(t) // 3
            t.extend(ids); keys.append((str(o.Id), w))
            if mat is not None:
                per_photo.setdefault(mat.Index, [mat, []])[1].append(ti)
        nm = o.Attributes.Name or ""
        ranges.append({"id": str(o.Id), "name": nm or layer_name(o), "from": frm, "to": len(t) // 3})
    photo = None; runs = []; notes = []
    best = None
    for idx, (mat, tl) in per_photo.items():
        ph = photo_of(mat)
        if not ph: continue
        path, W, H, M = ph
        k = 1.0 / s
        pxm = math.sqrt(abs((M.M00 * M.M11 - M.M01 * M.M10) * k * k * W * H))
        notes.append("%s: %dx%d px, %.1f px/m" % (mat.Name, W, H, pxm))
        if best is None or pxm > best[5]: best = (mat, path, W, H, M, pxm, tl)
    if best:
        mat, path, W, H, M, pxm, tl = best
        xs = v[0::3]; ys = v[1::3]
        cx = (min(xs) + max(xs)) / 2 if xs else 0; cy = (min(ys) + max(ys)) / 2 if ys else 0
        photo = {"name": mat.Name, "w": W, "h": H, "pxm": round(pxm, 2), "map": photo_map(W, H, M, s, cx, cy), "file": data_url(path)}
        for i in sorted(tl):
            if runs and runs[-1][0] + runs[-1][1] == i: runs[-1][1] += 1
            else: runs.append([i, 1])
        note = "%s chosen (%s)" % (mat.Name, "; ".join(notes))
    else:
        note = "no terrain material with a world-mapped photo (run Ortho fix on the terrain)"
    return {"v": v, "t": t, "ranges": ranges, "keys": keys, "photo": photo, "photo_path": best[1] if best else None,
            "photo_runs": [x for r in runs for x in r], "note": note}

def grade_part(c):
    """The stored grading, in terms of the imported triangles (port of terrain_grade_part)."""
    raw = get("grade")
    try: g = json.loads(raw) if raw else None
    except Exception: g = None
    if not g: return {"removed": [], "tris": []}
    removed = []; tris = []
    for r in c["ranges"]:
        e = g.get(r["id"])
        if not e or not e.get("tris"): continue
        rm = set(e.get("remove") or [])
        xs = []; ys = []
        for item in e["tris"]:
            vv = item[0]
            tris.extend(round(float(x), 3) for x in vv)
            xs += [float(vv[0]), float(vv[3]), float(vv[6])]; ys += [float(vv[1]), float(vv[4]), float(vv[7])]
        if not rm: continue
        bx0, bx1, by0, by1 = min(xs) - 1, max(xs) + 1, min(ys) - 1, max(ys) + 1
        V = c["v"]; T = c["t"]
        for i in range(r["from"], r["to"]):
            a, b, d = T[3 * i] * 3, T[3 * i + 1] * 3, T[3 * i + 2] * 3
            if max(V[a], V[b], V[d]) < bx0 or min(V[a], V[b], V[d]) > bx1: continue
            if max(V[a + 1], V[b + 1], V[d + 1]) < by0 or min(V[a + 1], V[b + 1], V[d + 1]) > by1: continue
            if tri_key(c["keys"][i][1]) in rm: removed.append(i)
    return {"removed": removed, "tris": tris}

# ---------------------------------------------------------------- underlay (the model's lines, seen from above)
def _r3(x): return round(x, 3)

class _Seg:
    def __init__(self): self.out = []; self.tri = []

def _mesh_lines(m, terrain):
    """Local-coordinate segments of a mesh: borders, and creases over 20 deg (welded or not). Terrain: borders only."""
    segs = []
    te = m.TopologyEdges; tv = m.TopologyVertices
    m.FaceNormals.ComputeFaceNormals()
    cos20 = math.cos(math.radians(20))
    for i in range(te.Count):
        cf = te.GetConnectedFaces(i)
        keep = len(cf) != 2
        if not keep and not terrain:
            n0 = m.FaceNormals[cf[0]]; n1 = m.FaceNormals[cf[1]]
            keep = (n0.X * n1.X + n0.Y * n1.Y + n0.Z * n1.Z) < cos20
        if keep:
            ij = te.GetTopologyVertices(i)
            a = tv[ij.I]; b = tv[ij.J]
            segs.append((a.X, a.Y, a.Z, b.X, b.Y, b.Z))
    return segs

def _curve_lines(c):
    segs = []
    pl = None
    ok, p = c.TryGetPolyline()
    if ok: pl = p
    else:
        try:
            pc = c.ToPolyline(0, 0, 0.1, 0, 0, 0.05, 0, 0, True)
            if pc: pl = pc.ToPolyline()
        except Exception: pl = None
    if pl is None: return segs
    for i in range(pl.Count - 1):
        a = pl[i]; b = pl[i + 1]; segs.append((a.X, a.Y, a.Z, b.X, b.Y, b.Z))
    return segs

def _geom_lines(g, terrain, cache_key, cache):
    if cache_key is not None and cache_key in cache: return cache[cache_key]
    if isinstance(g, rg.Mesh): segs = _mesh_lines(g, terrain)
    elif isinstance(g, rg.Curve): segs = _curve_lines(g)
    elif isinstance(g, rg.Extrusion): segs = []; [segs.extend(_curve_lines(e.DuplicateCurve())) for e in g.ToBrep().Edges]
    elif isinstance(g, rg.Brep): segs = []; [segs.extend(_curve_lines(e.DuplicateCurve())) for e in g.Edges]
    else: segs = []
    if cache_key is not None: cache[cache_key] = segs
    return segs

def underlay_segs():
    """Visible lines of the whole model in plan, metres: [x1,y1,x2,y2,...]; terrain shows only its borders."""
    s = to_m()
    ters = set(o.Id for o in find_terrains())
    out = []; cache = {}
    def add(segs, xf):
        ident = xf.IsIdentity
        for (x1, y1, z1, x2, y2, z2) in segs:
            if not ident:
                p = rg.Point3d(x1, y1, z1); q = rg.Point3d(x2, y2, z2); p.Transform(xf); q.Transform(xf)
                x1, y1, x2, y2 = p.X, p.Y, q.X, q.Y
            if abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6: continue
            out.extend((_r3(x1 * s), _r3(y1 * s), _r3(x2 * s), _r3(y2 * s)))
    def walk(o, xf, terrain, depth):
        if len(out) >= MAX_UNDERLAY_SEGMENTS * 4 or depth > 40: return
        if o.IsHidden or not layer_visible(o.Attributes.LayerIndex): return
        g = o.Geometry
        if isinstance(g, rg.InstanceReferenceGeometry):
            d = doc().InstanceDefinitions.FindId(g.ParentIdefId)
            if d is None: return
            x2 = xf * g.Xform
            for c in d.GetObjects(): walk(c, x2, terrain, depth + 1)
        else:
            key = (str(o.Id), terrain) if depth > 0 else None   # block parts: reuse per definition object
            add(_geom_lines(g, terrain, key, cache), xf)
    for o in doc().Objects:
        if o.IsDeleted: continue
        try:
            if o.Attributes.IsInstanceDefinitionObject: continue
        except Exception: pass
        walk(o, rg.Transform.Identity, o.Id in ters, 0)
    return out

# ---------------------------------------------------------------- modifiers (port of import_modifiers / import_surfaces)
def _mod_layer(o):
    """The object's own layer (last part of the path = its SketchUp tag) says modifier."""
    return bool(MOD_RE.search(layer_name(o).split("::")[-1]))

def _mod_container(o):
    if MOD_RE.search(o.Attributes.Name or "") or _mod_layer(o): return True
    g = o.Geometry
    if isinstance(g, rg.InstanceReferenceGeometry):
        d = doc().InstanceDefinitions.FindId(g.ParentIdefId)
        if d is not None and MOD_RE.search(d.Name or ""): return True
    return False

def _mod_walk(fn):
    """fn(geometry, transform) for every object on a modifier layer or inside a modifier block; never the terrain
    itself or LAT Plan's own result."""
    skip = set(o.Id for o in find_terrains())
    def walk(o, xf, inside, depth):
        if depth > 40: return
        if depth == 0 and (o.Id in skip or o.Attributes.GetUserString("LAT_plan_output")): return
        g = o.Geometry
        if isinstance(g, rg.InstanceReferenceGeometry):
            d = doc().InstanceDefinitions.FindId(g.ParentIdefId)
            if d is None: return
            x2 = xf * g.Xform; ins = inside or _mod_container(o)
            for c in d.GetObjects(): walk(c, x2, ins, depth + 1)
        elif inside or _mod_layer(o):
            fn(g, xf)
    es = Rhino.DocObjects.ObjectEnumeratorSettings(); es.HiddenObjects = True; es.LockedObjects = True
    for o in doc().Objects.GetObjectList(es):
        if o.IsDeleted: continue
        try:
            if o.Attributes.IsInstanceDefinitionObject: continue
        except Exception: pass
        walk(o, rg.Transform.Identity, False, 0)

def modifier_segs():
    """[[x1,y1,z1,x2,y2,z2], ...] world metres: curves, and the borders/creases of meshes and polysurface edges."""
    s = to_m(); out = []
    def fn(g, xf):
        for (x1, y1, z1, x2, y2, z2) in _geom_lines(g, False, None, None):
            p = rg.Point3d(x1, y1, z1); q = rg.Point3d(x2, y2, z2); p.Transform(xf); q.Transform(xf)
            if p.DistanceTo(q) < 1e-9: continue
            out.append([round(p.X * s, 5), round(p.Y * s, 5), round(p.Z * s, 5), round(q.X * s, 5), round(q.Y * s, 5), round(q.Z * s, 5)])
    _mod_walk(fn)
    return out

def modifier_tris():
    """Flat [x1,y1,z1, x2,y2,z2, x3,y3,z3, ...] world metres of meshes and polysurfaces on modifiers."""
    s = to_m(); out = []
    def fn(g, xf):
        if isinstance(g, rg.Mesh): ms = [g]
        elif isinstance(g, (rg.Brep, rg.Extrusion)):
            b = g if isinstance(g, rg.Brep) else g.ToBrep()
            try: ms = list(rg.Mesh.CreateFromBrep(b, rg.MeshingParameters.Default) or [])
            except Exception: ms = []
        elif isinstance(g, rg.SubD):
            try: ms = [rg.Mesh.CreateFromSubD(g, 2)]
            except Exception: ms = []
        else: return
        for m in ms:
            if m is None: continue
            V = m.Vertices; pts = []
            for i in range(V.Count):
                p = rg.Point3d(V[i]); p.Transform(xf); pts.append((round(p.X * s, 5), round(p.Y * s, 5), round(p.Z * s, 5)))
            for f in m.Faces:
                for tri in ((f.A, f.B, f.C), (f.A, f.C, f.D)) if f.IsQuad else ((f.A, f.B, f.C),):
                    for i in tri: out.extend(pts[i])
    _mod_walk(fn)
    return out

# ---------------------------------------------------------------- snapshot from above (port of snapshot)
def snapshot(req):
    """Top view of the model as a JPEG data URL, like SketchUp's snapshot; the user's view is put back after."""
    import System.Drawing as sd
    s = to_m(); k = 1.0 / s
    view = doc().Views.ActiveView
    if view is None: raise Exception("no active view")
    vp = view.ActiveViewport
    if req.get("site"):
        bb = doc().Objects.BoundingBoxVisible
        b = [bb.Min.X * s, bb.Min.Y * s, bb.Max.X * s, bb.Max.Y * s]; zt = bb.Max.Z
    else:
        b = [float(v) for v in req["bounds"]]; zt = doc().Objects.BoundingBoxVisible.Max.Z
    sz = vp.Size; a = float(sz.Width) / max(sz.Height, 1)
    px = req.get("px") or [1600]
    iw = int(min(max(int(px[0]), 400), 4096)); ih = max(int(round(iw / a)), 1)
    path = os.path.join(System.IO.Path.GetTempPath(), "lat_plan_snapshot.jpg")
    keep = Rhino.DocObjects.ViewportInfo(vp); keep_name = vp.Name
    try:
        vp.ChangeToParallelProjection(True)
        vp.SetProjection(Rhino.Display.DefinedViewportProjection.Top, None, False)
        box = rg.BoundingBox(rg.Point3d(b[0] * k, b[1] * k, zt - 1), rg.Point3d(b[2] * k, b[3] * k, zt))
        vp.ZoomBoundingBox(box)
        ok, l, r, bo, tp, n, f = vp.GetFrustum()
        c = vp.CameraLocation
        out_b = [(c.X + l) * s, (c.Y + bo) * s, (c.X + r) * s, (c.Y + tp) * s]
        bmp = view.CaptureToBitmap(sd.Size(iw, ih), False, False, False)
        if bmp is None: raise Exception("view capture failed")
        bmp.Save(path, sd.Imaging.ImageFormat.Jpeg); bmp.Dispose()
    finally:
        vp.SetViewProjection(keep, True)
        if vp.Name != keep_name: vp.Name = keep_name
        view.Redraw()
    with open(path, "rb") as fh: data = base64.b64encode(fh.read()).decode()
    return {"url": "data:image/jpeg;base64," + data, "bounds": out_b, "mode": req.get("mode"), "w": iw, "site": bool(req.get("site"))}

# ---------------------------------------------------------------- coloured faces seen from above (materials view)
def _hex(c):
    return "#%02x%02x%02x" % (c.R, c.G, c.B)

def colour_of(a, inh=None):
    m = material_of(a)
    if m is not None: return _hex(m.DiffuseColor), m
    try:
        if int(a.ColorSource) == 1: return _hex(a.ObjectColor), None
        return _hex(doc().Layers[a.LayerIndex].Color), None
    except Exception:
        return "#cccccc", None

def coloured_faces(photo_mat_index=None):
    """Port of send_materials: every non-vertical face (mesh faces; polysurfaces through their render mesh), colour
    seen from above, sorted by height. Flat list per face: colour index (negative = the photo shows instead), 1 loop,
    n, x1, y1, ... (counter-clockwise), in metres rounded to cm."""
    s = to_m(); ters = set(o.Id for o in find_terrains())
    cols = {}; recs = []
    def faces_of(g):
        if isinstance(g, rg.Mesh): return [g]
        if isinstance(g, (rg.Brep, rg.Extrusion)):
            b = g if isinstance(g, rg.Brep) else g.ToBrep()
            try: return list(rg.Mesh.CreateFromBrep(b, rg.MeshingParameters.Minimal) or [])
            except Exception: return []
        return []
    def walk(o, xf, inh_col, terrain, depth):
        if len(recs) >= MAX_MAT_FACES or depth > 40: return
        if o.IsHidden or not layer_visible(o.Attributes.LayerIndex): return
        g = o.Geometry
        if isinstance(g, rg.InstanceReferenceGeometry):
            d = doc().InstanceDefinitions.FindId(g.ParentIdefId)
            if d is None: return
            for c in d.GetObjects(): walk(c, xf * g.Xform, inh_col, terrain, depth + 1)
            return
        ms = faces_of(g)
        if not ms: return
        hexc, mat = colour_of(o.Attributes)
        under = (mat is not None and photo_mat_index is not None and mat.Index == photo_mat_index) or terrain
        ci = cols.setdefault(hexc, len(cols))
        for m in ms:
            V = m.Vertices; pts = []
            for i in range(V.Count):
                p = rg.Point3d(V[i]); p.Transform(xf); pts.append((p.X * s, p.Y * s, p.Z * s))
            for f in m.Faces:
                idx = (f.A, f.B, f.C, f.D) if f.IsQuad else (f.A, f.B, f.C)
                P = [pts[i] for i in idx]
                a2 = 0.0
                for k in range(len(P)):
                    q = P[(k + 1) % len(P)]; a2 += P[k][0] * q[1] - q[0] * P[k][1]
                if abs(a2) < 1e-6: continue          # vertical: a line from above
                if a2 < 0: P = P[::-1]
                rec = [-(ci + 1) if under else ci, 1, len(P)]
                for p in P: rec += [round(p[0], 2), round(p[1], 2)]
                recs.append((sum(p[2] for p in P) / len(P), rec))
                if len(recs) >= MAX_MAT_FACES: return
    for o in doc().Objects:
        if o.IsDeleted: continue
        try:
            if o.Attributes.IsInstanceDefinitionObject: continue
        except Exception: pass
        walk(o, rg.Transform.Identity, None, o.Id in ters, 0)
    recs.sort(key=lambda r: r[0])
    flat = []
    for _, r in recs: flat.extend(r)
    return list(cols.keys()), flat, len(recs)

# ---------------------------------------------------------------- view, terrain height
def camera_view():
    v = doc().Views.ActiveView
    if v is None: return None
    vp = v.ActiveViewport
    d = vp.CameraDirection; d.Unitize()
    if d.Z > -0.9998: return None
    s = to_m()
    ok, l, r, b, t, n, f = vp.GetFrustum()
    if not ok: return None
    w = (r - l); h = (t - b)
    if vp.IsPerspectiveProjection:
        dist = vp.CameraLocation.DistanceTo(vp.CameraTarget)
        w = w * dist / n; h = h * dist / n
    eye = vp.CameraLocation
    return {"cx": eye.X * s, "cy": eye.Y * s, "width": w * s, "height": h * s}

class TerrainZ:
    def __init__(self):
        self.tris = []; self.grid = {}
        for o, tris in terrain_triangles():
            for w, _ in tris: self.tris.append([c for p in w for c in p])
        for i, w in enumerate(self.tris):
            x0, x1 = min(w[0], w[3], w[6]), max(w[0], w[3], w[6]); y0, y1 = min(w[1], w[4], w[7]), max(w[1], w[4], w[7])
            for gx in range(int(math.floor(x0 / 5.0)), int(math.floor(x1 / 5.0)) + 1):
                for gy in range(int(math.floor(y0 / 5.0)), int(math.floor(y1 / 5.0)) + 1):
                    self.grid.setdefault((gx, gy), []).append(i)

    def z(self, x, y):
        best = None
        for i in self.grid.get((int(math.floor(x / 5.0)), int(math.floor(y / 5.0))), []):
            w = self.tris[i]
            d = (w[4] - w[7]) * (w[0] - w[6]) + (w[6] - w[3]) * (w[1] - w[7])
            if abs(d) < 1e-14: continue
            l1 = ((w[4] - w[7]) * (x - w[6]) + (w[6] - w[3]) * (y - w[7])) / d
            l2 = ((w[7] - w[1]) * (x - w[6]) + (w[0] - w[6]) * (y - w[7])) / d
            l3 = 1 - l1 - l2
            if l1 < -1e-9 or l2 < -1e-9 or l3 < -1e-9: continue
            zz = l1 * w[2] + l2 * w[5] + l3 * w[8]
            if best is None or zz > best: best = zz
        return None if best is None else round(best, 4)
