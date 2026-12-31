#!/usr/bin/env python3
"""cradl_verify.py -- inspect the built STEP case, not just the CAD process exit status.

Run through FreeCAD's Python:

    CRADL_OUT=OUTDIR CRADL_CONFIG=CRADL.json freecadcmd cradl_verify.py

Writes OUTDIR/verify.json. Exit 1 for hard geometry failures; review and unverified gates are
reported separately. A passing geometry check is not a claim that the case is mechanically or
manufacturing-ready: FEM, calibrated fit, minimum local wall thickness, assembly interactions,
thermal and RF behaviour still need their own evidence.
"""
import json
import math
import os
import sys

import Part
import FreeCAD as App

VERSION = 7


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def step_solid_details(solids):
    """Describe each imported STEP solid in the final case coordinate frame."""
    details = []
    for index, solid in enumerate(solids):
        bounds = solid.BoundBox
        limits = [float(bounds.XMin), float(bounds.YMin), float(bounds.ZMin),
                  float(bounds.XMax), float(bounds.YMax), float(bounds.ZMax)]
        if not all(math.isfinite(value) for value in limits):
            raise ValueError('STEP solid %d has non-finite case-frame bounds' % index)
        if any(limits[axis] > limits[axis + 3] for axis in range(3)):
            raise ValueError('STEP solid %d has inverted case-frame bounds' % index)
        volume_mm3 = float(solid.Volume)
        if not math.isfinite(volume_mm3) or volume_mm3 <= 0:
            raise ValueError('STEP solid %d has a non-positive or non-finite volume' % index)
        center = [(limits[axis] + limits[axis + 3]) / 2.0 for axis in range(3)]
        details.append({
            'index': int(index),
            'bounds_case_step_mm': [round(value, 4) for value in limits],
            'center_case_step_mm': [round(value, 4) for value in center],
            'volume_cm3': round(volume_mm3 / 1000.0, 6),
        })
    return details




PUSH_FORCE_DIRECTIONS = {
    '+x': (1.0, 0.0, 0.0), '-x': (-1.0, 0.0, 0.0),
    '+y': (0.0, 1.0, 0.0), '-y': (0.0, -1.0, 0.0),
    '+z': (0.0, 0.0, 1.0), '-z': (0.0, 0.0, -1.0),
}


def validate_strength_force_directions(strength, config=None, read_error=None):
    """Independently compare recorded FEM vectors with configured loads and Push semantics.

    This validates vector provenance and internal consistency, not the physical correctness of
    user-supplied forces, boundary conditions, materials, or mechanical adequacy.
    """
    if read_error:
        return {
            'status': 'blocker', 'load_rows_checked': 0,
            'evidence': ['strength.json exists but could not be read: %s' % read_error],
            'summary': 'FEM force-direction provenance cannot be read.',
            'next_step': 'Regenerate strength.json and inspect the FEM output.',
        }

    errors = []
    reviews = []
    configured_by_key = {}
    configured_rows = []
    config_available = config is not None
    if config_available and not isinstance(config, dict):
        errors.append('The supplied CRADL config is not an object.')
        config_available = False
    if config_available:
        configured = config.get('loads', [])
        if configured is None:
            configured = []
        if not isinstance(configured, list):
            errors.append('CRADL config loads is not a list.')
            configured = []
        for config_index, item in enumerate(configured):
            if not isinstance(item, dict):
                errors.append('CRADL config loads[%d] is not an object.' % config_index)
                continue
            name = item.get('name')
            piece = item.get('piece')
            if not isinstance(name, str) or not name.strip() or not isinstance(piece, str) or not piece.strip():
                errors.append('CRADL config loads[%d] needs non-empty name and piece fields.' % config_index)
                continue
            key = (name, piece)
            configured_rows.append((key, item))
            configured_by_key.setdefault(key, []).append(item)
            push = item.get('push')
            if not isinstance(push, str) or push not in PUSH_FORCE_DIRECTIONS:
                errors.append('Configured load %s/%s has invalid Push direction %r.' % (name, piece, push))
            explicit = item.get('force_direction')
            if explicit is not None:
                if (not isinstance(explicit, (list, tuple)) or len(explicit) != 3
                        or not all(finite(value) for value in explicit)):
                    errors.append('Configured load %s/%s force_direction is not three finite numbers.' % key)
                else:
                    explicit_length = math.sqrt(sum(float(value) ** 2 for value in explicit))
                    if abs(explicit_length - 1.0) > 1e-4:
                        errors.append('Configured load %s/%s force_direction is not unit length.' % key)

    if strength is None:
        if errors:
            return {
                'status': 'blocker', 'load_rows_checked': 0, 'evidence': errors,
                'summary': 'Configured FEM force-direction inputs are malformed.',
                'next_step': 'Correct the load configuration before running FEM.',
            }
        if config_available and not configured_rows:
            return {
                'status': 'pass', 'load_rows_checked': 0,
                'evidence': ['No FEM load cases are configured.'],
                'summary': 'No applied force directions require verification.',
                'next_step': None,
            }
        return {
            'status': 'unverified', 'load_rows_checked': 0,
            'evidence': ['No strength.json is available to verify applied force directions.'],
            'summary': 'Configured FEM force directions have not been solved and recorded.',
            'next_step': 'Run cradl strength with the current configuration and retain strength.json.',
        }
    if not isinstance(strength, dict) or not isinstance(strength.get('loads'), list):
        return {
            'status': 'blocker', 'load_rows_checked': 0,
            'evidence': errors + ['strength.json must be an object containing a loads list.'],
            'summary': 'FEM force-direction output is malformed.',
            'next_step': 'Regenerate strength.json and inspect the FEM output.',
        }

    if not config_available:
        reviews.append('The CRADL config was not supplied; explicit vectors cannot be compared with their configured inputs.')
    records_by_key = {}
    checked = 0
    explicit_checked = 0
    push_checked = 0
    for index, result in enumerate(strength['loads']):
        if not isinstance(result, dict):
            errors.append('strength.loads[%d] is not an object.' % index)
            continue
        name = result.get('load')
        piece = result.get('piece')
        config_item = None
        key = (name, piece)
        if config_available:
            if not isinstance(name, str) or not isinstance(piece, str):
                errors.append('strength.loads[%d] is missing its load name or piece.' % index)
            else:
                matches = configured_by_key.get(key, [])
                if len(matches) == 0:
                    errors.append('FEM result %s/%s does not match a configured load.' % (name, piece))
                elif len(matches) > 1:
                    reviews.append('Configured load identity %s/%s is ambiguous; this FEM row cannot be attributed to one configured load.' % (name, piece))
                else:
                    config_item = matches[0]
                    records_by_key.setdefault(key, []).append(index)
        push = result.get('push')
        if push is None:
            reviews.append('FEM result %d omits its cardinal Push direction.' % index)
        elif not isinstance(push, str) or push not in PUSH_FORCE_DIRECTIONS:
            errors.append('FEM result %d has invalid Push direction %r.' % (index, push))
        if config_item is not None and push is not None and push != config_item.get('push'):
            errors.append('FEM result %s/%s Push direction disagrees with the configured load.' % (name, piece))

        source = result.get('force_direction_source')
        expected_direction = None
        expected_source = None
        if config_item is not None:
            explicit = config_item.get('force_direction')
            if explicit is not None:
                expected_source = 'explicit'
                if (isinstance(explicit, (list, tuple)) and len(explicit) == 3
                        and all(finite(value) for value in explicit)):
                    expected_direction = [float(value) for value in explicit]
            else:
                expected_source = 'push'
                configured_push = config_item.get('push')
                expected_direction = PUSH_FORCE_DIRECTIONS.get(configured_push) if isinstance(configured_push, str) else None
            if source is None:
                reviews.append('FEM result %s/%s omits force_direction_source provenance.' % (name, piece))
            elif source != expected_source:
                errors.append('FEM result %s/%s direction source %r disagrees with configured source %r.' %
                              (name, piece, source, expected_source))
        elif source == 'push':
            expected_direction = PUSH_FORCE_DIRECTIONS.get(push) if isinstance(push, str) else None
        elif source == 'explicit':
            reviews.append('FEM result %s/%s is explicit but no matching configured vector is available.' %
                           (name, piece))
        elif source is None:
            reviews.append('FEM result %d omits force_direction_source provenance.' % index)
        else:
            errors.append('FEM result %d has unknown force_direction_source %r.' % (index, source))

        frame = result.get('force_direction_frame')
        if frame is None:
            reviews.append('FEM result %d omits the force-direction coordinate frame.' % index)
        elif frame != 'case_step_axes':
            errors.append('FEM result %d force direction is not expressed in case_step_axes.' % index)

        direction = result.get('force_direction_step')
        if direction is None:
            reviews.append('FEM result %d omits its applied force_direction_step vector.' % index)
            continue
        if (not isinstance(direction, (list, tuple)) or len(direction) != 3
                or not all(finite(value) for value in direction)):
            errors.append('FEM result %d force_direction_step is not three finite numbers.' % index)
            continue
        vector = [float(value) for value in direction]
        length = math.sqrt(sum(value * value for value in vector))
        if abs(length - 1.0) > 1e-4:
            errors.append('FEM result %d applied force direction is not unit length (%.6f).' % (index, length))
            continue
        checked += 1
        if source == 'explicit':
            explicit_checked += 1
        elif source == 'push':
            push_checked += 1
        if expected_direction is not None:
            if max(abs(vector[axis] - expected_direction[axis]) for axis in range(3)) > 1e-5:
                errors.append('FEM result %s/%s applied vector disagrees with its configured or Push-derived direction.' %
                              (name, piece))

    if config_available:
        for key, _item in configured_rows:
            matches = records_by_key.get(key, [])
            if not matches:
                reviews.append('Configured load %s/%s has no matching strength.json result row.' % key)
            elif len(matches) > 1:
                errors.append('Configured load %s/%s has %d duplicate strength.json result rows.' %
                              (key[0], key[1], len(matches)))

    evidence = [
        'FEM result rows with a valid unit vector: %d.' % checked,
        'Explicit-vector rows checked: %d.' % explicit_checked,
        'Push-derived rows checked: %d.' % push_checked,
    ]
    if not strength['loads']:
        evidence.append('strength.json contains no FEM load result rows.')
    evidence.extend(errors)
    evidence.extend(reviews)
    if errors:
        status = 'blocker'
        summary = 'FEM force-direction metadata is malformed or contradicts its configured load.'
        next_step = 'Regenerate strength.json from the current config and inspect each load vector, source and frame.'
    elif reviews:
        status = 'unverified'
        summary = 'FEM force-direction records are incomplete or cannot be compared with their configured inputs.'
        next_step = 'Regenerate missing provenance or rerun verification with the exact CRADL config used for FEM.'
    else:
        status = 'pass'
        summary = 'Every FEM force vector is finite, unit length, in case STEP axes and consistent with its configured or Push-derived direction.'
        next_step = None
    return {
        'status': status,
        'load_rows_checked': checked,
        'explicit_rows_checked': explicit_checked,
        'push_rows_checked': push_checked,
        'evidence': evidence,
        'summary': summary,
        'next_step': next_step,
    }


