#! python 3
# LAT Plan for Rhino (LATP-2): opens the LAT Plan window (the SketchUp plan editor) on this Rhino model.
# Stage 2: + Update terrain (one mesh per material, grading) and Restore.
import os, sys, importlib
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "latplan")
if HERE not in sys.path: sys.path.insert(0, HERE)
import lp_rhino, lp_drape, lp_host
importlib.reload(lp_rhino); importlib.reload(lp_drape); importlib.reload(lp_host)     # always the files on disk (after Update)
lp_host.open_window(lp_rhino, lp_drape)
