#!/usr/bin/env python3
"""cradl_access.py -- conservative 2D cable-egress routing candidates for CRADL.

The planner works in KiCad board coordinates. Its obstacles are deliberately conservative
footprint/keep-out envelopes, not resolved FreeCAD solids. A route is therefore a candidate,
never a verified cable passage. The final CAD stage must sweep the selected cable envelope
through the real assembly and check it against exact solids before cutting either conformal skin.

Routes are orthogonal. Direct, unobstructed paths are preferred because they introduce no bends.
Detours use a grid search whose obstacle inflation and straight-run constraints preserve room for
the selected cable's minimum bend radius.
"""
import heapq
import math

DIRECTIONS = {
    'left': (-1, 0),
    'right': (1, 0),
    'top': (0, -1),
    'bottom': (0, 1),
}
_OPPOSITE = {'left': 'right', 'right': 'left', 'top': 'bottom', 'bottom': 'top'}


def cable_exit_point(box, direction):
    """Return the center of the selected cable-exit edge of a [x0,y0,x1,y1] box."""
    if len(box) != 4 or box[0] >= box[2] or box[1] >= box[3]:
        raise ValueError('connector envelope must be a positive [x0,y0,x1,y1] box')
    if direction == 'left':
        return [float(box[0]), (float(box[1]) + float(box[3])) / 2.0]
    if direction == 'right':
        return [float(box[2]), (float(box[1]) + float(box[3])) / 2.0]
    if direction == 'top':
        return [(float(box[0]) + float(box[2])) / 2.0, float(box[1])]
    if direction == 'bottom':
        return [(float(box[0]) + float(box[2])) / 2.0, float(box[3])]
    raise ValueError('cable exit direction must be left, right, top or bottom')


def _rect(value):
    if isinstance(value, dict):
        value = value.get('box')
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError('route obstacles must be rectangles or objects with a box')
    x0, y0, x1, y1 = (float(v) for v in value)
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)) or x0 > x1 or y0 > y1:
        raise ValueError('route obstacle has invalid bounds')
    return [x0, y0, x1, y1]


def _inside(point, rect):
    x, y = point
    return rect[0] - 1e-9 <= x <= rect[2] + 1e-9 and rect[1] - 1e-9 <= y <= rect[3] + 1e-9


def _segment_hits_rect(a, b, rect):
    """Intersection test for an axis-aligned segment and an inflated rectangle."""
    if abs(a[0] - b[0]) < 1e-9:
        x = a[0]
        lo, hi = sorted((a[1], b[1]))
        return rect[0] <= x <= rect[2] and hi >= rect[1] and lo <= rect[3]
    if abs(a[1] - b[1]) < 1e-9:
        y = a[1]
        lo, hi = sorted((a[0], b[0]))
        return rect[1] <= y <= rect[3] and hi >= rect[0] and lo <= rect[2]
    raise ValueError('route segments must be orthogonal')


def _clear_segment(a, b, obstacles):
    return not any(_segment_hits_rect(a, b, r) for r in obstacles)


def _simplify(points):
    out = []
    for point in points:
        p = [round(float(point[0]), 4), round(float(point[1]), 4)]
        if out and math.dist(out[-1], p) < 1e-6:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            if (abs(a[0] - b[0]) < 1e-6 and abs(b[0] - p[0]) < 1e-6) or (
                    abs(a[1] - b[1]) < 1e-6 and abs(b[1] - p[1]) < 1e-6):
                out[-1] = p
                continue
        out.append(p)
    return out


def _wall(point, outline):
    x0, y0, x1, y1 = outline
    choices = {
        'left': abs(point[0] - x0),
        'right': abs(x1 - point[0]),
        'top': abs(point[1] - y0),
        'bottom': abs(y1 - point[1]),
    }
    return min(choices, key=choices.get)


def _direct_route(outline, start, direction, obstacles):
    x0, y0, x1, y1 = outline
    targets = {
        'left': [x0, start[1]],
        'right': [x1, start[1]],
        'top': [start[0], y0],
        'bottom': [start[0], y1],
    }
    end = targets[direction]
    if not _clear_segment(start, end, obstacles):
        return None
    return [list(start), end]