def validate_connector_port_frames(report):
    """Independently validate connector port coordinates and outward normals in report.json.

    The case STEP files are translated versions of the assembly STEP geometry (not rotated).
    Source and final coordinates must therefore differ by the recorded translation only.
    Missing legacy provenance is unverified; malformed or contradictory metadata is a blocker.
    """
    if not isinstance(report, dict):
        return {
            'status': 'blocker', 'ports_checked': 0, 'evidence': ['Build report is not an object.'],
            'summary': 'Connector port coordinate-frame metadata cannot be read.',
            'next_step': 'Regenerate report.json from a successful case build.',
        }

    ports = report.get('connector_ports')
    legacy_routes = report.get('cable_routes', [])
    legacy_mating = report.get('mating_envelopes', [])
    has_legacy_ports = (
        isinstance(legacy_routes, list) and bool(legacy_routes)
    ) or (
        isinstance(legacy_mating, list) and bool(legacy_mating)
    )
    if ports is None:
        if has_legacy_ports:
            return {
                'status': 'unverified', 'ports_checked': 0,
                'evidence': ['Legacy cable/mating records exist but the canonical connector_ports list is absent.'],
                'summary': 'Connector locations exist, but their source-to-case-STEP frame relationship was not recorded.',
                'next_step': 'Rebuild with a CRADL version that writes canonical connector_ports frame metadata.',
            }
        return {
            'status': 'pass', 'ports_checked': 0, 'evidence': ['No connector access ports were requested.'],
            'summary': 'No connector port coordinate frames require verification.',
            'next_step': None,
        }
    if not isinstance(ports, list):
        return {
            'status': 'blocker', 'ports_checked': 0,
            'evidence': ['report.json connector_ports is %r, not a list.' % type(ports).__name__],
            'summary': 'The connector_ports manifest is malformed.',
            'next_step': 'Regenerate the case build report; connector port records must be a list.',
        }
    if not ports:
        if has_legacy_ports:
            return {
                'status': 'unverified', 'ports_checked': 0,
                'evidence': ['Legacy cable/mating records exist but connector_ports is empty.'],
                'summary': 'Legacy connector records cannot be independently checked against the final STEP frame.',
                'next_step': 'Rebuild with canonical connector_ports metadata.',
            }
        return {
            'status': 'pass', 'ports_checked': 0, 'evidence': ['The canonical connector_ports list is empty.'],
            'summary': 'No connector port coordinate frames require verification.',
            'next_step': None,
        }

    errors = []
    reviews = []
    translation = report.get('case_step_translation_mm')
    shift = None
    if translation is None:
        reviews.append('The top-level case_step_translation_mm is absent.')
    elif (not isinstance(translation, (list, tuple)) or len(translation) != 3
          or not all(finite(value) for value in translation)):
        errors.append('case_step_translation_mm must contain three finite numbers.')
    else:
        shift = [float(value) for value in translation]
    if report.get('case_step_translation_from') not in ('assembly_step_mm', None):
        errors.append('case_step_translation_from is not assembly_step_mm.')
    elif report.get('case_step_translation_from') is None:
        reviews.append('case_step_translation_from is not explicitly labelled.')
    if report.get('case_step_translation_to') not in ('case_step_mm', None):
        errors.append('case_step_translation_to is not case_step_mm.')
    elif report.get('case_step_translation_to') is None:
        reviews.append('case_step_translation_to is not explicitly labelled.')

    seen_refs = set()
    point_count = 0
    axis_count = 0
    for index, item in enumerate(ports):
        prefix = 'connector_ports[%d]' % index
        if not isinstance(item, dict):
            errors.append('%s is not an object.' % prefix)
            continue
        ref = item.get('ref')
        if not isinstance(ref, str) or not ref.strip():
            errors.append('%s has no non-empty connector reference.' % prefix)
            ref = 'index %d' % index
        elif ref in seen_refs:
            errors.append('%s duplicates connector reference %s.' % (prefix, ref))
        seen_refs.add(ref)
        if item.get('kind') not in ('cable_exit', 'mating_face'):
            errors.append('%s (%s) has unsupported port kind %r.' % (prefix, ref, item.get('kind')))

        source_raw = item.get('actual_point_cad_mm')
        step_raw = item.get('actual_point_step_mm')
        source = None
        step_point = None
        if source_raw is not None:
            if item.get('source_coordinate_frame') not in ('assembly_step_mm', None):
                errors.append('%s (%s) source coordinate frame is not assembly_step_mm.' % (prefix, ref))
            elif item.get('source_coordinate_frame') is None:
                reviews.append('%s (%s) source coordinate frame is not explicitly labelled.' % (prefix, ref))
            if (not isinstance(source_raw, (list, tuple)) or len(source_raw) != 3
                    or not all(finite(value) for value in source_raw)):
                errors.append('%s (%s) source CAD point is not three finite coordinates.' % (prefix, ref))
            else:
                source = [float(value) for value in source_raw]
        else:
            reviews.append('%s (%s) has no source assembly-STEP point for provenance.' % (prefix, ref))

        if step_raw is not None:
            if item.get('coordinate_frame') not in ('case_step_mm', None):
                errors.append('%s (%s) final point coordinate frame is not case_step_mm.' % (prefix, ref))
            elif item.get('coordinate_frame') is None:
                reviews.append('%s (%s) final point coordinate frame is not explicitly labelled.' % (prefix, ref))
            if (not isinstance(step_raw, (list, tuple)) or len(step_raw) != 3
                    or not all(finite(value) for value in step_raw)):
                errors.append('%s (%s) case STEP point is not three finite coordinates.' % (prefix, ref))
            else:
                step_point = [float(value) for value in step_raw]
                point_count += 1
        else:
            if item.get('coordinate_frame') not in (None, 'case_step_mm'):
                errors.append('%s (%s) has an unexpected case STEP frame label.' % (prefix, ref))
            if source is not None and shift is not None:
                reviews.append('%s (%s) has no stored final STEP point; a point can only be reconstructed from the translation.' %
                               (prefix, ref))
            else:
                errors.append('%s (%s) has no usable case STEP point.' % (prefix, ref))

        if source is not None and step_point is not None and shift is not None:
            expected = [source[axis] + shift[axis] for axis in range(3)]
            deltas = [abs(step_point[axis] - expected[axis]) for axis in range(3)]
            if max(deltas) > 0.001:
                errors.append('%s (%s) source+translation disagrees with actual_point_step_mm (max delta %.6f mm).' %
                              (prefix, ref, max(deltas)))

        source_axis_raw = item.get('actual_outward_axis_assembly')
        step_axis_raw = item.get('actual_outward_axis_step')
        source_axis = None
        step_axis = None
        axis_frame = item.get('axis_coordinate_frame')
        if axis_frame not in ('case_step_axes', None):
            errors.append('%s (%s) outward axis coordinate frame is not case_step_axes.' % (prefix, ref))
        elif step_axis_raw is not None and axis_frame is None:
            reviews.append('%s (%s) outward axis coordinate frame is not explicitly labelled.' % (prefix, ref))
        if source_axis_raw is not None:
            if (not isinstance(source_axis_raw, (list, tuple)) or len(source_axis_raw) != 3
                    or not all(finite(value) for value in source_axis_raw)):
                errors.append('%s (%s) source outward axis is not three finite numbers.' % (prefix, ref))
            else:
                source_axis = [float(value) for value in source_axis_raw]
                if abs(math.sqrt(sum(value * value for value in source_axis)) - 1.0) > 1e-4:
                    errors.append('%s (%s) source outward axis is not unit length.' % (prefix, ref))
            if item.get('source_coordinate_frame') not in ('assembly_step_mm', None):
                errors.append('%s (%s) source outward axis has an unexpected frame label.' % (prefix, ref))

        if step_axis_raw is not None:
            if (not isinstance(step_axis_raw, (list, tuple)) or len(step_axis_raw) != 3
                    or not all(finite(value) for value in step_axis_raw)):
                errors.append('%s (%s) case STEP outward axis is not three finite numbers.' % (prefix, ref))
            else:
                step_axis = [float(value) for value in step_axis_raw]
                if abs(math.sqrt(sum(value * value for value in step_axis)) - 1.0) > 1e-4:
                    errors.append('%s (%s) case STEP outward axis is not unit length.' % (prefix, ref))
                else:
                    axis_count += 1
        else:
            reviews.append('%s (%s) has no measured outward unit normal.' % (prefix, ref))

        if source_axis is not None and step_axis is not None:
            if max(abs(source_axis[axis] - step_axis[axis]) for axis in range(3)) > 1e-5:
                errors.append('%s (%s) source and case STEP outward axes disagree; case export is expected to apply translation only.' %
                              (prefix, ref))

    evidence = [
        'Connector ports checked: %d.' % len(ports),
        'Ports with a stored final STEP point: %d.' % point_count,
        'Ports with a stored final STEP outward unit normal: %d.' % axis_count,
    ]
    evidence.extend(errors)
    evidence.extend(reviews)
    if errors:
        status = 'blocker'
        summary = 'Connector port coordinate or outward-axis metadata is malformed or contradictory.'
        next_step = 'Regenerate the case report and verify every source point, final STEP point, translation and unit outward normal.'
    elif reviews:
        status = 'unverified'
        summary = 'Connector port frame metadata is structurally usable but missing some independent provenance.'
        next_step = 'Rebuild with complete source/final coordinate and outward-normal metadata before relying on port-directed FEM placement.'
    else:
        status = 'pass'
        summary = 'Every connector port point and measured outward normal agrees with the recorded assembly-to-case STEP transform.'
        next_step = None
    return {
        'status': status,
        'ports_checked': len(ports),
        'points_checked': point_count,
        'axes_checked': axis_count,
        'evidence': evidence,
        'summary': summary,
        'next_step': next_step,
    }


