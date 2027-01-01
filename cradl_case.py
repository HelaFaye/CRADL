"""cradl_case.py -- a two-part CRADL case (Conformal Relief and Direct Contact Layout: README.md)
for any KiCad board, from its 3D export. Runs in FreeCAD (freecadcmd), whose geometry is
OpenCASCADE's:

    CRADL_BOARD=board.json CRADL_STEP=board.step CRADL_CONFIG=cradl.json CRADL_OUT=outdir \\
        freecadcmd cradl_case.py

board.json is cradl_board.py's; board.step is the populated board from
`kicad-cli pcb export step --subst-models` (every part where KiCad puts it); cradl.json the
board's numbers (below; any left out take the defaults). Writes back.step, middle*.step and front.step in
KiCad's 3D model frame (x = the board's X, y = minus its Y, z = 0 at its front face), so a
footprint at the board's origin carries them (gbagate's hw/carrier-touch/render_case.py, for one).

The rules, for any board:
  - The case is a box round the board's outline (edge clearance, walls), from below its lowest
    part to above its tallest, cut at the parting planes ('splits', mm above the board's front)
    into printed parts, bottom up: back.step, middle1.step..., front.step. A plane at the board's
    front and one under a module stacked on it make the part between them a conformal frame (the
    spacer), solid but for each part's relief, instead of an empty column.
  - Each relief opens towards the plane its part arrives from: in the bottom part upwards (the
    board is lowered in), in the top part downwards (it is lowered on), in a part between two
    planes upwards for what touches the upper plane (it hangs from the module above) and
    downwards for the rest (it stands on the board below).
  - Every part is relieved by its own shape grown by `clear` (OpenCASCADE's offset) and the
    volume it sweeps to the parting plane (a prism from each face that looks that way), so that
    each half lifts off straight; a part whose offset fails takes its bounding box, and
    'recess': 'box' gives every part its box. The board is relieved by its outline grown by
    `edge_clear`, and not at all on its back, which presses on the case: the direct contact.
  - Pockets (air, from the board to the outer wall less its thickness), windows (through the
    cover) and openings (through a wall, for a connector's plug) come from the markers on the
    board (cradl_board.py); holes get the screw's clearance and counterbore in the front half and
    a heat-set insert's hole in the back half.
"""
import json
import math
import os
import re
import sys

import FreeCAD as App
import Import
import Part

DEFAULTS = {
    'split': 0.0,            # one parting plane, mm above the board's front face ('splits' for several)
    'splits': None,          # parting planes, mm above the board's front: a printed part between each
    'clear': 0.25,           # round every part in a recess
    'edge_clear': 0.3,       # round the board's edge
    'wall': 1.6,             # side walls
    'back_wall': 1.0,        # under the lowest part
    'top_wall': 1.2,         # over the tallest part
    'plug_margin': 1.8,      # an opening's growth round its part, where no size is given
    'shape_margin': 0.5,     # a shaped opening's growth round the part's outline at the wall
    'screw': [3.4, 6.2, 2.2],    # clearance, counterbore diameter and depth
    'insert': [4.0, 4.6],        # heat-set insert's hole: diameter, depth
    'tolerance': {},         # extra per-axis tolerance by reference, as a CRADL_TOLERANCE field: {"U1": "z 0.4"}
    'skin': True,            # True: each piece a skin a wall thick round what it holds (a thin profile,
    #                          or per piece: {"back": false}: that piece solid, flat outside, flush on
    #                          the board but for each part's recess),
    #                          material only where it carries); False: a solid block less the reliefs
    'recess': 'shape',       # 'shape': each part's own shape, grown and swept to the parting plane;
    #                          'box': its bounding box (quicker, looser)
    'fasten': 'screws',      # 'screws': screws through the front into inserts in the back (screw, insert);
    #                          'snap': no extra parts: pegs from the back through the boards' holes
    #                          (a collar between boards stands in for spacers), bosses on the front that
    #                          press the top board onto them, and snap tongues in the front's walls whose
    #                          hooks catch windows in the back's lip (needs 'lip')
    'peg': {'clear': 0.1, 'collar': None, 'tip': 0.8, 'boss': 5.6},  # mm: in the hole; a collar's diameter
    #                          (None: no standoffs, locating pins only: the back's through the carrier,
    #                          the front boss's through the top board); the front boss's diameter; how
    #                          far a pin's chamfered tip goes past its board
    'snap': {'width': 6.0, 'hook': 0.5, 'slit': 0.6, 'factor': 0.6, 'per_long_side': 2, 'per_short_side': 1,
             'relief': 1.0, 'keep_middle': 0.25, 'style': 'inside'},
    #                          'style': 'inside' (tabs rising from the lower piece's lip inside the upper
    #                          piece's wall, in a groove half its thickness, each hook catching a small
    #                          window through it: the outer wall unbroken but for the windows, which also
    #                          let a pin release the hooks) or 'wall' (tongues slit in the upper wall)
    #                          'relief': a round end (mm across) to each slit, not a square notch;
    #                          'keep_middle': the middle fraction of each wall kept whole (where a grip
    #                          squeezes); a wall that cannot fit its tongues elsewhere takes fewer
    #                          a tongue's width, its hook's depth, the slits' width, the fraction of the
    #                          resin's yield strain it may bend to (repeatedly); its length is sized from
    #                          the resin (cradl_strength.snap_length)
    'buttons': [],           # flexure flaps over buttons under the case: {"piece": "back", "at": [X, Y],
    #                          "free_toward": [X, Y]} (the board's coordinates: the button, and where the
    #                          flap's free end points; its hinge is the other end), and optionally
    #                          "travel" (0.25 mm), "width" ([hinge, free end]: [3.0, 5.0], a trapezoid,
    #                          its long side the free end), "flap" (0.8 mm thick), "slot" (0.5), "gap"
    #                          (0.05, the cup off the button at rest), "cup" ([1.8, 0.9]: a doughnut on
    #                          the flap's inside that sits over the button, keeping it aligned and in
    #                          touch when pressed), "factor" (0.4 of the resin's yield strain at the
    #                          hinge: pressed often). The flap's length comes from the resin; a dish in
    #                          the outer face brings it to its thickness, a clear space inside lets it move
    'skin_blend': 1.5,       # mm: a 45-degree skirt blending each skin bulge into the plate (0: none)
    'lip': None,             # {"height": 1.5, "clear": 0.1, "radius": 0.6, "thickness": 0.6}: a lip joint at each parting
    #                          plane (thickness: the lip's, of the wall; unset, half the wall less the clearance;
    #                          a thinner lip leaves the upper wall's strip outside it thicker): the lower
    #                          piece's wall goes on up by height over the inner half of its thickness
    #                          (less clear), the upper piece's wall is rebated to take it, so the upper
    #                          wall's bottom edge cannot swing in (it rests on the lip, the lip on the
    #                          wall below) and the pieces align as they go together
    'print_scale': None,     # [sx, sy, sz]: also export each piece scaled by these for printing
    #                          (NAME_print.step), from cradl_calibrate.py's measurements
    'pads': [],              # contact pads: {"piece": "front", "edge": "top"|"bottom"|"left"|"right",
    #                          "at": mm along that edge, "width": mm, "z": [z0, z1] (mm above the board's
    #                          front), "gap": mm}: a block on the wall's inside standing within gap of the
    #                          board's edge (its outline) over z, so the board stops the wall at once
    #                          (cradl_strength.py counts it as a stop); added after the reliefs are cut,
    #                          which would carve it back to the clearance
    'access': {'margin': 1.0, 'min': 3.0},   # every jumper's hole out of the case: its courtyard grown by margin,
    #                          at least min across (room for tweezers or an iron's tip); a footprint's
    #                          CRADL_ACCESS field: none (no hole), open (a hole, though not a jumper), WxH
    'access_points': [],     # holes for jumpers that are not footprints of their own (a module's):
    #                          {"name": "J1 on the display", "at": [X, Y], "size": [w, h], "side": "front"|"back"}
    'window_radius': 1.5,    # a window's corners rounded (mm): each covers r(sqrt2 - 1) of the window
    #                          along its diagonal, and spreads the stress a sharp corner gathers
    'ribs': [],              # stiffening ribs (cradl_strength.py --apply sizes and places them):
    #                          {"piece": "back", "from": [X, Y], "to": [X, Y], "width": mm, "height": mm}
    #                          on the board's coordinates, standing in from the piece's outer face
    #                          (or "z": [z0, z1], mm above the board's front); part of the skin before
    #                          the reliefs are cut, so a rib steps round every part with its clearance
}


def bar(x0, y0, x1, y1, width, z0, z1):
    """A rib: a bar from (x0, y0) to (x1, y1), width wide, from z0 to z1."""
    dx, dy = x1 - x0, y1 - y0
    n = (dx * dx + dy * dy) ** 0.5 or 1.0
    px, py = -dy / n * width / 2, dx / n * width / 2
    pts = [App.Vector(x0 + px, y0 + py, z0), App.Vector(x1 + px, y1 + py, z0),
           App.Vector(x1 - px, y1 - py, z0), App.Vector(x0 - px, y0 - py, z0)]
    face = Part.Face(Part.makePolygon(pts + [pts[0]]))
    return face.extrude(App.Vector(0, 0, z1 - z0))


def grown(s, d):
    """A solid grown by d all round (OpenCASCADE's offset, sharp corners kept), or None where the
    offset fails or comes out wrong (then the part takes its box)."""
    if d <= 0:
        return s
    for join in (2, 0):                       # intersection (sharp), then arcs
        try:
            g = s.makeOffsetShape(d, 0.01, False, False, 0, join, False)
        except Exception:
            continue
        if g.isNull() or not g.Solids:
            continue
        g = g.Solids[0] if len(g.Solids) == 1 else Part.makeCompound(g.Solids)
        b, sb = g.BoundBox, s.BoundBox
        if g.isValid() and g.Volume > s.Volume and abs(b.XLength - sb.XLength - 2 * d) < 0.05 * max(1.0, sb.XLength):
            return g
    return None


