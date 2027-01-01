#!/usr/bin/env python3
"""cradl_cable.py -- reusable FreeCAD/OpenCASCADE cable-envelope geometry."""
def cable_pipe(points, radius, bend_radius):
    """Create a solid circular cable envelope along a centerline with true-radius 90-degree bends."""
    import FreeCAD as App
    import Part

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