def validate_strength_port_provenance(strength, report, read_error=None):
    """Cross-check port-targeted FEM output against the builder's final case STEP ports.

    This validates traceability only. It does not validate applied forces, boundary conditions,
    material properties, mesh convergence or mechanical adequacy.
    """
    if read_error:
        return {
            'status': 'blocker', 'port_loads_checked': 0,
            'evidence': ['strength.json exists but could not be read: %s' % read_error],
            'summary': 'FEM port provenance cannot be read.',
            'next_step': 'Regenerate strength.json and inspect the FEM tool output.',
        }
    if strength is None:
        return {
            'status': 'unverified', 'port_loads_checked': 0,
            'evidence': ['No strength.json is present in the build output.'],
            'summary': 'No FEM port-target provenance is available to compare.',
            'next_step': 'Run cradl strength with application-specific loads when FEM evidence is required.',
        }
    if not isinstance(strength, dict) or not isinstance(strength.get('loads'), list):
        return {
            'status': 'blocker', 'port_loads_checked': 0,
            'evidence': ['strength.json must be an object containing a loads list.'],
            'summary': 'FEM output is malformed.',
            'next_step': 'Regenerate strength.json and inspect the FEM tool output.',
        }

    canonical_manifest_present = isinstance(report, dict) and 'connector_ports' in report
    ports = report.get('connector_ports', []) if isinstance(report, dict) else []
    if canonical_manifest_present and not isinstance(ports, list):
        return {
            'status': 'blocker', 'port_loads_checked': 0,
            'evidence': ['report.json connector_ports is malformed.'],
            'summary': 'The builder connector port manifest cannot be read.',
            'next_step': 'Regenerate report.json with a canonical connector_ports list.',
        }
    if not isinstance(ports, list):
        ports = []
    by_ref = {}
    for item in ports:
        if isinstance(item, dict) and isinstance(item.get('ref'), str):
            by_ref.setdefault(item['ref'], []).append(item)

    errors = []
    reviews = []
    checked = 0
    for index, load in enumerate(strength['loads']):
        if not isinstance(load, dict):
            errors.append('strength.loads[%d] is not an object.' % index)
            continue
        target = load.get('at')
        target_ref = target.get('port') if isinstance(target, dict) else None
        stored_ref = load.get('port_ref')
        if target_ref is None and stored_ref is None:
            continue
        if not isinstance(target_ref, str) or not target_ref:
            errors.append('strength load %d has port_ref but its at target is not {port: REF}.' % index)
            continue
        checked += 1
        ref = target_ref
        if not canonical_manifest_present:
            reviews.append('FEM load for %s cannot be compared because report.json predates canonical connector_ports metadata.' % ref)
            continue
        if stored_ref is None:
            reviews.append('strength load for %s omits port_ref provenance.' % ref)
        elif stored_ref != ref:
            errors.append('strength load %d port_ref %r disagrees with at.port %r.' % (index, stored_ref, ref))
        matches = by_ref.get(ref, [])
        if len(matches) != 1:
            errors.append('strength load %d refers to %s, but report.json has %d canonical port records.' %
                          (index, ref, len(matches)))
            continue
        port = matches[0]
        expected_source = port.get('actual_point_cad_mm')
        result_source = load.get('port_point_cad_mm')
        if expected_source is None:
            reviews.append('%s has no source assembly-STEP point in report.json.' % ref)
        elif (not isinstance(expected_source, (list, tuple)) or len(expected_source) != 3
              or not all(finite(value) for value in expected_source)):
            errors.append('%s has an invalid source assembly-STEP point in report.json.' % ref)
        elif result_source is None:
            reviews.append('strength load for %s omits port_point_cad_mm provenance.' % ref)
        elif (not isinstance(result_source, (list, tuple)) or len(result_source) != 3
              or not all(finite(value) for value in result_source)):
            errors.append('strength load for %s has invalid port_point_cad_mm.' % ref)
        elif max(abs(float(result_source[axis]) - float(expected_source[axis])) for axis in range(3)) > 0.001:
            errors.append('strength load for %s source point disagrees with report.json.' % ref)
        if load.get('port_source_coordinate_frame') not in ('assembly_step_mm', None):
            errors.append('strength load for %s declares an unexpected source coordinate frame.' % ref)
        elif load.get('port_source_coordinate_frame') is None and result_source is not None:
            reviews.append('strength load for %s does not explicitly label its source coordinate frame.' % ref)

        expected_point = port.get('actual_point_step_mm')
        result_point = load.get('port_point_step_mm')
        if expected_point is None:
            reviews.append('%s has no final STEP point in report.json.' % ref)
        elif (not isinstance(expected_point, (list, tuple)) or len(expected_point) != 3
              or not all(finite(value) for value in expected_point)):
            errors.append('%s has an invalid final STEP point in report.json.' % ref)
        elif result_point is None:
            reviews.append('strength load for %s omits port_point_step_mm provenance.' % ref)
        elif (not isinstance(result_point, (list, tuple)) or len(result_point) != 3
              or not all(finite(value) for value in result_point)):
            errors.append('strength load for %s has invalid port_point_step_mm.' % ref)
        elif max(abs(float(result_point[axis]) - float(expected_point[axis])) for axis in range(3)) > 0.001:
            errors.append('strength load for %s does not use the builder-reported final STEP port point.' % ref)
        if load.get('coordinate_frame') not in ('case_step_mm', None):
            errors.append('strength load for %s declares an unexpected port coordinate frame.' % ref)
        elif load.get('coordinate_frame') is None and result_point is not None:
            reviews.append('strength load for %s does not explicitly label its port coordinate frame.' % ref)

        expected_axis = port.get('actual_outward_axis_step')
        result_axis = load.get('port_outward_axis_step')
        if load.get('port_outward_axis_frame') not in ('case_step_axes', None):
            errors.append('strength load for %s declares an unexpected outward-axis frame.' % ref)
        elif load.get('port_outward_axis_frame') is None and result_axis is not None:
            reviews.append('strength load for %s does not explicitly label its outward-axis frame.' % ref)
        if expected_axis is not None:
            if (not isinstance(expected_axis, (list, tuple)) or len(expected_axis) != 3
                    or not all(finite(value) for value in expected_axis)):
                errors.append('%s has an invalid measured outward axis in report.json.' % ref)
            elif result_axis is None:
                reviews.append('strength load for %s omits its measured outward normal provenance.' % ref)
            elif (not isinstance(result_axis, (list, tuple)) or len(result_axis) != 3
                  or not all(finite(value) for value in result_axis)):
                errors.append('strength load for %s has invalid port_outward_axis_step.' % ref)
            elif max(abs(float(result_axis[axis]) - float(expected_axis[axis])) for axis in range(3)) > 1e-5:
                errors.append('strength load for %s outward normal disagrees with report.json.' % ref)
        elif result_axis is not None:
            reviews.append('strength load for %s has an outward normal, but report.json has none to compare.' % ref)

    evidence = ['Port-targeted FEM load records checked: %d.' % checked]
    evidence.extend(errors)
    evidence.extend(reviews)
    if errors:
        status = 'blocker'
        summary = 'FEM load port provenance contradicts the builder-reported connector geometry.'
        next_step = 'Rerun cradl strength against the current build report and inspect each port target, STEP point and outward normal.'
    elif reviews:
        status = 'unverified'
        summary = 'FEM port provenance is present but incomplete or predates the current frame metadata.'
        next_step = 'Regenerate strength.json with current case STEP coordinate and outward-normal provenance.'
    else:
        status = 'pass'
        summary = ('No port-targeted FEM loads were present.' if checked == 0 else
                   'Every port-targeted FEM result matches its measured case STEP point and available outward normal.')
        next_step = None
    return {
        'status': status,
        'port_loads_checked': checked,
        'evidence': evidence,
        'summary': summary,
        'next_step': next_step,
    }


