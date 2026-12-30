"""cradl_bridge.py -- what CRADL's window asks of KiCad, through kicad-python (KiCad's IPC API, KiCad 9
and 10): the open board as text (unsaved edits included), the selection, and the few changes the
window makes, each one step in KiCad's undo:

  - a footprint's field (CRADL_OPENING, CRADL_TOLERANCE): set, changed or removed; a new field copies
    the Value field's text settings and is hidden;
  - a rule area by name ('CRADL pocket ...', 'CRADL window ...'): added over a box on a copper layer,
    restricting nothing, or removed;
  - the preview: lines, circles and labels on a user layer, removed again by their ids.

FileBridge reads a board file and changes nothing (the window outside KiCad, for a look or a test).
"""
import json
import os

MM = 1_000_000


class NotInKiCad(Exception):
    pass


class FileBridge:
    """a board file, read only"""
    live = False

    def __init__(self, path):
        self.path = path

    def name(self):
        return self.path

    def text(self):
        return open(self.path, encoding='utf-8').read()

    def selection(self):
        return []

    def _no(self, *a, **k):
        raise NotInKiCad('open the board in KiCad\'s PCB editor and start CRADL from its toolbar to change it')

    set_field = add_rule_area = remove_rule_area = draw = erase = select = save = _no

    def user_layers(self):
        return []


class KiCadBridge:
    live = True

    def __init__(self):
        from kipy import KiCad
        self.kicad = KiCad()
        self.board = self.kicad.get_board()
        doc = self.board.document
        self._path = os.path.join(doc.project.path, self.board.name) if getattr(doc, 'project', None) else self.board.name

    # reading
    def name(self):
        return self._path

    def kicad_cli(self):
        try:
            return self.kicad.get_kicad_binary_path('kicad-cli')
        except Exception:
            return None

    def text(self):
        return self.board.get_as_string()

    def _footprints(self):
        return {f.reference_field.text.value: f for f in self.board.get_footprints()}

    def selection(self):
        from kipy.board_types import FootprintInstance
        return [s.reference_field.text.value for s in self.board.get_selection() if isinstance(s, FootprintInstance)]

    def select(self, ref):
        fp = self._footprints().get(ref)
        if fp is not None:
            self.board.clear_selection()
            self.board.add_to_selection(fp)

    def user_layers(self):
        """the board's enabled user layers, by name (User.1 ...)"""
        from kipy.board_types import BoardLayer
        names = [BoardLayer.Name(v) for v in self.board.get_enabled_layers()]
        return ['User.%s' % n[len('BL_User_'):] for n in names if n.startswith('BL_User_')]

    # changes
    def _commit(self, message, fn):
        commit = self.board.begin_commit()
        try:
            out = fn()
        except Exception:
            self.board.drop_commit(commit)
            raise
        self.board.push_commit(commit, message)
        return out

    def set_field(self, ref, name, value):
        """the footprint's field set to value (None: removed)"""
        from kipy.board_types import Field
        fp = self._footprints().get(ref)
        if fp is None:
            raise KeyError('no footprint %s on the board' % ref)
        items = list(fp.definition.items)
        mine = [i for i in items if isinstance(i, Field) and i.name == name]
        if value is None:
            if not mine:
                return
            fp.definition.items = [i for i in items if not (isinstance(i, Field) and i.name == name)]
        elif mine:
            t = mine[0].text
            t.value = value
        else:
            f = Field(proto=fp.value_field.proto)
            f._proto.ClearField('id')                    # a new field, not the Value
            f.name = name
            t = f.text
            t.value = value
            f.visible = False
            fp.definition.add_item(f)
        self._commit('CRADL: %s %s' % (ref, name), lambda: self.board.update_items(fp))

    def _layer(self, name):
        from kipy.board_types import BoardLayer
        return BoardLayer.Value('BL_' + name.replace('.', '_'))

    def add_rule_area(self, name, layer, box):
        from kipy.board_types import Zone, ZoneType
        from kipy.common_types import PolygonWithHoles
        from kipy.geometry import PolyLine, PolyLineNode
        x0, y0, x1, y1 = box
        line = PolyLine()
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
            line.append(PolyLineNode.from_xy(int(round(x * MM)), int(round(y * MM))))
        poly = PolygonWithHoles()
        poly.outline = line
        z = Zone()
        z.type = ZoneType.ZT_RULE_AREA
        z.name = name
        z.layers = [self._layer(layer)]
        z.outline = poly
        ras = z.rule_area_settings
        if ras is not None:                              # a marker: it restricts nothing
            for k in ('keepout_copper', 'keepout_vias', 'keepout_tracks', 'keepout_pads', 'keepout_footprints'):
                setattr(ras, k, False)
        self._commit('CRADL: %s' % name, lambda: self.board.create_items(z))

    def remove_rule_area(self, name):
        zs = [z for z in self.board.get_zones() if z.name == name]
        if zs:
            self._commit('CRADL: remove %s' % name, lambda: self.board.remove_items(zs))

    def draw(self, shapes, layer):
        """the preview's shapes on a user layer, as one undo step; their ids"""
        from kipy.board_types import BoardCircle, BoardSegment, BoardText
        from kipy.geometry import Vector2
        lay = self._layer(layer)

        def v(x, y):
            return Vector2.from_xy(int(round(x * MM)), int(round(y * MM)))
        items = []
        for sh in shapes:
            width = 0.25 if sh['kind'] == 'cable_route' else 0.05 if sh['kind'] in ('slot', 'press') else 0.12
            if 'polyline' in sh:
                pts = sh['polyline']
                for a, b in zip(pts, pts[1:]):
                    s = BoardSegment()
                    s.start, s.end, s.layer = v(*a), v(*b), lay
                    s.attributes.stroke.width = int(width * MM)
                    items.append(s)
                if not pts:
                    continue
                where = pts[0]
            elif 'polygon' in sh:
                pts = sh['polygon'] + sh['polygon'][:1]
                for a, b in zip(pts, pts[1:]):
                    s = BoardSegment()
                    s.start, s.end, s.layer = v(*a), v(*b), lay
                    s.attributes.stroke.width = int(width * MM)
                    items.append(s)
                where = sh['polygon'][0]
            else:
                cx, cy, r = sh['circle']
                c = BoardCircle()
                c.center, c.radius_point, c.layer = v(cx, cy), v(cx + r, cy), lay
                c.attributes.stroke.width = int(width * MM)
                items.append(c)
                where = [cx + r, cy]
            if sh.get('label'):
                t = BoardText()
                t.value, t.position, t.layer = sh['label'], v(where[0], where[1] - 0.6), lay
                t.attributes.size = v(0.7, 0.7)
                items.append(t)
        made = self._commit('CRADL: show the plan', lambda: self.board.create_items(items))
        return [str(i.id.value) for i in made]

    def erase(self, ids):
        from kipy.proto.common.types import KIID
        if ids:
            kiids = []
            for i in ids:
                k = KIID()
                k.value = i
                kiids.append(k)
            self._commit('CRADL: hide the plan', lambda: self.board.remove_items_by_id(kiids))

    def save(self):
        self.board.save()


def config_load(path):
    return json.load(open(path)) if path and os.path.exists(path) else {}


def config_save(path, cfg):
    with open(path, 'w') as fh:
        json.dump(cfg, fh, indent=1)
        fh.write('\n')
