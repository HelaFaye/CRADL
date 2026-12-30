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
    'cable_access.v1': {
        'id': 'connector.cable_access_clearance.v1',
        'radial_clearance_mm': 0.25,
        'provenance': (
            'Provisional starting clearance inherited from CRADL case part-clearance defaults; '
            'not a cable-specific fit measurement. Prefer CRADL_CABLE_CLEARANCE or a calibrated '
            'process fit class for a production design.'
        ),
        'review_required': True,
    },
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

# Manufacturer-specific cable examples for sizing egress passages. These are not connector standards
# and are not claims about every cable in a family. An unknown or project-specific cable needs an
# explicit measured diameter and minimum bend radius instead of a guessed fallback.
CABLE_PROFILE_VERSION = 1
CONNECTOR_CABLE_PROFILES = {
    'usb-c-avpro-20gbps': {
        'connector_family': 'USB Type-C',
        'cable_diameter_mm': 5.8,
        'minimum_bend_radius_mm': 30.0,
        'provenance': 'AVPro Global Bullet Train USB-C cable product specification.',
        'source_url': 'https://www.avproglobal.com/products/BT-USBC',
    },
    'usb-a-to-usb-c-extron': {
        'connector_family': 'USB Type-A to USB Type-C',
        'cable_diameter_mm': 5.5,
        'minimum_bend_radius_mm': 45.0,
        'provenance': 'Extron USBA-C Plus cable specification.',
        'source_url': 'https://media.extron.com/public/download/files/specs/usba-c_plus_6123-D1.pdf',
    },
    'hdmi-type-a-extron-ultra': {
        'connector_family': 'HDMI Type-A',
        'cable_diameter_mm': 5.7,
        'minimum_bend_radius_mm': 20.3,
        'provenance': 'Extron HDMI Ultra cable specification.',
        'source_url': 'https://www.extron.com/product/hdmiultra',
    },
    'rj45-cat6-lapp-sftp': {
        'connector_family': 'RJ45 Cat 6 S/FTP',
        'cable_diameter_mm': 6.2,
        'minimum_bend_radius_mm': 31.0,
        'provenance': 'LAPP Cat.6 S/FTP H patch cable data sheet.',
        'source_url': 'https://t3.lappcdn.com/fileadmin/DAM/Lapp_Hungaria/Dokumente/2_RJ45_patch_cable_S-FTP_Cat.6_H_EN_-_Rev._1.pdf',
    },
}

RULES = {
    'connector.access_path.v1': {
        'kind': 'connector_access',
        'intent_values': ('external', 'internal'),
        'access_modes': ('mating_window', 'wall_mating_opening', 'cable_slot'),
        'direct_mating_edge_reach_mm': 1.0,
        'selection_policy': (
            'Do not infer exterior access from connector classification. Require explicit external '
            'intent and a selected mating/cable-exit direction. If that direction is within '
            'direct_mating_edge_reach_mm of its matching board edge, propose a model-derived wall '
            'aperture; otherwise route a cable slot to a suitable wall. Cable OD sizes only the '
            'remote cable passage, never the connector mating aperture.'
        ),
        'cable_route_constraints': (
            'The swept cable envelope must clear all assembled solids, supports, fasteners and '
            'structurally critical regions, and respect the selected cable minimum bend radius.'
        ),
        'unknown_profile_policy': 'require an explicit cable diameter and bend-radius override; never guess',
        'review_required': True,
        'review_reason': (
            'Confirm exterior-access intent, mating direction, plug insertion envelope, selected cable, '
            'cable bend radius, strain relief and calibrated print clearance against the actual assembly.'
        ),
        'evidence_basis': (
            'explicit connector access intent, resolved 3D mating geometry, selected cable profile, '
            'case boundary distance and collision-free cable sweep'
        ),
        'provenance': (
            'CRADL connector-access design rule v1. Cable profile values are manufacturer-specific '
            'examples, not universal dimensions for every cable using that connector family.'
        ),
    },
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



def connector_access_intent(value):
    """Return (intent, error); unspecified intent never silently means external access."""
    intent = str(value or '').strip().lower()
    if not intent:
        return 'unspecified', None
    if intent in RULES['connector.access_path.v1']['intent_values']:
        return intent, None
    return None, intent


def resolve_cable_profile(profile_id, clearance_mm, cable_diameter_mm=None,
                          minimum_bend_radius_mm=None):
    """Resolve a sourced example cable or an explicit custom cable envelope.

    The returned slot_diameter_mm is a round cable passage's minimum cut diameter after
    adding radial fit clearance on both sides. Cable routing still needs a collision-free
    swept-path check; this function does not claim that such a path exists.
    """
    import math

    key = str(profile_id or '').strip().lower()
    profile = CONNECTOR_CABLE_PROFILES.get(key)
    if not profile and key not in ('', 'custom'):
        raise ValueError('unknown connector cable profile %r; select a listed profile or use custom' % key)
    if profile is None and cable_diameter_mm is None:
        raise ValueError('a custom cable requires an explicit cable diameter')
    try:
        clearance = float(clearance_mm)
    except (TypeError, ValueError):
        raise ValueError('cable radial clearance must be a finite non-negative number')
    if not math.isfinite(clearance) or clearance < 0:
        raise ValueError('cable radial clearance must be a finite non-negative number')

    source_diameter = profile.get('cable_diameter_mm') if profile else None
    diameter_value = cable_diameter_mm if cable_diameter_mm is not None else source_diameter
    try:
        diameter = float(diameter_value)
    except (TypeError, ValueError):
        raise ValueError('cable diameter must be a finite positive number')
    if not math.isfinite(diameter) or diameter <= 0:
        raise ValueError('cable diameter must be a finite positive number')

    # An explicit diameter override describes a different physical cable. Do not retain the
    # bend radius of the profile sample unless the user explicitly supplies the matching value.
    if minimum_bend_radius_mm is not None:
        try:
            bend = float(minimum_bend_radius_mm)
        except (TypeError, ValueError):
            raise ValueError('minimum bend radius must be a finite positive number')
        if not math.isfinite(bend) or bend <= 0:
            raise ValueError('minimum bend radius must be a finite positive number')
    elif profile is not None and cable_diameter_mm is None:
        bend = profile.get('minimum_bend_radius_mm')
    else:
        bend = None

    return {
        'profile_id': key or 'custom',
        'connector_family': profile.get('connector_family') if profile else 'custom',
        'cable_diameter_mm': round(diameter, 3),
        'radial_clearance_mm': round(clearance, 3),
        'slot_diameter_mm': round(diameter + 2.0 * clearance, 3),
        'minimum_bend_radius_mm': bend,
        'provenance': profile.get('provenance') if profile else 'User-supplied cable dimensions; record the cable part number or measurement.',
        'source_url': profile.get('source_url') if profile else None,
        'review_required': True,
        'review_reason': (
            'Verify the actual cable OD, bend radius, connector interface, strain relief, '
            'collision-free swept path and calibrated print clearance.'
        ),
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
    return {'version': RULE_VERSION, 'rules': RULES,
            'cable_profile_version': CABLE_PROFILE_VERSION,
            'connector_cable_profiles': CONNECTOR_CABLE_PROFILES}