def validate_strength_tunnel_provenance(strength, report, cable_gauge_bounds,
                                           cable_path_wall_thickness, auto_report=None,
                                           read_error=None):
    """Cross-check route-local FEM evidence against the imported gauge and sampled ligament.

    This is a numerical traceability/resolution screen only. The wall thickness samples are
    not guaranteed global minima; the 0.5 edge/thickness ratio is a review heuristic, not a
    strength limit or a resin/process design rule.
    """
    routes = report.get('cable_routes', []) if isinstance(report, dict) else []
    if not isinstance(routes, list):
        return {
            'status': 'blocker', 'routes_checked': 0, 'loads_checked': 0,
            'evidence': ['report.json cable_routes is not a list.'],
            'summary': 'Cable route manifest is malformed.',
            'next_step': 'Rebuild the case and inspect report.json.',
        }
    if not routes:
        return {
            'status': 'pass', 'routes_checked': 0, 'loads_checked': 0,
            'evidence': ['No cable exit routes were requested.'],
            'summary': 'No cable-exit FEM corridor requires verification.',
            'next_step': None,
        }
    if read_error:
        return {
            'status': 'blocker', 'routes_checked': 0, 'loads_checked': 0,
            'evidence': ['strength.json exists but could not be read: %s' % read_error],
            'summary': 'Cable-exit FEM evidence cannot be read.',
            'next_step': 'Regenerate strength.json and inspect the FEM output.',
        }
    if strength is None:
        return {
            'status': 'unverified', 'routes_checked': 0, 'loads_checked': 0,
            'evidence': ['No strength.json is present; no cable-exit FEM corridor was solved.'],
            'summary': 'Cable-exit geometry exists but no port-targeted FEM corridor evidence is available.',
            'next_step': 'Run the automatic strength workflow with an application-specific port load and local tunnel refinement.',
        }
    if not isinstance(strength, dict) or not isinstance(strength.get('loads'), list):
        return {
            'status': 'blocker', 'routes_checked': 0, 'loads_checked': 0,
            'evidence': ['strength.json must be an object containing a loads list.'],
            'summary': 'Cable-exit FEM report is malformed.',
            'next_step': 'Regenerate strength.json.',
        }

    errors = []
    reviews = []
    missing = []
    routes_checked = 0
    loads_checked = 0
    route_refs = set()
    load_records = strength['loads']
    files = report.get('files', []) if isinstance(report, dict) else []

    for route in routes:
        if not isinstance(route, dict) or not isinstance(route.get('ref'), str) or not route['ref'].strip():
            errors.append('A cable route has no valid connector reference.')
            continue
        ref = route['ref']
        if ref in route_refs:
            errors.append('Cable route manifest duplicates connector reference %s.' % ref)
            continue
        route_refs.add(ref)
        routes_checked += 1

        matching = []
        for load in load_records:
            if not isinstance(load, dict):
                errors.append('strength.json contains a non-object load row.')
                continue
            target = load.get('at')
            target_ref = target.get('port') if isinstance(target, dict) else load.get('port_ref')
            if target_ref is not None and str(target_ref) == ref:
                matching.append(load)
        if not matching:
            missing.append('%s has no FEM load targeted at its resolved connector port.' % ref)
            continue

        declared_gauge = route.get('gauge_bounds_case_step_mm')
        imported_gauge = cable_gauge_bounds.get(ref) if isinstance(cable_gauge_bounds, dict) else None
        if route.get('gauge_coordinate_frame') != 'case_step_mm':
            errors.append('%s cable gauge is not declared in case_step_mm.' % ref)
        if (not isinstance(declared_gauge, (list, tuple)) or len(declared_gauge) != 6
                or not all(finite(value) for value in declared_gauge)
                or any(float(declared_gauge[axis]) >= float(declared_gauge[axis + 3]) for axis in range(3))):
            errors.append('%s has malformed gauge_bounds_case_step_mm.' % ref)
            declared_gauge = None
        if (not isinstance(imported_gauge, (list, tuple)) or len(imported_gauge) != 6
                or not all(finite(value) for value in imported_gauge)):
            missing.append('%s exact exported gauge bounds were not re-imported by the verifier.' % ref)
            imported_gauge = None
        if declared_gauge is not None and imported_gauge is not None:
            if max(abs(float(declared_gauge[index]) - float(imported_gauge[index]))
                   for index in range(6)) > 0.03:
                errors.append('%s FEM tunnel gauge bounds differ from the imported cable gauge STEP.' % ref)

        route_samples = cable_path_wall_thickness.get(ref, {}) if isinstance(cable_path_wall_thickness, dict) else {}
        if not isinstance(route_samples, dict) or route_samples.get('status') != 'sampled':
            missing.append('%s has no completed local cable-path thickness sample.' % ref)
            route_piece_samples = {}
        else:
            route_piece_samples = route_samples.get('pieces', {})
            if not isinstance(route_piece_samples, dict):
                route_piece_samples = {}
                errors.append('%s cable-path sample has malformed per-piece results.' % ref)

        route_load_keys = []
        for load in matching:
            loads_checked += 1
            tunnel = load.get('tunnel_region')
            piece = load.get('piece')
            load_name = str(load.get('load') or '?')
            if not isinstance(tunnel, dict):
                missing.append('%s load %s has no tunnel_region record.' % (ref, load_name))
                continue
            if tunnel.get('ref') != ref:
                errors.append('%s load %s tunnel_region ref is %r.' % (ref, load_name, tunnel.get('ref')))
            if tunnel.get('wall') != route.get('wall'):
                errors.append('%s load %s tunnel exit wall disagrees with report.json.' % (ref, load_name))
            if tunnel.get('gauge_file') != route.get('gauge_file'):
                errors.append('%s load %s tunnel gauge file disagrees with report.json.' % (ref, load_name))
            if tunnel.get('gauge_coordinate_frame') != 'case_step_mm':
                errors.append('%s load %s tunnel gauge frame is not case_step_mm.' % (ref, load_name))
            tunnel_gauge = tunnel.get('gauge_bounds_case_step_mm')
            if declared_gauge is not None:
                if (not isinstance(tunnel_gauge, (list, tuple)) or len(tunnel_gauge) != 6
                        or not all(finite(value) for value in tunnel_gauge)):
                    errors.append('%s load %s has malformed tunnel gauge bounds.' % (ref, load_name))
                elif max(abs(float(tunnel_gauge[index]) - float(declared_gauge[index]))
                         for index in range(6)) > 0.03:
                    errors.append('%s load %s tunnel gauge bounds differ from the builder report.' % (ref, load_name))

            if tunnel.get('analysis_coordinate_frame') != 'case_step_mm':
                errors.append('%s load %s analysis region is not explicitly in case_step_mm.' % (ref, load_name))
            analysis = tunnel.get('analysis_bounds_case_step_mm')
            piece_bounds = tunnel.get('piece_mesh_bounds_case_step_mm')
            if (not isinstance(analysis, (list, tuple)) or len(analysis) != 6
                    or not all(finite(value) for value in analysis)
                    or any(float(analysis[axis]) >= float(analysis[axis + 3]) for axis in range(3))):
                errors.append('%s load %s has invalid tunnel analysis bounds.' % (ref, load_name))
                analysis = None
            if (not isinstance(piece_bounds, (list, tuple)) or len(piece_bounds) != 6
                    or not all(finite(value) for value in piece_bounds)
                    or any(float(piece_bounds[axis]) >= float(piece_bounds[axis + 3]) for axis in range(3))):
                errors.append('%s load %s has invalid piece mesh bounds.' % (ref, load_name))
                piece_bounds = None
            if analysis is not None and piece_bounds is not None:
                for axis in range(3):
                    if (float(analysis[axis]) < float(piece_bounds[axis]) - 0.03
                            or float(analysis[axis + 3]) > float(piece_bounds[axis + 3]) + 0.03):
                        errors.append('%s load %s tunnel analysis region extends outside its case piece mesh bounds.' %
                                      (ref, load_name))
                        break
                wall = route.get('wall')
                boundary_ok = (
                    (wall == 'right' and abs(float(analysis[3]) - float(piece_bounds[3])) <= 0.03)
                    or (wall == 'left' and abs(float(analysis[0]) - float(piece_bounds[0])) <= 0.03)
                    or (wall == 'top' and abs(float(analysis[4]) - float(piece_bounds[4])) <= 0.03)
                    or (wall == 'bottom' and abs(float(analysis[1]) - float(piece_bounds[1])) <= 0.03)
                )
                if not boundary_ok:
                    errors.append('%s load %s analysis region is not clipped to the selected exit-wall boundary.' %
                                  (ref, load_name))
                if imported_gauge is not None and any(
                        min(float(analysis[axis + 3]), float(imported_gauge[axis + 3]))
                        <= max(float(analysis[axis]), float(imported_gauge[axis]))
                        for axis in range(3)):
                    errors.append('%s load %s analysis region does not overlap the imported cable gauge bounds.' %
                                  (ref, load_name))

            if tunnel.get('status') != 'sampled_refined':
                missing.append('%s load %s tunnel corridor is not sampled on a locally refined mesh (%r).' %
                               (ref, load_name, tunnel.get('status')))
            element_count = tunnel.get('element_count')
            local_stress = tunnel.get('max_von_mises_mpa')
            max_edge = tunnel.get('max_element_edge_mm')
            target_size = tunnel.get('target_element_mm')
            if (not isinstance(element_count, int) or isinstance(element_count, bool) or element_count < 1
                    or not finite(local_stress) or not finite(max_edge) or float(max_edge) <= 0
                    or not finite(target_size) or float(target_size) <= 0):
                missing.append('%s load %s local corridor stress/mesh metrics are incomplete.' %
                               (ref, load_name))
                continue

            sample = route_piece_samples.get(piece, {}) if isinstance(piece, str) else {}
            sampled_thickness = sample.get('minimum_sampled_mm') if isinstance(sample, dict) else None
            if not finite(sampled_thickness) or float(sampled_thickness) <= 0:
                missing.append('%s/%s has no positive local wall-thickness sample to compare with its mesh size.' %
                               (ref, piece))
                continue
            thickness = float(sampled_thickness)
            edge = float(max_edge)
            ratio = edge / thickness
            route_load_keys.append({
                'ref': ref, 'load': load_name, 'piece': piece,
                'tunnel_stress_mpa': float(local_stress),
                'element_count': element_count,
                'max_element_edge_mm': edge,
                'sampled_ligament_mm': thickness,
                'edge_to_sampled_ligament_ratio': round(ratio, 4),
                'resolution_screen': 'at_or_below_half_sampled_ligament' if ratio <= 0.5 else 'review_coarse_relative_to_sampled_ligament',
            })
            if ratio > 0.5:
                reviews.append('%s load %s local max tetra edge %.4f mm exceeds half the sampled %.4f mm ligament; inspect/refine the corridor mesh.' %
                               (ref, load_name, edge, thickness))

        if matching and not route_load_keys and not any(item.startswith('%s load' % ref) for item in missing):
            missing.append('%s has no complete local tunnel-region metrics.' % ref)

    auto_strength = auto_report.get('strength', {}) if isinstance(auto_report, dict) else {}
    mesh_convergence = auto_strength.get('mesh_convergence', {}) if isinstance(auto_strength, dict) else {}
    if strength is not None and routes_checked and not isinstance(auto_report, dict):
        missing.append('auto.json is missing; automatic local tunnel mesh convergence cannot be independently confirmed.')
    elif strength is not None and routes_checked:
        levels = mesh_convergence.get('levels') if isinstance(mesh_convergence, dict) else None
        if mesh_convergence.get('converged') is not True:
            missing.append('auto.json does not report converged global and tunnel-corridor mesh metrics.')
        elif not isinstance(levels, list) or len(levels) < 3:
            missing.append('Mesh-convergence report has fewer than three levels (baseline plus two local refinements).')
        else:
            for route in routes:
                ref = str(route.get('ref')) if isinstance(route, dict) else ''
                if not any((isinstance(load, dict) and isinstance(load.get('at'), dict)
                            and str(load['at'].get('port')) == ref) for load in load_records):
                    continue
                key_matches = [load for load in load_records
                               if isinstance(load, dict) and isinstance(load.get('at'), dict)
                               and str(load['at'].get('port')) == ref]
                for load in key_matches:
                    metric_key = '%s [%s]' % (str(load.get('load') or '').strip(),
                                              str(load.get('governs') or '').strip())
                    local_values = []
                    for level in levels:
                        level_loads = level.get('loads') if isinstance(level, dict) else None
                        row = level_loads.get(metric_key) if isinstance(level_loads, dict) else None
                        value = row.get('tunnel_stress_mpa') if isinstance(row, dict) else None
                        if not finite(value):
                            missing.append('%s load %s lacks a corridor stress metric at one mesh level.' %
                                           (ref, load.get('load')))
                            break
                        local_values.append(float(value))
                    if len(local_values) == len(levels):
                        delta = abs(local_values[-1] - local_values[-2]) / max(
                            abs(local_values[-1]), abs(local_values[-2]), 1e-9) * 100.0
                        tolerance = mesh_convergence.get('tolerance_percent')
                        if not finite(tolerance) or delta > float(tolerance) + 1e-6:
                            missing.append('%s load %s final tunnel stress levels differ by %.3f%%, outside the recorded tolerance.' %
                                           (ref, load.get('load'), delta))

    evidence = ['Cable routes checked: %d.' % routes_checked,
                'Port-targeted cable FEM load records checked: %d.' % loads_checked]
    evidence.extend(errors)
    evidence.extend(missing)
    evidence.extend(reviews)
    if route_load_keys:
        evidence.extend(['%s/%s: corridor stress %.4f MPa; %d elements; max edge %.4f mm; sampled ligament %.4f mm; edge/ligament %.3f.' %
                         (item['ref'], item['load'], item['tunnel_stress_mpa'], item['element_count'],
                          item['max_element_edge_mm'], item['sampled_ligament_mm'],
                          item['edge_to_sampled_ligament_ratio']) for item in route_load_keys])
    if errors:
        status = 'blocker'
        summary = 'FEM cable-exit corridor evidence contradicts the imported gauge, case wall or coordinate frame.'
        next_step = 'Regenerate the FEM corridor against the exact exported gauge and selected exit-wall piece.'
    elif reviews:
        status = 'review'
        summary = 'Cable-exit corridor is measured, but its element size is coarse relative to the sampled ligament.'
        next_step = 'Refine the cable-exit corridor mesh and compare local stress across at least two refinements.'
    elif missing:
        status = 'unverified'
        summary = 'Cable-exit tunnel mesh or convergence provenance is incomplete.'
        next_step = 'Run the automatic cable-port FEM workflow with the exact gauge, local corridor refinement and at least three mesh levels.'
    else:
        status = 'pass'
        summary = 'Cable-exit corridor FEM metadata matches the imported gauge and sampled case piece; local mesh resolution and convergence evidence are recorded.'
        next_step = None
    return {
        'status': status,
        'routes_checked': routes_checked,
        'loads_checked': loads_checked,
        'load_regions': route_load_keys,
        'evidence': evidence,
        'summary': summary,
        'next_step': next_step,
    }


