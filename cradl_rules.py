#!/usr/bin/env python3
"""cradl_rules.py -- versioned, inspectable rules behind first-pass board interpretation.

These v1 rules are candidate generators, not proof that a feature is ready to cut into a case.
Their numeric thresholds are the existing CRADL heuristics, not calibrated printer limits or
manufacturer specifications. A suggestion carries its rule id, evidence, confidence and review
requirement so the UI and later design-quality gate can make the same decision.

When a rule changes in a way that changes generated geometry or classification, version its id.
"""
import re

RULE_VERSION = 1

# Build defaults added only when the user's explicit assembly choice requires them. These are
# versioned engineering starting points derived from the GBAGate touch-carrier iterations, not
# universal values for every resin, printer, enclosure or load case.
DESIGN_DEFAULTS = {
    'snap_lip.v1': {
        'id': 'fastening.snap_lip.v1',
        'lip': {'height': 1.5, 'clear': 0.1, 'radius': 0.6, 'thickness': 0.6},
        'snap': {'style': 'inside'},
        'provenance': (
            'GBAGate touch-carrier case configuration and 24–29 December 2026 rebuild record; '
            'inside tabs preserve the outer wall better than wall-slit tongues. The lip dimensions '
            'are provisional until this case is checked for its actual resin, loads and stack-up.'
        ),
        'review_required': True,
    },
}

# CRADL_ROLE is an optional per-footprint classification override. "auto" is represented
# by an empty field; "ignore" explicitly excludes the footprint from automatic suggestions.
ROLE_TO_RULE = {
    'connector': 'connector.edge_opening.v1',
    'button': 'button.flexure_flap.v1',
    'radio': 'radio.antenna_pocket.v1',
    'display': 'display.active_window.v1',
}
VALID_ROLES = ('auto', 'ignore') + tuple(ROLE_TO_RULE)

RULES = {
    'connector.edge_opening.v1': {
        'kind': 'opening',
        'reference_pattern': r'^(J|P|CN|X|USB)\d',
        'name_pattern': r'usb|conn|jack|jst|header|socket|rj\d\d|molex|barrel|hdmi|sd.?card|terminal|dc.?jack|type.?c',
        'shelled_pattern': r'usb|hdmi|jack|rj\d\d|barrel|type.?c',
        'edge_reach_mm': 1.0,
        'confidence': {
            'reference_and_name': 'medium',
            'name_only': 'medium',
            'reference_only': 'low',
        },
        'review_required': True,
        'review_reason': (
            'Confirm the connector mouth, plug/overmould envelope, insertion direction and cable '
            'clearance against the actual 3D model; a courtyard touching the edge does not prove '
            'that the proposed cutout is correct.'
        ),
        'evidence_basis': 'footprint reference, library/value/model names, and courtyard-to-outline distance',
        'provenance': 'CRADL v1 heuristic; 1.0 mm threshold is not a printer calibration',
    },
    'button.flexure_flap.v1': {
        'kind': 'button',
        'reference_pattern': r'^(SW|S|K|BTN)\d',
        'name_pattern': r'sw_push|sw_spst|button|tactile|tact|push|kmr|evq|pts\d|tl\d{4}|reset|boot',
        'side_pressed_pattern': r'side|horizontal|right.?angle',
        'pair_distance_mm': 12.0,
        'lone_run_mm': 9.0,
        'confidence': {
            'reference_and_name': 'medium',
            'name_only': 'medium',
            'reference_only': 'low',
        },
        'review_required': True,
        'review_reason': (
            'Confirm actuator direction, switch body and travel, required press force, flap reach, '
            'hinge clearance and nearby components. Name/position matching does not establish these.'
        ),
        'evidence_basis': 'footprint reference and library/value/model names; board side; switch positions',
        'provenance': 'CRADL v1 heuristic; pairing and lone-flap reach are provisional layout rules',
    },
    'radio.antenna_pocket.v1': {
        'kind': 'pocket',
        'name_pattern': r'antenna|ant_|esp32|esp8266|wroom|wrover|nrf5|rf_module|lora|rfm9|cc1101|supermini|xiao|ble_|wifi',
        'confidence_by_geometry': {
            'footprint_keepout': 'high',
            'named_board_antenna_area': 'medium',
            'footprint_courtyard_fallback': 'low',
        },
        'review_required': True,
        'review_reason': (
            'Verify that the selected region is the actual antenna keep-out and that the chosen resin, '
            'wall distance and nearby hardware meet the radio design requirements. The courtyard fallback '
            'is only a conservative candidate envelope, not an antenna location.'
        ),
        'evidence_basis': 'module naming plus footprint keep-out, named board antenna rule area, or courtyard fallback',
        'provenance': 'CRADL v1 inference; resin RF properties are not measured by this rule',
    },
    'display.active_window.v1': {
        'kind': 'window',
        'name_pattern': r'lcd|oled|display|tft|e.?paper|epd|ssd13|st77|ili9',
        'confidence': 'low',
        'review_required': True,
        'review_reason': (
            'Set the opening to the display active area and account for bezel, cover glass, touch layer '
            'and viewing margin. The footprint courtyard is not the active pixel area.'
        ),
        'evidence_basis': 'display-like footprint library/value/model names; courtyard as candidate envelope',
        'provenance': 'CRADL v1 heuristic; active-area dimensions must come from component documentation or explicit board metadata',
    },
}

COMPILED = {
    rule_id: {
        key: re.compile(rule[key], re.I)
        for key in ('reference_pattern', 'name_pattern', 'shelled_pattern', 'side_pressed_pattern')
        if key in rule
    }
    for rule_id, rule in RULES.items()
}


def classify_role(value):
    """Return (role, error). Empty means automatic inference; invalid values are blockers."""
    role = str(value or '').strip().lower()
    if not role or role == 'auto':
        return 'auto', None
    if role == 'ignore' or role in ROLE_TO_RULE:
        return role, None
    return None, role


def annotate(suggestion, rule_id, confidence, evidence, geometry_confidence=None, explicit_role=False):
    """Attach classification confidence separately from geometry confidence."""
    rule = RULES[rule_id]
    suggestion.update({
        'rule': rule_id,
        'rule_version': RULE_VERSION,
        'confidence': confidence,  # compatibility: this means classification confidence
        'classification_confidence': confidence,
        'geometry_confidence': geometry_confidence or confidence,
        'classification_source': 'CRADL_ROLE' if explicit_role else 'reference/name heuristic',
        'review_required': bool(rule['review_required']),
        'review_reason': rule['review_reason'],
        'evidence': list(evidence),
    })
    return suggestion


def catalog():
    """A JSON-serializable copy suitable for CLI reports and the plugin."""
    return {'version': RULE_VERSION, 'rules': RULES}
