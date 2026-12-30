#!/usr/bin/env python3
"""cradl_resins.py -- CRADL's resin catalog (materials/resins.json) read: each resin's strength (yield,
else tensile), stiffness, heat deflection and elongation, from its sheet's figures. No numpy, so the
KiCad window and the preview read it too; cradl_strength.py uses it for the strength check.
"""
import json
import re


def lower(v):
    """a sheet's value: a number, or 'a-b' (the lower end)"""
    if isinstance(v, (int, float)):
        return float(v)
    m = re.match(r'\s*([0-9.]+)', str(v))
    return float(m.group(1)) if m else None


def flat(mech):
    """the mechanical table, or its most-cured column where a sheet gives several cure states"""
    if any(isinstance(v, dict) for k, v in mech.items() if k != 'methods'):
        cols = [k for k, v in mech.items() if isinstance(v, dict) and k != 'methods']
        return mech[cols[-1]]
    return mech


def strength_of(mech):
    m = flat(mech)
    for k in ('tensile_yield_mpa', 'tensile_mpa', 'tensile_break_mpa'):
        if k in m and lower(m[k]):
            return lower(m[k]), k
    return None, None


def modulus_of(mech):
    m = flat(mech)
    for k in ('youngs_modulus_mpa', 'tensile_modulus_mpa', 'flexural_modulus_mpa', 'flexural_modulus_mpa_corrected'):
        if k in m and lower(m[k]):
            return lower(m[k]), k
    return None, None


def snap_strain(strength_mpa, modulus_mpa, factor=0.6):
    """the strain a snap may bend to, again and again: a fraction of the yield strain (yield over
    modulus). 0.6 is the usual figure for a snap meant to be opened as well as closed"""
    return factor * strength_mpa / modulus_mpa


def snap_length(t, y, strain):
    """a cantilever snap's length (mm) for a hook that deflects it y, its root t thick, bending to
    no more than strain at the root: from strain = 1.5 t y / L^2 (a beam of constant section,
    loaded at its free end)"""
    return (1.5 * t * y / strain) ** 0.5


def resins(catalog):
    data = json.load(open(catalog))
    out = []
    for r in data['resins']:
        s, sk = strength_of(r.get('mechanical', {}))
        e, ek = modulus_of(r.get('mechanical', {}))
        if s and e:
            hdt = None
            m = flat(r['mechanical'])
            for k in ('hdt_c_0_455mpa', 'hdt_c_0_45mpa', 'hdt_c'):
                if k in m:
                    hdt = lower(m[k])
                    break
            out.append({'name': '%s %s' % (r['maker'], r['name']), 'strength': s, 'strength_key': sk,
                        'modulus': e, 'modulus_key': ek, 'hdt': hdt,
                        'elongation': lower(m.get('elongation_break_pct', 'nan') or 'nan') if 'elongation_break_pct' in m else None})
    return out
