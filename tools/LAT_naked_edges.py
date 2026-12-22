#! python 3
# LAT naked edges (LATNE-1) - Rhino 9
# Toggles visible naked edges on the selected meshes / blocks (also everything inside the blocks, nested too).
# Use after Mesh cleanup on imported models with several materials: a Rhino mesh holds one material, so the border
# between roof and wall material is the end of two meshes (a naked edge), which normal Shaded does not draw.
# How: those objects get the display mode "LAT massing" (= Shaded with mesh edges and mesh naked edges on), in all
# viewports. If any selected object does not have it yet, all get it; otherwise it is removed from all.
# Installs "LAT massing" on this PC if it is missing. One undo step. Changing a block changes all its copies.
import Rhino, System
import Rhino.Geometry as rg
import rhinoscriptsyntax as rs
from System.Collections.Generic import List

VERSION = "LATNE-1"
MODE = "LAT massing"
DM = Rhino.Display.DisplayModeDescription
doc = Rhino.RhinoDoc.ActiveDoc

def massing_mode():
    """The LAT massing display mode, made from Shaded if missing; its edge settings are (re)set every time."""
    m = next((x for x in DM.GetDisplayModes() if x.EnglishName == MODE), None)
    if m is None:
        shaded = next((x for x in DM.GetDisplayModes() if x.EnglishName == "Shaded"), None)
        if shaded is None: raise Exception("no Shaded display mode to copy")
        m = DM.GetDisplayMode(DM.CopyDisplayMode(shaded.Id, MODE))
        print("LAT naked edges: display mode '%s' installed on this PC" % MODE)
    a = m.DisplayAttributes
    a.ShowMeshEdges = True
    a.ShowMeshNakedEdges = True
    if a.MeshNakedEdgeThickness < 1: a.MeshNakedEdgeThickness = 1   # a copy of Shaded may have 0 = not drawn
    DM.UpdateDisplayMode(m)
    return DM.GetDisplayMode(m.Id)

def has_mode(attr, mode):
    try: return attr.HasDisplayModeOverride(System.Guid.Empty) and attr.GetDisplayModeSetting(System.Guid.Empty) == mode.Id
    except Exception:
        try: return attr.HasDisplayModeOverride(System.Guid.Empty)
        except Exception: return False

def run():
    ids = rs.GetObjects("Select meshes / blocks to show or hide naked edges (LAT)", filter=8 | 16 | 32 | 4096, preselect=True)
    if not ids: return
    mode = massing_mode()
    top = []; defs = {}
    def add_def(d):
        if d is None or d.Index in defs: return
        defs[d.Index] = d
        for o in d.GetObjects():
            if isinstance(o.Geometry, rg.InstanceReferenceGeometry):
                add_def(doc.InstanceDefinitions.FindId(o.Geometry.ParentIdefId))
    for i in ids:
        o = doc.Objects.FindId(i)
        if o is None: continue
        if isinstance(o.Geometry, rg.InstanceReferenceGeometry):
            add_def(doc.InstanceDefinitions.FindId(o.Geometry.ParentIdefId))
        else:
            top.append(o)
    inner = [o for d in defs.values() for o in d.GetObjects() if not isinstance(o.Geometry, rg.InstanceReferenceGeometry)]
    targets = top + inner
    if not targets: print("LAT naked edges: nothing to change"); return
    turn_on = any(not has_mode(o.Attributes, mode) for o in targets)
    def change(a):
        a = a.Duplicate()
        if turn_on: a.SetDisplayModeOverride(mode)
        else: a.RemoveDisplayModeOverride()
        return a
    rec = doc.BeginUndoRecord("LAT naked edges")
    try:
        for o in top:
            doc.Objects.ModifyAttributes(o, change(o.Attributes), True)
        for idx, d in defs.items():
            geo = List[rg.GeometryBase](); att = List[Rhino.DocObjects.ObjectAttributes]()
            for o in d.GetObjects():
                geo.Add(o.Geometry.Duplicate())
                att.Add(o.Attributes.Duplicate() if isinstance(o.Geometry, rg.InstanceReferenceGeometry) else change(o.Attributes))
            if not doc.InstanceDefinitions.ModifyGeometry(idx, geo, att):
                print("LAT naked edges: could not change block '%s'" % d.Name)
    finally:
        doc.EndUndoRecord(rec)
    doc.Views.Redraw()
    print("LAT naked edges %s: %s on %d objects (%d loose, %d inside %d block definitions)" %
          (VERSION, "ON" if turn_on else "OFF", len(targets), len(top), len(inner), len(defs)))

run()
