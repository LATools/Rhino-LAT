#! python 3
# LAT mesh to polysurface (LATMP-2) - Rhino 9
# For buildings and other hard-edged massing: first the same cleanup as LAT mesh cleanup (join touching pieces of the
# same tag + material, snap gaps under 1 cm, remove duplicate faces and hidden walls), then each mesh becomes a
# polysurface: every flat area of one material becomes ONE face (holes kept), faces are joined.
# Result: Shaded "surface edges" show every real corner AND every material border (also where two materials meet on
# a flat wall), and no triangulation lines. Plants and other meshes stay meshes, so mesh naked edges can stay off.
# Works on loose meshes and inside blocks (all copies change). Meshes with too many non-flat faces (terrain, rocks,
# round things) are kept as cleaned meshes. Polysurfaces can be run again (they are meshed and rebuilt). One undo step.
# LATMP-2: flat areas within 5 deg / 5 cm (massing accuracy), and each area made truly flat: every corner moves to
# where the planes of its areas meet (a few cm at most), so faces stay closed. LATMP-1 (1 deg / 5 mm) left slightly
# uneven roofs split into faces with faint lines between them.
import os, math, time
import Rhino, System
import Rhino.Geometry as rg
import rhinoscriptsyntax as rs
from System.Collections.Generic import List

VERSION = "LATMP-2"
FLAT_DEG = 5.0        # faces within this angle and ...
FLAT_DIST_M = 0.05    # ... this distance (metres) from a common plane count as one flat area
MAX_MOVE_M = 0.15     # a corner is moved onto the planes only if that moves it less than this
MAX_FACES = 3000      # a mesh that would give more polysurface faces than this stays a mesh
PLANT = ("veget", "tree", "grupper", "cutout", "plant", "busk", "trær", "tre ")

doc = Rhino.RhinoDoc.ActiveDoc
HERE = os.path.dirname(os.path.abspath(__file__))

def load_cleanup():
    ns = {"__name__": "lat_mesh_cleanup", "LAT_NO_RUN": True, "__file__": os.path.join(HERE, "LAT_mesh_cleanup.py")}
    with open(ns["__file__"], encoding="utf-8") as f:
        exec(compile(f.read(), ns["__file__"], "exec"), ns)
    return ns

MC = load_cleanup()

def is_plant(a, m):
    try: n = doc.Layers[a.LayerIndex].FullPath.lower()
    except Exception: n = ""
    return any(k in n for k in PLANT)

def face_pts(m, f):
    fc = m.Faces[f]
    return [rg.Point3d(m.Vertices[i]) for i in ((fc.A, fc.B, fc.C, fc.D) if fc.IsQuad else (fc.A, fc.B, fc.C))]

def face_area_vec(vs):
    n = rg.Vector3d(0, 0, 0)
    for k in range(1, len(vs) - 1): n += rg.Vector3d.CrossProduct(vs[k] - vs[0], vs[k + 1] - vs[0])
    return n * 0.5

def regions(m, ang, dist):
    """Flood-fill faces into flat areas, largest faces first. Each new face is compared with the plane fitted to the
    area so far (not with the first face), so slightly uneven surfaces grow into one area. Returns face index lists."""
    te = m.TopologyEdges
    nf = m.Faces.Count
    cos_t = math.cos(math.radians(ang))
    pts = [face_pts(m, f) for f in range(nf)]
    av = [face_area_vec(p) for p in pts]
    order = sorted(range(nf), key=lambda f: -av[f].Length)
    seen = [False] * nf
    out = []
    for s in order:
        if seen[s]: continue
        ref = rg.Vector3d(av[s])
        N = rg.Vector3d(av[s]); A = av[s].Length
        C = rg.Vector3d(0, 0, 0)
        for p in pts[s]: C += rg.Vector3d(p) * (A / len(pts[s]))
        reg = [s]; seen[s] = True; stack = [s]
        while stack:
            f = stack.pop()
            for e in te.GetEdgesForFace(f):
                for g in te.GetConnectedFaces(e):
                    if seen[g]: continue
                    ag = av[g]; la = ag.Length
                    if la <= 0: continue
                    n = rg.Vector3d(N); n.Unitize()
                    if abs(n * ag) / la < cos_t: continue          # flipped faces (common in imports) count too
                    c = rg.Point3d(C * (1.0 / A)) if A > 0 else pts[s][0]
                    d0 = n * rg.Vector3d(c)
                    if any(abs(n * rg.Vector3d(p) - d0) > dist for p in pts[g]): continue
                    seen[g] = True; reg.append(g); stack.append(g)
                    N += ag if ag * ref >= 0 else -ag
                    A += la
                    for p in pts[g]: C += rg.Vector3d(p) * (la / len(pts[g]))
        out.append(reg)
    return out

