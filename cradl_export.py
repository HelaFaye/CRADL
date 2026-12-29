#!/usr/bin/env python3
"""cradl_export.py -- the files to print: each piece of a CRADL case as STL (and STEP), scaled for the
resin's shrinkage when the config has a print scale (cradl_calibrate.py measure --apply). Run by
FreeCAD (`cradl export` does):

    CRADL_CASE=OUTDIR CRADL_CONFIG=CRADL.json CRADL_OUT=PRINTDIR freecadcmd cradl_export.py

For each piece in OUTDIR/report.json: PRINTDIR/NAME.stl and NAME.step, scaled by print_scale
[sx, sy, sz] about the origin if the config has one (the names then end _print), meshed to 0.01 mm
of the solid. A config without print_scale exports the pieces as modelled and says so: printed so,
they come out smaller by the resin's shrinkage (Siraya Tech: 1.5-2 % per axis).
"""
import json
import os
import re

import FreeCAD as App
import Mesh
import MeshPart
import Part

case = os.environ['CRADL_CASE']
out = os.environ.get('CRADL_OUT', os.path.join(case, 'print'))
cfg = json.load(open(os.environ['CRADL_CONFIG'])) if os.environ.get('CRADL_CONFIG') else {}
scale = cfg.get('print_scale')
os.makedirs(out, exist_ok=True)
report = json.load(open(os.path.join(case, 'report.json')))
written = []
for name in report['files']:
    shape = Part.read(os.path.join(case, name + '.step'))
    tag = name
    if scale:
        m = App.Matrix()
        m.scale(*scale)
        shape = shape.transformGeometry(m)
        tag = name + '_print'
    step = os.path.join(out, tag + '.step')
    shape.exportStep(step)
    text = open(step).read()
    open(step, 'w').write(re.sub(r"(FILE_NAME\('[^']*',)'[^']*'", r"\1'2026-12-24T00:00:00'", text, count=1))
    mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.01, AngularDeflection=0.2, Relative=False)
    stl = os.path.join(out, tag + '.stl')
    mesh.write(stl)
    b = shape.BoundBox
    written.append(tag)
    print('%s: %.2f x %.2f x %.2f mm, %.2f cm3, %d triangles%s'
          % (stl, b.XLength, b.YLength, b.ZLength, shape.Volume / 1000, mesh.CountFacets,
             '' if shape.isValid() else ', NOT VALID'))
if not scale:
    print('no print_scale in the config: exported as modelled. Printed so, the pieces come out smaller by '
          "the resin's shrinkage; measure the calibration print first (cradl calibrate)")
else:
    print('scaled by %s (the config\'s print_scale)' % (scale,))
