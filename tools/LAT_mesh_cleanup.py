#! python 3
# LAT mesh cleanup (LATMC-5) - Rhino 9
# Cleans imported mesh geometry (SketchUp/DWG/round-trip exports) so edges display like SketchUp:
#   per tag + material, meshes that touch (within 1 cm) are joined into one mesh;
#   points closer than 1 cm are snapped together; collapsed and duplicate faces are removed
#   (one copy kept; two faces facing each other = hidden internal wall, both removed);
#   then welded, and split again only where faces meet at more than 20 degrees (real corners keep their line).
# Blocks: the meshes inside the block definition are cleaned (all copies of the block change). Breps are left alone.
# Textures: points are only merged where their texture coordinates match, so mapping is kept.
# Run: the Rhino-LAT panel, or type the alias meshclean
# One undo step undoes everything.
import math, time
import Rhino, System
import Rhino.Geometry as rg
import rhinoscriptsyntax as rs
from System.Collections.Generic import List

VERSION = "LATMC-5"
TOL_M = 0.01      # gaps and inaccuracies below this (metres) are treated as unwanted
ANGLE = 20.0      # degrees: sharper corners keep a visible edge

def snap_points(pts, tol):
    """Cluster points closer than tol. Returns rep index per point and rep positions."""
    cells = {}
    reps = []
    out = []
    for p in pts:
        cx, cy, cz = (int(math.floor(p[0] / tol)), int(math.floor(p[1] / tol)), int(math.floor(p[2] / tol)))
        best = -1; bd = tol
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for r in cells.get((cx + dx, cy + dy, cz + dz), ()):
                        q = reps[r]
                        d = math.sqrt((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2)
                        if d < bd:
                            bd = d; best = r
        if best < 0:
            best = len(reps); reps.append(p); cells.setdefault((cx, cy, cz), []).append(best)
        out.append(best)
    return out, reps

def clean(pts, uvs, faces, tol):
    """pts: [(x,y,z)], uvs: [(u,v)] or None, faces: [(a,b,c)] or [(a,b,c,d)].
    Returns new pts, uvs, faces and stats."""
    st = {"faces_in": len(faces), "points_in": len(pts)}
    rep, reps = snap_points(pts, tol)
    st["points_snapped"] = len(pts) - len(reps)
    # new vertex = (position rep, uv) so textures stay intact
    key = {}; npts = []; nuvs = [] if uvs is not None else None; vmap = []
    for i, r in enumerate(rep):
        k = (r, round(uvs[i][0], 4), round(uvs[i][1], 4)) if uvs is not None else (r,)
        if k not in key:
            key[k] = len(npts); npts.append(reps[r])
            if uvs is not None: nuvs.append(uvs[i])
        vmap.append(key[k])
    # remap faces, drop collapsed ones
    nf = []; degenerate = 0
    for f in faces:
        g = []
        for i in f:
            v = vmap[i]
            if not g or g[-1] != v: g.append(v)
        if len(g) > 1 and g[0] == g[-1]: g.pop()
        if len(set(g)) < 3 or len(g) != len(set(g)):
            if len(set(g)) >= 3:  # quad with a repeated corner -> triangle
                seen = []; [seen.append(x) for x in g if x not in seen]; g = seen
            else:
                degenerate += 1; continue
        nf.append(tuple(g))
    st["degenerate_removed"] = degenerate
    # duplicates by position (independent of UV)
    groups = {}
    for fi, f in enumerate(nf):
        ps = [rep_of for rep_of in (npos_key(npts[v]) for v in f)]
        k = tuple(sorted(ps))
        m = ps.index(min(ps)); o = tuple(ps[m:] + ps[:m])
        groups.setdefault(k, []).append((fi, o))
    keep = []; dup = 0; walls = 0
    for k, lst in groups.items():
        if len(lst) == 1:
            keep.append(lst[0][0]); continue
        byo = {}
        for fi, o in lst: byo.setdefault(o, []).append(fi)
        ors = sorted(byo.values(), key=len, reverse=True)
        if len(ors) == 1:
            keep.append(ors[0][0]); dup += len(ors[0]) - 1
        else:
            a, b = ors[0], ors[1]
            if len(a) == len(b):
                walls += 1; dup += len(a) + len(b) - 2
            else:
                keep.append(a[0]); dup += len(a) + len(b) - 1
    keep.sort()
    st["duplicates_removed"] = dup
    st["internal_walls_removed"] = walls
    nf = [nf[i] for i in keep]
    # drop unused vertices
    used = sorted({v for f in nf for v in f}); um = {o: n for n, o in enumerate(used)}
    npts = [npts[i] for i in used]
    if nuvs is not None: nuvs = [nuvs[i] for i in used]
    nf = [tuple(um[v] for v in f) for f in nf]
    st["faces_out"] = len(nf)
    return npts, nuvs, nf, st

def npos_key(p):
    return (round(p[0], 6), round(p[1], 6), round(p[2], 6))

def touch_groups(meshes_pts, keys, tol):
    """Union-find: meshes with the same key that share a point within tol end up in one group."""
    parent = list(range(len(meshes_pts)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    cells = {}
    for mi, pts in enumerate(meshes_pts):
        for p in pts:
            c = (int(math.floor(p[0] / tol)), int(math.floor(p[1] / tol)), int(math.floor(p[2] / tol)))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for mj in cells.get((c[0] + dx, c[1] + dy, c[2] + dz), ()):
                            if keys[mj] == keys[mi]:
                                a, b = find(mi), find(mj)
                                if a != b: parent[a] = b
            lst = cells.setdefault(c, [])
            if not lst or lst[-1] != mi: lst.append(mi)
    out = {}
    for i in range(len(meshes_pts)): out.setdefault(find(i), []).append(i)
    return list(out.values())

# ---------------------------------------------------------------- Rhino side
doc = Rhino.RhinoDoc.ActiveDoc

def mesh_data(m):
    pts = [(p.X, p.Y, p.Z) for p in m.Vertices]
    uvs = [(t.X, t.Y) for t in m.TextureCoordinates] if m.TextureCoordinates.Count == m.Vertices.Count and m.Vertices.Count else None
    faces = []
    for f in m.Faces:
        faces.append((f.A, f.B, f.C, f.D) if f.IsQuad else (f.A, f.B, f.C))
    return pts, uvs, faces

def build_mesh(pts, uvs, faces):
    m = rg.Mesh()
    for p in pts: m.Vertices.Add(p[0], p[1], p[2])
    if uvs is not None:
        for t in uvs: m.TextureCoordinates.Add(t[0], t[1])
    for f in faces:
        if len(f) == 4: m.Faces.AddFace(f[0], f[1], f[2], f[3])
        else: m.Faces.AddFace(f[0], f[1], f[2])
    m.Normals.ComputeNormals()
    # LATMC-5: weld like Rhino's Weld command, also across texture seams (points with different texture coordinates
    # were kept apart before, so those edges stayed visible as lines); then split again at real corners.
    m.Weld(math.radians(ANGLE))
    m.Unweld(math.radians(ANGLE), True)
    m.Compact()
    return m

def mat_key(a):
    # by NAME, not by index: imports often give every piece its own copy of the same material
    try: lay = doc.Layers[a.LayerIndex]
    except Exception: lay = None
    lname = lay.FullPath if lay else "?"
    src = int(a.MaterialSource)
    mi = a.MaterialIndex if src == 1 else (lay.RenderMaterialIndex if (lay and src == 0) else -1)
    try: mname = doc.Materials[mi].Name if mi >= 0 else ("(parent)" if src == 3 else "(default)")
    except Exception: mname = "#%d" % mi
    return (lname, mname)

def key_name(k):
    return "%s | %s" % k

def diagnose(data, keys, tol):
    """Why meshes were not joined: tag/material combinations, and touching pieces kept apart by them."""
    cnt = {}
    for k in keys: cnt[k] = cnt.get(k, 0) + 1
    print("  %d meshes, %d tag/material combinations:" % (len(keys), len(cnt)))
    for k, n in sorted(cnt.items(), key=lambda kv: -kv[1])[:8]:
        print("    %5d x  %s" % (n, key_name(k)))
    same = touch_groups([d[0] for d in data], [0] * len(keys), tol)
    blocked = sum(1 for g in same if len({keys[i] for i in g}) > 1)
    print("  ignoring tag/material, the %d meshes form %d touching groups; %d of these mix tags/materials" % (len(keys), len(same), blocked))

def clean_set(items, tol, total):
    """items: [(mesh, attributes)]. Returns [(new_mesh, attributes, member_indices)]."""
    data = [mesh_data(m) for m, _ in items]
    keys = [mat_key(a) for _, a in items]
    if len(items) > 1: diagnose(data, keys, tol)
    out = []
    for grp in touch_groups([d[0] for d in data], keys, tol):
        pts = []; uvs = []; faces = []; textured = all(data[i][1] is not None for i in grp)
        for i in grp:
            p, u, f = data[i]
            b = len(pts); pts += p
            if textured: uvs += u
            faces += [tuple(b + v for v in fc) for fc in f]
        np_, nu, nf, st = clean(pts, uvs if textured else None, faces, tol)
        st["joined"] = len(grp)
        for k, v in st.items(): total[k] = total.get(k, 0) + v
        if nf:
            out.append((build_mesh(np_, nu, nf), items[grp[0]][1], grp))
    return out

def run():
    ids = rs.GetObjects("Select meshes and blocks to clean (LAT mesh cleanup)", filter=32 | 4096, preselect=True)
    if not ids: return
    tol = TOL_M * Rhino.RhinoMath.UnitScale(Rhino.UnitSystem.Meters, doc.ModelUnitSystem)
    t0 = time.time()
    total = {}
    top = []      # (mesh, attributes, id)
    defs = {}     # idef index -> definition
    def add_def(idef):
        if idef is None or idef.Index in defs: return
        defs[idef.Index] = idef
        for o in idef.GetObjects():
            if isinstance(o.Geometry, rg.InstanceReferenceGeometry):
                add_def(doc.InstanceDefinitions.FindId(o.Geometry.ParentIdefId))
    for i in ids:
        o = doc.Objects.FindId(i)
        if o is None: continue
        g = o.Geometry
        if isinstance(g, rg.Mesh): top.append((g, o.Attributes, o.Id))
        elif isinstance(g, rg.InstanceReferenceGeometry):
            add_def(doc.InstanceDefinitions.FindId(g.ParentIdefId))
    rec = doc.BeginUndoRecord("LAT mesh cleanup")
    try:
        n_new = 0
        if top:
            res = clean_set([(m, a) for m, a, _ in top], tol, total)
            for m, a, grp in res:
                doc.Objects.AddMesh(m, a.Duplicate()); n_new += 1
            for _, _, oid in top: doc.Objects.Delete(oid, True)
        for idx, idef in defs.items():
            objs = idef.GetObjects()
            meshes = [(o.Geometry, o.Attributes) for o in objs if isinstance(o.Geometry, rg.Mesh)]
            if not meshes: continue
            geo = List[rg.GeometryBase](); att = List[Rhino.DocObjects.ObjectAttributes]()
            for o in objs:   # everything that is not a mesh stays as it is
                if not isinstance(o.Geometry, rg.Mesh):
                    geo.Add(o.Geometry.Duplicate()); att.Add(o.Attributes.Duplicate())
            for m, a, grp in clean_set(meshes, tol, total):
                geo.Add(m); att.Add(a.Duplicate()); n_new += 1
            if not doc.InstanceDefinitions.ModifyGeometry(idx, geo, att):
                print("LAT mesh cleanup: could not update block '%s'" % idef.Name)
    finally:
        doc.EndUndoRecord(rec)
    doc.Views.Redraw()
    print("LAT mesh cleanup %s: %d meshes -> %d (%d top-level, %d block definitions) in %.1f s" %
          (VERSION, total.get("joined", 0), n_new, len(top), len(defs), time.time() - t0))
    print("  faces %d -> %d | points snapped %d | duplicates removed %d | internal walls removed %d | collapsed faces removed %d" %
          (total.get("faces_in", 0), total.get("faces_out", 0), total.get("points_snapped", 0),
           total.get("duplicates_removed", 0), total.get("internal_walls_removed", 0), total.get("degenerate_removed", 0)))

if not globals().get("LAT_NO_RUN"):   # LAT mesh to polysurface loads this file for its cleanup functions
    run()