def region_loops(m, reg):
    """Boundary loops (topology vertex index lists) of a set of faces."""
    te = m.TopologyEdges
    inset = set(reg)
    nxt = {}
    edges = set()
    for f in reg:
        for e in te.GetEdgesForFace(f):
            if e in edges: continue
            cf = te.GetConnectedFaces(e)
            if sum(1 for g in cf if g in inset) == 1:
                edges.add(e)
    adj = {}
    for e in edges:
        iv = te.GetTopologyVertices(e)
        adj.setdefault(iv.I, []).append(iv.J); adj.setdefault(iv.J, []).append(iv.I)
    loops = []
    used = set()
    for e in edges:
        iv = te.GetTopologyVertices(e)
        key = (min(iv.I, iv.J), max(iv.I, iv.J))
        if key in used: continue
        loop = [iv.I, iv.J]; used.add(key)
        while True:
            a, b = loop[-2], loop[-1]
            cand = [c for c in adj.get(b, []) if (min(b, c), max(b, c)) not in used]
            if not cand: break
            c = cand[0]; used.add((min(b, c), max(b, c)))
            if c == loop[0]: break
            loop.append(c)
        if len(loop) >= 3: loops.append(loop)
    return loops

def fit_plane(m, reg):
    """Area-weighted plane through a set of faces: (normal, d) with normal . p = d."""
    n = rg.Vector3d(0, 0, 0); c = rg.Vector3d(0, 0, 0); area = 0.0
    ref = rg.Vector3d(m.FaceNormals[reg[0]])
    for f in reg:
        fc = m.Faces[f]
        vs = [rg.Point3d(m.Vertices[i]) for i in ((fc.A, fc.B, fc.C, fc.D) if fc.IsQuad else (fc.A, fc.B, fc.C))]
        for k in range(1, len(vs) - 1):
            cr = rg.Vector3d.CrossProduct(vs[k] - vs[0], vs[k + 1] - vs[0])
            a = cr.Length * 0.5
            n += cr if cr * ref >= 0 else -cr; area += a
            c += (rg.Vector3d(vs[0]) + rg.Vector3d(vs[k]) + rg.Vector3d(vs[k + 1])) * (a / 3.0)
    if area <= 0 or not n.Unitize(): return None
    c = c * (1.0 / area)
    return (n, n * c)

def solve3(A, b):
    det = (A[0][0] * (A[1][1] * A[2][2] - A[1][2] * A[2][1]) - A[0][1] * (A[1][0] * A[2][2] - A[1][2] * A[2][0])
           + A[0][2] * (A[1][0] * A[2][1] - A[1][1] * A[2][0]))
    if abs(det) < 1e-18: return None
    out = []
    for col in range(3):
        M = [row[:] for row in A]
        for r in range(3): M[r][col] = b[r]
        out.append((M[0][0] * (M[1][1] * M[2][2] - M[1][2] * M[2][1]) - M[0][1] * (M[1][0] * M[2][2] - M[1][2] * M[2][0])
                    + M[0][2] * (M[1][0] * M[2][1] - M[1][1] * M[2][0])) / det)
    return out

def snap_to_planes(p0, planes, max_move):
    """Point closest to p0 that lies on all planes (least squares, slightly tied to p0)."""
    lam = 1e-4
    A = [[lam if r == c else 0.0 for c in range(3)] for r in range(3)]
    b = [lam * p0.X, lam * p0.Y, lam * p0.Z]
    for n, d in planes:
        nv = (n.X, n.Y, n.Z)
        for r in range(3):
            b[r] += nv[r] * d
            for c in range(3): A[r][c] += nv[r] * nv[c]
    x = solve3(A, b)
    if x is None: return p0
    q = rg.Point3d(x[0], x[1], x[2])
    return q if q.DistanceTo(p0) <= max_move else p0

def to_breps(m, tol, total):
    """Mesh -> list of polysurfaces, or None if it is not worth it (too many non-flat faces)."""
    m = m.DuplicateMesh()
    m.Weld(math.pi)                      # topology across the whole mesh
    m.Faces.CullDegenerateFaces()
    m.FaceNormals.ComputeFaceNormals()
    sc_ = Rhino.RhinoMath.UnitScale(Rhino.UnitSystem.Meters, doc.ModelUnitSystem)
    regs = regions(m, FLAT_DEG, FLAT_DIST_M * sc_)
    if len(regs) > MAX_FACES: return None
    tv = m.TopologyVertices
    planes = [fit_plane(m, reg) for reg in regs]
    # which areas touch each corner
    vregs = {}
    for ri, reg in enumerate(regs):
        for f in reg:
            for tvi in tv.IndicesFromFace(f): vregs.setdefault(tvi, set()).add(ri)
    pos = {}
    def corner(i):
        if i not in pos:
            pl = [planes[r] for r in vregs.get(i, ()) if planes[r] is not None]
            p0 = rg.Point3d(tv[i])
            pos[i] = snap_to_planes(p0, pl, MAX_MOVE_M * sc_) if pl else p0
            if pos[i].DistanceTo(p0) > tol * 0.01: total["corners_moved"] = total.get("corners_moved", 0) + 1
        return pos[i]
    faces = []
    for reg in regs:
        crvs = []
        for loop in region_loops(m, reg):
            pts = [corner(i) for i in loop] + [corner(loop[0])]
            pl = rg.Polyline(pts); pl.ReduceSegments(tol * 0.1)
            if pl.Count >= 4: crvs.append(rg.PolylineCurve(pl))
        bs = rg.Brep.CreatePlanarBreps(crvs, tol) if crvs else None
        if not bs:                       # could not be made flat: keep its triangles as faces
            total["not_flat_areas"] = total.get("not_flat_areas", 0) + 1
            for f in reg:
                fc = m.Faces[f]
                vs = [rg.Point3d(m.Vertices[i]) for i in ((fc.A, fc.B, fc.C, fc.D) if fc.IsQuad else (fc.A, fc.B, fc.C))]
                b = rg.Brep.CreateFromCornerPoints(*(vs + [tol])) if len(vs) in (3, 4) else None
                if b: faces.append(b)
            continue
        total["flat_areas"] = total.get("flat_areas", 0) + 1
        faces.extend(bs)
    if not faces: return None
    joined = rg.Brep.JoinBreps(faces, tol * 2)
    return list(joined) if joined else faces