def _grid_route(outline, start, initial_direction, obstacles, grid_mm, bend_radius):
    x0, y0, x1, y1 = outline

    def axis_nodes(lo, hi, origin, spacing):
        values = [float(origin), float(lo), float(hi)]
        steps = int(math.ceil(max(origin - lo, hi - origin) / spacing))
        for k in range(1, steps + 1):
            below, above = origin - k * spacing, origin + k * spacing
            if lo < below < hi:
                values.append(below)
            if lo < above < hi:
                values.append(above)
        return sorted(set(round(v, 6) for v in values))

    xs = axis_nodes(x0, x1, start[0], grid_mm)
    ys = axis_nodes(y0, y1, start[1], grid_mm)
    nx, ny = len(xs) - 1, len(ys) - 1
    ix, iy = xs.index(round(start[0], 6)), ys.index(round(start[1], 6))

    def point(i, j):
        return [xs[i], ys[j]]

    def on_wall(i, j):
        return i == 0 or i == nx or j == 0 or j == ny

    start_point = point(ix, iy)
    if any(_inside(start_point, r) for r in obstacles):
        return None

    # A turn needs a full 2R straight run between consecutive bends, leaving at least
    # R tangent length on both sides of a rounded 90-degree transition.
    min_run = 2.0 * bend_radius
    max_expansions = 250000
    expansions = 0
    initial_state = (ix, iy, initial_direction, 0.0)
    queue = [(0.0, 0.0, initial_state)]
    best = {initial_state: 0.0}
    parent = {}
    goal = None
    while queue and expansions < max_expansions:
        _, cost, state = heapq.heappop(queue)
        expansions += 1
        if cost > best.get(state, float('inf')) + 1e-9:
            continue
        i, j, direction, run_mm = state
        here = point(i, j)
        exit_wall = (
            'left' if i == 0 and direction == 'left' else
            'right' if i == nx and direction == 'right' else
            'top' if j == 0 and direction == 'top' else
            'bottom' if j == ny and direction == 'bottom' else
            None
        )
        if exit_wall and (i, j) != (ix, iy) and run_mm >= bend_radius:
            goal = state
            break
        for next_direction, (di, dj) in DIRECTIONS.items():
            if next_direction == _OPPOSITE[direction]:
                continue
            if next_direction != direction and run_mm + 1e-9 < min_run:
                continue
            if run_mm == 0 and next_direction != initial_direction:
                continue
            ni, nj = i + di, j + dj
            if ni < 0 or ni > nx or nj < 0 or nj > ny:
                continue
            there = point(ni, nj)
            if not _clear_segment(here, there, obstacles):
                continue
            step_length = math.dist(here, there)
            next_run = min(min_run, round(run_mm + step_length, 4)) if next_direction == direction else round(step_length, 4)
            next_state = (ni, nj, next_direction, next_run)
            turn_cost = 0.2 * min(grid_mm, step_length) if next_direction != direction else 0.0
            next_cost = cost + step_length + turn_cost
            if next_cost + 1e-9 >= best.get(next_state, float('inf')):
                continue
            best[next_state] = next_cost
            parent[next_state] = state
            gx, gy = there
            heuristic = min(gx - x0, x1 - gx, gy - y0, y1 - gy)
            heapq.heappush(queue, (next_cost + max(0.0, heuristic), next_cost, next_state))
    if goal is None:
        return None
    states = [goal]
    while states[-1] != initial_state:
        states.append(parent[states[-1]])
    states.reverse()
    return _simplify([start] + [point(s[0], s[1]) for s in states[1:]])

