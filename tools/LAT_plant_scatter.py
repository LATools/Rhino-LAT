#! python 3
# LAT plant scatter v1 (Rhino 9)
# Select a few plant blocks (e.g. 3 pines), then click points: each click places one of them
# at random, with a random rotation around Z and a random size. Enter finishes. Undo removes the batch.
import random
import Rhino
import scriptcontext as sc
import System

KEY = 'LAT_plant_scatter'
st = sc.sticky.get(KEY, {'smin': 0.8, 'smax': 1.2, 'seed': 0})


def pick_sources():
    go = Rhino.Input.Custom.GetObject()
    go.SetCommandPrompt('Select plant blocks to pick from')
    go.GeometryFilter = Rhino.DocObjects.ObjectType.InstanceReference
    go.EnablePreSelect(True, True)
    go.GetMultiple(1, 0)
    if go.CommandResult() != Rhino.Commands.Result.Success:
        return None
    src = []
    for i in range(go.ObjectCount):
        o = go.Object(i).Object()
        src.append((o.InstanceDefinition.Index, o.Attributes.Duplicate()))
    return src


def main():
    src = pick_sources()
    if not src:
        return
    names = sorted({sc.doc.InstanceDefinitions[i].Name for i, _ in src})
    print('Scatter from: ' + ', '.join(names))
    smin = Rhino.Input.Custom.OptionDouble(st['smin'], 0.01, 100)
    smax = Rhino.Input.Custom.OptionDouble(st['smax'], 0.01, 100)
    rnd = random.Random()
    placed = []
    undo = sc.doc.BeginUndoRecord('LAT plant scatter')
    try:
        while True:
            gp = Rhino.Input.Custom.GetPoint()
            gp.SetCommandPrompt('Click to place a plant (Enter when done)')
            gp.AddOptionDouble('MinScale', smin)
            gp.AddOptionDouble('MaxScale', smax)
            gp.AcceptNothing(True)
            r = gp.Get()
            if r == Rhino.Input.GetResult.Option:
                continue
            if r != Rhino.Input.GetResult.Point:
                break
            pt = gp.Point()
            idx, attr = rnd.choice(src)
            lo, hi = sorted((smin.CurrentValue, smax.CurrentValue))
            s = rnd.uniform(lo, hi)
            x = Rhino.Geometry.Transform.Translation(Rhino.Geometry.Vector3d(pt))
            x = x * Rhino.Geometry.Transform.Rotation(rnd.uniform(0, 2 * System.Math.PI), Rhino.Geometry.Vector3d.ZAxis, Rhino.Geometry.Point3d.Origin)
            x = x * Rhino.Geometry.Transform.Scale(Rhino.Geometry.Point3d.Origin, s)
            placed.append(sc.doc.Objects.AddInstanceObject(idx, x, attr.Duplicate()))
            sc.doc.Views.Redraw()
    finally:
        sc.doc.EndUndoRecord(undo)
    st['smin'], st['smax'] = smin.CurrentValue, smax.CurrentValue
    sc.sticky[KEY] = st
    print('Placed {} plants.'.format(len(placed)))


main()
