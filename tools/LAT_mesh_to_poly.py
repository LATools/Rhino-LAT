#! python 3
# LAT mesh to polysurface (LATMP-1) - Rhino 9
# For buildings and other hard-edged massing: first the same cleanup as LAT mesh cleanup (join touching pieces of the
# same tag + material, snap gaps under 1 cm, remove duplicate faces and hidden walls), then each mesh becomes a
# polysurface: every flat area of one material becomes ONE face (holes kept), faces are joined.
# Result: Shaded "surface edges" show every real corner AND every material border (also where two materials meet on
# a flat wall), and no triangulation lines. Plants and other meshes stay meshes, so mesh naked edges can stay off.
# Works on loose meshes and inside blocks (all copies change). Meshes with too many non-flat faces (terrain, rocks,
# round things) are kept as cleaned meshes. One undo step.
import os, math, time
import Rhino, System
import Rhino.Geometry as rg
import rhinoscriptsyntax as rs
from System.Collections.Generic import List

VERSION = "LATMP-1"
FLAT_DEG = 1.0        # faces within this angle and ...
FLAT_DIST_M = 0.005   # ... this distance (metres) from a common plane count as one flat area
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

def regions(m, ang, dist):
    """Flood-fill faces into flat areas. Returns lists of face indices."""
    m.FaceNormals.ComputeFaceNormals()
    te = m.TopologyEdges
    nf = m.Faces.Count
    cos_t = math.cos(math.radians(ang))
    seen = [False] * nf
    out = []
    for s in range(nf):
        if seen[s]: continue
        n0 = rg.Vector3d(m.FaceNormals[s]); c0 = m.Faces.GetFaceCenter(s)
        pl = rg.Plane(c0, n0)
        reg = [s]; seen[s] = True; stack = [s]
        while stack:
            f = stack.pop()
            for e in te.GetEdgesForFace(f):
                for g in te.GetConnectedFaces(e):
                    if seen[g]: continue
                    ng = rg.Vector3d(m.FaceNormals[g])
                    if n0 * ng < cos_t: continue
                    if abs(pl.DistanceTo(m.Faces.GetFaceCenter(g))) > dist: continue
                    ok = True
                    fc = m.Faces[g]
                    for vi in ((fc.A, fc.B, fc.C, fc.D) if fc.IsQuad else (fc.A, fc.B, fc.C)):
                        if abs(pl.DistanceTo(rg.Point3d(m.Vertices[vi]))) > dist: ok = False; break
                    if not ok: continue
                    seen[g] = True; reg.append(g); stack.append(g)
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

def to_breps(m, tol):
    """Mesh -> list of polysurfaces, or None if it is not worth it (too many non-flat faces)."""
    m = m.DuplicateMesh()
    m.Weld(math.pi)                      # topology across the whole mesh
    m.Faces.CullDegenerateFaces()
    dist = FLAT_DIST_M * Rhino.RhinoMath.UnitScale(Rhino.UnitSystem.Meters, doc.ModelUnitSystem)
    regs = regions(m, FLAT_DEG, dist)
    if len(regs) > MAX_FACES: return None
    tv = m.TopologyVertices
    faces = []
    for reg in regs:
        crvs = []
        for loop in region_loops(m, reg):
            pts = [rg.Point3d(tv[i]) for i in loop] + [rg.Point3d(tv[loop[0]])]
            pl = rg.Polyline(pts); pl.ReduceSegments(tol * 0.1)
            crvs.append(rg.PolylineCurve(pl))
        if not crvs: continue
        bs = rg.Brep.CreatePlanarBreps(crvs, tol)
        if not bs:                       # not planar enough: keep its triangles as faces
            for f in reg:
                fc = m.Faces[f]
                vs = [rg.Point3d(m.Vertices[i]) for i in ((fc.A, fc.B, fc.C, fc.D) if fc.IsQuad else (fc.A, fc.B, fc.C))]
                b = rg.Brep.CreateFromCornerPoints(*(vs + [tol])) if len(vs) in (3, 4) else None
                if b: faces.append(b)
            continue
        faces.extend(bs)
    if not faces: return None
    joined = rg.Brep.JoinBreps(faces, tol * 2)
    return list(joined) if joined else faces

def convert(items, tol, total):
    """items: [(mesh, attributes)] -> [(geometry, attributes)]"""
    out = []
    hard = [(m, a) for m, a in items if not is_plant(a, m)]
    soft = [(m, a) for m, a in items if is_plant(a, m)]
    out += [(m.Duplicate(), a) for m, a in soft]
    for m, a, grp in MC["clean_set"](hard, tol, total):
        bs = to_breps(m, tol)
        if bs is None:
            out.append((m, a)); total["kept_mesh"] = total.get("kept_mesh", 0) + 1
        else:
            for b in bs: out.append((b, a))
            total["polysurfaces"] = total.get("polysurfaces", 0) + len(bs)
    return out

def run():
    ids = rs.GetObjects("Select building meshes / blocks to turn into polysurfaces (LAT)", filter=32 | 4096, preselect=True)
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
        if isinstance(g, rg.Mesh): top.append((g, o.Attributes, o.Id))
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
            meshes = [(o.Geometry, o.Attributes) for o in objs if isinstance(o.Geometry, rg.Mesh)]
            if not meshes: continue
            geo = List[rg.GeometryBase](); att = List[Rhino.DocObjects.ObjectAttributes]()
            for o in objs:
                if not isinstance(o.Geometry, rg.Mesh):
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
    print("  cleanup: %d meshes joined, duplicates %d, internal walls %d, points snapped %d" %
          (total.get("joined", 0), total.get("duplicates_removed", 0), total.get("internal_walls_removed", 0), total.get("points_snapped", 0)))

run()
