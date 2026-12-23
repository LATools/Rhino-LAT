# LAT Plan for Rhino - Update terrain (LPD-1)
# Rhino version of the SketchUp drape: the plan window sends the regions (2D outlines per material, metres) and the
# grading (terrain triangles to replace and the new ones). Here:
#   1. the original terrain (the "ter" object, never changed) is read as triangles, the grading swapped in;
#   2. the region outlines are projected straight down onto it and cut into it (Rhino's own mesh splitting);
#   3. every piece gets the material of the region it lies in (or keeps the terrain's own, e.g. the orthophoto);
#   4. the result is ONE MESH PER MATERIAL on layer "LAT Plan terrain"; the original terrain is hidden, not changed.
# Restore deletes the result and shows the original again.
import math, json, time
import Rhino, System
import Rhino.Geometry as rg
from System.Collections.Generic import List

VERSION = "LPD-6"
# LPD-6: Rhino copies the photo material for every new result mesh; the copies the previous result used are
# deleted once nothing uses them (they piled up, 4 per update). Same in Restore.
# LPD-5: faster face labelling: region edges bucketed in 1 m bands of y, so a point only tests nearby edges;
# timings per step in the stats.
# LPD-4: a new graded triangle takes the material of the replaced triangle under its centre (photo tiles),
# not the most common one: the wrong tile showed the bare base colour (beige).
# LPD-3: meshes are cleaned (degenerate faces, unused points) and checked before they are added; Rhino silently
# refuses invalid meshes, which left whole materials out (holes in the terrain).
# LPD-2: every face is labelled by its own centre (LPD-1 labelled whole split pieces by one face: where an outline did
# not close on the mesh, a whole piece took one material and large wrong areas appeared).
OUT_LAYER = "LAT Plan terrain"
TAG = "LAT_plan_output"        # user string on result objects
HIDDEN = "LAT_plan_hidden"     # user string on original terrain objects hidden by an update

def doc(): return Rhino.RhinoDoc.ActiveDoc

def unit():   # metres -> model units
    return Rhino.RhinoMath.UnitScale(Rhino.UnitSystem.Meters, doc().ModelUnitSystem)

# ---------------------------------------------------------------- point in region (even-odd over all rings)
def pip(x, y, ring):
    inside = False; n = len(ring); j = n - 1
    for i in range(n):
        xi, yi = ring[i]; xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi: inside = not inside
        j = i
    return inside

class RegionIndex:
    def __init__(self, regions):
        self.regs = []
        for ri, r in enumerate(regions):
            rings = [[(float(p[0]), float(p[1])) for p in ring] for ring in r.get("paths", []) if len(ring) >= 3]
            if not rings: continue
            xs = [p[0] for g in rings for p in g]; ys = [p[1] for g in rings for p in g]
            self.regs.append((ri, rings, (min(xs), min(ys), max(xs), max(ys))))

        # edges of every region bucketed by 1 m bands of y (a crossing test only needs edges spanning that y)
        self.band = 1.0; self.bands = []
        for ri, rings, b in self.regs:
            bk = {}
            for g in rings:
                n = len(g)
                for i in range(n):
                    x1, y1 = g[i - 1]; x2, y2 = g[i]
                    if y1 == y2: continue
                    e = (x1, y1, x2, y2)
                    for k in range(int(math.floor(min(y1, y2) / self.band)), int(math.floor(max(y1, y2) / self.band)) + 1):
                        bk.setdefault(k, []).append(e)
            self.bands.append(bk)

    def label(self, x, y):
        """index of the region containing (x, y) in metres; regions from the window are disjoint"""
        k = int(math.floor(y / self.band))
        for (ri, rings, b), bk in zip(self.regs, self.bands):
            if x < b[0] or x > b[2] or y < b[1] or y > b[3]: continue
            inside = False
            for x1, y1, x2, y2 in bk.get(k, ()):
                if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1: inside = not inside
            if inside: return ri
        return None