def sampled_wall_thickness(shape, max_samples=128, deflection_mm=0.6, region_box=None,
                           normal_axis=None, normal_alignment_threshold=0.85):
    """Measure sampled normal thicknesses on a final solid; this is not a guaranteed global minimum.

    Surface triangle centroids are sampled deterministically. For each sample, the facet normal is
    oriented by inside/outside probes and a line is sectioned against the same solid to the next
    boundary. The reported minimum is explicitly sample-limited and remains a review/unverified
    result until calibrated feature limits and sampling coverage are established.
    """
    if max_samples < 1 or not finite(deflection_mm) or deflection_mm <= 0:
        raise ValueError('wall-thickness sampling requires a positive sample limit and deflection')
    if (not finite(normal_alignment_threshold) or normal_alignment_threshold <= 0
            or normal_alignment_threshold > 1):
        raise ValueError('normal alignment threshold must be in (0, 1]')
    axis = None
    if normal_axis is not None:
        if not isinstance(normal_axis, (list, tuple)) or len(normal_axis) != 3 or not all(finite(v) for v in normal_axis):
            raise ValueError('normal_axis must contain three finite values')
        axis = App.Vector(float(normal_axis[0]), float(normal_axis[1]), float(normal_axis[2]))
        if axis.Length < 1e-9:
            raise ValueError('normal_axis must have non-zero length')
        axis.normalize()
    vertices, triangles = shape.tessellate(float(deflection_mm))
    if not vertices or not triangles:
        raise ValueError('case solid could not be tessellated for wall-thickness sampling')
    facet_count = len(triangles)
    candidate_triangles = triangles
    if region_box is not None:
        if (not isinstance(region_box, (list, tuple)) or len(region_box) != 6
                or not all(finite(v) for v in region_box)):
            raise ValueError('region_box must be six finite [xmin,ymin,zmin,xmax,ymax,zmax] values')
        rx0, ry0, rz0, rx1, ry1, rz1 = [float(v) for v in region_box]
        if rx0 >= rx1 or ry0 >= ry1 or rz0 >= rz1:
            raise ValueError('region_box must have positive dimensions')
        candidate_triangles = []
        for indices in triangles:
            a, b, d = (vertices[int(i)] for i in indices)
            cx, cy, cz = ((a.x + b.x + d.x) / 3.0,
                          (a.y + b.y + d.y) / 3.0,
                          (a.z + b.z + d.z) / 3.0)
            if not (rx0 <= cx <= rx1 and ry0 <= cy <= ry1 and rz0 <= cz <= rz1):
                continue
            if axis is not None:
                facet_normal = (b - a).cross(d - a)
                if facet_normal.Length < 1e-8:
                    continue
                facet_normal.normalize()
                if abs(facet_normal.dot(axis)) < normal_alignment_threshold:
                    continue
            candidate_triangles.append(indices)
    candidate_count = len(candidate_triangles)
    stride = max(1, int(math.ceil(candidate_count / float(max_samples))))
    selected = candidate_triangles[::stride][:max_samples]
    box = shape.BoundBox
    diagonal = math.sqrt(box.XLength ** 2 + box.YLength ** 2 + box.ZLength ** 2)
    ray_length = max(2.0, diagonal * 1.5)
    probe = max(0.025, min(0.08, float(deflection_mm) * 0.1))
    samples = []
    unresolved = 0
    degenerate = 0
    for indices in selected:
        try:
            a, b, d = (vertices[int(i)] for i in indices)
            normal = (b - a).cross(d - a)
            if normal.Length < 1e-8:
                degenerate += 1
                continue
            normal.normalize()
            point = App.Vector((a.x + b.x + d.x) / 3.0,
                               (a.y + b.y + d.y) / 3.0,
                               (a.z + b.z + d.z) / 3.0)
            plus_inside = shape.isInside(point + normal * probe, 1e-5, False)
            minus_inside = shape.isInside(point - normal * probe, 1e-5, False)
            if plus_inside == minus_inside:
                unresolved += 1
                continue
            outward = normal if minus_inside else normal * -1.0
            start = point - outward * probe
            end = start - outward * ray_length
            section = shape.section(Part.makeLine(start, end))
            distances = []
            for vertex in section.Vertexes:
                distance = (vertex.Point - start).dot(outward * -1.0)
                if probe * 0.5 < distance <= ray_length:
                    distances.append(float(distance))
            if not distances:
                unresolved += 1
                continue
            # The ray starts `probe` millimetres inside the first surface; restore that
            # offset so the result measures face-to-face thickness rather than the shorter chord.
            thickness = probe + min(distances)
            samples.append({
                'thickness_mm': thickness,
                'at_mm': [float(point.x), float(point.y), float(point.z)],
            })
        except Exception:
            unresolved += 1
    samples.sort(key=lambda item: item['thickness_mm'])
    result = {
        'method': 'deterministic tessellated surface-centroid inward normal rays',
        'guaranteed_global_minimum': False,
        'deflection_mm': float(deflection_mm),
        'probe_offset_mm': round(probe, 4),
        'mesh_facets': facet_count,
        'region_box_mm': [float(v) for v in region_box] if region_box is not None else None,
        'normal_axis': [round(axis.x, 6), round(axis.y, 6), round(axis.z, 6)] if axis is not None else None,
        'normal_alignment_threshold': float(normal_alignment_threshold) if axis is not None else None,
        'candidate_facets': candidate_count,
        'status': 'no_surface_in_region' if candidate_count == 0 else 'sampled' if samples else 'no_resolved_samples',
        'sample_limit': int(max_samples),
        'sampled_facets': len(selected),
        'resolved_samples': len(samples),
        'unresolved_samples': unresolved,
        'degenerate_facets': degenerate,
        'sample_cap_reached': candidate_count > max_samples,
        'minimum_sampled_mm': round(samples[0]['thickness_mm'], 4) if samples else None,
        'minimum_location_mm': [round(v, 4) for v in samples[0]['at_mm']] if samples else None,
        'thin_samples': [
            {'thickness_mm': round(item['thickness_mm'], 4),
             'at_mm': [round(v, 4) for v in item['at_mm']]}
            for item in samples[:10]
        ],
    }
    return result


