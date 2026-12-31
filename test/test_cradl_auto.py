#!/usr/bin/env python3
"""test_cradl_auto.py -- first-pass synthesis is evidence-gated, repeatable and non-mutating."""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import cradl_auto as ca  # noqa: E402
import cradl_kicad as ck  # noqa: E402
import cradl_plan as cp  # noqa: E402
import cradl_rules as cr  # noqa: E402
from window_fixtures import BOARD  # noqa: E402

fails = 0


def check(name, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', name, detail), flush=True)
    fails += not ok


board = ck.read_board_text(BOARD)
by_ref = {fp['ref']: fp for fp in board['footprints']}
# Stand-ins for model references on a board whose geometry is resolved by the test build.
by_ref['J1']['models'] = ['usb-c-body.step', 'usb-c-shell.step']
by_ref['SW1']['models'] = ['tactile-switch.step']
by_ref['U1']['models'] = ['esp32-module.step']
by_ref['U1']['keepouts'] = [{'name': 'antenna', 'box': [21.0, 15.0, 39.0, 21.0]}]
source_board = copy.deepcopy(board)
config = {'fasten': 'screws', 'material': {'catalog': 'materials/resins.json', 'name': 'Blu'}}
source_config = copy.deepcopy(config)

result = ca.synthesize(board, config)
decisions = {d.get('id'): d for d in result['decisions']}
derived_fps = {fp['ref']: fp for fp in result['board']['footprints']}
check('synthesis does not mutate source board or config',
      board == source_board and config == source_config)
check('model-backed USB-C candidate creates an actual opening spec',
      any(o['ref'] == 'J1' and o['wall'] == 'right' and o['shape'] == 0.5
          for o in result['board']['openings'])
      and derived_fps['J1']['fields']['CRADL_OPENING'] == 'right shape+0.5',
      str([o for o in result['board']['openings'] if o['ref'] == 'J1']))
check('model-backed tactile switch adds a flap to derived config',
      len(result['config'].get('buttons', [])) == 1
      and result['config']['buttons'][0]['name'] == 'SW1'
      and result['config']['buttons'][0]['piece'] == 'back',
      str(result['config'].get('buttons')))
check('antenna pocket comes from its own keep-out, not its courtyard',
      any(p['name'] == 'CRADL pocket (U1 antenna)' and p['box'] == [21.0, 15.0, 39.0, 21.0]
          for p in result['board']['pockets']),
      str(result['board']['pockets']))
check('automatic decisions retain evidence and state that applied features still need review',
      all(d.get('evidence') and d.get('status') == 'applied' and d.get('review_required') is True
          for d in result['decisions'] if d.get('kind') in ('opening', 'button', 'pocket')),
      str([(d.get('id'), d.get('status'), d.get('review_required')) for d in result['decisions']]))

# Without a physical model, a connector proposal is recorded but not cut into the derived case.
no_model = copy.deepcopy(board)
next(fp for fp in no_model['footprints'] if fp['ref'] == 'J1')['models'] = []
skipped = ca.synthesize(no_model, {'fasten': 'screws'})
skip_decision = next(d for d in skipped['decisions'] if d.get('id') == 'opening:J1')
check('connector without a model is left for review instead of cutting a guessed opening',
      skip_decision['status'] == 'review'
      and 'No 3D model' in skip_decision['reason']
      and not any(o['ref'] == 'J1' for o in skipped['board']['openings']))

# Even with an explicit display role and a model, the courtyard cannot stand in for active pixels.
display_board = copy.deepcopy(board)
display = copy.deepcopy(next(fp for fp in display_board['footprints'] if fp['ref'] == 'U1'))
display.update({'ref': 'DS1', 'lib': 'Display:OLED', 'value': 'OLED display',
                'role': 'display', 'models': ['oled.step'], 'courtyard': [44.0, 18.0, 56.0, 26.0],
                'keepouts': []})
display_board['footprints'].append(display)
display_result = ca.synthesize(display_board, {'fasten': 'screws'})
display_decision = next(d for d in display_result['decisions'] if d.get('id') == 'window:DS1')
check('display role does not turn the courtyard into a screen aperture',
      display_decision['status'] == 'review'
      and 'active/viewing-area outline' in display_decision['reason']
      and not any(w['name'].endswith('DS1') for w in display_result['board']['windows']))

# Snap closure defaults only when the user explicitly selected snap, and preserves all overrides.
snap_cfg = {'fasten': 'snap', 'lip': {'clear': 0.2, 'custom_note': 'keep'}, 'snap': {'width': 8.0}}
snap_source = copy.deepcopy(snap_cfg)
snap_result = ca.synthesize(board, snap_cfg, auto_features=False)
check('snap profile fills missing lip settings but preserves explicit lip and snap overrides',
      snap_cfg == snap_source
      and snap_result['config']['lip'] == {
          'clear': 0.2, 'custom_note': 'keep', 'height': 1.5, 'radius': 0.6, 'thickness': 0.6
      }
      and snap_result['config']['snap'] == {'width': 8.0, 'style': 'inside'},
      str((snap_result['config'].get('lip'), snap_result['config'].get('snap'))))
check('snap default is marked provisional for resin/load review',
      any(d.get('id') == 'fastening.snap_lip.v1' and d.get('status') == 'applied_provisional'
          and d.get('review_required') for d in snap_result['decisions']))
check('explicit wall-slit snap style is retained but flagged for strength review',
      any(d.get('id') == 'fastening.snap_wall_style.review.v1'
          for d in ca.synthesize(board, {'fasten': 'snap', 'lip': {'height': 1.5},
                                        'snap': {'style': 'wall'}}, auto_features=False)['decisions']))


# An interior connector explicitly intended for exterior access gets a board-space cable route,
# but the route remains review-only until FreeCAD checks the swept cable against STEP solids.
access_board = copy.deepcopy(board)
access_fp = copy.deepcopy(by_ref['J1'])
access_fp.update({
    'courtyard': [10.0, 15.0, 18.0, 25.0],
    'models': ['usb-c-receptacle.step'],
    'fields': {
        'CRADL_ACCESS_INTENT': 'external',
        'CRADL_CABLE_PROFILE': 'usb-c-avpro-20gbps',
        'CRADL_CABLE_EXIT': 'right',
    },
})
access_board['footprints'] = [access_fp]
access_board['openings'] = []
access_board['pockets'] = []
access_board['windows'] = []
access_board['rule_areas'] = []
access_config = {'fasten': 'screws'}
access_result = ca.synthesize(access_board, access_config)
access_decision = next(d for d in access_result['decisions'] if d.get('kind') == 'cable_route')
access_route = access_result['board'].get('cable_routes', [{}])[0]
check('interior externally accessible connector gets a straight cable route to the right wall',
      access_decision['status'] == 'planned_review'
      and access_route.get('route_kind') == 'straight'
      and access_route.get('wall') == 'right'
      and access_route.get('points') == [[18.0, 20.0], [60.05, 20.0]],
      str((access_decision, access_route)))
check('route plan retains cable profile, passage dimensions and exact STEP-verification requirement',
      access_route.get('profile_id') == 'usb-c-avpro-20gbps'
      and access_route.get('slot_width_mm') == 6.3
      and access_route.get('geometry_confidence') == 'low'
      and 'STEP' in access_route.get('geometry_basis', '')
      and access_decision.get('review_required') is True)
check('route candidate does not masquerade as an applied case cut',
      not access_result['board'].get('openings')
      and access_decision['action'].get('cable_route', {}).get('status') == 'candidate')
check('connector route planning does not mutate original board or config',
      access_fp['fields']['CRADL_ACCESS_INTENT'] == 'external'
      and access_config == {'fasten': 'screws'})


route_preview = cp.plan(access_board, access_config)
route_preview_shapes = [shape for shape in route_preview if shape.get('kind') == 'cable_route']
check('KiCad plan preview draws the candidate cable centerline and labels it unverified',
      len(route_preview_shapes) == 1
      and route_preview_shapes[0].get('polyline') == access_route.get('points')
      and 'UNVERIFIED' in route_preview_shapes[0].get('label', '')
      and route_preview_shapes[0].get('wall') == 'right',
      str(route_preview_shapes))

missing_exit_board = copy.deepcopy(access_board)
missing_exit_board['footprints'][0]['fields'].pop('CRADL_CABLE_EXIT')
missing_exit = ca.synthesize(missing_exit_board, access_config)
missing_exit_decision = next(d for d in missing_exit['decisions'] if d.get('kind') == 'cable_route')
check('missing cable-exit direction remains a review blocker, not an inferred orientation',
      missing_exit_decision['status'] == 'review'
      and 'CRADL_CABLE_EXIT' in missing_exit_decision['reason']
      and not missing_exit['board'].get('cable_routes'))

internal_board = copy.deepcopy(access_board)
internal_board['footprints'][0]['fields']['CRADL_ACCESS_INTENT'] = 'internal'
internal_result = ca.synthesize(internal_board, access_config)
check('connector explicitly marked internal does not receive an exterior route',
      not internal_result['board'].get('cable_routes')
      and not [d for d in internal_result['decisions'] if d.get('kind') == 'cable_route'])

# FEM mesh convergence must compare the same application loads on unchanged geometry.
coarse = {
    'resins': [{
        'rows': [
            {'load': 'thumb front', 'governs': 'front', 'stress_mpa': 12.0, 'deflection_mm': 0.18},
            {'load': 'grip wall', 'governs': 'wall', 'stress_mpa': 18.0, 'deflection_mm': 0.24,
             'tunnel_ref': 'J10', 'tunnel_region_status': 'sampled_refined',
             'tunnel_stress_mpa': 14.0, 'tunnel_element_count': 155,
             'tunnel_max_element_edge_mm': 0.27, 'tunnel_target_element_mm': 0.3},
        ]
    }]
}
fine = {
    'resins': [{
        'rows': [
            {'load': 'thumb front', 'governs': 'front', 'stress_mpa': 12.6, 'deflection_mm': 0.184},
            {'load': 'grip wall', 'governs': 'wall', 'stress_mpa': 18.7, 'deflection_mm': 0.246,
             'tunnel_ref': 'J10', 'tunnel_region_status': 'sampled_refined',
             'tunnel_stress_mpa': 14.7, 'tunnel_element_count': 1260,
             'tunnel_max_element_edge_mm': 0.14, 'tunnel_target_element_mm': 0.15},
        ]
    }]
}
coarse_metrics = ca.strength_mesh_metrics(coarse)
fine_metrics = ca.strength_mesh_metrics(fine)
mesh_check = ca.compare_mesh_metrics(coarse_metrics, fine_metrics, 10.0)
check('mesh refinement is accepted when every configured load changes by no more than tolerance',
      mesh_check['converged'] is True and mesh_check['worst_delta_percent'] < 10.0,
      str(mesh_check))

not_converged = copy.deepcopy(fine_metrics)
not_converged['grip wall [wall]']['stress_mpa'] = 22.0
not_converged['grip wall [wall]']['tunnel_stress_mpa'] = 20.0
mesh_check = ca.compare_mesh_metrics(coarse_metrics, not_converged, 10.0)
check('mesh refinement remains unresolved when a local stress peak moves materially',
      mesh_check['converged'] is False and mesh_check['worst_delta_percent'] > 10.0,
      str(mesh_check))

changed_loads = dict(fine_metrics)
changed_loads['missing grip case [wall]'] = changed_loads.pop('grip wall [wall]')
mesh_check = ca.compare_mesh_metrics(coarse_metrics, changed_loads, 10.0)
check('mesh levels cannot be compared if the configured load set changed',
      mesh_check['converged'] is False and mesh_check['missing_loads'] == ['grip wall [wall]']
      and mesh_check['added_loads'] == ['missing grip case [wall]'],
      str(mesh_check))

try:
    ca.strength_mesh_metrics({'resins': [{'rows': [{'load': 'bad'}]}]})
    malformed_metrics_failed = False
except ValueError:
    malformed_metrics_failed = True
matching_mesh_check = ca.compare_mesh_metrics(coarse_metrics, fine_metrics, 10.0)
check('mesh convergence includes tunnel-corridor stress for cable-port loads',
      'tunnel_stress_mpa' in coarse_metrics['grip wall [wall]']
      and matching_mesh_check['converged']
      and 'tunnel_stress_mpa' in matching_mesh_check['by_load']['grip wall [wall]'], str(matching_mesh_check))
missing_tunnel_metric = copy.deepcopy(coarse)
missing_tunnel_metric['resins'][0]['rows'][1]['tunnel_stress_mpa'] = None
try:
    ca.strength_mesh_metrics(missing_tunnel_metric)
    missing_tunnel_rejected = False
except ValueError:
    missing_tunnel_rejected = True
check('cable-port load cannot enter mesh convergence without a refined tunnel-region stress metric',
      missing_tunnel_rejected)
legacy_metrics = ca.strength_mesh_metrics({'resins': [{'rows': [
    {'load': 'thumb', 'governs': 'front', 'stress_mpa': 4.0, 'deflection_mm': 0.1}
]}]})
check('ordinary non-cable load convergence remains compatible without tunnel metrics',
      legacy_metrics == {'thumb [front]': {'stress_mpa': 4.0, 'deflection_mm': 0.1}})
check('mesh convergence compares local tunnel stress for cable-port loads',
      'tunnel_stress_mpa' in coarse_metrics['grip wall [wall]']
      and 'tunnel_stress_mpa' in mesh_check['by_load']['grip wall [wall]'], str(mesh_check))
missing_tunnel_metric = copy.deepcopy(coarse)
missing_tunnel_metric['resins'][0]['rows'][1]['tunnel_stress_mpa'] = None
try:
    ca.strength_mesh_metrics(missing_tunnel_metric)
    missing_tunnel_rejected = False
except ValueError:
    missing_tunnel_rejected = True
check('cable-port loads cannot enter convergence without a refined tunnel stress sample',
      missing_tunnel_rejected)
missing_refinement_metrics = dict(fine_metrics)
missing_refinement_metrics['grip wall [wall]'] = dict(missing_refinement_metrics['grip wall [wall]'])
missing_refinement_metrics['grip wall [wall]'].pop('tunnel_stress_mpa')
check('mesh comparison refuses a corridor metric that disappears between levels',
      ca.compare_mesh_metrics(coarse_metrics, missing_refinement_metrics, 10.0)['converged'] is False)
check('incomplete FEM records are not treated as mesh convergence', malformed_metrics_failed)


# Connector access intent and manufacturer-specific cable profiles are explicit inputs, not guesses.
check('connector access intent distinguishes external, internal and unspecified states',
      cr.connector_access_intent('external') == ('external', None)
      and cr.connector_access_intent('internal') == ('internal', None)
      and cr.connector_access_intent('') == ('unspecified', None)
      and cr.connector_access_intent('maybe') == (None, 'maybe'))
usb_c = cr.resolve_cable_profile('usb-c-avpro-20gbps', 0.25)
check('USB-C cable passage includes radial clearance and preserves the profile bend radius',
      usb_c['cable_diameter_mm'] == 5.8 and usb_c['slot_diameter_mm'] == 6.3
      and usb_c['minimum_bend_radius_mm'] == 30.0 and usb_c['review_required'] is True,
      str(usb_c))
hdmi = cr.resolve_cable_profile('hdmi-type-a-extron-ultra', 0.3)
check('HDMI cable passage is sized from its selected manufacturer profile',
      hdmi['slot_diameter_mm'] == 6.3 and hdmi['minimum_bend_radius_mm'] == 20.3)
custom = cr.resolve_cable_profile('custom', 0.2, cable_diameter_mm=4.0,
                                  minimum_bend_radius_mm=18.0)
check('custom cable passage requires and retains explicit diameter and bend-radius inputs',
      custom['slot_diameter_mm'] == 4.4 and custom['minimum_bend_radius_mm'] == 18.0)
custom_without_bend = cr.resolve_cable_profile('custom', 0.2, cable_diameter_mm=4.0)
check('custom cable without a supplied bend radius remains explicitly unknown',
      custom_without_bend['minimum_bend_radius_mm'] is None
      and custom_without_bend['review_required'] is True)
for args in (
    ('unknown-profile', 0.2, None, None),
    ('custom', -0.1, 4.0, 18.0),
    ('custom', 0.2, None, 18.0),
    ('custom', 0.2, 4.0, 0.0),
):
    try:
        cr.resolve_cable_profile(*args)
        invalid_profile_rejected = False
    except ValueError:
        invalid_profile_rejected = True
    check('invalid/incomplete cable profiles fail closed: %s' % (args,), invalid_profile_rejected)

sys.exit(1 if fails else 0)