# ---------------------------------------------------------------- materials
def hex_color(h):
    h = (h or "#cccccc").lstrip("#")
    try: return System.Drawing.Color.FromArgb(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except Exception: return System.Drawing.Color.LightGray

def region_material(r):
    """Rhino material for a plan material (by name 'LAT <name>'), colour kept in step with the plan."""
    name = "LAT " + (r.get("name") or r.get("mat") or "material")
    mats = doc().Materials
    idx = mats.Find(name, True)
    col = hex_color(r.get("color"))
    if idx < 0:
        m = Rhino.DocObjects.Material(); m.Name = name; m.DiffuseColor = col
        idx = mats.Add(m)
    else:
        m = mats[idx]
        if m.DiffuseColor.ToArgb() != col.ToArgb():
            m2 = m.Duplicate() if hasattr(m, "Duplicate") else Rhino.DocObjects.Material(m)
            m2.DiffuseColor = col; mats.Modify(m2, idx, True)
    return idx

def out_layer():
    L = doc().Layers
    i = L.FindByFullPath(OUT_LAYER, -1)
    if i < 0:
        l = Rhino.DocObjects.Layer(); l.Name = OUT_LAYER; i = L.Add(l)
    return i

# ---------------------------------------------------------------- the terrain with the grading swapped in
def terrain_mesh(R, ter, grade):
    """One mesh (model units) of a terrain object: its triangles, grading applied. Returns (mesh, face materials)."""
    k = unit(); s = 1.0 / k
    tris = []
    for m, xf, a in R.walk_meshes(ter):
        mat = R.material_of(a)
        mi = mat.Index if mat is not None else -1
        V = m.Vertices; pts = []
        for i in range(V.Count):
            p = rg.Point3d(V[i]); p.Transform(xf); pts.append((p.X, p.Y, p.Z))
        for f in m.Faces:
            for t in ((f.A, f.B, f.C), (f.A, f.C, f.D)) if f.IsQuad else ((f.A, f.B, f.C),):
                tris.append(([pts[t[0]], pts[t[1]], pts[t[2]]], mi))
    stats = {"terrain_tris": len(tris)}
    entry = (grade or {}).get(str(ter.Id))
    if entry and entry.get("tris"):
        rm = set(entry.get("remove") or [])
        keymat = {}; kept = []; corners = []; removed = 0; old = []
        for w, mi in tris:
            key = R.tri_key([(p[0] * s, p[1] * s, p[2] * s) for p in w])
            if key in rm:
                removed += 1; keymat[key] = mi; corners.extend(w); old.append((w, mi)); continue
            kept.append((w, mi))
        if removed != len(rm):
            stats["grade"] = "SKIPPED (terrain changed: %d/%d triangles found)" % (removed, len(rm))
        else:
            # snap new corners within 2 mm to the corners of replaced triangles, so they join the kept terrain
            cell = 0.1 * k; grid = {}
            for c in set(corners): grid.setdefault((int(math.floor(c[0] / cell)), int(math.floor(c[1] / cell))), []).append(c)
            tol = 0.002 * k
            fallback_mi = max(set(keymat.values()), key=list(keymat.values()).count) if keymat else -1
            # plan grid of replaced triangles, to find the one under a new triangle's centre
            gc = 5.0 * k; tg = {}
            for w, mi in old:
                xs = [q[0] for q in w]; ys = [q[1] for q in w]
                for ax in range(int(math.floor(min(xs) / gc)), int(math.floor(max(xs) / gc)) + 1):
                    for ay in range(int(math.floor(min(ys) / gc)), int(math.floor(max(ys) / gc)) + 1):
                        tg.setdefault((ax, ay), []).append((w, mi))
            def under(x, y):
                best = None; bd = None
                for w, mi in tg.get((int(math.floor(x / gc)), int(math.floor(y / gc))), ()):
                    (x1, y1, _), (x2, y2, _), (x3, y3, _) = w
                    dd = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
                    if abs(dd) < 1e-12: continue
                    l1 = ((y2 - y3) * (x - x3) + (x3 - x2) * (y - y3)) / dd
                    l2 = ((y3 - y1) * (x - x3) + (x1 - x3) * (y - y3)) / dd
                    e = -min(l1, l2, 1 - l1 - l2)
                    if e <= 0: return mi
                    if bd is None or e < bd: bd = e; best = mi
                return best
            for item in entry["tris"]:
                v = item[0]; key = item[1] if len(item) > 1 else None
                pts = []
                for j in range(3):
                    p = (float(v[3 * j]) * k, float(v[3 * j + 1]) * k, float(v[3 * j + 2]) * k)
                    gx, gy = int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell)); best = None; bd = tol
                    for ax in (gx - 1, gx, gx + 1):
                        for ay in (gy - 1, gy, gy + 1):
                            for c in grid.get((ax, ay), ()):
                                d = math.hypot(c[0] - p[0], c[1] - p[1])
                                if d < bd: bd = d; best = c
                    if best is not None:
                        p = best if abs(p[2] - best[2]) < 0.005 * k else (best[0], best[1], p[2])
                    pts.append(p)
                mi = keymat.get(key)
                if mi is None:
                    mi = under(sum(q[0] for q in pts) / 3.0, sum(q[1] for q in pts) / 3.0)
                    if mi is None: mi = fallback_mi
                kept.append((pts, mi))
            stats["grade"] = "replaced %d with %d" % (removed, len(entry["tris"]))
            tris = kept
    m = rg.Mesh(); fm = []
    vmap = {}
    for w, mi in tris:
        ids = []
        for p in w:
            kk = (round(p[0] * 2000), round(p[1] * 2000), round(p[2] * 2000))
            if kk not in vmap: vmap[kk] = m.Vertices.Add(p[0], p[1], p[2])
            ids.append(vmap[kk])
        if ids[0] != ids[1] and ids[1] != ids[2] and ids[0] != ids[2]:
            m.Faces.AddFace(ids[0], ids[1], ids[2]); fm.append(mi)
    m.Normals.ComputeNormals()
    return m, fm, stats