def verify(out_dir, config=None):
    out_dir = os.path.abspath(out_dir)
    checks = []

    def add(check_id, status, summary, evidence=None, next_step=None):
        checks.append({
            'id': check_id,
            'status': status,
            'summary': summary,
            'evidence': list(evidence or []),
            'next_step': next_step,
        })

    board_path = os.path.join(out_dir, 'board.json')
    report_path = os.path.join(out_dir, 'report.json')
    board = report = None
    try:
        with open(board_path, encoding='utf-8') as stream:
            board = json.load(stream)
        add('board_manifest', 'pass', 'The exact board manifest used by the build is available.')
    except Exception as ex:
        add('board_manifest', 'blocker', 'The build output is missing a readable board manifest.',
            ['%s: %s' % (type(ex).__name__, ex)], 'Re-run cradl build and retain OUTDIR/board.json.')
    try:
        with open(report_path, encoding='utf-8') as stream:
            report = json.load(stream)
        add('build_report', 'pass', 'The case builder report is readable.')
    except Exception as ex:
        add('build_report', 'blocker', 'The case builder report is missing or unreadable.',
            ['%s: %s' % (type(ex).__name__, ex)], 'Re-run cradl build and retain OUTDIR/report.json.')

    if not isinstance(report, dict):
        report = {}
    if not isinstance(board, dict):
        board = {}

    connector_port_frames = validate_connector_port_frames(report)
    add('connector_port_frames', connector_port_frames['status'],
        connector_port_frames['summary'], connector_port_frames['evidence'],
        connector_port_frames['next_step'])

    strength_report = None
    strength_read_error = None
    strength_path = os.path.join(out_dir, 'strength.json')
    if os.path.isfile(strength_path):
        try:
            with open(strength_path, encoding='utf-8') as stream:
                strength_report = json.load(stream)
        except Exception as ex:
            strength_read_error = '%s: %s' % (type(ex).__name__, ex)
    auto_report = None
    auto_path = os.path.join(out_dir, 'auto.json')
    if os.path.isfile(auto_path):
        try:
            with open(auto_path, encoding='utf-8') as stream:
                auto_report = json.load(stream)
        except Exception:
            auto_report = None
    fem_port_provenance = validate_strength_port_provenance(
        strength_report, report, strength_read_error)
    add('fem_port_provenance', fem_port_provenance['status'],
        fem_port_provenance['summary'], fem_port_provenance['evidence'],
        fem_port_provenance['next_step'])
    fem_force_direction_provenance = validate_strength_force_directions(
        strength_report, config, strength_read_error)
    add('fem_force_direction_provenance', fem_force_direction_provenance['status'],
        fem_force_direction_provenance['summary'], fem_force_direction_provenance['evidence'],
        fem_force_direction_provenance['next_step'])

    names = report.get('files')
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
        add('piece_manifest', 'blocker', 'The builder report does not name any case STEP pieces.',
            ['report.json files=%r' % names], 'Rebuild the case and inspect the builder report.')
        names = []
    else:
        add('piece_manifest', 'pass', 'The report names %d case pieces.' % len(names), names)

    part_results = {}
    part_shapes = {}
    for name in names:
        if os.path.basename(name) != name:
            add('piece_manifest:' + name, 'blocker', 'Unsafe case piece name in builder report.',
                [name], 'Rebuild the case with plain piece names.')
            continue
        metrics = report.get(name)
        if not isinstance(metrics, dict):
            add('step_metrics:' + name, 'blocker', 'The builder report has no metrics for %s.' % name,
                ['Missing report.json entry.'], 'Rebuild the case so each exported part has its own metrics.')
            continue
        path = os.path.join(out_dir, name + '.step')
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            add('step_file:' + name, 'blocker', 'The exported STEP file for %s is missing or empty.' % name,
                [path], 'Re-run the case export and verify that every named part was written.')
            continue
        try:
            shape = Part.read(path)
            if shape.isNull():
                raise ValueError('FreeCAD imported a null shape')
            solids = list(shape.Solids)
            if not solids:
                raise ValueError('STEP contains no solid')
            valid = bool(shape.isValid())
            if not valid:
                add('step_validity:' + name, 'blocker', '%s is an invalid OpenCASCADE shape.' % name,
                    ['Imported solid count: %d.' % len(solids)], 'Repair the case geometry before using this STEP.')
                continue
            if metrics.get('valid') is False:
                add('builder_validity:' + name, 'blocker', 'The builder itself reported %s as invalid.' % name,
                    ['report.json valid=false despite the exported STEP importing.'],
                    'Investigate the source geometry; a later import must not override the builder failure.')
                continue

            bb = shape.BoundBox
            actual_size = [float(bb.XLength), float(bb.YLength), float(bb.ZLength)]
            expected_size = metrics.get('size_mm')
            if not isinstance(expected_size, list) or len(expected_size) != 3 or not all(finite(x) for x in expected_size):
                add('step_dimensions:' + name, 'blocker', 'The builder dimensions for %s are missing or invalid.' % name,
                    ['size_mm=%r' % expected_size], 'Rebuild the case with a valid per-piece report.')
                continue
            size_errors = [abs(actual_size[i] - float(expected_size[i])) for i in range(3)]
            if any(v > 0.03 for v in size_errors):
                add('step_dimensions:' + name, 'blocker', 'The imported STEP dimensions disagree with the builder report for %s.' % name,
                    ['Reported mm: %s.' % expected_size, 'Imported mm: %s.' % [round(v, 4) for v in actual_size],
                     'Absolute deltas mm: %s.' % [round(v, 4) for v in size_errors]],
                    'Check STEP export/import transforms and regenerate the case.')
                continue

            actual_volume = float(shape.Volume) / 1000.0
            expected_volume = metrics.get('volume_cm3')
            if not finite(expected_volume) or abs(actual_volume - float(expected_volume)) > max(0.02, abs(float(expected_volume)) * 0.01):
                add('step_volume:' + name, 'blocker', 'The imported STEP volume disagrees with the builder report for %s.' % name,
                    ['Reported cm3: %r.' % expected_volume, 'Imported cm3: %.5f.' % actual_volume],
                    'Check for lost or changed solids during STEP export/import.')
                continue

            solid_details = step_solid_details(solids)
            part_results[name] = {
                'path': path,
                'valid': True,
                'solid_count': len(solids),
                'solid_details': solid_details,
                'size_mm': [round(v, 4) for v in actual_size],
                'volume_cm3': round(actual_volume, 5),
            }
            part_shapes[name] = shape
            add('step_geometry:' + name, 'pass', '%s re-imports as valid solid geometry.' % name,
                ['Solids: %d.' % len(solids),
                 'Size mm: %s.' % [round(v, 3) for v in actual_size],
                 'Volume cm3: %.4f.' % actual_volume])
            if len(solids) > 1:
                solid_evidence = ['Imported solid count: %d.' % len(solids)]
                solid_evidence.extend(
                    'Solid %d: bounds case_step_mm=%s; center case_step_mm=%s; volume_cm3=%.6f.' %
                    (item['index'], item['bounds_case_step_mm'], item['center_case_step_mm'],
                     item['volume_cm3']) for item in solid_details)
                add('connected_solid:' + name, 'review', '%s contains multiple disconnected solids.' % name,
                    solid_evidence,
                    'Review each indexed solid and its final case-STEP bounds; decide whether the islands '
                    'are intended separate printable regions or need a geometry-derived connection.')
        except Exception as ex:
            add('step_import:' + name, 'blocker', 'FreeCAD could not verify the STEP geometry for %s.' % name,
                ['%s: %s' % (type(ex).__name__, ex), path],
                'Repair or regenerate the failed piece before relying on the case.')

    # Every generated cable tunnel carries a solid gauge through the final assembly. Re-import
    # it and prove that it clears every exported case piece, rather than trusting the CAD return code.
    cable_routes = report.get('cable_routes', [])
    cable_route_results = []
    cable_gauges = {}
    cable_gauge_bounds = {}
    if not isinstance(cable_routes, list):
        add('cable_routes', 'blocker', 'The builder cable-route report is malformed.',
            ['report.json cable_routes=%r.' % cable_routes],
            'Rebuild the case and inspect the cable-route synthesis.')
    elif not cable_routes:
        add('cable_routes', 'pass', 'No external connector cable passages were requested.')
    else:
        for route in cable_routes:
            if not isinstance(route, dict) or not route.get('ref'):
                add('cable_route:unknown', 'blocker', 'A cable route is missing its connector reference.',
                    ['Malformed cable route: %r.' % route])
                continue
            ref = str(route['ref'])
            route_errors = []
            if route.get('status') != 'built':
                route_errors.append('Builder status is %r, not built.' % route.get('status'))
            if route.get('assembly_collision_free') is not True:
                route_errors.append('Exact assembly collision check did not pass.')
            if route.get('structural_collision_check') != 'passed':
                route_errors.append('Structural feature collision check did not pass.')
            if route.get('gauge_exported') is not True:
                route_errors.append('Cable gauge STEP was not successfully exported.')
            gauge_name = route.get('gauge_file')
            if not isinstance(gauge_name, str) or os.path.basename(gauge_name) != gauge_name:
                route_errors.append('Cable gauge file name is missing or unsafe.')
            gauge = None
            if isinstance(gauge_name, str) and os.path.basename(gauge_name) == gauge_name:
                gauge_path = os.path.join(out_dir, gauge_name)
                if not os.path.isfile(gauge_path) or os.path.getsize(gauge_path) == 0:
                    route_errors.append('Cable gauge STEP is missing or empty: %s.' % gauge_path)
                else:
                    try:
                        gauge = Part.read(gauge_path)
                        if gauge.isNull() or not gauge.Solids or not gauge.isValid() or gauge.Volume <= 0:
                            route_errors.append('Cable gauge STEP did not import as a valid solid.')
                        else:
                            cable_gauges[ref] = gauge
                            gb = gauge.BoundBox
                            actual_gauge_bounds = [float(gb.XMin), float(gb.YMin), float(gb.ZMin),
                                                   float(gb.XMax), float(gb.YMax), float(gb.ZMax)]
                            cable_gauge_bounds[ref] = [round(value, 4) for value in actual_gauge_bounds]
                            declared_bounds = route.get('gauge_bounds_case_step_mm')
                            declared_frame = route.get('gauge_coordinate_frame')
                            if declared_bounds is None:
                                add('cable_gauge_frame:' + ref, 'unverified',
                                    'The exported cable gauge is valid, but its builder report has no final STEP-frame bounds.',
                                    ['The exact gauge geometry was imported from %s.' % gauge_name],
                                    'Rebuild with canonical gauge_bounds_case_step_mm metadata before using this route as a local FEM refinement region.')
                            elif (declared_frame != 'case_step_mm'
                                  or not isinstance(declared_bounds, (list, tuple))
                                  or len(declared_bounds) != 6
                                  or not all(finite(value) for value in declared_bounds)
                                  or float(declared_bounds[0]) >= float(declared_bounds[3])
                                  or float(declared_bounds[1]) >= float(declared_bounds[4])
                                  or float(declared_bounds[2]) >= float(declared_bounds[5])):
                                add('cable_gauge_frame:' + ref, 'blocker',
                                    'The builder cable gauge bounds are malformed or use the wrong coordinate frame.',
                                    ['frame=%r bounds=%r' % (declared_frame, declared_bounds)],
                                    'Regenerate report.json from the exact exported gauge in case_step_mm.')
                            else:
                                deltas = [abs(actual_gauge_bounds[index] - float(declared_bounds[index]) )
                                          for index in range(6)]
                                if max(deltas) > 0.03:
                                    add('cable_gauge_frame:' + ref, 'blocker',
                                        'The gauge bounds in report.json disagree with the re-imported exported STEP gauge.',
                                        ['Declared bounds: %s.' % declared_bounds,
                                         'Imported bounds: %s.' % [round(value, 4) for value in actual_gauge_bounds],
                                         'Maximum absolute delta mm: %.4f.' % max(deltas)],
                                        'Check the builder transform and regenerate the exported gauge report.')
                                else:
                                    add('cable_gauge_frame:' + ref, 'pass',
                                        'The gauge bounds match the re-imported exported cable STEP in the final case frame.',
                                        ['Coordinate frame: case_step_mm.',
                                         'Bounds mm: %s.' % [round(value, 4) for value in actual_gauge_bounds],
                                         'Maximum absolute delta mm: %.4f.' % max(deltas)])
                    except Exception as ex:
                        route_errors.append('Cable gauge STEP import failed: %s: %s.' % (type(ex).__name__, ex))
            if gauge is not None:
                if set(part_shapes) != set(names):
                    route_errors.append('Not every case STEP piece imported successfully for cable clearance verification.')
                else:
                    for piece_name in names:
                        try:
                            overlap = gauge.common(part_shapes[piece_name]).Volume
                        except Exception as ex:
                            route_errors.append('Cable gauge intersection with %s failed: %s: %s.'
                                                % (piece_name, type(ex).__name__, ex))
                            continue
                        if overlap > 0.05:
                            route_errors.append('Cable gauge intersects %s by %.4f mm3.' % (piece_name, overlap))
            if route_errors:
                add('cable_passage:' + ref, 'blocker',
                    'The requested cable passage is not proven clear through the exported case pieces.',
                    route_errors,
                    'Inspect the cable gauge, mating face, route and case solids; correct the interference before printing.')
                cable_route_results.append({'ref': ref, 'status': 'blocked', 'errors': route_errors})
            else:
                add('cable_passage:' + ref, 'pass',
                    'The exact cable gauge clears every exported case STEP piece.',
                    ['Profile: %s.' % route.get('profile_id'),
                     'Cable OD mm: %s; swept radius mm: %s.' %
                     (route.get('cable_diameter_mm'), route.get('swept_radius_mm')),
                     'Route: %s to the %s wall; %.3f mm.' %
                     (route.get('route_kind'), route.get('wall'), route.get('route_length_mm')),
                     'Gauge: %s.' % gauge_name,
                     'Exact assembly and structural-feature checks passed in the builder.'])
                cable_route_results.append({'ref': ref, 'status': 'pass', 'gauge_file': gauge_name})
    if cable_route_results:
        add('cable_routes', 'pass' if all(r['status'] == 'pass' for r in cable_route_results) else 'blocker',
            'Cable passage verification completed for %d requested connector route(s).' % len(cable_route_results),
            ['%s: %s.' % (r['ref'], r['status']) for r in cable_route_results])

    # A direct connector aperture is not proof that a physical plug can be inserted.
    # Verify each explicitly supplied STEP plug envelope against every completed case piece.
    mating_envelopes = report.get('mating_envelopes', [])
    mating_results = []
    verified_mating_refs = set()
    if not isinstance(mating_envelopes, list):
        add('connector_mating_gauges', 'blocker',
            'The builder plug-insertion gauge report is malformed.',
            ['report.json mating_envelopes=%r.' % mating_envelopes])
    else:
        for mating in mating_envelopes:
            if not isinstance(mating, dict) or not mating.get('ref'):
                add('connector_mating:unknown', 'blocker',
                    'A plug-insertion gauge is missing its connector reference.',
                    ['Malformed mating envelope: %r.' % mating])
                continue
            ref = str(mating['ref'])
            verified_mating_refs.add(ref)
            errors = []
            if mating.get('status') != 'built':
                errors.append('Builder status is %r, not built.' % mating.get('status'))
            if mating.get('case_clearance_check') != 'passed':
                errors.append('Builder did not complete the exact case-solid clearance check.')
            if mating.get('gauge_exported') is not True:
                errors.append('Plug-insertion gauge STEP was not exported successfully.')
            gauge_name = mating.get('gauge_file')
            gauge = None
            if not isinstance(gauge_name, str) or os.path.basename(gauge_name) != gauge_name:
                errors.append('Plug-insertion gauge file name is missing or unsafe.')
            else:
                gauge_path = os.path.join(out_dir, gauge_name)
                if not os.path.isfile(gauge_path) or os.path.getsize(gauge_path) == 0:
                    errors.append('Plug-insertion gauge STEP is missing or empty: %s.' % gauge_path)
                else:
                    try:
                        gauge = Part.read(gauge_path)
                        if gauge.isNull() or not gauge.Solids or not gauge.isValid() or gauge.Volume <= 0:
                            errors.append('Plug-insertion gauge STEP did not import as a valid solid.')
                    except Exception as ex:
                        errors.append('Plug-insertion gauge STEP import failed: %s: %s.' % (type(ex).__name__, ex))
            if gauge is not None:
                if set(part_shapes) != set(names):
                    errors.append('Not every case STEP piece imported; plug clearance cannot be proven.')
                else:
                    for piece_name in names:
                        try:
                            overlap = gauge.common(part_shapes[piece_name]).Volume
                        except Exception as ex:
                            errors.append('Plug gauge intersection with %s failed: %s: %s.'
                                          % (piece_name, type(ex).__name__, ex))
                            continue
                        if overlap > 0.05:
                            errors.append('Plug insertion envelope intersects %s by %.4f mm3.'
                                          % (piece_name, overlap))
            if errors:
                add('connector_mating:' + ref, 'blocker',
                    'The supplied physical plug envelope is not proven clear through the mating aperture.',
                    errors,
                    'Inspect the plug STEP datum, selected connector face and opening geometry; correct the interference before printing.')
                mating_results.append({'ref': ref, 'status': 'blocked', 'errors': errors})
            else:
                add('connector_mating:' + ref, 'pass',
                    'The supplied physical plug envelope clears every exported case STEP piece.',
                    ['Datum: %s.' % mating.get('datum_convention'),
                     'Selected side: %s; face model: %s.' % (mating.get('direction'), mating.get('actual_model')),
                     'Gauge: %s.' % gauge_name])
                mating_results.append({'ref': ref, 'status': 'pass', 'gauge_file': gauge_name})

        openings = board.get('openings', [])
        footprints = {fp.get('ref'): fp for fp in board.get('footprints', [])
                      if isinstance(fp, dict) and fp.get('ref')}
        direct_refs = set()
        for opening in openings if isinstance(openings, list) else []:
            if not isinstance(opening, dict) or not opening.get('ref'):
                continue
            fp = footprints.get(opening.get('ref'), {})
            fields = fp.get('fields', {}) if isinstance(fp, dict) else {}
            if (fields.get('CRADL_ACCESS_INTENT') == 'external'
                    and fields.get('CRADL_CABLE_EXIT') == opening.get('wall')):
                direct_refs.add(str(opening['ref']))
        for ref in sorted(direct_refs - verified_mating_refs):
            add('connector_mating:' + ref, 'unverified',
                'The direct connector aperture has no physical plug-insertion STEP envelope.',
                ['The opening span and connector shell geometry were built, but plug-body clearance was not measured.'],
                'Set CRADL_MATING_MODEL to a real plug STEP model whose local X=0 plane is the mating datum, whose body extends in +X, and whose Y/Z origin is the datum centre.')
        if mating_results:
            add('connector_mating_gauges',
                'pass' if all(item['status'] == 'pass' for item in mating_results) else 'blocker',
                'Plug-insertion verification completed for %d connector(s).' % len(mating_results),
                ['%s: %s.' % (item['ref'], item['status']) for item in mating_results])
        elif not direct_refs:
            add('connector_mating_gauges', 'pass', 'No direct external connector mating apertures require a plug-insertion gauge.')

    # A print-scaled STEP is required only when a measured scale is present in the case config.
    scale = config.get('print_scale') if isinstance(config, dict) else None
    if scale is None:
        add('print_step', 'unverified', 'No print-scaled STEP validation was requested by the current config.',
            ['No print_scale is configured.'], 'Measure the intended printer/resin process and export calibrated print parts.')
    elif (not isinstance(scale, list) or len(scale) != 3 or
          not all(finite(v) and v > 0 for v in scale)):
        add('print_step', 'blocker', 'print_scale is not three positive finite axis scales.',
            ['print_scale=%r' % scale], 'Re-measure the calibration coupon and correct print_scale.')
    else:
        missing_print = []
        bad_print = []
        for name in names:
            metrics = report.get(name, {})
            path = os.path.join(out_dir, name + '_print.step')
            if not isinstance(metrics, dict) or not isinstance(metrics.get('size_mm'), list) or not finite(metrics.get('volume_cm3')):
                bad_print.append('%s: missing or invalid unscaled metrics' % name)
                continue
            if not os.path.isfile(path) or os.path.getsize(path) == 0:
                missing_print.append(path)
                continue
            try:
                shape = Part.read(path)
                if shape.isNull() or not shape.Solids or not shape.isValid():
                    bad_print.append('%s: invalid or no solid' % path)
                    continue
                bb = shape.BoundBox
                actual_size = [bb.XLength, bb.YLength, bb.ZLength]
                expected_size = [float(metrics['size_mm'][i]) * float(scale[i]) for i in range(3)]
                if any(abs(actual_size[i] - expected_size[i]) > 0.04 for i in range(3)):
                    bad_print.append('%s: size %.4f,%.4f,%.4f mm; expected %.4f,%.4f,%.4f mm' %
                                     (path, actual_size[0], actual_size[1], actual_size[2],
                                      expected_size[0], expected_size[1], expected_size[2]))
                expected_volume = float(metrics['volume_cm3']) * scale[0] * scale[1] * scale[2]
                if abs(float(shape.Volume) / 1000.0 - expected_volume) > max(0.02, expected_volume * 0.01):
                    bad_print.append('%s: volume %.5f cm3; expected %.5f cm3' %
                                     (path, float(shape.Volume) / 1000.0, expected_volume))
            except Exception as ex:
                bad_print.append('%s: %s: %s' % (path, type(ex).__name__, ex))
        if missing_print or bad_print:
            add('print_step', 'blocker', 'One or more calibrated print STEP files are missing or invalid.',
                ['Missing: %s.' % missing_print, 'Invalid: %s.' % bad_print],
                'Regenerate and re-import every calibrated print STEP file.')
        else:
            add('print_step', 'pass', 'Every configured print-scaled STEP file imports as valid solid geometry.',
                ['Scale: %s.' % scale, 'Parts: %d.' % len(names)])

    # Compare requested connector openings with openings the builder actually located and cut.
    expected_openings = board.get('openings', [])
    spans = report.get('opening_spans', [])
    if isinstance(expected_openings, list) and isinstance(spans, list):
        expected_refs = sorted({o.get('ref') for o in expected_openings if isinstance(o, dict) and o.get('ref')})
        cut_refs = {s.get('ref') for s in spans if isinstance(s, dict)}
        missing = [ref for ref in expected_refs if ref not in cut_refs]
        if missing:
            add('connector_openings', 'blocker', 'One or more requested connector openings were not represented in the built geometry.',
                ['Missing opening spans for: %s.' % ', '.join(missing)],
                'Check each connector model, selected part, wall and opening definition.')
        else:
            add('connector_openings', 'pass', 'Every requested connector opening has at least one recorded cut span.',
                ['Requested refs: %s.' % (', '.join(expected_refs) if expected_refs else 'none'),
                 'Recorded spans: %d.' % len(spans)])
    else:
        add('connector_openings', 'unverified', 'Opening intent could not be compared with built spans.',
            ['board.json openings or report.json opening_spans is missing or malformed.'])

    peg_clashes = report.get('peg_clashes', [])
    if peg_clashes:
        add('peg_clearance', 'blocker', 'One or more locating pegs intersect a component model.',
            ['%s: %s mm3 at hole %s.' % (p.get('part'), p.get('mm3'), p.get('hole')) for p in peg_clashes],
            'Move the affected mounting feature or component, then rebuild and verify.')
    else:
        add('peg_clearance', 'pass', 'No peg/component interferences were reported by the builder.')

    access = report.get('access', [])
    blocked_access = [a for a in access if isinstance(a, dict) and a.get('blocked_by')]
    if blocked_access:
        add('service_access', 'review', 'Some requested access holes are intentionally blocked by other hardware.',
            ['%s blocked by %s.' % (a.get('name'), ', '.join(a.get('blocked_by', []))) for a in blocked_access],
            'Confirm that the named jumpers or service points do not need external access in the finished assembly.')
    else:
        add('service_access', 'pass', 'No requested service-access hole is reported as blocked.')

    boxed = report.get('boxed_solids', 0)
    if finite(boxed) and boxed > 0 or report.get('recess') == 'box':
        add('recess_accuracy', 'review', 'At least part of the component relief uses bounding boxes rather than exact component shape.',
            ['Builder recess mode: %r.' % report.get('recess'), 'Box-fallback component solids: %r.' % boxed],
            'Inspect the affected reliefs and use shaped recesses where the component geometry supports them.')
    else:
        add('recess_accuracy', 'pass', 'The builder reports shaped component reliefs without box fallbacks.')

    buttons = report.get('buttons', [])
    if not isinstance(buttons, list):
        add('button_flexures', 'blocker', 'The builder button-flexure report is malformed.',
            ['report.json buttons=%r.' % buttons], 'Rebuild the case and inspect button feature generation.')
    elif not buttons:
        add('button_flexures', 'pass', 'No button flexures are configured in this case.')
    else:
        missing_button_data = [b for b in buttons if not isinstance(b, dict) or
                               not finite(b.get('strain_at_hinge')) or not finite(b.get('strain_allowed')) or
                               not finite(b.get('flap_force_n')) or not finite(b.get('cup_height_mm'))]
        failed_buttons = [b for b in buttons if isinstance(b, dict) and
                          finite(b.get('strain_at_hinge')) and finite(b.get('strain_allowed')) and
                          b['strain_at_hinge'] > b['strain_allowed'] + 1e-4]
        if failed_buttons:
            add('button_flexures', 'blocker', 'One or more button flexures exceed their configured allowable hinge strain.',
                ['%s: hinge strain %.4f exceeds %.4f.' %
                 (b.get('name', b.get('at')), b['strain_at_hinge'], b['strain_allowed'])
                 for b in failed_buttons],
                'Re-size the flap from the selected resin and travel, or choose a different button mechanism.')
        elif missing_button_data:
            add('button_flexures', 'unverified', 'One or more button flexure results are incomplete.',
                ['Incomplete builder records: %d of %d.' % (len(missing_button_data), len(buttons))],
                'Rebuild the button features and verify hinge strain, flap force and cup reach.')
        else:
            add('button_flexures', 'pass', 'Every button flexure has valid recorded hinge-strain and reach data.',
                ['Button flexures checked: %d.' % len(buttons)])

    snap = report.get('snaps')
    if report.get('fasten') == 'snap':
        if not isinstance(snap, dict):
            add('snap_flexures', 'blocker', 'Snap fastening was selected but no snap verification data was emitted.',
                ['report.json snaps=%r.' % snap], 'Rebuild with a supported snap/lip configuration.')
        elif not finite(snap.get('strain_at_root')) or not finite(snap.get('strain_allowed')):
            add('snap_flexures', 'unverified', 'Snap strain data is incomplete.',
                ['Root strain: %r; allowable: %r.' % (snap.get('strain_at_root'), snap.get('strain_allowed'))],
                'Rebuild and verify the snap tongue or tab strain against the selected resin.')
        elif snap['strain_at_root'] > snap['strain_allowed'] + 1e-4:
            add('snap_flexures', 'blocker', 'The snap tongue root strain exceeds its configured allowable strain.',
                ['Root strain %.4f; allowable %.4f.' % (snap['strain_at_root'], snap['strain_allowed'])],
                'Re-size the snap geometry for the selected resin and opening deflection.')
        else:
            add('snap_flexures', 'pass', 'Snap flexure strain is within its recorded allowable value.',
                ['Style: %r.' % snap.get('style'),
                 'Tongues: %r; inside tabs: %r.' % (snap.get('tongues'), snap.get('tabs')),
                 'Root strain: %r; allowable: %r.' % (snap.get('strain_at_root'), snap.get('strain_allowed'))])
    else:
        add('snap_flexures', 'pass', 'Snap flexures are not used by this fastening configuration.')

    # Sample local thickness on every final piece. These measurements are not a guaranteed global
    # minimum and must not be treated as a pass until process/material-specific limits are calibrated.
    wall_thickness = {}
    for name, shape in part_shapes.items():
        try:
            wall_thickness[name] = sampled_wall_thickness(shape)
        except Exception as ex:
            wall_thickness[name] = {
                'method': 'deterministic tessellated surface-centroid inward normal rays',
                'guaranteed_global_minimum': False,
                'status': 'unavailable',
                'error': '%s: %s' % (type(ex).__name__, ex),
            }
    wall_evidence = []
    for name in sorted(wall_thickness):
        sample = wall_thickness[name]
        if sample.get('minimum_sampled_mm') is None:
            wall_evidence.append('%s: no resolved thickness samples (%s).' %
                                 (name, sample.get('error', 'all rays unresolved')))
        else:
            wall_evidence.append(
                '%s: %.4f mm minimum sampled at %s; %d/%d rays resolved; cap reached=%s.' %
                (name, sample['minimum_sampled_mm'], sample['minimum_location_mm'],
                 sample['resolved_samples'], sample['sampled_facets'], sample['sample_cap_reached']))
    add('wall_thickness', 'unverified',
        'Local wall thickness was sampled on the final STEP solids, but the result is not a guaranteed global minimum.',
        wall_evidence or ['No final case solids were available for sampling.'],
        'Define resin/process-specific minimums, validate sampling against known thin-wall coupons and higher-resolution local meshes, then compare every sampled region against those limits.')

    # A separate, finer sample around each physical cable envelope helps localize wall
    # thinning caused by an egress cut. The gauge's bounding box plus a small context margin
    # defines the sampling window; no thickness threshold is assumed or inferred.
    cable_path_wall_thickness = {}
    cable_exit_wall_thickness = {}
    route_refs = sorted({str(route.get('ref')) for route in cable_routes
                         if isinstance(route, dict) and route.get('ref')})
    for ref in route_refs:
        gauge = cable_gauges.get(ref)
        route_report = {'status': 'unavailable', 'pieces': {}}
        if gauge is None:
            route_report['reason'] = 'The exact cable gauge could not be imported; local wall sampling was not attempted.'
            cable_path_wall_thickness[ref] = route_report
            continue
        gb = gauge.BoundBox
        margin = 1.5
        region = [gb.XMin - margin, gb.YMin - margin, gb.ZMin - margin,
                  gb.XMax + margin, gb.YMax + margin, gb.ZMax + margin]
        route_report.update({
            'status': 'sampled',
            'region_margin_mm': margin,
            'region_source': 'imported cable gauge STEP bounding box plus context margin',
            'region_box_mm': [round(float(v), 4) for v in region],
            'pieces': {},
        })
        for piece_name, piece_shape in part_shapes.items():
            try:
                route_report['pieces'][piece_name] = sampled_wall_thickness(
                    piece_shape, max_samples=256, deflection_mm=0.3, region_box=region)
            except Exception as ex:
                route_report['pieces'][piece_name] = {
                    'method': 'deterministic tessellated surface-centroid inward normal rays',
                    'guaranteed_global_minimum': False,
                    'status': 'unavailable',
                    'error': '%s: %s' % (type(ex).__name__, ex),
                }
        cable_path_wall_thickness[ref] = route_report
    if cable_path_wall_thickness:
        cable_path_evidence = []
        wall_normal_axes = {
            'left': [-1.0, 0.0, 0.0], 'right': [1.0, 0.0, 0.0],
            'top': [0.0, 1.0, 0.0], 'bottom': [0.0, -1.0, 0.0],
        }
        for ref, route_result in sorted(cable_path_wall_thickness.items()):
            route = next((item for item in cable_routes
                          if isinstance(item, dict) and str(item.get('ref')) == ref), {})
            wall_axis = wall_normal_axes.get(route.get('wall'))
            exit_wall_result = {'status': 'unavailable', 'wall': route.get('wall'), 'pieces': {}}
            for piece_name, sample in sorted(route_result.get('pieces', {}).items()):
                if sample.get('minimum_sampled_mm') is None:
                    cable_path_evidence.append(
                        '%s/%s all-surface path sample: no resolved samples (%s).' %
                        (ref, piece_name, sample.get('error', sample.get('status', 'unavailable'))))
                else:
                    cable_path_evidence.append(
                        '%s/%s all-surface path sample: %.4f mm at %s; %d/%d rays resolved.' %
                        (ref, piece_name, sample['minimum_sampled_mm'], sample['minimum_location_mm'],
                         sample['resolved_samples'], sample['sampled_facets']))
                if wall_axis is not None and piece_name in part_shapes:
                    try:
                        wall_sample = sampled_wall_thickness(
                            part_shapes[piece_name], max_samples=256, deflection_mm=0.3,
                            region_box=route_result['region_box_mm'], normal_axis=wall_axis,
                            normal_alignment_threshold=0.85)
                        if wall_sample['candidate_facets'] == 0:
                            wall_sample['status'] = 'no_wall_face_in_region'
                        elif wall_sample['resolved_samples'] == 0:
                            wall_sample['status'] = 'no_resolved_samples'
                        else:
                            wall_sample['status'] = 'sampled'
                        exit_wall_result['pieces'][piece_name] = wall_sample
                    except Exception as ex:
                        exit_wall_result['pieces'][piece_name] = {
                            'status': 'unavailable',
                            'error': '%s: %s' % (type(ex).__name__, ex),
                            'guaranteed_global_minimum': False,
                        }
                else:
                    exit_wall_result['pieces'][piece_name] = {
                        'status': 'no_selected_wall_axis' if wall_axis is None else 'piece_unavailable',
                        'guaranteed_global_minimum': False,
                    }
            if any(item.get('status') == 'sampled' for item in exit_wall_result['pieces'].values()):
                exit_wall_result['status'] = 'sampled'
            cable_exit_wall_thickness[ref] = exit_wall_result
        add('cable_path_wall_thickness', 'unverified',
            'Wall thickness was sampled at finer resolution around each cable envelope; all-surface values include tunnel edges and are not a guaranteed minimum.',
            cable_path_evidence,
            'Inspect thin sampled regions in FreeCAD and validate them with local feature geometry and application-specific strength/load cases.')
        exit_evidence = []
        for ref, route_result in sorted(cable_exit_wall_thickness.items()):
            for piece_name, sample in sorted(route_result.get('pieces', {}).items()):
                if sample.get('minimum_sampled_mm') is None:
                    exit_evidence.append('%s/%s selected-wall sample: %s.' %
                                         (ref, piece_name, sample.get('status', 'unavailable')))
                else:
                    exit_evidence.append(
                        '%s/%s selected-wall sample: %.4f mm at %s; %d/%d rays; cap reached=%s.' %
                        (ref, piece_name, sample['minimum_sampled_mm'], sample['minimum_location_mm'],
                         sample['resolved_samples'], sample['sampled_facets'], sample['sample_cap_reached']))
        add('cable_exit_wall_thickness', 'unverified',
            'A separate normal-aligned sample was taken on the selected cable-exit wall; it is a sampled wall-face thickness, not a guaranteed minimum or strength verdict.',
            exit_evidence,
            'Review this sidewall sample separately from tunnel-edge ligament readings; validate wall thickness with local mesh refinement, material limits and cable insertion/strain-relief load cases.')
        fem_tunnel_provenance = validate_strength_tunnel_provenance(
            strength_report, report, cable_gauge_bounds, cable_path_wall_thickness,
            auto_report, strength_read_error)
        add('fem_tunnel_provenance', fem_tunnel_provenance['status'],
            fem_tunnel_provenance['summary'], fem_tunnel_provenance['evidence'],
            fem_tunnel_provenance['next_step'])

    add('assembly_interference', 'unverified', 'Piece-to-piece mating and insertion/removal paths have not been proven by this check.',
        ['Designed lips, snaps and pegs require assembly-aware contact checks; simple pairwise intersection is insufficient.'],
        'Verify the assembled stack, snap engagement and straight removal path for every piece.')
    add('fem_strength', 'unverified', 'No finite-element strength result is validated by this geometry check.',
        ['STEP validity does not prove stress, deflection, contact or fatigue margins.'],
        'Run cradl strength with application-specific load cases and review every wall, rib and flexure verdict.')
    add('process_calibration', 'unverified', 'Printer/resin shrinkage and fit are not established by this geometry check.',
        ['A print_scale alone is not proof that the intended process calibration is current.'],
        'Measure the calibration coupon using the intended printer, resin, orientation and cure process.')
    add('thermal_rf', 'unverified', 'Thermal and RF behaviour are outside this STEP geometry check.',
        ['Material HDT and antenna detuning require separate component/material evidence.'],
        'Review hot-component keep-outs and measure RF behaviour where the case surrounds an antenna.')

    counts = {key: sum(c['status'] == status for c in checks)
              for key, status in (('blockers', 'blocker'), ('review', 'review'),
                                  ('unverified', 'unverified'), ('passed', 'pass'))}
    status = ('blocked' if counts['blockers'] else 'review' if counts['review']
              else 'unverified' if counts['unverified'] else 'verified')
    return {
        'verification_version': VERSION,
        'status': status,
        'geometry_integrity_passed': counts['blockers'] == 0,
        'ready_to_print': False,
        'counts': counts,
        'parts': part_results,
        'connector_port_frames': connector_port_frames,
        'fem_port_provenance': fem_port_provenance,
        'fem_force_direction_provenance': fem_force_direction_provenance,
        'fem_tunnel_provenance': fem_tunnel_provenance if 'fem_tunnel_provenance' in locals() else {
            'status': 'pass' if not cable_routes else 'unverified',
            'routes_checked': 0, 'loads_checked': 0, 'load_regions': [],
            'evidence': ['No cable-exit tunnel verifier input was required.'] if not cable_routes else
                        ['Tunnel FEM provenance was not evaluated.'],
            'summary': 'No cable-exit tunnel FEM region required checking.' if not cable_routes else
                       'Cable-exit tunnel FEM provenance could not be evaluated.',
            'next_step': None if not cable_routes else 'Review the local cable-path wall sample and FEM tunnel report.',
        },
        'wall_thickness': wall_thickness,
        'cable_path_wall_thickness': cable_path_wall_thickness,
        'cable_exit_wall_thickness': cable_exit_wall_thickness,
        'cable_routes': cable_route_results if isinstance(cable_routes, list) else [],
        'cable_gauge_bounds_case_step_mm': cable_gauge_bounds,
        'checks': checks,
    }