def tolerance_pieces(g, tol, up):
    """A grown solid with its tolerance added, as copies of it moved along each axis by up to
    tol[axis] both ways (in steps no longer than the solid is thick that way, so they join). The
    copy moved towards the parting plane (up: +z) is left out: the sweep to the plane covers it.
    The corners between two axes come out a little short: a small buffer, not an exact box sum."""
    out = [g]
    b = g.BoundBox
    size = (b.XLength, b.YLength, b.ZLength)
    for axis, t in enumerate(tol):
        if t <= 0:
            continue
        steps = min(2, max(1, int(-(-t // max(size[axis], 0.05)))))
        for sign in (1, -1):
            if axis == 2 and (sign > 0) == up:
                continue
            for k in range(1, steps + 1):
                c = g.copy()
                c.translate(App.Vector(*[sign * t * k / steps if i == axis else 0 for i in range(3)]))
                out.append(c)
    return out


def shaped_opening(s, wall, edge, outer, margin):
    """A hole the shape of a part where it meets a wall: the part sliced 0.3 mm inside the board's
    edge, the outer wire of the biggest piece (a sheet-metal shell's outline, not its inside) grown
    by margin, run from 1 mm inside the edge out past the wall's outer face. None if the slice
    gives nothing to work with (the opening then falls back to its box)."""
    n = App.Vector(*{'top': (0, 1, 0), 'bottom': (0, -1, 0), 'left': (-1, 0, 0), 'right': (1, 0, 0)}[wall])
    plane_n = App.Vector(abs(n.x), abs(n.y), 0)
    at = edge - 0.3 * (n.x + n.y)                  # 0.3 mm inside the edge, along the wall's axis
    try:
        wires = s.slice(plane_n, at)
    except Exception:
        return None
    faces = []
    for wr in wires:
        try:
            if wr.isClosed():
                faces.append(Part.Face(wr))
        except Exception:
            pass
    if not faces:
        return None
    f = Part.Face(max(faces, key=lambda x: x.Area).OuterWire)
    if margin > 0:
        try:
            f = f.makeOffset2D(margin, 2, False, False, False)
        except Exception:
            return None
    f.translate(n * (-0.7))                        # back to 1 mm inside the edge
    try:
        return f.extrude(n * (abs(outer - edge) + 2.0))
    except Exception:
        return None


def swept(g, zs, up):
    """The volume a solid sweeps on its way to the parting plane zs (up: towards +z): itself and a
    prism from each face that looks that way (a face's normal, at its middle, has some z that way),
    run to the plane. What the case must leave for the part to come out of it straight."""
    out = [g]
    for f in g.Faces:
        try:
            u0, u1, v0, v1 = f.ParameterRange
            n = f.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        except Exception:
            continue
        if (n.z if up else -n.z) < 0.02:
            continue
        b = f.BoundBox
        dz = (zs - b.ZMin) if up else (zs - b.ZMax)
        if (dz <= 0) if up else (dz >= 0):
            continue
        try:
            pr = f.extrude(App.Vector(0, 0, dz))
        except Exception:
            continue
        if not pr.isNull() and pr.Solids:
            out.append(pr)
    return out


def env(name):
    v = os.environ.get(name)
    if not v:
        sys.stderr.write(__doc__)
        raise SystemExit('cradl_case.py: %s not set' % name)
    return v


def box(x0, x1, y0, y1, z0, z1):
    return Part.makeBox(x1 - x0, y1 - y0, z1 - z0, App.Vector(x0, y0, z0))


def rbox(x0, x1, y0, y1, z0, z1, r):
    """A box with its four vertical edges rounded to r: cut, it leaves an opening with filleted
    inside corners (a sharp inside corner concentrates stress; cradl_strength.py found the
    peak of a squeezed case at its window's corner)"""
    b = box(x0, x1, y0, y1, z0, z1)
    r = min(r, (x1 - x0) / 2 - 0.01, (y1 - y0) / 2 - 0.01)
    if r <= 0:
        return b
    edges = [e for e in b.Edges if abs(e.Vertexes[0].Point.z - e.Vertexes[-1].Point.z) > 1e-6]
    return b.makeFillet(r, edges)


def cyl(x, y, z0, z1, d):
    return Part.makeCylinder(d / 2, z1 - z0, App.Vector(x, y, z0))


def leaves(doc):
    """The 3D export's placed parts: App::Part objects with no App::Part in them, each with its
    shape where the board has it (its global placement: KiCad nests a model of several files one
    level deeper, and a nested part's own shape is relative to its parent) and its model's name
    (the label, without FreeCAD's numeric suffix, of its ancestor just under the export's root)."""
    def parts_in(o):
        return [p for p in o.InList if p.TypeId == 'App::Part']
    out = []
    for o in doc.Objects:
        if o.TypeId != 'App::Part':
            continue
        if any(c.TypeId == 'App::Part' for c in o.Group):
            continue
        if o.Shape.isNull() or not o.Shape.Solids:
            continue
        named = o
        while parts_in(named) and parts_in(parts_in(named)[0]):     # up to the child of the root
            named = parts_in(named)[0]
        shape = o.Shape.copy()
        shape.Placement = o.getGlobalPlacement()
        out.append((re.sub(r'\d{3}$', '', named.Label), shape))
    return out



def connector_exit_face(candidates, direction):
    """Find the connector's actual planar exterior face for the explicitly selected cable direction.

    Candidate names/solids must already have been resolved against the footprint's model refs.
    The face must lie at the model's outermost extent along the selected board-axis direction and
    its normal must be aligned with that direction. Ambiguous/missing geometry is a hard failure.
    """
    axes = {
        'left': App.Vector(-1, 0, 0),
        'right': App.Vector(1, 0, 0),
        'top': App.Vector(0, 1, 0),     # KiCad -Y is FreeCAD +Y
        'bottom': App.Vector(0, -1, 0),
    }
    if direction not in axes:
        raise ValueError('unsupported connector cable direction %r' % direction)
    axis = axes[direction]
    support = []
    for _, solid in candidates:
        bb = solid.BoundBox
        if direction == 'right':
            support.append(bb.XMax)
        elif direction == 'left':
            support.append(-bb.XMin)
        elif direction == 'top':
            support.append(bb.YMax)
        else:
            support.append(-bb.YMin)
    if not support:
        raise ValueError('connector model has no solids')
    extreme = max(support)
    faces = []
    for name, solid in candidates:
        for face in solid.Faces:
            try:
                bb = face.BoundBox
                point = face.CenterOfMass
                face_support = (
                    bb.XMax if direction == 'right' else
                    -bb.XMin if direction == 'left' else
                    bb.YMax if direction == 'top' else
                    -bb.YMin
                )
                if abs(face_support - extreme) > 0.08:
                    continue
                u0, u1, v0, v1 = face.ParameterRange
                normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
                alignment = normal.dot(axis)
                if alignment < 0.9:
                    continue
                area = float(face.Area)
                if area > 0.01:
                    faces.append((area, name, point))
            except Exception:
                continue
    if not faces:
        raise ValueError(
            'no planar cable/mating face at the connector model extreme toward %s; '
            'check CRADL_CABLE_EXIT and the STEP model' % direction
        )
    faces.sort(key=lambda item: item[0], reverse=True)
    largest = faces[0]
    if len(faces) > 1 and abs(largest[0] - faces[1][0]) < max(0.01, largest[0] * 0.01):
        separation = (largest[2] - faces[1][2]).Length
        if separation > 0.2:
            raise ValueError('connector model has multiple competing %s cable faces' % direction)
    return largest[2], axis, largest[1]


def mating_envelope_shape(path, face_center, axis, roll_degrees=0.0):
    """Load a real plug STEP envelope and align its datum to a connector mating face.

    The plug model convention is explicit: the mating datum is the local X=0 plane,
    the body extends in +X, and the centre of that plane is local Y=Z=0.
    """
    import math
    try:
        roll = float(roll_degrees or 0.0)
    except (TypeError, ValueError):
        raise ValueError('mating-envelope roll must be a finite angle in degrees')
    if not math.isfinite(roll):
        raise ValueError('mating-envelope roll must be a finite angle in degrees')
    shape = Part.read(path)
    if shape.isNull() or not shape.Solids or not shape.isValid() or shape.Volume <= 0:
        raise ValueError('plug STEP must import as a valid solid with positive volume')
    bb = shape.BoundBox
    if bb.XLength <= 0.1 or abs(bb.XMin) > 0.05:
        raise ValueError('plug STEP body must start at its local X=0 mating plane and extend in +X')
    datum_faces = []
    for face in shape.Faces:
        try:
            fb = face.BoundBox
            if abs(fb.XMin) > 0.05 or abs(fb.XMax) > 0.05 or float(face.Area) <= 0.01:
                continue
            u0, u1, v0, v1 = face.ParameterRange
            normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
            if normal.dot(App.Vector(-1, 0, 0)) < 0.9:
                continue
            datum_faces.append((float(face.Area), face.CenterOfMass))
        except Exception:
            continue
    datum_area = sum(area for area, _ in datum_faces)
    if datum_area <= 0:
        raise ValueError('plug STEP has no planar mating face at local X=0 facing -X')
    datum_y = sum(area * point.y for area, point in datum_faces) / datum_area
    datum_z = sum(area * point.z for area, point in datum_faces) / datum_area
    if abs(datum_y) > 0.1 or abs(datum_z) > 0.1:
        raise ValueError('plug STEP mating-face datum centre must be at local Y=Z=0')
    x_axis = App.Vector(axis.x, axis.y, axis.z)
    x_axis.normalize()
    z_axis = App.Vector(0, 0, 1)
    y_axis = z_axis.cross(x_axis)
    if y_axis.Length < 0.99:
        raise ValueError('plug mating axis must be one of the four board-plane directions')
    y_axis.normalize()
    rotation = App.Rotation(x_axis, y_axis, z_axis, 'ZXY')
    if abs(roll) > 1e-9:
        rotation = App.Rotation(x_axis, roll).multiply(rotation)
    placement = App.Placement(face_center, rotation)
    shape.Placement = placement.multiply(shape.Placement)
    if not shape.isValid():
        raise ValueError('aligned plug STEP envelope is not a valid solid')
    return shape


def cable_pipe(points, radius, bend_radius):
    """Create a solid circular cable envelope along a centerline with true-radius 90-degree bends."""
    import math

    if len(points) < 2 or radius <= 0 or bend_radius <= 0:
        raise ValueError('cable pipe needs at least two points and positive radius/bend radius')
    vectors = [App.Vector(float(p[0]), float(p[1]), float(p[2])) for p in points]
    edges = []
    cursor = vectors[0]

    def unit(vector):
        length = vector.Length
        if length < 1e-6:
            raise ValueError('cable route contains a zero-length segment')
        return App.Vector(vector.x / length, vector.y / length, vector.z / length)

    def add_line(start, end):
        if (start - end).Length > 1e-5:
            edges.append(Part.makeLine(start, end))

    for index in range(1, len(vectors) - 1):
        previous, corner, following = vectors[index - 1], vectors[index], vectors[index + 1]
        incoming = unit(corner - previous)
        outgoing = unit(following - corner)
        dot = max(-1.0, min(1.0, incoming.dot(outgoing)))
        if dot > 0.999:
            continue
        if dot < -0.999 or abs(dot) > 1e-4:
            raise ValueError('cable route contains a non-orthogonal or reversing bend')
        tangent = bend_radius
        if previous.distanceToPoint(corner) < tangent + 0.05 or following.distanceToPoint(corner) < tangent + 0.05:
            raise ValueError('cable route has insufficient straight length for its %.3f mm bend radius' % bend_radius)
        p1 = corner - incoming * tangent
        p2 = corner + outgoing * tangent
        center = corner - incoming * tangent + outgoing * tangent
        radial = (p1 - center) + (p2 - center)
        if radial.Length < 1e-6:
            raise ValueError('could not resolve a cable bend center')
        midpoint = center + unit(radial) * bend_radius
        add_line(cursor, p1)
        edges.append(Part.Arc(p1, midpoint, p2).toShape())
        cursor = p2
    add_line(cursor, vectors[-1])
    if not edges:
        raise ValueError('cable route produced no spine edges')
    spine = Part.Wire(edges)
    first_tangent = unit(vectors[1] - vectors[0])
    circle = Part.makeCircle(radius, vectors[0], first_tangent)
    profile = Part.Wire([circle])
    tube = spine.makePipeShell([profile], True, False, 0)
    if tube.isNull() or not tube.Solids or not tube.isValid() or tube.Volume <= 0:
        raise ValueError('OpenCASCADE could not create a valid solid cable envelope')
    return tube


def main():
    spec = json.load(open(env('CRADL_BOARD')))
    cfg = dict(DEFAULTS)
    cfg.update(json.load(open(env('CRADL_CONFIG'))))
    step, out = env('CRADL_STEP'), env('CRADL_OUT')
    os.makedirs(out, exist_ok=True)
    c, ec, t = cfg['clear'], cfg['edge_clear'], spec['board']['thickness']
    ox0, oy0, ox1, oy1 = spec['board']['outline']

    doc = App.newDocument('cradl')
    Import.insert(step, doc.Name)
    parts = leaves(doc)
    # the board's own body: KiCad exports it as a plain shape (not a part) named <board>_PCB, the
    # outline's size, a little thinner than the board (no copper or mask); a module of the same
    # outline (the touch carrier's screen) is a part, and one of the footprints' models
    models = {m for f in spec['footprints'] for m in f['models']}
    feats = [(o.Label, o.Shape) for o in doc.Objects
             if o.TypeId == 'Part::Feature' and not o.Shape.isNull() and o.Shape.Solids
             and [p for p in o.InList if p.TypeId == 'App::Part']
             and not [q for p in o.InList if p.TypeId == 'App::Part' for q in p.InList if q.TypeId == 'App::Part']]
    def outline_sized(s):
        # the outline has half the Edge.Cuts line's width round it (as KiCad's own bounding box does), the
        # body none: a 0.1 mm line makes them differ by 0.1, a 0.5 mm line by 0.5
        b = s.BoundBox
        return abs(b.XLength - (ox1 - ox0)) < 0.6 and abs(b.YLength - (oy1 - oy0)) < 0.6 and 0.5 * t < b.ZLength < 1.1 * t
    bodies = ([p for p in feats if p[0].endswith('_PCB') and outline_sized(p[1])]
              or [p for p in feats + parts if outline_sized(p[1]) and p[0] not in models])
    if not bodies:
        raise SystemExit('cradl_case.py: no board body in %s' % step)
    body = bodies[0]
    parts = [p for p in parts if p is not body and p[0] != body[0]]
    bb = body[1].BoundBox
    # board -> export: x = X + dx, y = -Y + dy, matched centre to centre: the outline carries half the
    # Edge.Cuts line's width all round and the body none, so corners would be off by that much
    dx, dy, zb = bb.Center.x - (ox0 + ox1) / 2, bb.Center.y + (oy0 + oy1) / 2, bb.ZMin

    def X(x):
        return x + dx

    def Y(y):
        return -y + dy
    X0, X1, Y0, Y1 = X(ox0), X(ox1), Y(oy1), Y(oy0)
    zf = zb + t                                                    # the board's front face
    # the parting planes, bottom up: 'splits' (mm above the board's front), or the older 'split'
    planes = sorted(zf + v for v in (cfg.get('splits') or [cfg['split']]))
    zmin = min([s.BoundBox.ZMin for _, sh in parts for s in sh.Solids] + [zb])
    zmax = max([s.BoundBox.ZMax for _, sh in parts for s in sh.Solids] + planes)
    floor = min(zmin - c, zb) - cfg['back_wall']
    top = max(zmax + c, planes[-1]) + cfg['top_wall']
    bounds = [floor] + planes + [top]
    nl = len(bounds) - 1                                           # layers: printed parts, bottom up
    w = cfg['wall']
    ex0, ex1, ey0, ey1 = X0 - ec - w, X1 + ec + w, Y0 - ec - w, Y1 + ec + w
    cuts = [[] for _ in range(nl)]
    envs = [[] for _ in range(nl)]       # the skin: what each piece keeps round its reliefs
    protected_cable_features = []       # ribs, stops and joints that a cable passage may not weaken
    cable_tools = []                    # exact cable envelopes appended to the case cuts
    cable_routes_report = []
    connector_ports_report = []
    mating_tools = []                   # explicit plug-insertion envelopes aligned to resolved port faces
    mating_envelopes_report = []
    bw, tw = cfg['back_wall'], cfg['top_wall']

    def layers_of(z0, z1):
        return [i for i in range(nl) if z0 < bounds[i + 1] and z1 > bounds[i]]

    def toward(i, zmax_raw):
        """Which way a part's relief opens in layer i: towards the plane the part comes from. The
        bottom layer is lowered onto from above (up), the top layer lowered onto what is below it
        (down); in a layer between two planes, a part touching the upper plane hangs from what
        sits on it (up), anything else stands on what is under it (down)."""
        if i == 0:
            return True
        if i == nl - 1:
            return False
        return zmax_raw >= bounds[i + 1] - 0.3
    # the board: its back presses on the case, its edge has edge_clear, up to the first plane
    above = [z for z in planes if z >= zf - 1e-6]
    zb_top = above[0] if above else top
    for i in layers_of(zb, zb_top):
        cuts[i].append(box(X0 - ec, X1 + ec, Y0 - ec, Y1 + ec, zb, zb_top))
    # the skin's plate under the board (its back presses there) and the walls round it all
    for i in layers_of(zb - bw, zb):
        envs[i].append(box(X0 - ec, X1 + ec, Y0 - ec, Y1 + ec, zb - bw, zb))
    for i in range(nl):
        ring = box(ex0, ex1, ey0, ey1, bounds[i], bounds[i + 1]).cut(
            box(X0 - ec, X1 + ec, Y0 - ec, Y1 + ec, bounds[i] - 1, bounds[i + 1] + 1))
        envs[i].append(ring)
    # extra tolerance per footprint (its CRADL_TOLERANCE field, or the config's 'tolerance' by
    # reference), for the export's parts of its models near it
    tolerances = {f['ref']: f.get('tolerance') for f in spec['footprints']}
    for ref, text in cfg.get('tolerance', {}).items():
        words = str(text).replace(',', ' ').split()
        tolerances[ref] = ([float(words[0])] * 3 if len(words) == 1 else
                           [dict(zip(words[::2], map(float, words[1::2]))).get(a, 0.0) for a in 'xyz'])
    def tolerance_of(name, shape):
        for f in spec['footprints']:
            tl = tolerances.get(f['ref'])
            if not tl or name not in f['models']:
                continue
            cx0, cy0, cx1, cy1 = f['courtyard']
            ctr = shape.BoundBox.Center
            if X(cx0) - 3 <= ctr.x <= X(cx1) + 3 and Y(cy1) - 3 <= ctr.y <= Y(cy0) + 3:
                return tl
        return None
    solids = [(name, s, tolerance_of(name, sh)) for name, sh in parts for s in sh.Solids]
    boxed = tolerated = shaped = modules = 0
    blended = [0]                                          # skin bulges blended into the plate
    bulges = []                                            # where the back's skin bulges past the plate
    module_z = []                                          # stacked boards: (bottom, top)
    for _, s, tol in solids:
        b = s.BoundBox
        if tol and s.Volume < 0.5:          # a pad or a sliver: its neighbours' room covers it
            tol = None
        tx, ty, tz = tol or (0.0, 0.0, 0.0)
        tolerated += bool(tol)
        x0, x1, y0, y1 = b.XMin - c - tx, b.XMax + c + tx, b.YMin - c - ty, b.YMax + c + ty
        z0, z1 = b.ZMin - c - tz, b.ZMax + c + tz
        # a board stacked on the board (a module's PCB, the outline's size and shape): its edge gets
        # the board's edge clearance, not a part's, so the walls hold it as closely as the board
        module = (abs(b.XLength - (ox1 - ox0)) < 0.6 and abs(b.YLength - (oy1 - oy0)) < 0.6
                  and b.ZLength < 2.5)
        if module:
            x0, x1, y0, y1 = X0 - ec, X1 + ec, Y0 - ec, Y1 + ec
            modules += 1
            module_z.append((b.ZMin, b.ZMax))
        g = grown(s, c) if cfg['recess'] == 'shape' and not module else None
        boxed += g is None and cfg['recess'] == 'shape' and not module
        for i in layers_of(z0, z1):
            up = toward(i, b.ZMax)
            target = bounds[i + 1] if up else bounds[i]
            # its skin: its box a wall thick all round, from beyond it to the plane it opens to
            envs[i].append(box(x0 - w, x1 + w, y0 - w, y1 + w, z0 - bw, target) if up
                           else box(x0 - w, x1 + w, y0 - w, y1 + w, target, z1 + tw))
            # where the skin bulges out past the plate under the board round a part, a 45-degree skirt
            # blends the bulge into the plate: no sharp inside corner where the two meet
            sk = cfg.get('skin_blend', 1.5)
            if up and sk and i == 0 and z0 - bw < zb - bw - 0.05:
                bulges.append([x0 - w, x1 + w, y0 - w, y1 + w, z0 - bw])     # blended per cluster, below
            if g is None:
                cuts[i].append(box(x0, x1, y0, y1, z0, target) if up else box(x0, x1, y0, y1, target, z1))
                continue
            for piece in (tolerance_pieces(g, tol, up) if tol else [g]):
                cuts[i].extend(swept(piece, target, up))
    # the bulges, merged where they touch (a module's parts make one), each blended into the plate by
    # one 45-degree skirt round its extent: a few lofts, not one per part
    sk = cfg.get('skin_blend', 1.5)
    if bulges and sk:
        groups = []
        for b_ in bulges:
            merged = [g_ for g_ in groups if b_[0] <= g_[1] and b_[1] >= g_[0] and b_[2] <= g_[3] and b_[3] >= g_[2]]
            for g_ in merged:
                groups.remove(g_)
                b_ = [min(b_[0], g_[0]), max(b_[1], g_[1]), min(b_[2], g_[2]), max(b_[3], g_[3]), min(b_[4], g_[4])]
            groups.append(b_)
        for gx0, gx1, gy0, gy1, gz in groups:
            d_ = min(sk, (zb - bw) - gz)
            if d_ <= 0.05:
                continue
            za, zt_ = zb - bw - d_, zb - bw
            # within the case's outline: a bulge by the edge must not push its skirt past the walls
            cx_ = lambda v: min(max(v, ex0), ex1)
            cy_ = lambda v: min(max(v, ey0), ey1)
            r0 = [(cx_(gx0), cy_(gy0)), (cx_(gx1), cy_(gy0)), (cx_(gx1), cy_(gy1)), (cx_(gx0), cy_(gy1))]
            r1 = [(cx_(gx0 - d_), cy_(gy0 - d_)), (cx_(gx1 + d_), cy_(gy0 - d_)), (cx_(gx1 + d_), cy_(gy1 + d_)),
                  (cx_(gx0 - d_), cy_(gy1 + d_))]
            try:
                w0_ = Part.makePolygon([App.Vector(x_, y_, za) for x_, y_ in r0] + [App.Vector(r0[0][0], r0[0][1], za)])
                w1_ = Part.makePolygon([App.Vector(x_, y_, zt_) for x_, y_ in r1] + [App.Vector(r1[0][0], r1[0][1], zt_)])
                envs[0].append(Part.makeLoft([w0_, w1_], True))
                blended[0] += 1
            except Exception:
                pass
    for p in spec['pockets']:
        px0, py0, px1, py1 = p['box']
        if p['side'] in ('back', 'both'):
            cuts[0].append(box(X(px0), X(px1), Y(py1), Y(py0), floor + cfg['back_wall'], zb))
            envs[0].append(box(X(px0) - w, X(px1) + w, Y(py1) - w, Y(py0) + w, floor, zb))
        if p['side'] in ('front', 'both'):
            cuts[nl - 1].append(box(X(px0), X(px1), Y(py1), Y(py0), bounds[nl - 1], top - cfg['top_wall']))
            envs[nl - 1].append(box(X(px0) - w, X(px1) + w, Y(py1) - w, Y(py0) + w, bounds[nl - 1], top))
    for wdw in spec['windows']:
        px0, py0, px1, py1 = wdw['box']
        if wdw['side'] in ('front', 'both'):
            cuts[nl - 1].append(rbox(X(px0), X(px1), Y(py1), Y(py0), bounds[nl - 1] - 1, top + 1, cfg['window_radius']))
        if wdw['side'] in ('back', 'both'):
            cuts[0].append(rbox(X(px0), X(px1), Y(py1), Y(py0), floor - 1, zb, cfg['window_radius']))
    # access holes: every jumper (a footprint the board reader marks so, or one marked CRADL_ACCESS open
    # or WxH, or the config's access_points) gets an open hole straight out through its side of the case,
    # sized to work it, unless something else in the case is in the way (a module plugged on it, a board
    # stacked over it): then no hole, and the report names what is in the way
    acc = dict(DEFAULTS['access'], **cfg.get('access', {}))
    access_report = []
    wanted = []
    for f in spec['footprints']:
        a = f.get('access')
        if a == 'none' or not (f.get('jumper') or a):
            continue
        wanted.append((f['ref'], f['side'], f['courtyard'], a if isinstance(a, list) else None, set(f['models'])))
    for ap in cfg.get('access_points', []):
        sw, sh = ap.get('size', [acc['min'], acc['min']])
        x_, y_ = ap['at']
        wanted.append((ap.get('name', 'access point'), ap.get('side', 'front'), [x_ - sw / 2, y_ - sh / 2, x_ + sw / 2, y_ + sh / 2],
                       [sw, sh], set()))
    for name, side, crt, size, own in wanted:
        cx0, cy0, cx1, cy1 = crt
        mx, my = (cx0 + cx1) / 2, (cy0 + cy1) / 2
        W, H = size or (max(cx1 - cx0 + 2 * acc['margin'], acc['min']), max(cy1 - cy0 + 2 * acc['margin'], acc['min']))
        hx0, hx1, hy0, hy1 = mx - W / 2, mx + W / 2, my - H / 2, my + H / 2           # the hole, board coordinates
        # the way out: the column over the jumper itself (just inside its courtyard), from the board's
        # face to beyond the case; anything else in it blocks the way
        ins = min(0.2, (cx1 - cx0) / 4, (cy1 - cy0) / 4)
        z0c, z1c = (floor - 1, zb - 0.05) if side == 'back' else (zf + 0.05, top + 1)
        col = box(X(cx0) + ins, X(cx1) - ins, Y(cy1) + ins, Y(cy0) - ins, z0c, z1c)
        cb = col.BoundBox
        blockers = []
        for nm, s_, _ in solids:
            bb_ = s_.BoundBox
            if bb_.XMax < cb.XMin or bb_.XMin > cb.XMax or bb_.YMax < cb.YMin or bb_.YMin > cb.YMax \
                    or bb_.ZMax < cb.ZMin or bb_.ZMin > cb.ZMax:
                continue
            if nm in own and X(cx0) - 3 <= bb_.Center.x <= X(cx1) + 3 and Y(cy1) - 3 <= bb_.Center.y <= Y(cy0) + 3:
                continue                                   # the jumper's own model (its pins, its shunt)
            try:
                if s_.common(col).Volume > 0.05:
                    blockers.append(nm)
            except Exception:
                blockers.append(nm)
        entry = {'name': name, 'side': side, 'box': [round(v, 3) for v in (hx0, hy0, hx1, hy1)]}
        if blockers:
            entry['blocked_by'] = sorted(set(blockers))
            access_report.append(entry)
            print('access: %s has no straight way out of the case: %s in the way' % (name, ', '.join(entry['blocked_by'])))
            continue
        r_ = max(0.0, min(cfg['window_radius'], W / 2 - 0.05, H / 2 - 0.05))
        if side == 'back':
            for i in layers_of(floor - 1, zb):
                cuts[i].append(rbox(X(hx0), X(hx1), Y(hy1), Y(hy0), floor - 1, min(bounds[i + 1], zb), r_))
        else:
            for i in layers_of(zf, top + 1):
                cuts[i].append(rbox(X(hx0), X(hx1), Y(hy1), Y(hy0), max(bounds[i], zf), top + 1, r_))
        access_report.append(entry)
    opening_spans = []                                     # each opening along its wall, board coordinates (the preview)

    def span_record(o, a0, a1, how):
        lo, hi = (a0 - dx, a1 - dx) if o['wall'] in ('top', 'bottom') else (dy - a1, dy - a0)
        opening_spans.append({'ref': o['ref'], 'wall': o['wall'], 'size': o['size'], 'part': o['part'],
                              'shape': o['shape'], 'span': [round(lo, 3), round(hi, 3)], 'how': how})
    # a model file only one footprint uses is that footprint's wherever it sits (a module on its socket
    # reaches far past the socket's courtyard: the touch carrier's screen, its card slot 30-60 mm off);
    # one several footprints share is told apart by being near the footprint
    users = {}
    for f in spec['footprints']:
        for m in set(f['models']):
            users[m] = users.get(m, 0) + 1

    # Re-resolve every board-space candidate against the actual connector STEP mating face.
    # The initial KiCad-space planner is only a topology hint: the final route is replanned from
    # this physical face at its real Z height, then swept and checked against exact assembly solids.
    if spec.get('cable_routes'):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import cradl_access
    for requested in spec.get('cable_routes', []):
        ref = requested.get('ref')
        fp_ = next((f for f in spec.get('footprints', []) if f.get('ref') == ref), None)
        if not isinstance(fp_, dict):
            raise SystemExit('cradl_case.py: cable route references unknown connector %r' % ref)
        direction = requested.get('source_exit_direction')
        model_refs = set(fp_.get('models') or [])
        if not model_refs:
            raise SystemExit('cradl_case.py: %s has no resolved STEP model for its cable route' % ref)
        cx0, cy0, cx1, cy1 = fp_['courtyard']
        near = (X(cx0) - 3, X(cx1) + 3, Y(cy1) - 3, Y(cy0) + 3)
        connector_solids = [
            (name, solid)
            for name, model in parts if name in model_refs
            for solid in model.Solids
            if (users.get(name, 0) == 1 or
                (near[0] <= solid.BoundBox.Center.x <= near[1]
                 and near[2] <= solid.BoundBox.Center.y <= near[3]))
        ]
        if not connector_solids:
            raise SystemExit('cradl_case.py: %s connector STEP model did not resolve to solids' % ref)
        try:
            face_center, cable_axis, face_model = connector_exit_face(connector_solids, direction)
        except Exception as ex:
            raise SystemExit('cradl_case.py: %s connector cable face unresolved: %s' % (ref, ex))
        cable_diameter = float(requested.get('cable_diameter_mm', 0))
        radial_clearance = float(requested.get('radial_clearance_mm', 0))
        bend_radius = float(requested.get('minimum_bend_radius_mm', 0) or 0)
        if cable_diameter <= 0 or radial_clearance < 0 or bend_radius <= 0:
            raise SystemExit('cradl_case.py: %s cable profile lacks a positive diameter/bend radius or valid clearance' % ref)
        cable_radius = cable_diameter / 2.0 + radial_clearance
        port = face_center + cable_axis * 0.15
        start_board = [port.x - dx, dy - port.y]
        obstacle_boxes = []
        own_model_bounds = [
            (name, solid.BoundBox.Center, solid.BoundBox.XLength,
             solid.BoundBox.YLength, solid.BoundBox.ZLength)
            for name, solid in connector_solids
        ]

        def own_connector_solid(name, solid):
            bb_ = solid.BoundBox
            for own_name, center, xlen, ylen, zlen in own_model_bounds:
                if (name == own_name and (bb_.Center - center).Length < 0.01
                        and abs(bb_.XLength - xlen) < 0.01
                        and abs(bb_.YLength - ylen) < 0.01
                        and abs(bb_.ZLength - zlen) < 0.01):
                    return True
            return False
        for name, solid, _ in solids:
            if own_connector_solid(name, solid):
                continue
            bb_ = solid.BoundBox
            if bb_.ZMax < port.z - cable_radius or bb_.ZMin > port.z + cable_radius:
                continue
            obstacle_boxes.append([
                bb_.XMin - dx, dy - bb_.YMax,
                bb_.XMax - dx, dy - bb_.YMin,
            ])
        # The physical PCB is an obstacle too when the chosen cable envelope intersects its Z band.
        body_bb = body[1].BoundBox
        if body_bb.ZMax >= port.z - cable_radius and body_bb.ZMin <= port.z + cable_radius:
            obstacle_boxes.append([
                body_bb.XMin - dx, dy - body_bb.YMax,
                body_bb.XMax - dx, dy - body_bb.YMin,
            ])
        for other in spec.get('footprints', []):
            if other.get('ref') == ref:
                continue
            other_models = set(other.get('models') or [])
            other_model_resolved = False
            if other_models and other.get('courtyard'):
                ox0_, oy0_, ox1_, oy1_ = other['courtyard']
                other_near = (X(ox0_) - 3, X(ox1_) + 3, Y(oy1_) - 3, Y(oy0_) + 3)
                for model_name, model_shape in parts:
                    if model_name not in other_models:
                        continue
                    model_center = model_shape.BoundBox.Center
                    if (users.get(model_name, 0) == 1 or
                            (other_near[0] <= model_center.x <= other_near[1]
                             and other_near[2] <= model_center.y <= other_near[3])):
                        other_model_resolved = True
                        break
            if not other_model_resolved and other.get('courtyard'):
                # An unmodelled component has unknown height/shape. Reserve its courtyard
                # rather than route through an area that is only empty because its STEP is absent.
                obstacle_boxes.append(other['courtyard'])
            for keepout in other.get('keepouts', []):
                obstacle_boxes.append(keepout.get('box', keepout))
        # Reserve fastening hardware even though screws themselves are not part of the board STEP.
        if cfg.get('fasten', 'screws') == 'snap':
            fastener_diameter = float(cfg.get('peg', {}).get('boss') or 5.6)
        else:
            fastener_diameter = float(cfg.get('screw', [3.4, 6.2, 2.2])[1])
        fastener_radius = fastener_diameter / 2.0
        for hole in spec.get('holes', []):
            hx, hy = float(hole['x']), float(hole['y'])
            obstacle_boxes.append([
                hx - fastener_radius, hy - fastener_radius,
                hx + fastener_radius, hy + fastener_radius,
            ])
        for area in spec.get('rule_areas', []):
            if area.get('side') in (fp_.get('side', 'front'), 'both'):
                obstacle_boxes.append(area.get('box', area))
        try:
            physical_route = cradl_access.plan_cable_route(
                spec['board']['outline'], start_board, direction, obstacle_boxes,
                cable_diameter, radial_clearance, bend_radius,
            )
        except Exception as ex:
            raise SystemExit('cradl_case.py: %s physical cable route failed: %s' % (ref, ex))
        if physical_route.get('status') != 'candidate':
            raise SystemExit('cradl_case.py: %s has no cable route from its actual STEP face: %s'
                             % (ref, physical_route.get('reason', 'no feasible route')))
        points = [list(point) for point in physical_route['points']]
        # Continue the final normal segment past the case's outside wall, not merely to Edge.Cuts.
        wall = physical_route['wall']
        # The gauge has a closed end cap. Extend its centerline beyond the outside surface
        # by at least one full swept radius so the cap itself is not left inside the case wall.
        overrun = cable_radius + 0.75
        outer = {
            'left': ox0 - ec - w - overrun,
            'right': ox1 + ec + w + overrun,
            'top': oy0 - ec - w - overrun,
            'bottom': oy1 + ec + w + overrun,
        }[wall]
        if wall in ('left', 'right'):
            points[-1][0] = outer
        else:
            points[-1][1] = outer
        cad_points = [[X(point[0]), Y(point[1]), face_center.z] for point in points]
        try:
            tube = cable_pipe(cad_points, cable_radius, bend_radius)
        except Exception as ex:
            raise SystemExit('cradl_case.py: %s cable envelope could not be swept: %s' % (ref, ex))

        # Exact collision gate against every other STEP component and the PCB. A box-based
        # route is not enough: if the swept cable volume intersects real hardware, stop the build.
        assembly_collisions = []
        for name, solid, _ in solids:
            if own_connector_solid(name, solid):
                continue
            try:
                overlap = tube.common(solid).Volume
            except Exception as ex:
                raise SystemExit('cradl_case.py: %s cable/assembly collision check failed for %s: %s'
                                 % (ref, name, ex))
            if overlap > 0.05:
                assembly_collisions.append({'part': name, 'overlap_mm3': round(overlap, 4)})
        try:
            board_overlap = tube.common(body[1]).Volume
        except Exception as ex:
            raise SystemExit('cradl_case.py: %s cable/PCB collision check failed: %s' % (ref, ex))
        if board_overlap > 0.05:
            assembly_collisions.append({'part': 'PCB', 'overlap_mm3': round(board_overlap, 4)})
        if assembly_collisions:
            raise SystemExit('cradl_case.py: %s cable envelope intersects assembly geometry: %s'
                             % (ref, json.dumps(assembly_collisions, sort_keys=True)))

        affected_layers = layers_of(tube.BoundBox.ZMin, tube.BoundBox.ZMax)
        if not affected_layers:
            raise SystemExit('cradl_case.py: %s cable envelope does not intersect a case skin' % ref)
        for layer_index in affected_layers:
            cuts[layer_index].append(tube)
        actual_route_length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        route_record = dict(requested)
        route_record.update({
            'status': 'built',
            'route_kind': physical_route['route_kind'],
            'points': points,
            'wall': wall,
            'route_length_mm': round(actual_route_length, 3),
            'turns': physical_route['turns'],
            'actual_exit_cad_mm': [round(port.x, 4), round(port.y, 4), round(port.z, 4)],
            'actual_exit_board_mm': [round(start_board[0], 4), round(start_board[1], 4)],
            'actual_model': face_model,
            'swept_radius_mm': round(cable_radius, 4),
            'affected_case_layers': affected_layers,
            'assembly_collisions': [],
            'assembly_collision_free': True,
            'structural_collision_check': 'pending',
            'gauge_file': 'cable-route-%s.step' % re.sub(r'[^A-Za-z0-9_.-]', '_', str(ref)),
            'verification_required': 'cable gauge must be clear of all exported case STEP pieces',
        })
        cable_tools.append({'ref': ref, 'shape': tube, 'record': route_record})
        cable_routes_report.append(route_record)
        connector_ports_report.append({
            'ref': ref, 'kind': 'cable_exit', 'wall': wall,
            'source_coordinate_frame': 'assembly_step_mm',
            'actual_point_cad_mm': [round(port.x, 4), round(port.y, 4), round(port.z, 4)],
            'actual_outward_axis_assembly': [round(cable_axis.x, 6), round(cable_axis.y, 6), round(cable_axis.z, 6)],
            'actual_model': face_model,
            'source': 'resolved connector STEP exit face plus 0.15 mm outward offset',
        })

    # An optional STEP plug envelope proves the volume needed for insertion at a direct
    # mating aperture. No generic connector-family dimensions are invented.
    for fp_ in spec.get('footprints', []):
        fields = fp_.get('fields', {})
        raw_model = str(fields.get('CRADL_MATING_MODEL') or '').strip()
        if not raw_model:
            continue
        ref = fp_.get('ref')
        if fields.get('CRADL_ACCESS_INTENT') != 'external':
            raise SystemExit('cradl_case.py: %s has CRADL_MATING_MODEL but is not marked for external access' % ref)
        direction = str(fields.get('CRADL_CABLE_EXIT') or '').strip().lower()
        opening = next((item for item in spec.get('openings', []) if item.get('ref') == ref), None)
        if not isinstance(opening, dict) or opening.get('wall') != direction:
            raise SystemExit('cradl_case.py: %s plug insertion gauge requires a direct opening on its selected %s side'
                             % (ref, direction or 'unknown'))
        model_refs = set(fp_.get('models') or [])
        if not model_refs:
            raise SystemExit('cradl_case.py: %s plug insertion gauge has no connector STEP model' % ref)
        cx0, cy0, cx1, cy1 = fp_['courtyard']
        near = (X(cx0) - 3, X(cx1) + 3, Y(cy1) - 3, Y(cy0) + 3)
        connector_solids = [
            (name, solid)
            for name, model in parts if name in model_refs
            for solid in model.Solids
            if (users.get(name, 0) == 1 or
                (near[0] <= solid.BoundBox.Center.x <= near[1]
                 and near[2] <= solid.BoundBox.Center.y <= near[3]))
        ]
        if not connector_solids:
            raise SystemExit('cradl_case.py: %s connector STEP model did not resolve to solids for its mating gauge' % ref)
        try:
            face_center, mating_axis, face_model = connector_exit_face(connector_solids, direction)
        except Exception as ex:
            raise SystemExit('cradl_case.py: %s mating face unresolved for plug insertion gauge: %s' % (ref, ex))
        board_source = spec.get('source_path') or env('CRADL_BOARD')
        board_dir = os.path.dirname(os.path.abspath(board_source))
        raw_model = raw_model.replace('${KIPRJMOD}', board_dir)
        model_path = os.path.expanduser(os.path.expandvars(raw_model))
        if not os.path.isabs(model_path):
            model_path = os.path.join(board_dir, model_path)
        model_path = os.path.realpath(model_path)
        if not os.path.isfile(model_path):
            raise SystemExit('cradl_case.py: %s plug insertion STEP does not exist: %s' % (ref, model_path))
        try:
            gauge = mating_envelope_shape(
                model_path, face_center, mating_axis, fields.get('CRADL_MATING_ROLL', 0.0))
        except Exception as ex:
            raise SystemExit('cradl_case.py: %s plug insertion STEP is invalid or mis-datumed: %s' % (ref, ex))
        if not any(item.get('ref') == ref for item in connector_ports_report):
            connector_ports_report.append({
                'ref': ref, 'kind': 'mating_face', 'wall': direction,
                'source_coordinate_frame': 'assembly_step_mm',
                'actual_point_cad_mm': [round(face_center.x, 4), round(face_center.y, 4), round(face_center.z, 4)],
                'actual_outward_axis_assembly': [round(mating_axis.x, 6), round(mating_axis.y, 6), round(mating_axis.z, 6)],
                'actual_model': face_model,
                'source': 'resolved directional connector STEP mating face',
            })
        gauge_name = 'mating-gauge-%s.step' % re.sub(r'[^A-Za-z0-9_.-]', '_', str(ref))
        mating_record = {
            'ref': ref, 'status': 'built', 'model': os.path.relpath(model_path, board_dir),
            'gauge_file': gauge_name, 'direction': direction,
            'roll_degrees': float(fields.get('CRADL_MATING_ROLL') or 0.0),
            'actual_face_cad_mm': [round(face_center.x, 4), round(face_center.y, 4), round(face_center.z, 4)],
            'actual_model': face_model,
            'datum_convention': 'local X=0 mating plane, +X outward, Y=Z=0 at mating-plane centre',
            'case_clearance_check': 'pending',
        }
        mating_tools.append({'ref': ref, 'shape': gauge, 'record': mating_record})
        mating_envelopes_report.append(mating_record)

    for o in spec['openings']:
        cx0, cy0, cx1, cy1 = o['courtyard']
        near = (X(cx0) - 3, X(cx1) + 3, Y(cy1) - 3, Y(cy0) + 3)
        named_cands = [
            (name, solid)
            for name, sh in parts
            if name in o['models'] and (not o['part'] or o['part'] in name)
            and (users.get(name, 0) == 1
                 or (near[0] <= sh.BoundBox.Center.x <= near[1]
                     and near[2] <= sh.BoundBox.Center.y <= near[3]))
            for solid in sh.Solids
        ]
        cands = [solid for _, solid in named_cands]
        if not cands:
            print('opening: %s found no part of its model%s: no opening cut' % (o['ref'], ' named like "%s"' % o['part'] if o['part'] else ''))
        wall = o['wall']
        fp_record = next((item for item in spec.get('footprints', [])
                          if item.get('ref') == o.get('ref')), {})
        access_fields = fp_record.get('fields', {}) if isinstance(fp_record, dict) else {}
        if (access_fields.get('CRADL_ACCESS_INTENT') == 'external'
                and str(access_fields.get('CRADL_CABLE_EXIT') or '').strip().lower() == wall
                and not any(item.get('ref') == o.get('ref') for item in connector_ports_report)
                and named_cands):
            try:
                face_center, face_axis, face_model = connector_exit_face(named_cands, wall)
                connector_ports_report.append({
                    'ref': o['ref'], 'kind': 'mating_face', 'wall': wall,
                    'source_coordinate_frame': 'assembly_step_mm',
                    'actual_point_cad_mm': [round(face_center.x, 4), round(face_center.y, 4), round(face_center.z, 4)],
                    'actual_outward_axis_assembly': [round(face_axis.x, 6), round(face_axis.y, 6), round(face_axis.z, 6)],
                    'actual_model': face_model,
                    'source': 'resolved directional connector STEP mating face; plug insertion envelope not supplied',
                    'plug_insertion_gauge': 'not supplied',
                })
            except Exception as ex:
                print('opening: %s connector port unresolved: %s' % (o['ref'], ex), flush=True)
        reach = {'top': lambda b: b.YMax >= Y1 - 0.5, 'bottom': lambda b: b.YMin <= Y0 + 0.5,
                 'left': lambda b: b.XMin <= X0 + 0.5, 'right': lambda b: b.XMax >= X1 - 0.5}[wall]
        hits = [s.BoundBox for s in cands if reach(s.BoundBox)]
        if not hits and cands:                                     # nothing at the edge: the whole part
            u = cands[0].BoundBox
            for s in cands[1:]:
                u.add(s.BoundBox)
            hits = [u]
        if o.get('shape') is not None:                             # the part's own outline at the wall
            margin = cfg['shape_margin'] if o['shape'] < 0 else o['shape']
            edge = {'top': Y1, 'bottom': Y0, 'left': X0, 'right': X1}[wall]
            outer = {'top': ey1, 'bottom': ey0, 'left': ex0, 'right': ex1}[wall]
            done = []
            for s in [s for s in cands if reach(s.BoundBox)]:
                g = shaped_opening(s, wall, edge, outer, margin)
                if g is not None:
                    gb = g.BoundBox
                    if wall in ('top', 'bottom'):
                        span_record(o, gb.XMin, gb.XMax, 'shaped')
                    else:
                        span_record(o, gb.YMin, gb.YMax, 'shaped')
                    for i in layers_of(gb.ZMin, gb.ZMax):
                        cuts[i].append(g)
                    done.append(g)
            shaped += bool(done)
            if done:
                continue
        for b in hits:
            if wall in ('top', 'bottom'):
                a0, a1 = b.XMin, b.XMax
            else:
                a0, a1 = b.YMin, b.YMax
            z0, z1 = b.ZMin, b.ZMax
            if o['size']:
                ac, zc, W, H = (a0 + a1) / 2, (z0 + z1) / 2, o['size'][0], o['size'][1]
                a0, a1, z0, z1 = ac - W / 2, ac + W / 2, zc - H / 2, zc + H / 2
            else:
                m = cfg['plug_margin']
                a0, a1, z0, z1 = a0 - m, a1 + m, z0 - m, z1 + m
            span_record(o, a0, a1, 'box')
            # from 1 mm inside the part's face on that wall (a connector's mouth: the plug stops there)
            # out through the wall
            if wall == 'top':
                g = box(a0, a1, min(b.YMax, Y1) - 1.0, ey1 + 1, z0, z1)
            elif wall == 'bottom':
                g = box(a0, a1, ey0 - 1, max(b.YMin, Y0) + 1.0, z0, z1)
            elif wall == 'left':
                g = box(ex0 - 1, max(b.XMin, X0) + 1.0, a0, a1, z0, z1)
            else:
                g = box(min(b.XMax, X1) - 1.0, ex1 + 1, a0, a1, z0, z1)
            for i in layers_of(z0, z1):
                cuts[i].append(g)
    # screws from the front through every layer above the board into heat-set inserts under it
    sd, cbd, cbh = cfg['screw']
    idia, idep = cfg['insert']
    snap = cfg.get('fasten') == 'snap'
    if snap and not (cfg.get('lip') and nl > 1):
        raise SystemExit("cradl_case.py: fasten 'snap' needs a 'lip' and two pieces or more")
    pegs, peg_clashes, front_pins = [], [], []
    if snap:
        pg = dict(DEFAULTS['peg'], **cfg.get('peg', {}))
        boards = sorted(module_z)                          # the stacked boards above the carrier
        for h in spec['holes']:
            hx, hy = X(h['x']), Y(h['y'])
            pin = h['drill'] - 2 * pg['clear']
            # the peg (part of the back): from inside the back's skin through the carrier, a collar to
            # the next board (the spacer), a pin through it, and so on; a chamfered tip past the top one
            top_board = boards[-1][1] if boards else zf
            if pg.get('collar'):
                # a peg with collars: the back's, through the carrier, a collar to each next board
                # (the spacer), a pin through it; a chamfered tip past the top one
                parts_ = [cyl(hx, hy, zb - bw, zf, pin)]
                z = zf
                for (b0, b1) in boards:
                    parts_.append(cyl(hx, hy, z, b0, pg['collar']))
                    parts_.append(cyl(hx, hy, b0, b1, pin))
                    z = b1
                tip_top = z + pg['tip']
                parts_.append(Part.makeCone(pin / 2, pin / 2 - 0.4, tip_top - z, App.Vector(hx, hy, z)))
                pegs.append(parts_[0].fuse(parts_[1:]).removeSplitter())
                for i in range(1, nl):
                    cuts[i].append(cyl(hx, hy, bounds[i] - 1, (boards[-1][0] if boards else zf + 0.5), pg['collar'] + 0.5))
                    cuts[i].append(cyl(hx, hy, bounds[i] - 1, tip_top + 0.2, pin + 0.3))
            else:
                # no standoffs: a locating pin from the back up through the carrier (a chamfered tip
                # just past it), and one from the front's boss down through the top board; each
                # board's height is its own (its headers), the case only locates and holds it
                tip_top = zf + pg['tip']
                pegs.append(cyl(hx, hy, zb - bw, zf, pin).fuse(
                    Part.makeCone(pin / 2, pin / 2 - 0.4, tip_top - zf, App.Vector(hx, hy, zf))).removeSplitter())
                for i in range(1, nl):
                    cuts[i].append(cyl(hx, hy, bounds[i] - 1, tip_top + 0.3, pin + 0.6))
                if boards:
                    b0, b1 = boards[-1]
                    tip_bot = b0 - pg['tip']
                    front_pins.append(cyl(hx, hy, b0, top_board + 0.5, pin).fuse(
                        Part.makeCone(pin / 2 - 0.4, pin / 2, b0 - tip_bot, App.Vector(hx, hy, tip_bot))).removeSplitter())
            # the front's boss presses the top board round its hole
            envs[nl - 1].append(cyl(hx, hy, top_board, top, pg['boss']))
            peg = pegs[-1] if not front_pins else pegs[-1].fuse(front_pins[-1])
            # a peg must not run into a part (a collar against a part by a mounting hole): say so
            for name_, s_, _ in solids:
                bb_ = s_.BoundBox
                mod_ = (abs(bb_.XLength - (ox1 - ox0)) < 0.6 and abs(bb_.YLength - (oy1 - oy0)) < 0.6
                        and bb_.ZLength < 2.5)
                if mod_ or not bb_.intersect(peg.BoundBox):
                    continue
                try:
                    v_ = peg.common(s_).Volume
                except Exception:
                    v_ = 0.0
                if v_ > 0.01:
                    peg_clashes.append({'hole': h.get('ref'), 'part': name_, 'mm3': round(v_, 3)})
    for h in ([] if snap else spec['holes']):
        hx, hy = X(h['x']), Y(h['y'])
        for i in range(nl):
            if bounds[i + 1] > zf + 1e-6:
                cuts[i].append(cyl(hx, hy, max(bounds[i], zb) - 1, bounds[i + 1] + 1, sd))
        cuts[nl - 1].append(cyl(hx, hy, top - cbh, top + 1, cbd))
        for i in layers_of(zb - idep, zb):
            cuts[i].append(cyl(hx, hy, zb - idep, zb + 0.1, idia))
            envs[i].append(cyl(hx, hy, zb - idep - bw, zb, idia + 2 * w))     # the insert's boss
        for i in range(nl):                                        # the screw's boss in the front
            if bounds[i + 1] > zf + 1e-6:
                envs[i].append(cyl(hx, hy, max(bounds[i], zb), bounds[i + 1], cbd + 2 * w if i == nl - 1 else sd + 2 * w))
    def cut_all(shape, tools, batch=100):     # in batches: one cut of thousands runs out of memory
        for i in range(0, len(tools), batch):
            shape = shape.cut(tools[i:i + batch])
        return shape
    names = ['back'] + ['middle%d' % i for i in range(1, nl - 1)] + ['front'] if nl > 1 else ['case']
    # ribs: in from the piece's outer face (the bottom of the lowest piece, the top of the highest),
    # or over the z given; the skin's reliefs then carve them round the parts
    for r in cfg.get('ribs', []):
        i = names.index(r['piece'])
        if 'z' in r:
            z0, z1 = zf + r['z'][0], zf + r['z'][1]
        elif i == nl - 1 and nl > 1:
            z0, z1 = bounds[i + 1] - r['height'], bounds[i + 1]
        else:
            z0, z1 = bounds[i], bounds[i] + r['height']
        (fx, fy), (tx, ty) = r['from'], r['to']
        rib_shape = bar(X(fx), Y(fy), X(tx), Y(ty), r['width'], z0, z1)
        envs[i].append(rib_shape)
        protected_cable_features.append(('rib %s' % r.get('piece'), rib_shape))
    def body_of(i):
        slab = box(ex0, ex1, ey0, ey1, bounds[i], bounds[i + 1])
        sk = cfg['skin']
        if isinstance(sk, dict):                           # per piece: {"back": false, "front": true}
            sk = sk.get(names[i], True)
        if not sk:
            return slab
        skin = envs[i][0].multiFuse(envs[i][1:]) if len(envs[i]) > 1 else envs[i][0]
        return slab.common(skin).removeSplitter()
    lips = []
    lip_rounded = [0.0]
    if cfg.get('lip') and nl > 1:
        lh, lc = cfg['lip']['height'], cfg['lip'].get('clear', 0.1)
        ix0, ix1, iy0, iy1 = X0 - ec, X1 + ec, Y0 - ec, Y1 + ec          # the walls' inner faces
        half = (cfg['lip']['thickness'] + cfg['lip'].get('clear', 0.1)) if cfg['lip'].get('thickness') else w / 2   # the rebate's depth: the lip's thickness and clearance
        for k in range(1, nl):                             # the plane between piece k-1 and piece k
            zp = bounds[k]
            # the rebate in the upper piece: the inner half of its wall, from the plane up past the lip
            rebate = box(ix0 - half, ix1 + half, iy0 - half, iy1 + half, zp - 1, zp + lh + lc) \
                .cut(box(ix0, ix1, iy0, iy1, zp - 2, zp + lh + lc + 1))
            ring = box(ix0 - half + lc, ix1 + half - lc, iy0 - half + lc, iy1 + half - lc, zp, zp + lh) \
                .cut(box(ix0, ix1, iy0, iy1, zp - 1, zp + lh + 1))
            # round the rebate's inside corner (the cut's top outer edges) and the lip's top outer edges
            # to match: the corner the lip bears into was a sharp notch
            rl = min(cfg['lip'].get('radius', 0.6), half - lc - 0.05, lh - 0.05)
            def outer_top(sh, z_top, xo0, xo1, yo0, yo1):
                out_ = []
                for e_ in sh.Edges:
                    a_, b_ = e_.Vertexes[0].Point, e_.Vertexes[-1].Point
                    if abs(a_.z - z_top) < 1e-6 and abs(b_.z - z_top) < 1e-6 and (
                            (abs(a_.x - xo0) < 1e-6 and abs(b_.x - xo0) < 1e-6) or (abs(a_.x - xo1) < 1e-6 and abs(b_.x - xo1) < 1e-6)
                            or (abs(a_.y - yo0) < 1e-6 and abs(b_.y - yo0) < 1e-6) or (abs(a_.y - yo1) < 1e-6 and abs(b_.y - yo1) < 1e-6)):
                        out_.append(e_)
                return out_
            if rl > 0.05:
                try:
                    rebate = rebate.makeFillet(rl, outer_top(rebate, zp + lh + lc, ix0 - half, ix1 + half, iy0 - half, iy1 + half))
                    ring = ring.makeFillet(rl, outer_top(ring, zp + lh, ix0 - half + lc, ix1 + half - lc,
                                                         iy0 - half + lc, iy1 + half - lc))
                    lip_rounded[0] = rl
                except Exception as ex:
                    print('cradl_case.py: the lip joint not rounded (%s)' % ex)
            # the upper piece's reliefs carve the lip (not the rebate, which holds it)
            tools = [t for t in cuts[k] if t.BoundBox.ZMin < ring.BoundBox.ZMax]
            lip_shape = cut_all(ring, tools) if tools else ring
            lips.append((k - 1, lip_shape))
            protected_cable_features.append(('lip joint %d' % k, lip_shape))
            cuts[k].append(rebate)
    # button flaps
    flap_cups, button_report = [], []
    if cfg.get('buttons'):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import cradl_strength as cs
        mat = cfg.get('material', {})
        catalog = mat.get('catalog', 'materials/resins.json')
        if not os.path.exists(catalog):
            catalog = os.path.join(os.path.dirname(os.path.abspath(__file__)), catalog)
        resin = next((r for r in cs.resins(catalog) if mat.get('name', 'Blu').lower() in r['name'].lower()), None)
        for bt in cfg['buttons']:
            i = names.index(bt.get('piece', names[0]))
            down = (i == 0)                                # the back: its outside is below
            travel, t_f = bt.get('travel', 0.25), bt.get('flap', 0.8)
            wr, wf = bt.get('width', [3.0, 5.0])
            sl, gap = bt.get('slot', 0.5), bt.get('gap', 0.05)
            cup_o, cup_i = bt.get('cup', [1.8, 0.9])
            strain = cs.snap_strain(resin['strength'], resin['modulus'], bt.get('factor', 0.4)) if resin else 0.008
            defl = travel + gap
            L = cs.snap_length(t_f, defl, strain)
            px, py = X(bt['at'][0]), Y(bt['at'][1])
            qx, qy = X(bt['free_toward'][0]), Y(bt['free_toward'][1])
            dl = ((qx - px) ** 2 + (qy - py) ** 2) ** 0.5
            dx_, dy_ = (qx - px) / dl, (qy - py) / dl          # towards the free end
            nx_, ny_ = -dy_, dx_
            reach = bt.get('reach', 2.0)                       # the free end past the button's centre
            def trap(r_len, f_len, w_r, w_f):
                rx, ry = px - dx_ * r_len, py - dy_ * r_len
                fx, fy = px + dx_ * f_len, py + dy_ * f_len
                return [(rx + nx_ * w_r / 2, ry + ny_ * w_r / 2), (fx + nx_ * w_f / 2, fy + ny_ * w_f / 2),
                        (fx - nx_ * w_f / 2, fy - ny_ * w_f / 2), (rx - nx_ * w_r / 2, ry - ny_ * w_r / 2)]
            def prism(pts, z0, z1):
                vs = [App.Vector(x_, y_, z0) for x_, y_ in pts]
                return Part.Face(Part.makePolygon(vs + [vs[0]])).extrude(App.Vector(0, 0, z1 - z0))
            flap_pts = trap(L, reach, wr, wf)
            big_pts = trap(L, reach + sl, wr + 2 * sl, wf + 2 * sl)
            dm = bt.get('dish_margin', 0.5)
            dish_pts = trap(L + dm, reach + sl + dm, wr + 2 * (sl + dm), wf + 2 * (sl + dm))
            pad_pts = trap(L + dm + 2.5, reach + sl + dm + 2.5, wr + 2 * (sl + dm + 2.5), wf + 2 * (sl + dm + 2.5))
            def loft(inner, z_in_, outer, z_out_):
                w0 = Part.makePolygon([App.Vector(x_, y_, z_in_) for x_, y_ in inner] + [App.Vector(inner[0][0], inner[0][1], z_in_)])
                w1 = Part.makePolygon([App.Vector(x_, y_, z_out_) for x_, y_ in outer] + [App.Vector(outer[0][0], outer[0][1], z_out_)])
                return Part.makeLoft([w0, w1], True)
            fb = prism(big_pts, -1e3, 1e3).BoundBox
            # the button's face: the part under its centre nearest the outside; the flap's inside sits a
            # clearance off the nearest part anywhere under it (a taller part beside the button)
            under = [s_ for _, s_, _ in solids if s_.BoundBox.XMin <= px <= s_.BoundBox.XMax
                     and s_.BoundBox.YMin <= py <= s_.BoundBox.YMax]
            # the parts under the flap itself (its outline, not its bounding box: a tall part beside it
            # must not sink it)
            column = prism(big_pts, zb - 50, zf + 50)
            near_ = []
            for _, s_, _ in solids:
                bb_ = s_.BoundBox
                if not (bb_.XMin < fb.XMax and bb_.XMax > fb.XMin and bb_.YMin < fb.YMax and bb_.YMax > fb.YMin):
                    continue
                try:
                    if s_.common(column).Volume > 1e-4:
                        near_.append(s_)
                except Exception:
                    near_.append(s_)
            if down:
                under = [s_ for s_ in under if s_.BoundBox.ZMax <= zb + 1e-3]
                near_ = [s_ for s_ in near_ if s_.BoundBox.ZMax <= zb + 1e-3]
                if not under:
                    raise SystemExit('cradl_case.py: no part under the button at %s' % (bt['at'],))
                face_ = min(s_.BoundBox.ZMin for s_ in under)
                z_in = min([face_] + [s_.BoundBox.ZMin for s_ in near_]) - c
                z_out = z_in - t_f
                # round the buttons, the skin as deep as the case already goes (the lowest part's level):
                # stiff where a thumb rests between them, no thicker overall
                if bt.get('pad', True):
                    envs[i].append(prism(pad_pts, floor, zb))
                depth = z_out - floor
                wide = trap(L + dm + depth, reach + sl + dm + depth, wr + 2 * (sl + dm + depth), wf + 2 * (sl + dm + depth))
                cuts[i].append(prism(dish_pts, z_out - 0.01, z_out + 0.0) if depth <= 0.01 else
                               loft(dish_pts, z_out, wide, floor - 0.01))  # the dish: tapered out, 45 degrees
                cuts[i].append(prism(wide, floor - 1, floor))
                cuts[i].append(prism(big_pts, z_out - 1, z_in + 0.01).cut(prism(flap_pts, z_out - 2, z_in + 1)))
                cuts[i].append(prism(big_pts, z_in, zb + 0.01))          # free to move inside
                protected_cable_features.append(('button flap %s' % bt.get('name', 'button'),
                                                   prism(flap_pts, z_out, z_in)))
                flap_cups.append((i, cyl(px, py, z_in - 0.01, face_ - gap, cup_o).cut(
                    cyl(px, py, z_in - 1, face_ + 1, cup_i))))
            else:
                under = [s_ for s_ in under if s_.BoundBox.ZMin >= zf - 1e-3]
                near_ = [s_ for s_ in near_ if s_.BoundBox.ZMin >= zf - 1e-3]
                if not under:
                    raise SystemExit('cradl_case.py: no part under the button at %s' % (bt['at'],))
                face_ = max(s_.BoundBox.ZMax for s_ in under)
                z_in = max([face_] + [s_.BoundBox.ZMax for s_ in near_]) + c
                z_out = z_in + t_f
                cuts[i].append(prism(dish_pts, z_out, top + 1))
                cuts[i].append(prism(big_pts, z_in - 0.01, z_out + 1).cut(prism(flap_pts, z_in - 1, z_out + 2)))
                cuts[i].append(prism(big_pts, zf, z_in))
                protected_cable_features.append(('button flap %s' % bt.get('name', 'button'),
                                                   prism(flap_pts, z_in, z_out)))
                flap_cups.append((i, cyl(px, py, face_ + gap, z_in + 0.01, cup_o).cut(
                    cyl(px, py, face_ - 1, z_in + 1, cup_i))))
            E_ = resin['modulus'] if resin else 1800.0
            I_ = (wr + wf) / 2 * t_f ** 3 / 12
            button_report.append({'at': bt['at'], 'piece': names[i], 'flap_length_mm': round(L, 2),
                                  'flap_mm': t_f, 'travel_mm': travel, 'strain_at_hinge': round(1.5 * t_f * defl / L ** 2, 4),
                                  'strain_allowed': round(strain, 4), 'cup_height_mm': round(abs(face_ - z_in) - gap, 2),
                                  'flap_force_n': round(3 * E_ * I_ * defl / L ** 3, 2)})
    tongues, tabs = [], []
    if snap and lips:
        sp = dict(DEFAULTS['snap'], **cfg.get('snap', {}))
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import cradl_strength as cs
        mat = cfg.get('material', {})
        catalog = mat.get('catalog', 'materials/resins.json')
        if not os.path.exists(catalog):
            catalog = os.path.join(os.path.dirname(os.path.abspath(__file__)), catalog)
        resin = next((r for r in cs.resins(catalog) if mat.get('name', 'Blu').lower() in r['name'].lower()), None)
        strain = cs.snap_strain(resin['strength'], resin['modulus'], sp['factor']) if resin else 0.01
        lh, lc = cfg['lip']['height'], cfg['lip'].get('clear', 0.1)
        defl = sp['hook'] - lc                              # how far the tongue bends going over the lip
        half = (cfg['lip']['thickness'] + cfg['lip'].get('clear', 0.1)) if cfg['lip'].get('thickness') else w / 2   # the rebate's depth: the lip's thickness and clearance
        inside = sp.get('style', 'inside') == 'inside'
        t_snap = (half - lc) if inside else w              # a tab is the lip's thickness; a tongue the wall's
        L = cs.snap_length(t_snap, defl, strain)
        zp = bounds[1]
        L = min(max(L, lh + 2.0), top - zp - cfg['top_wall'] - 1.0)
        hb = sp['width'] / 2
        # where: along each wall, clear of its corners' pegs and of openings in that wall
        busy = {'top': [], 'bottom': [], 'left': [], 'right': []}
        for o in spec['openings']:
            cx0, cy0, cx1, cy1 = o['courtyard']
            if o['wall'] in ('top', 'bottom'):
                busy[o['wall']].append((cx0 - 2, cx1 + 2))
            elif o['wall'] in ('left', 'right'):
                busy[o['wall']].append((cy0 - 2, cy1 + 2))
        def spots(lo, hi, n, taken):
            km = sp.get('keep_middle', 0.25)
            if km:
                mid = (lo + hi) / 2
                taken = list(taken) + [(mid - (hi - lo) * km / 2, mid + (hi - lo) * km / 2)]
            out_ = []
            for k in range(n):
                want = lo + (hi - lo) * (k + 1) / (n + 1)
                for shift in [0] + [d * s_ for s_ in range(1, 40) for d in (1, -1)]:
                    p_ = want + shift * 0.5
                    if lo + 12 < p_ < hi - 12 and all(not (a - hb - sp['slit'] - 1 < p_ < b + hb + sp['slit'] + 1)
                                                      for a, b in taken):
                        out_.append(p_)
                        break
            return out_
        walls = [('top', spots(ox0, ox1, sp['per_long_side'], busy['top'])),
                 ('bottom', spots(ox0, ox1, sp['per_long_side'], busy['bottom'])),
                 ('left', spots(oy0, oy1, sp['per_short_side'], busy['left'])),
                 ('right', spots(oy0, oy1, sp['per_short_side'], busy['right']))]
        ix0, ix1, iy0, iy1 = X0 - ec, X1 + ec, Y0 - ec, Y1 + ec
        for wall, at_list in walls:
            for at in at_list:
                # in KiCad's view: top = Y min (export y max), bottom = Y max, left = X min, right = X max
                if wall in ('top', 'bottom'):
                    face = iy1 if wall == 'top' else iy0           # the wall's inner face (export y)
                    out_dir = 1 if wall == 'top' else -1           # outward, export y
                    a0, a1 = X(at - hb), X(at + hb)
                    def slab_(n0, n1, z0, z1, a0=a0, a1=a1, face=face, out_dir=out_dir):
                        y0_, y1_ = sorted((face + out_dir * n0, face + out_dir * n1))
                        return box(a0, a1, y0_, y1_, z0, z1)
                else:
                    face = ix0 if wall == 'left' else ix1
                    out_dir = -1 if wall == 'left' else 1
                    a0, a1 = sorted((Y(at + hb), Y(at - hb)))
                    def slab_(n0, n1, z0, z1, a0=a0, a1=a1, face=face, out_dir=out_dir):
                        x0_, x1_ = sorted((face + out_dir * n0, face + out_dir * n1))
                        return box(x0_, x1_, a0, a1, z0, z1)
                if inside:
                    # the tab: the lip's footprint (the wall's inner half, less the clearance), from the
                    # plane up L, part of the lower piece; the upper wall grooved to take it
                    tab = slab_(0.0, half - lc, zp, zp + L)
                    groove = slab_(-0.5, half, zp - 1, zp + L + lc)
                    groove = (box(a0 - lc, a1 + lc, groove.BoundBox.YMin, groove.BoundBox.YMax, zp - 1, zp + L + lc)
                              if wall in ('top', 'bottom') else
                              box(groove.BoundBox.XMin, groove.BoundBox.XMax, a0 - lc, a1 + lc, zp - 1, zp + L + lc))
                    cuts[nl - 1].append(groove)
                    # its hook at the top, outward: flat below (it holds), sloped above (the front coming
                    # down pushes the tab in); the window through the wall it catches, its corners rounded
                    zh1 = zp + L
                    zh0 = zh1 - min(1.2, L / 3)
                    if wall in ('top', 'bottom'):
                        nb = face + out_dir * (half - lc)
                        no = nb + out_dir * sp['hook']
                        pts = [App.Vector(a0, nb, zh0), App.Vector(a0, no, zh0), App.Vector(a0, nb, zh1)]
                        wedge = Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(App.Vector(a1 - a0, 0, 0))
                        y0_, y1_ = sorted((face - 0.5, face + out_dir * (w + 1)))
                        win = box(a0 - 0.2, a1 + 0.2, y0_, y1_, zh0 - lc, zh1 + 0.3)
                        edges = [e_ for e_ in win.Edges if abs(e_.Vertexes[0].Point.y - e_.Vertexes[-1].Point.y) > 1e-6]
                    else:
                        nb = face + out_dir * (half - lc)
                        no = nb + out_dir * sp['hook']
                        pts = [App.Vector(nb, a0, zh0), App.Vector(no, a0, zh0), App.Vector(nb, a0, zh1)]
                        wedge = Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(App.Vector(0, a1 - a0, 0))
                        x0_, x1_ = sorted((face - 0.5, face + out_dir * (w + 1)))
                        win = box(x0_, x1_, a0 - 0.2, a1 + 0.2, zh0 - lc, zh1 + 0.3)
                        edges = [e_ for e_ in win.Edges if abs(e_.Vertexes[0].Point.x - e_.Vertexes[-1].Point.x) > 1e-6]
                    try:
                        win = win.makeFillet(0.4, edges)
                    except Exception:
                        pass
                    cuts[nl - 1].append(win)
                    tabs.append(tab.fuse(wedge).removeSplitter())
                    continue
                sl = sp['slit']
                # the slits either side of the tongue, through the wall, from below the plane up L
                rr = max(sp.get('relief', 1.0), sl) / 2              # each slit ends in a round relief
                if wall in ('top', 'bottom'):
                    for e0, e1 in ((a0 - sl, a0), (a1, a1 + sl)):
                        y0_, y1_ = sorted((face - out_dir * 0.5, face + out_dir * (w + 1)))
                        cuts[nl - 1].append(box(e0, e1, y0_, y1_, zp - 1, zp + L))
                        cuts[nl - 1].append(Part.makeCylinder(rr, y1_ - y0_, App.Vector((e0 + e1) / 2, y0_, zp + L),
                                                              App.Vector(0, 1, 0)))
                else:
                    for e0, e1 in ((a0 - sl, a0), (a1, a1 + sl)):
                        x0_, x1_ = sorted((face - out_dir * 0.5, face + out_dir * (w + 1)))
                        cuts[nl - 1].append(box(x0_, x1_, e0, e1, zp - 1, zp + L))
                        cuts[nl - 1].append(Part.makeCylinder(rr, x1_ - x0_, App.Vector(x0_, (e0 + e1) / 2, zp + L),
                                                              App.Vector(1, 0, 0)))
                # the hook: a wedge on the tongue's inner face, in the rebate, at the lip's height:
                # square on top (it holds), sloped below (the lead-in that pushes the tongue out)
                zh0, zh1 = zp + 0.15, zp + min(lh - 0.2, 1.2)
                nf = half                                   # the rebate's face: half a wall out from the inner face
                pts = []
                if wall in ('top', 'bottom'):
                    yf = face + out_dir * nf
                    yi = yf - out_dir * sp['hook']
                    pts = [App.Vector(a0, yf, zh0), App.Vector(a0, yf, zh1), App.Vector(a0, yi, zh1)]
                    wedge = Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(App.Vector(a1 - a0, 0, 0))
                else:
                    xf = face + out_dir * nf
                    xi = xf - out_dir * sp['hook']
                    pts = [App.Vector(xf, a0, zh0), App.Vector(xf, a0, zh1), App.Vector(xi, a0, zh1)]
                    wedge = Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(App.Vector(0, a1 - a0, 0))
                tongues.append(wedge)
                # the window in the lip the hook drops into (through the lip, a little wider and taller)
                win = slab_(-0.3, half + 0.3, zh0 - 0.1, zh1 + 0.15)          # through the lip
                if wall in ('top', 'bottom'):
                    win = box(a0 - 0.3, a1 + 0.3, win.BoundBox.YMin, win.BoundBox.YMax, win.BoundBox.ZMin, win.BoundBox.ZMax)
                else:
                    win = box(win.BoundBox.XMin, win.BoundBox.XMax, a0 - 0.3, a1 + 0.3, win.BoundBox.ZMin, win.BoundBox.ZMax)
                lips = [(i_, r_.cut(win)) for i_, r_ in lips]
        snap_report = {'style': 'inside' if inside else 'wall', 'tabs': len(tabs),
                       'tongues': len(tongues), 'length_mm': round(L, 2), 'deflection_mm': round(defl, 2),
                       'strain_allowed': round(strain, 4), 'strain_at_root': round(1.5 * t_snap * defl / L ** 2, 4),
                       'resin': resin['name'] if resin else None}
    else:
        snap_report = None

    # Do not weaken locating, fastening, snap or button hardware to make a cable fit.
    protected_cable_features.extend(('locating peg', shape) for shape in pegs)
    protected_cable_features.extend(('front locating pin', shape) for shape in front_pins)
    protected_cable_features.extend(('button cup', shape) for _, shape in flap_cups)
    protected_cable_features.extend(('snap tongue', shape) for shape in tongues)
    protected_cable_features.extend(('inside snap tab', shape) for shape in tabs)
    for cable in cable_tools:
        for label, protected in protected_cable_features:
            try:
                overlap = cable['shape'].common(protected).Volume
            except Exception as ex:
                raise SystemExit('cradl_case.py: %s structural collision check failed (%s): %s'
                                 % (cable['ref'], label, ex))
            if overlap > 0.05:
                raise SystemExit('cradl_case.py: %s cable passage would weaken %s (%.4f mm3 overlap)'
                                 % (cable['ref'], label, overlap))
        cable['record']['structural_collision_check'] = 'passed'
    pieces = [cut_all(body_of(i), cuts[i]) for i in range(nl)]
    for i, ring in lips:
        pieces[i] = pieces[i].fuse(ring).removeSplitter()
    for peg in pegs:                                       # the pegs: part of the lowest piece
        pieces[0] = pieces[0].fuse(peg).removeSplitter()
    for fp_ in front_pins:                                 # the front's pins: part of the top piece
        pieces[nl - 1] = pieces[nl - 1].fuse(fp_).removeSplitter()
    for i, cup in flap_cups:                               # the buttons' cups, on their flaps
        pieces[i] = pieces[i].fuse(cup).removeSplitter()
    for wg in tongues:                                     # the hooks: part of the top piece's tongues
        pieces[nl - 1] = pieces[nl - 1].fuse(wg).removeSplitter()
    for tb in tabs:                                        # the inside snaps: part of the lowest piece
        pieces[0] = pieces[0].fuse(tb).removeSplitter()
    for pd in cfg.get('pads', []):                         # after the reliefs: they stand in the clearance
        i = names.index(pd['piece'])
        g, hw, at = pd['gap'], pd['width'] / 2, pd['at']
        z0, z1 = zf + pd['z'][0], zf + pd['z'][1]
        e = pd['edge']
        if e == 'top':          # the board's Y min (its top in KiCad's view)
            b = box(X(at - hw), X(at + hw), Y(oy0 - g), Y(oy0 - ec - 0.2), z0, z1)
        elif e == 'bottom':
            b = box(X(at - hw), X(at + hw), Y(oy1 + ec + 0.2), Y(oy1 + g), z0, z1)
        elif e == 'left':
            b = box(X(ox0 - ec - 0.2), X(ox0 - g), Y(at + hw), Y(at - hw), z0, z1)
        else:
            b = box(X(ox1 + g), X(ox1 + ec + 0.2), Y(at + hw), Y(at - hw), z0, z1)
        for cable in cable_tools:
            try:
                overlap = cable['shape'].common(b).Volume
            except Exception as ex:
                raise SystemExit('cradl_case.py: %s contact-stop collision check failed: %s' % (cable['ref'], ex))
            if overlap > 0.05:
                raise SystemExit('cradl_case.py: %s cable passage would cut through a contact stop' % cable['ref'])
        pieces[i] = pieces[i].fuse(b).removeSplitter()
    # A plug-insertion envelope is an independent physical gauge. It must clear the
    # completed case solids, not just the cutting tool used to make the aperture.
    for mating in mating_tools:
        collisions = []
        for piece_name, piece_shape in zip(names, pieces):
            try:
                overlap = mating['shape'].common(piece_shape).Volume
            except Exception as ex:
                raise SystemExit('cradl_case.py: %s mating-gauge intersection check failed for %s: %s'
                                 % (mating['ref'], piece_name, ex))
            if overlap > 0.05:
                collisions.append({'piece': piece_name, 'overlap_mm3': round(overlap, 4)})
        if collisions:
            raise SystemExit('cradl_case.py: %s plug insertion envelope intersects the case: %s'
                             % (mating['ref'], json.dumps(collisions, sort_keys=True)))
        mating['record']['case_clearance_check'] = 'passed'
        mating['record']['case_collisions'] = []
    move = App.Vector(-dx, -dy, -zf)                               # to KiCad's model frame
    case_step_translation = [float(move.x), float(move.y), float(move.z)]
    for connector_port in connector_ports_report:
        source_point = connector_port.get('actual_point_cad_mm')
        if not isinstance(source_point, (list, tuple)) or len(source_point) != 3:
            raise SystemExit('cradl_case.py: %s connector port has no source CAD point'
                             % connector_port.get('ref', '?'))
        connector_port['actual_point_step_mm'] = [
            round(float(source_point[i]) + case_step_translation[i], 4) for i in range(3)]
        connector_port['coordinate_frame'] = 'case_step_mm'
        connector_port['translation_from_frame'] = 'assembly_step_mm'
        source_axis = connector_port.get('actual_outward_axis_assembly')
        if source_axis is not None:
            if (not isinstance(source_axis, (list, tuple)) or len(source_axis) != 3
                    or not all(math.isfinite(float(v)) for v in source_axis)):
                raise SystemExit('cradl_case.py: %s connector port has an invalid outward axis'
                                 % connector_port.get('ref', '?'))
            axis_length = math.sqrt(sum(float(v) ** 2 for v in source_axis))
            if abs(axis_length - 1.0) > 1e-4:
                raise SystemExit('cradl_case.py: %s connector outward axis is not unit length'
                                 % connector_port.get('ref', '?'))
            connector_port['actual_outward_axis_step'] = [round(float(v), 6) for v in source_axis]
            connector_port['axis_coordinate_frame'] = 'case_step_axes'
    for cable in cable_routes_report:
        source_point = cable.get('actual_exit_cad_mm')
        if isinstance(source_point, (list, tuple)) and len(source_point) == 3:
            cable['actual_exit_step_mm'] = [
                round(float(source_point[i]) + case_step_translation[i], 4) for i in range(3)]
    for mating in mating_envelopes_report:
        source_point = mating.get('actual_face_cad_mm')
        if isinstance(source_point, (list, tuple)) and len(source_point) == 3:
            mating['actual_face_step_mm'] = [
                round(float(source_point[i]) + case_step_translation[i], 4) for i in range(3)]
    report = {}
    for name, shape in zip(names, pieces):
        shape.translate(move)
        path = os.path.join(out, name + '.step')
        shape.exportStep(path)
        text = open(path).read()
        text = re.sub(r"(FILE_NAME\('[^']*',)'[^']*'", r"\1'2026-12-24T00:00:00'", text, count=1)
        open(path, 'w').write(text)
        if cfg.get('print_scale'):                         # scaled for the resin's shrinkage (cradl_calibrate.py)
            sx, sy, sz = cfg['print_scale']
            mtx = App.Matrix()
            mtx.scale(sx, sy, sz)
            scaled = shape.transformGeometry(mtx)
            ppath = os.path.join(out, name + '_print.step')
            scaled.exportStep(ppath)
            ptext = open(ppath).read()
            ptext = re.sub(r"(FILE_NAME\('[^']*',)'[^']*'", r"\1'2026-12-24T00:00:00'", ptext, count=1)
            open(ppath, 'w').write(ptext)
        b = shape.BoundBox
        report[name] = {'size_mm': [round(b.XLength, 2), round(b.YLength, 2), round(b.ZLength, 2)],
                        'z_mm': [round(b.ZMin, 2), round(b.ZMax, 2)], 'volume_cm3': round(shape.Volume / 1000, 2),
                        'valid': shape.isValid()}
        print('%s: %.1f x %.1f x %.1f mm (z %.2f..%.2f), %.1f cm3%s'
              % (path, b.XLength, b.YLength, b.ZLength, b.ZMin, b.ZMax, shape.Volume / 1000,
                 '' if shape.isValid() else ', NOT VALID'))
    report.update({'parts': len(parts), 'solids': len(solids), 'files': names, 'cuts': [len(x) for x in cuts],
                   'recess': cfg['recess'], 'boxed_solids': boxed, 'tolerated_solids': tolerated,
                   'shaped_openings': shaped, 'opening_spans': opening_spans, 'access': access_report, 'module_boards': modules, 'ribs': len(cfg.get('ribs', [])), 'lips': len(lips),
                   'lip_radius': lip_rounded[0], 'skin_blends': blended[0],
                   'fasten': cfg.get('fasten', 'screws'), 'pegs': len(pegs), 'front_pins': len(front_pins),
                   'buttons': button_report, 'peg_clashes': peg_clashes, 'snaps': snap_report, 'pads': len(cfg.get('pads', [])),
                   'pockets': len(spec['pockets']), 'windows': len(spec['windows']),
                   'openings': len(spec['openings']), 'holes': len(spec['holes']),
                   'cable_routes': cable_routes_report, 'mating_envelopes': mating_envelopes_report,
                   'connector_ports': connector_ports_report,
                   'case_step_translation_mm': [round(v, 6) for v in case_step_translation],
                   'case_step_translation_from': 'assembly_step_mm',
                   'case_step_translation_to': 'case_step_mm'})
    for cable in cable_tools:
        gauge = cable['shape'].copy()
        gauge.translate(move)
        gauge_path = os.path.join(out, cable['record']['gauge_file'])
        gauge.exportStep(gauge_path)
        if not os.path.isfile(gauge_path) or os.path.getsize(gauge_path) == 0:
            raise SystemExit('cradl_case.py: %s cable gauge STEP export failed' % cable['ref'])
        cable['record']['gauge_file'] = os.path.basename(gauge_path)
        gauge_bounds = gauge.BoundBox
        cable['record']['gauge_bounds_case_step_mm'] = [
            round(float(gauge_bounds.XMin), 4), round(float(gauge_bounds.YMin), 4),
            round(float(gauge_bounds.ZMin), 4), round(float(gauge_bounds.XMax), 4),
            round(float(gauge_bounds.YMax), 4), round(float(gauge_bounds.ZMax), 4)]
        cable['record']['gauge_coordinate_frame'] = 'case_step_mm'
        cable['record']['gauge_bounds_source'] = 'translated solid cable gauge used for exported STEP'
        cable['record']['gauge_exported'] = True
    for mating in mating_tools:
        gauge = mating['shape'].copy()
        gauge.translate(move)
        gauge_path = os.path.join(out, mating['record']['gauge_file'])
        gauge.exportStep(gauge_path)
        if not os.path.isfile(gauge_path) or os.path.getsize(gauge_path) == 0:
            raise SystemExit('cradl_case.py: %s plug insertion gauge STEP export failed' % mating['ref'])
        mating['record']['gauge_exported'] = True
        mating['record']['gauge_file'] = os.path.basename(gauge_path)
    json.dump(report, open(os.path.join(out, 'report.json'), 'w'), indent=1)
    print('%d parts (%d solids, %d boxed, %d with extra tolerance), cuts per piece %s, %d pockets, '
          '%d windows, %d openings, %d holes'
          % (len(parts), len(solids), boxed, tolerated, [len(x) for x in cuts], len(spec['pockets']),
             len(spec['windows']), len(spec['openings']), len(spec['holes'])))


if __name__ == '__main__':
    try:
        main()
    except SystemExit as ex:                               # FreeCAD does not show why a script stopped: say it
        if ex.code not in (None, 0):
            print(ex.code if isinstance(ex.code, str) else 'cradl_case.py: stopped (%s)' % ex.code, flush=True)
        raise
