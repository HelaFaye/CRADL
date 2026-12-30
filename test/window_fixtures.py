"""window_fixtures.py -- a test board and a stand-in for KiCad, shared by the window tests"""


def fp(lib, ref, value, x, y, crt, layer='F.Cu', extra=''):
    cl = 'B.CrtYd' if layer == 'B.Cu' else 'F.CrtYd'
    return ('  (footprint "%s" (layer "%s") (at %g %g)\n    (property "Reference" "%s")\n    (property "Value" "%s")\n'
            '    (fp_rect (start %g %g) (end %g %g) (layer "%s"))\n%s  )\n'
            % (lib, layer, x, y, ref, value, crt[0], crt[1], crt[2], crt[3], cl, extra))


BOARD = ('(kicad_pcb (version 20240108) (general (thickness 1.6))\n'
         '  (gr_rect (start 0 0) (end 60 40) (stroke (width 0.1)) (layer "Edge.Cuts"))\n'
         + fp('Connector_USB:USB_C_Receptacle', 'J1', 'USB_C', 56, 20, (-4, -4.5, 4.5, 4.5),
              extra='    (property "CRADL_ACCESS_INTENT" "external")\n'
                    '    (property "CRADL_CABLE_EXIT" "right")\n')
         + fp('Connector_JST:JST_PH_B2B-PH-K_1x02', 'J3', 'BAT', 10, 37, (-2, -2, 4, 2.5),
              extra='    (property "CRADL_OPENING" "bottom 6x3")\n')
         + fp('Button_Switch_SMD:SW_Push_6x6mm', 'SW1', 'RESET', 30, 10, (-3, -3, 3, 3), 'B.Cu')
         + fp('RF_Module:ESP32-S3-WROOM-1', 'U1', 'ESP32-S3-WROOM-1', 30, 28, (-9, -10, 9, 10), 'B.Cu')
         + fp('Jumper:SolderJumper-2_P1.3mm_Open', 'JP1', '3V3', 45, 5, (-1.5, -1, 1.5, 1))
         + fp('MountingHole:MountingHole_3.2mm_M3', 'H1', 'M3', 4, 4, (-2, -2, 2, 2),
              extra='    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2))\n')
         + ')\n')


class FakeKiCad:
    """KiCad as the window sees it: the board's text, a selection, and a record of every change"""
    live = True

    def __init__(self, path):
        self.path, self.calls, self.sel, self.next_id = path, [], [], 0

    def name(self):
        return self.path

    def text(self):
        return getattr(self, 'board_text', BOARD)

    def selection(self):
        return list(self.sel)

    def user_layers(self):
        return ['User.1', 'User.2', 'User.3', 'User.4']

    def kicad_cli(self):
        return None

    def set_field(self, ref, name, value):
        self.calls.append(('set_field', ref, name, value))

    def add_rule_area(self, name, layer, box):
        self.calls.append(('add_rule_area', name, layer, list(box)))

    def remove_rule_area(self, name):
        self.calls.append(('remove_rule_area', name))

    def select(self, ref):
        self.calls.append(('select', ref))

    def draw(self, shapes, layer):
        self.calls.append(('draw', layer, len(shapes)))
        self.next_id += len(shapes)
        return ['id%d' % i for i in range(self.next_id - len(shapes), self.next_id)]

    def erase(self, ids):
        self.calls.append(('erase', list(ids)))

    def save(self):
        self.calls.append(('save',))