def main():
    out_dir = os.path.abspath(os.environ.get('CRADL_OUT', ''))
    if not out_dir or out_dir == os.path.abspath('.'):
        print('cradl_verify.py: CRADL_OUT must name the existing build output directory', file=sys.stderr)
        return 2
    config = None
    config_path = os.environ.get('CRADL_CONFIG')
    if config_path and os.path.isfile(config_path):
        try:
            with open(config_path, encoding='utf-8') as stream:
                config = json.load(stream)
        except Exception as ex:
            print('cradl_verify.py: config unreadable: %s: %s' % (type(ex).__name__, ex), file=sys.stderr)
            return 2
    try:
        result = verify(out_dir, config)
    except Exception as ex:
        result = {
            'verification_version': VERSION,
            'status': 'blocked',
            'geometry_integrity_passed': False,
            'ready_to_print': False,
            'counts': {'blockers': 1, 'review': 0, 'unverified': 0, 'passed': 0},
            'parts': {},
            'checks': [{'id': 'verifier_internal', 'status': 'blocker',
                        'summary': 'The geometry verifier could not complete.',
                        'evidence': ['%s: %s' % (type(ex).__name__, ex)],
                        'next_step': 'Inspect the verifier exception and rerun after correcting the build output.'}],
        }
    path = os.path.join(out_dir, 'verify.json')
    with open(path, 'w', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print('CRADL geometry verification: %s (%d blockers, %d review items, %d unverified gates)' %
          (result['status'].upper(), result['counts']['blockers'],
           result['counts']['review'], result['counts']['unverified']), flush=True)
    print('wrote %s' % path, flush=True)
    return 1 if result['counts']['blockers'] else 0


# FreeCADCmd executes scripts in its own startup context; the case builder uses the
# same environment-triggered convention. Do not silently exit without a verification artifact.
if __name__ == '__main__' or 'CRADL_OUT' in os.environ:
    sys.exit(main())
