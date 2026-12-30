#!/usr/bin/env python3
"""test_cradl_access.py -- connector cable-egress path planning and conservative failure cases."""
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cradl_access as access  # noqa: E402

fails = 0


def check(name, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', name, detail), flush=True)
    fails += not ok


check('connector cable-exit points use the selected physical envelope side',
      access.cable_exit_point([10, 12, 18, 24], 'right') == [18.0, 18.0]
      and access.cable_exit_point([10, 12, 18, 24], 'top') == [14.0, 12.0]
      and access.cable_exit_point([10, 12, 18, 24], 'left') == [10.0, 18.0]
      and access.cable_exit_point([10, 12, 18, 24], 'bottom') == [14.0, 24.0])

straight = access.plan_cable_route(
    [0, 0, 60, 40], [10, 20], 'right', [],
    cable_diameter_mm=5.8, radial_clearance_mm=0.25,
    minimum_bend_radius_mm=30.0)
check('unobstructed route is straight and exits the requested wall',
      straight['status'] == 'candidate' and straight['route_kind'] == 'straight'
      and straight['points'] == [[10.0, 20.0], [60.0, 20.0]]
      and straight['wall'] == 'right' and straight['turns'] == 0,
      str(straight))
check('slot is sized to cable OD plus radial clearance on both sides',
      straight['slot_width_mm'] == 6.3 and straight['slot_height_mm'] == 6.3)

detour = access.plan_cable_route(
    [0, 0, 60, 40], [5, 20], 'right', [[25, 17, 35, 23]],
    cable_diameter_mm=5.0, radial_clearance_mm=0.25,
    minimum_bend_radius_mm=3.0, grid_mm=1.0)
check('blocked direct path is rerouted with a bend-radius-aware orthogonal detour',
      detour['status'] == 'candidate' and detour['route_kind'] == 'orthogonal_detour'
      and detour['turns'] >= 1
      and detour['minimum_bend_radius_mm'] == 3.0
      and len(detour['points']) >= 3,
      str(detour))
check('detour is orthogonal and has enough run between successive bends',
      all(abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6
          for a, b in zip(detour['points'], detour['points'][1:]))
      and all(math.dist(a, b) >= 6.0 - 1e-6
              for a, b in zip(detour['points'][:-1], detour['points'][1:-1]))
      and math.dist(detour['points'][-2], detour['points'][-1]) >= 3.0 - 1e-6,
      str(detour.get('points')))
check('detour enters the selected exterior wall normal to that wall',
      (detour['wall'] == 'right'
       and detour['points'][-1][0] == 60.0 and detour['points'][-1][0] > detour['points'][-2][0])
      or (detour['wall'] == 'left'
          and detour['points'][-1][0] == 0.0 and detour['points'][-1][0] < detour['points'][-2][0])
      or (detour['wall'] == 'top'
          and detour['points'][-1][1] == 0.0 and detour['points'][-1][1] < detour['points'][-2][1])
      or (detour['wall'] == 'bottom'
          and detour['points'][-1][1] == 40.0 and detour['points'][-1][1] > detour['points'][-2][1]),
      str((detour['wall'], detour['points'][-2:], detour['wall'])))

blocked = access.plan_cable_route(
    [0, 0, 60, 40], [10, 20], 'right', [[8, 18, 12, 22]],
    cable_diameter_mm=4.0, radial_clearance_mm=0.2,
    minimum_bend_radius_mm=2.0)
check('a route whose cable exit is obstructed fails closed',
      blocked['status'] == 'blocked' and blocked.get('review_required') is True,
      str(blocked))
check('route candidates explicitly require exact STEP swept-solid verification',
      straight['verification_required'] == 'swept cable solid against resolved KiCad STEP assembly'
      and straight['review_required'] is True)

for kwargs in (
    {'outline': [0, 0, 10, 10], 'start': [5, 5], 'direction': 'diagonal',
     'obstacles': [], 'cable_diameter_mm': 4, 'radial_clearance_mm': 0.2,
     'minimum_bend_radius_mm': 2},
    {'outline': [0, 0, 10, 10], 'start': [5, 5], 'direction': 'right',
     'obstacles': [], 'cable_diameter_mm': 0, 'radial_clearance_mm': 0.2,
     'minimum_bend_radius_mm': 2},
    {'outline': [0, 0, 10, 10], 'start': [5, 5], 'direction': 'right',
     'obstacles': [], 'cable_diameter_mm': 4, 'radial_clearance_mm': -0.1,
     'minimum_bend_radius_mm': 2},
    {'outline': [0, 0, 10, 10], 'start': [5, 5], 'direction': 'right',
     'obstacles': [], 'cable_diameter_mm': 4, 'radial_clearance_mm': 0.2,
     'minimum_bend_radius_mm': -1},
):
    try:
        access.plan_cable_route(**kwargs)
        rejected = False
    except (TypeError, ValueError):
        rejected = True
    check('invalid route inputs are rejected: %s' % kwargs, rejected)

try:
    access.cable_exit_point([1, 1, 1, 2], 'right')
    rejected_box = False
except ValueError:
    rejected_box = True
check('degenerate connector bounds are rejected', rejected_box)

sys.exit(1 if fails else 0)