def plan_cable_route(outline, start, direction, obstacles, cable_diameter_mm,
                     radial_clearance_mm, minimum_bend_radius_mm, grid_mm=1.0):
    """Plan a conservative cable centerline to a board edge.

    Direction is the connector's explicit cable-exit direction in KiCad board coordinates.
    Rectangular courtyard/keep-out obstacles are inflated. Direct exits are tried first; detours
    require room for a minimum-radius bend. The caller must still verify a swept cable solid against
    resolved CAD geometry. A route returned with status='candidate' is not a verified passage.
    """
    if not isinstance(outline, (list, tuple)) or len(outline) != 4:
        raise ValueError('board outline must be [x0,y0,x1,y1]')
    x0, y0, x1, y1 = (float(v) for v in outline)
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)) or x0 >= x1 or y0 >= y1:
        raise ValueError('board outline must have finite positive dimensions')
    if direction not in DIRECTIONS:
        raise ValueError('connector cable exit direction must be left, right, top or bottom')
    sx, sy = (float(start[0]), float(start[1]))
    if not math.isfinite(sx) or not math.isfinite(sy) or sx < x0 or sx > x1 or sy < y0 or sy > y1:
        raise ValueError('cable exit must be inside the board outline')
    diameter, clearance, bend, grid = map(float, (cable_diameter_mm, radial_clearance_mm,
                                                    minimum_bend_radius_mm, grid_mm))
    if not all(math.isfinite(v) for v in (diameter, clearance, bend, grid)):
        raise ValueError('cable route dimensions must be finite')
    if diameter <= 0 or clearance < 0 or bend < 0 or grid <= 0:
        raise ValueError('cable diameter/grid must be positive and clearances/bend radius non-negative')
    raw_obstacles = [_rect(r) for r in obstacles]
    radius = diameter / 2.0
    direct_margin = radius + clearance
    direct_obstacles = [[r[0] - direct_margin, r[1] - direct_margin,
                         r[2] + direct_margin, r[3] + direct_margin] for r in raw_obstacles]
    direct = _direct_route([x0, y0, x1, y1], [sx, sy], direction, direct_obstacles)
    if direct:
        end = direct[-1]
        return {
            'status': 'candidate', 'route_kind': 'straight', 'points': direct,
            'wall': _wall(end, [x0, y0, x1, y1]),
            'cable_diameter_mm': diameter, 'radial_clearance_mm': clearance,
            'slot_width_mm': diameter + 2.0 * clearance,
            'slot_height_mm': diameter + 2.0 * clearance,
            'minimum_bend_radius_mm': bend, 'turns': 0,
            'route_length_mm': round(math.dist(*direct), 3),
            'obstacle_basis': 'footprint courtyard and keep-out bounding boxes',
            'review_required': True,
            'verification_required': 'swept cable solid against resolved KiCad STEP assembly',
        }

    if bend <= 0:
        return {'status': 'blocked', 'reason': 'detour requires a known positive minimum bend radius',
                'review_required': True}
    detour_margin = radius + clearance + bend
    detour_obstacles = [[r[0] - detour_margin, r[1] - detour_margin,
                         r[2] + detour_margin, r[3] + detour_margin] for r in raw_obstacles]
    routed = _grid_route([x0, y0, x1, y1], [sx, sy], direction, detour_obstacles, grid, bend)
    if not routed or len(routed) < 2:
        return {'status': 'blocked',
                'reason': 'no cable route satisfies obstacle clearance and minimum bend-radius spacing',
                'review_required': True}
    turns = max(0, len(routed) - 2)
    length = sum(math.dist(a, b) for a, b in zip(routed, routed[1:]))
    return {
        'status': 'candidate', 'route_kind': 'orthogonal_detour', 'points': routed,
        'wall': (
            'left' if abs(routed[-1][0] - x0) < 1e-5 and routed[-1][0] < routed[-2][0] else
            'right' if abs(routed[-1][0] - x1) < 1e-5 and routed[-1][0] > routed[-2][0] else
            'top' if abs(routed[-1][1] - y0) < 1e-5 and routed[-1][1] < routed[-2][1] else
            'bottom'
        ),
        'cable_diameter_mm': diameter, 'radial_clearance_mm': clearance,
        'slot_width_mm': diameter + 2.0 * clearance,
        'slot_height_mm': diameter + 2.0 * clearance,
        'minimum_bend_radius_mm': bend, 'turns': turns,
        'route_length_mm': round(length, 3),
        'obstacle_basis': 'courtyard/keep-out bounds inflated by cable radius, clearance and bend radius',
        'review_required': True,
        'verification_required': 'swept cable solid against resolved KiCad STEP assembly',
    }
