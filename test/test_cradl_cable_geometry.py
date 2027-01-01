#!/usr/bin/env python3
"""test_cradl_cable_geometry.py -- FreeCAD regression for planner-generated rounded cable detours.

The dimensions are deliberately synthetic test geometry. This verifies the shared planner and
production solid-sweep implementation, not a manufacturer cable profile or application load.
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import FreeCAD as App
import Part

import cradl_access
import cradl_cable

fails = 0


def check(name, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', name, detail), flush=True)
    fails += not ok


outline = [0.0, 0.0, 60.0, 40.0]
start = [10.0, 20.0]
obstacle_box = [25.0, 10.0, 35.0, 30.0]
cable_diameter = 2.0
radial_clearance = 0.2
cable_radius = cable_diameter / 2.0 + radial_clearance
bend_radius = 3.0

route = cradl_access.plan_cable_route(
    outline, start, 'right', [obstacle_box],
    cable_diameter, radial_clearance, bend_radius, grid_mm=1.0,
)
check('planner finds an orthogonal detour around the cable obstruction',
      route.get('status') == 'candidate'
      and route.get('route_kind') == 'orthogonal_detour'
      and route.get('turns', 0) >= 1
      and len(route.get('points', [])) >= 3,
      json.dumps(route, sort_keys=True))
if route.get('status') != 'candidate' or len(route.get('points', [])) < 3:
    sys.exit(1)

points = route['points']
orthogonal = all(
    (abs(a[0] - b[0]) < 1e-6) != (abs(a[1] - b[1]) < 1e-6)
    for a, b in zip(points, points[1:])
)
wall = route.get('wall')
wall_exit_matches = {
    'left': abs(points[-1][0] - outline[0]) < 1e-6 and points[-1][0] < points[-2][0],
    'right': abs(points[-1][0] - outline[2]) < 1e-6 and points[-1][0] > points[-2][0],
    'top': abs(points[-1][1] - outline[1]) < 1e-6 and points[-1][1] < points[-2][1],
    'bottom': abs(points[-1][1] - outline[3]) < 1e-6 and points[-1][1] > points[-2][1],
}.get(wall, False)
initial_direction_matches = points[1][0] > points[0][0] and abs(points[1][1] - points[0][1]) < 1e-6
check('detour starts along the connector exit direction and exits normally through its reported case wall',
      orthogonal and initial_direction_matches and wall_exit_matches,
      str({'wall': wall, 'points': points}))

turn_runs_valid = all(
    math.dist(points[i - 1], points[i]) >= bend_radius + 0.05
    and math.dist(points[i], points[i + 1]) >= bend_radius + 0.05
    for i in range(1, len(points) - 1)
)
check('each rounded corner has sufficient tangent length for its bend radius',
      turn_runs_valid, str(points))

centerline = [[float(point[0]), float(point[1]), 2.0] for point in points]
obstacle = Part.makeBox(
    obstacle_box[2] - obstacle_box[0], obstacle_box[3] - obstacle_box[1], 4.0,
    App.Vector(obstacle_box[0], obstacle_box[1], 0.0),
)
straight = cradl_cable.cable_pipe(
    [[start[0], start[1], 2.0], [outline[2], start[1], 2.0]],
    cable_radius, bend_radius,
)
straight_overlap = straight.common(obstacle).Volume
check('the straight swept cable is actually blocked by the 3D obstruction',
      straight_overlap > 0.05, 'overlap=%.6f mm^3' % straight_overlap)

detour = cradl_cable.cable_pipe(centerline, cable_radius, bend_radius)
detour_overlap = detour.common(obstacle).Volume
check('FreeCAD creates a valid positive-volume rounded cable solid',
      detour.isValid() and bool(detour.Solids) and detour.Volume > 0,
      'solids=%d volume=%.3f mm^3' % (len(detour.Solids), detour.Volume))
check('the rounded detour clears the exact 3D obstruction',
      detour_overlap <= 0.05, 'overlap=%.6f mm^3; route=%s' % (detour_overlap, points))

print('Bent cable geometry regression: %d failures' % fails, flush=True)
sys.exit(1 if fails else 0)