def extract(src, faces):
    """New mesh with the given faces of src."""
    m = rg.Mesh(); vm = {}
    for fi in faces:
        f = src.Faces[fi]
        ids = []
        for vi in ((f.A, f.B, f.C, f.D) if f.IsQuad else (f.A, f.B, f.C)):
            if vi not in vm:
                v = src.Vertices[vi]; vm[vi] = m.Vertices.Add(v.X, v.Y, v.Z)
            ids.append(vm[vi])
        if len(ids) == 4: m.Faces.AddFace(ids[0], ids[1], ids[2], ids[3])
        else: m.Faces.AddFace(ids[0], ids[1], ids[2])
    return m

# ---------------------------------------------------------------- cut, label, collect per material
def drape(R, regions, grade):
    t0 = time.time()
    k = unit(); s = 1.0 / k
    tol = max(doc().ModelAbsoluteTolerance, 0.001 * k)
    idx = RegionIndex(regions)
    rmat = {ri: region_material(regions[ri]) for ri, _, _ in idx.regs}
    results = []; stats_all = []
    for ter in R.find_terrains():
        tt = time.time()
        mesh, fm, st = terrain_mesh(R, ter, grade)
        st["t_mesh"] = round(time.time() - tt, 2); tt = time.time()
        # region outlines projected straight down onto the terrain (3D polylines on the mesh)
        crvs = List[rg.PolylineCurve]()
        bb = mesh.GetBoundingBox(True)
        ztop = bb.Max.Z + 10 * k
        for ri, rings, b in idx.regs:
            for g in rings:
                pl = rg.Polyline([rg.Point3d(x * k, y * k, ztop) for x, y in g] + [rg.Point3d(g[0][0] * k, g[0][1] * k, ztop)])
                pc = rg.PolylineCurve(pl)
                try: proj = rg.Curve.ProjectToMesh(pc, mesh, rg.Vector3d(0, 0, -1), tol)
                except Exception: proj = None
                for c in proj or []:
                    ok, p = c.TryGetPolyline()
                    if not ok:
                        q = c.ToPolyline(0, 0, 0.05, 0, 0, tol, 0, 0, True)
                        p = q.ToPolyline() if q else None
                    if p is not None and p.Count >= 2: crvs.Add(rg.PolylineCurve(p))
        st["outline_curves"] = crvs.Count
        st["t_project"] = round(time.time() - tt, 2); t_split = t_label = t_extract = 0.0
        # keep each face's original material through the split: one sub-mesh per original material
        groups = {}
        for fi, mi in enumerate(fm): groups.setdefault(mi, []).append(fi)
        per = {}   # material index -> list of meshes
        pieces_n = 0
        for mi, faces in groups.items():
            sub = mesh.DuplicateMesh()
            if len(groups) > 1:
                keep = set(faces)
                sub.Faces.DeleteFaces([i for i in range(mesh.Faces.Count) if i not in keep], True)
            parts = None; tt = time.time()
            if crvs.Count:
                try: parts = sub.SplitWithProjectedPolylines(crvs, tol)
                except Exception as ex: st["split_error"] = str(ex)
            parts = list(parts) if parts else [sub]
            t_split += time.time() - tt
            pieces_n += len(parts)
            for p in parts:
                if p.Faces.Count == 0: continue
                byt = {}; tt = time.time()
                for fi in range(p.Faces.Count):
                    c = p.Faces.GetFaceCenter(fi)
                    ri = idx.label(c.X * s, c.Y * s)
                    byt.setdefault(rmat[ri] if ri is not None else mi, []).append(fi)
                t_label += time.time() - tt; tt = time.time()
                for target, fl in byt.items():
                    per.setdefault(target, []).append(p if len(byt) == 1 else extract(p, fl))
                t_extract += time.time() - tt
        st["pieces"] = pieces_n
        st["t_split"] = round(t_split, 2); st["t_label"] = round(t_label, 2); st["t_extract"] = round(t_extract, 2)
        results.append((ter, per))
        stats_all.append(st)
    return results, stats_all, time.time() - t0

