#! python 3
# LAT Plan for Rhino (LATP-1): opens the LAT Plan window (the SketchUp plan editor) on this Rhino model.
# Stage 1 of the port: the window, the plan, the model's lines, the terrain and its orthophoto. Update terrain
# (the material drape and grading) is not ported yet.
import os, sys, importlib
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "latplan")
if HERE not in sys.path: sys.path.insert(0, HERE)
import lp_rhino, lp_host
importlib.reload(lp_rhino); importlib.reload(lp_host)     # always the files on disk (after Update)
lp_host.open_window(lp_rhino)