def brep_to_mesh(b):
    mp = Rhino.Geometry.MeshingParameters.Minimal
    ms = rg.Mesh.CreateFromBrep(b, mp)
    if not ms: return None
    m = rg.Mesh()
    for x in ms: m.Append(x)
    m.Normals.ComputeNormals(); m.Compact()
    return m

def convert(items, tol, total):
    """items: [(mesh or polysurface, attributes)] -> [(geometry, attributes)]"""
    out = []
    conv = []
    for g, a in items:
        if isinstance(g, rg.Brep):
            m = brep_to_mesh(g)
            if m is None: out.append((g.Duplicate(), a))
            else: conv.append((m, a))
        else: conv.append((g, a))
    items = conv
    hard = [(m, a) for m, a in items if not is_plant(a, m)]
    soft = [(m, a) for m, a in items if is_plant(a, m)]
    out += [(m.Duplicate(), a) for m, a in soft]
    for m, a, grp in MC["clean_set"](hard, tol, total):
        bs = to_breps(m, tol, total)
        if bs is None:
            out.append((m, a)); total["kept_mesh"] = total.get("kept_mesh", 0) + 1
        else:
            for b in bs: out.append((b, a))
            total["polysurfaces"] = total.get("polysurfaces", 0) + len(bs)
    return out

def run():
    ids = rs.GetObjects("Select building meshes / blocks to turn into polysurfaces (LAT)", filter=8 | 16 | 32 | 4096, preselect=True)
    if not ids: return
    tol = MC["TOL_M"] * Rhino.RhinoMath.UnitScale(Rhino.UnitSystem.Meters, doc.ModelUnitSystem)
    btol = doc.ModelAbsoluteTolerance
    t0 = time.time()
    total = {}
    top = []; defs = {}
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
        if isinstance(g, (rg.Mesh, rg.Brep)): top.append((g, o.Attributes, o.Id))
        elif isinstance(g, rg.InstanceReferenceGeometry): add_def(doc.InstanceDefinitions.FindId(g.ParentIdefId))
    def add(g, a):
        return doc.Objects.AddBrep(g, a) if isinstance(g, rg.Brep) else doc.Objects.AddMesh(g, a)
    rec = doc.BeginUndoRecord("LAT mesh to polysurface")
    try:
        if top:
            for g, a in convert([(m, at) for m, at, _ in top], tol, total): add(g, a.Duplicate())
            for _, _, oid in top: doc.Objects.Delete(oid, True)
        for idx, idef in defs.items():
            objs = idef.GetObjects()
            meshes = [(o.Geometry, o.Attributes) for o in objs if isinstance(o.Geometry, (rg.Mesh, rg.Brep))]
            if not meshes: continue
            geo = List[rg.GeometryBase](); att = List[Rhino.DocObjects.ObjectAttributes]()
            for o in objs:
                if not isinstance(o.Geometry, (rg.Mesh, rg.Brep)):
                    geo.Add(o.Geometry.Duplicate()); att.Add(o.Attributes.Duplicate())
            for g, a in convert(meshes, tol, total):
                geo.Add(g); att.Add(a.Duplicate())
            if not doc.InstanceDefinitions.ModifyGeometry(idx, geo, att):
                print("LAT mesh to polysurface: could not update block '%s'" % idef.Name)
    finally:
        doc.EndUndoRecord(rec)
    doc.Views.Redraw()
    print("LAT mesh to polysurface %s: %d polysurfaces, %d meshes kept as mesh (too round), %d block definitions, %.1f s" %
          (VERSION, total.get("polysurfaces", 0), total.get("kept_mesh", 0), len(defs), time.time() - t0))
    print("  flat areas %d (corners moved onto their planes: %d) | areas that could not be made flat, kept as triangles: %d" %
          (total.get("flat_areas", 0), total.get("corners_moved", 0), total.get("not_flat_areas", 0)))
    print("  cleanup: %d meshes joined, duplicates %d, internal walls %d, points snapped %d" %
          (total.get("joined", 0), total.get("duplicates_removed", 0), total.get("internal_walls_removed", 0), total.get("points_snapped", 0)))

run()