WRITE_LOG = []

def rebuild(src):
    """Plain copy of a mesh face by face (drops whatever made it invalid)."""
    m = rg.Mesh(); vm = {}
    for f in src.Faces:
        idx = (f.A, f.B, f.C, f.D) if f.IsQuad else (f.A, f.B, f.C)
        ids = []
        for vi in idx:
            if vi not in vm:
                v = src.Vertices[vi]; vm[vi] = m.Vertices.Add(v.X, v.Y, v.Z)
            ids.append(vm[vi])
        if len(set(ids)) < 3: continue
        if len(ids) == 4 and len(set(ids)) == 4: m.Faces.AddFace(ids[0], ids[1], ids[2], ids[3])
        else:
            u = list(dict.fromkeys(ids)); m.Faces.AddFace(u[0], u[1], u[2])
    m.Normals.ComputeNormals(); m.Compact()
    return m

def write(results):
    """Replace the previous result: one mesh per material on the output layer; original terrain hidden."""
    del WRITE_LOG[:]
    d = doc()
    old_mats = delete_outputs(d)
    li = out_layer(); n = 0
    for ter, per in results:
        for mi, parts in per.items():
            m = rg.Mesh()
            for p in parts: m.Append(p)
            m.Vertices.CombineIdentical(True, True)
            m.Faces.CullDegenerateFaces(); m.Vertices.CullUnused()
            m.Normals.ComputeNormals(); m.Compact()
            if not m.IsValid:
                ok, why = m.IsValidWithLog()
                WRITE_LOG.append("mesh for material %s invalid (%s); trying a rebuild" % (mi, (why or "").strip()[:200]))
                m = rebuild(m)
            a = Rhino.DocObjects.ObjectAttributes(); a.LayerIndex = li
            if mi is not None and mi >= 0:
                a.MaterialSource = Rhino.DocObjects.ObjectMaterialSource.MaterialFromObject; a.MaterialIndex = mi
            a.SetUserString(TAG, str(ter.Id)); a.Name = "LAT Plan terrain"
            gid = d.Objects.AddMesh(m, a)
            if gid == System.Guid.Empty: WRITE_LOG.append("mesh for material %s (%d faces) NOT added by Rhino" % (mi, m.Faces.Count))
            else: n += 1
        if not ter.IsHidden:
            ter.Attributes.SetUserString(HIDDEN, "1"); ter.CommitChanges()
            d.Objects.Hide(ter, True)
    drop_unused(d, old_mats)
    return n

def delete_outputs(d):
    """Delete the previous result; returns the material indices it used."""
    es = Rhino.DocObjects.ObjectEnumeratorSettings(); es.HiddenObjects = True; es.LockedObjects = True
    mats = set()
    for o in list(d.Objects.GetObjectList(es)):
        if o.Attributes.GetUserString(TAG):
            mats.add(o.Attributes.MaterialIndex); d.Objects.Delete(o, True)
    return mats

def drop_unused(d, mats):
    """Delete the given materials if no object, layer or block geometry uses them (not the plan's LAT materials)."""
    mats = set(i for i in mats if i is not None and i >= 0)
    if not mats: return
    es = Rhino.DocObjects.ObjectEnumeratorSettings(); es.HiddenObjects = True; es.LockedObjects = True
    for o in d.Objects.GetObjectList(es): mats.discard(o.Attributes.MaterialIndex)
    for l in d.Layers: mats.discard(l.RenderMaterialIndex)
    for idef in d.InstanceDefinitions:
        if idef is None or idef.IsDeleted: continue
        for o in idef.GetObjects(): mats.discard(o.Attributes.MaterialIndex)
    for i in mats:
        m = d.Materials[i]
        if m is None or m.IsDeleted or m.Name.startswith("LAT "): continue
        try:
            if not d.Materials.Delete(m): WRITE_LOG.append("material %d not deleted (in use?)" % i)
        except Exception as ex: WRITE_LOG.append("material %d not deleted: %s" % (i, ex))

def restore():
    d = doc()
    es = Rhino.DocObjects.ObjectEnumeratorSettings(); es.HiddenObjects = True
    n = sum(1 for o in d.Objects.GetObjectList(es) if o.Attributes.GetUserString(TAG))
    drop_unused(d, delete_outputs(d))
    s = Rhino.DocObjects.ObjectEnumeratorSettings(); s.HiddenObjects = True
    for o in d.Objects.GetObjectList(s):
        if o.Attributes.GetUserString(HIDDEN):
            d.Objects.Show(o, True)
            a = o.Attributes.Duplicate(); a.SetUserString(HIDDEN, None); d.Objects.ModifyAttributes(o, a, True)
    return n
