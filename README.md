# CRADL: Conformal Relief And Direct-contact Layout

A way of making a board and its 3D-printed case together, and the tools that do it: the case is
generated from a KiCad board, touches the board directly (solder mask against resin), is relieved
conformally round everything that stands off it, and its walls are as thick as its resin needs for
the loads it meets, with ribs where there is no room.

    cradl build BOARD.kicad_pcb CRADL.json OUTDIR      # automatic design, strength sizing, rebuild and verification
    cradl build --manual BOARD.kicad_pcb CRADL.json OUTDIR  # legacy one-pass geometry build
    cradl auto BOARD.kicad_pcb CRADL.json OUTDIR       # explicit alias for automatic build
    cradl verify OUTDIR [CRADL.json]                    # inspect the exported STEP case: OUTDIR/verify.json
    cradl strength CRADL.json OUTDIR [--all] [--apply] [--fine 0.6]   # its walls, from its resin
    cradl calibrate make|measure ...                   # the shrinkage calibration print
    cradl render BOARD.kicad_pcb OUTDIR OUT.png --view front|back|exploded   # the case on the board
    cradl export OUTDIR CRADL.json PRINTDIR            # STL and STEP to print, scaled once calibrated
    cradl suggest BOARD.kicad_pcb [CRADL.json]         # what CRADL proposes for each part
    cradl preview BOARD.kicad_pcb CRADL.json [OUTDIR]  # the case's shapes, flat, board coordinates
    cradl board BOARD.kicad_pcb OUT.json               # what CRADL reads from a board
    cradl assess BOARD.kicad_pcb [CRADL.json] [--json] [--strict]  # pre-build design gates

The KiCad plugin as a Plugin and Content Manager package: `python3 tools/package.py` writes
`dist/CRADL-<version>-pcm.zip`; in KiCad, Plugin and Content Manager > Install from File...
    cradl tools                                        # the kicad-cli, FreeCAD and FEM Python it found

`cradl` finds an installed FreeCAD and kicad-cli itself (or CRADL_FREECADCMD, CRADL_KICAD_CLI) and
a Python with gmsh and scikit-fem (CRADL_FEM_PYTHON); `--json` before the command gives progress
as JSON lines (for the KiCad plugin, `doc/PLUGIN.md`). The board is read from the `.kicad_pcb`
file (`cradl_kicad.py`): no KiCad Python needed (`cradl_board.py`, the older pcbnew reader, stays
for comparison). `cradl.sh` does the build's steps from a shell.

**CI FEM profile versus desktop use:** GitHub Actions provisions its own `CRADL_FEM_PYTHON`
virtual environment and runs a test-only cable-port simulation with a synthetic 1 N load, a fixed
three-level mesh schedule and CI-specific subprocess/job timeouts. Those settings exercise the
solver and geometry in a bounded, repeatable hosted-runner job; they are not recommended desktop
defaults, project load assumptions, or a product design profile. Desktop use should be based on the
actual board, `CRADL.json`, material and evidenced loads, with mesh controls and resources selected
for that model and workstation. The CI schedule is defined in `test/test_cradl_cable_route.py`,
not as a universal project configuration. The solver's numerical convergence gates in
`cradl_strength.py`, however, are shared by CI and desktop invocations.

Needs KiCad (10; its Python and kicad-cli), FreeCAD (its freecadcmd; OpenCASCADE), and for
`cradl_strength.py` a Python with gmsh, scikit-fem, meshio, scipy, numpy and pyamg. Tests:
`python3 test/test_cradl_strength.py`, `python3 test/test_cradl_calibrate.py`, `python3 test/test_cradl_kicad.py`, `python3 test/test_cradl_render.py`, `python3 test/test_cradl_plugin.py`, `python3 test/test_cradl_suggest.py`, `python3 test/test_cradl_window.py`, `python3 test/test_cradl_tabs.py`, `python3 test/test_cradl_assess.py`, `python3 test/test_cradl_auto.py`, `python3 test/test_cradl_package.py`, `python3 test/test_cradl_case_access.py` (a real build: kicad-cli and FreeCAD), `python3 test/test_cradl_verdict.py`; against a real KiCad, unattended (Xvfb, the plugin's Python): `python3 test/test_cradl_live.py BOARD.kicad_pcb [CRADL.json]` (its mesh checks skip without gmsh and scikit-fem);
mutation checks: `FEM_PYTHON=<a Python with gmsh> python3 tools/mutants.py test/mutants/cradl_strength.json`.

First made for the touch carrier of [gbagate](https://github.com/HelaFaye/gbagate)
(`hw/carrier-touch`, `doc/CARRIER.md`), which pins this repository as `tools/cradl` and holds its
own case's numbers in `hw/carrier-touch/cradl.json`. Licensed GPL-3.0, as gbagate.

A KiCad plugin and window for CRADL are planned: `doc/PLUGIN.md`.

## The method

The name (24 December 2026) for how gbagate's touch carrier and its case
are made together: the case touches the board directly, its solder mask against
the resin, and is relieved conformally round everything that stands off the
board, so the board needs no standoffs on that side and the case holds it flat.
The board is laid out for it, and the case is generated from the board.

Searched before naming it (24 December 2026): KiCad-to-enclosure tools exist,
but none found does this. [TurboCase](https://codeberg.org/MartijnBraam/TurboCase)
([Hackaday](https://hackaday.com/2024/06/03/turbocase-generates-a-pcb-shell-for-you))
stands a board on posts and cuts openings for connectors flagged with a height;
[OpenSCAD parametric generators](https://makerworld.com/en/models/3109619) work
from measured board sizes; a [FreeCAD workflow](https://hackaday.com/2020/07/07/designing-3d-printed-enclosures-for-kicad-pcbs)
builds an enclosure by hand round KiCad's STEP. RevK's PCBCase (now on Codeberg,
which refused this session's address) generates cases from KiCad boards and may
be the nearest; it was not read.

What makes a board CRADL:

- **One side is flat for the case.** Everything that stands off that side
  (here: the Supermini, soldered flat on the back, and the through-hole joints)
  gets a recess the shape of its model, a clearance round it (0.25 mm until the
  resin's shrinkage is known).
- **What radiates gets air, not resin.** The antenna gets a pocket in the case,
  sized by simulation (cases `back`, `back_pocket*`).
- **The board is laid out with the case in mind**: tented vias and tracks may
  run where the case presses (solder mask on resin), lands for a flat module's
  castellations run past its edge where an iron can reach, connectors face
  openings in the walls.

## The tools

For any KiCad board (``):

    cradl.sh BOARD.kicad_pcb CRADL.json OUTDIR

1. `kicad-cli pcb export step --subst-models` exports the populated board: every
   part where KiCad puts it, the 3D models KiCad already has.
2. `cradl_board.py` (KiCad's Python) reads what the export does not say: the
   outline and thickness, the mounting holes, and the CRADL markers drawn on the
   board (below), into `OUTDIR/board.json`.
3. `cradl_case.py` (FreeCAD's `freecadcmd`: OpenCASCADE) makes the printed
   parts, `OUTDIR/back.step`, `OUTDIR/middle1.step`... and `OUTDIR/front.step`,
   in KiCad's 3D model frame (x = the
   board's X, y = minus its Y, z = 0 at its front), and `OUTDIR/report.json`.

To see it: gbagate's `hw/carrier-touch/render_case.py` puts the two halves on the board,
see-through, in place or pulled apart, for `kicad-cli pcb render`.

### The rules

- CRADL balances mechanical stability against a thin profile; it is not about
  more material. Each printed part is a skin: a plate a `back_wall` thick under
  the board where its back presses (the direct contact), each part's relief
  grown by a `wall` all round (so a bump follows a module instead of the whole
  back being as thick as its tallest part), the walls round the outline,
  bosses round the inserts and screws, a wall round each pocket; less the
  reliefs. `"skin": false` gives a solid block less the reliefs instead.
- The parts' extent: a box round the board's outline (edge clearance, walls)
  from below its lowest part to above its tallest, cut into printed parts at
  the parting planes
  (`splits`, mm above the board's front). One plane gives a back and a front;
  two pieces keep the profile and the part count down, and are the default.
  With a module stacked on the board (a screen on sockets), the space between
  the two boards stays open in two pieces, since both boards pass through it as
  the parts go together; a plane at the board's front and one under the module
  would make a third part, a frame round everything between the boards.
- Each relief opens towards the plane its part arrives from: in the bottom part
  upwards (the board is lowered in), in the top part downwards (it is lowered
  on), and in a part between two planes upwards for what touches the upper
  plane (it hangs from the module above) and downwards for the rest (it stands
  on the board below).
- Every part is relieved by its own shape: its solid grown by `clear`
  (OpenCASCADE's offset), and the volume it sweeps to the parting plane (a prism
  from each face that looks that way, run to the plane), so each half lifts
  straight off. Where the offset fails (KiCad's library models with rounded
  edges, often), that part takes its bounding box, grown and carried the same
  way; the report counts them. `"recess": "box"` gives every part its box
  (seconds, not minutes). The board is grown by `edge_clear` round its edge and
  not at all on its back: that face presses on the case.
- A part whose dimensions are not sure gets extra room along the axes in
  doubt: a footprint's `CRADL_TOLERANCE` field (`x 0.3 y 0.5 z 0.4`, any of the
  axes, or one number for all three), or `"tolerance": {"U1": "z 0.4"}` in the
  config. The grown part is copied, moved that far both ways along each axis
  (in steps where a feature is thinner than that), before the sweep; a box
  grows by it.
- Mounting holes: the screw's clearance and counterbore in the front half, a
  heat-set insert's hole in the back half under the board.

### The markers on the board

- A rule area named `CRADL pocket ...`: air in the case on that side (back if
  on B.Cu, front if on F.Cu), from the board to the outer wall less its
  thickness: over an antenna. Size it by simulation (gbagate's `hw/sim/antenna_placement.py`).
- A rule area named `CRADL window ...`: a hole through that side's cover (a
  display's active area).
- Jumpers (a reference JP, SJ, SB or JMP, or a library or value naming a jumper
  or solder bridge): each gets an open hole straight out through its side of the
  case, its courtyard grown by `access.margin` (1 mm), at least `access.min`
  (3 mm) across: room for tweezers or an iron's tip. Unless something else in
  the case is in the way (a module plugged on it, a board over it): then no hole,
  and the report's `access` names what. A footprint's `CRADL_ACCESS` field:
  `none` (no hole), `open` (a hole, though not a jumper), `WxH` (its size);
  `access_points` in the config for a jumper that is not a footprint (a module's).
- A footprint field `CRADL_OPENING` = `top|bottom|left|right [WxH] [:part]`: a
  hole through that wall, from the face of what the footprint's model has at
  that edge (a connector's mouth) outwards, W x H mm if given, else the part
  grown by `plug_margin`; with `shape` (`shape+0.5` for a margin), the part's own
  outline where it meets the wall (sliced just inside the edge, the outer wire
  of the biggest piece: a sheet-metal shell's outline) grown by the margin
  (`shape_margin`, 0.5), so the cutout is moulded to the connector;
  `:part` picks the model files whose names contain it (a module whose model
  has several files). If nothing of the model reaches the edge (a cable leaving
  a connector inside), the opening runs from the whole model to the wall.
- A footprint field `CRADL_ROLE` overrides automatic component-name matching:
  `connector`, `button`, `radio`, or `display` selects that feature rule;
  `ignore` suppresses automatic suggestions for that footprint; an empty
  field means automatic inference. Unknown values are reported as a
  classification blocker instead of silently falling back to a guess. The
  override improves feature classification only: it does not prove the
  connector mouth, switch actuator, antenna region, or display active area.
  The KiCad window exposes this choice in the Selected part panel.

The rule areas restrict nothing (no keep-out, no routing effect); the fields
are hidden.

### The numbers (`CRADL.json`)

`splits` (parting planes above the board's front, a list; `split` for one),
`skin` (true), `clear` (0.25), `edge_clear`
(0.3), `wall` (1.6), `back_wall` (1.0), `top_wall` (1.2), `plug_margin` (1.8),
`shape_margin` (0.5),
`screw` ([3.4, 6.2, 2.2]: clearance, counterbore diameter and depth), `insert`
([4.0, 4.6]: hole, depth), `tolerance` (by reference, as above), `recess`
(`shape` or `box`). Any left out take these defaults.

### Connector mating access and cable egress

Connector classification is not an instruction to expose a connector. An automatic exterior opening
or cable route is proposed only when `CRADL_ACCESS_INTENT=external`; `internal` and an unset intent
produce no automatic exterior cut. The selected `CRADL_CABLE_EXIT` direction determines which wall
is eligible—CRADL never substitutes the nearest wall for the requested mating side. The current
direct-aperture candidate threshold is 1.0 mm from the matching board edge, measured from the
footprint courtyard; this is only a routing heuristic, not proof that the physical mating face reaches
the case wall. An externally accessible connector is then handled in one of two ways:

- If its actual mating face and plug-insertion envelope can meet an exterior face directly, create a
  local mating-side aperture whose boundary follows the resolved interface geometry.
- If the connector is recessed inside the assembly, route a cable slot from the connector's cable
  exit to a suitable case wall. Size the passage from the selected cable's outside diameter plus
  radial fit clearance, and keep the route within the cable's minimum bend radius.

The slot is a routed passage through the case, not merely an enlarged connector opening. Its swept
volume must avoid component solids, support/contact features, fasteners and structurally critical
regions. Final STEP geometry must prove the cable can pass; a board-edge distance estimate is not
enough.

The versioned `connector.access_path.v1` rule and cable-profile resolver currently include
manufacturer-specific examples: a 5.8 mm USB-C cable, a 5.5 mm USB-A-to-USB-C cable, a 5.7 mm
HDMI Type-A cable and a 6.2 mm RJ45 Cat 6 cable, each with its cited manufacturer's minimum bend
radius where specified. These are sample cable products, not universal cable-family dimensions.
Unknown cables require an explicit cable diameter and bend-radius input. The calculated passage
diameter is the cable diameter plus twice the selected radial clearance.

Connector routing metadata is recorded on each footprint with these fields:

- `CRADL_ACCESS_INTENT`: `external` or `internal`. Unset means unspecified; CRADL never assumes
  that every connector must be exposed.
- `CRADL_CABLE_PROFILE`: one of the versioned sample profiles or `custom`.
- `CRADL_CABLE_EXIT`: `left`, `right`, `top` or `bottom`, relative to the KiCad board frame.
- `CRADL_CABLE_DIAMETER`, `CRADL_CABLE_BEND_RADIUS`, `CRADL_CABLE_CLEARANCE`: optional custom
  dimensions and radial fit clearance, in millimetres.

These are independent of `CRADL_ACCESS`, which continues to mean jumper or service access holes.

**Implementation status:** the KiCad editor captures these fields; the parser preserves
them. Suggestions require explicit external intent and a selected exit side; a near-wall side gets a
model-derived mating-opening candidate, while a recessed side gets a review-only 2D cable-route
candidate displayed on the KiCad plan layer as UNVERIFIED. On build, FreeCAD resolves the connector's
directional planar face from its
actual STEP solid and replans from the measured face center and Z height. It then creates a solid,
bend-radius-aware cable envelope, checks it against the other assembly solids, PCB, ribs, contact
stops, button flaps, fasteners and snap features, and cuts it through the affected conformal case
piece(s). CRADL exports the exact cable envelope as a gauge STEP; `cradl verify` reimports it and
checks that it clears every final case STEP piece. Missing/ambiguous STEP faces, blocked routes,
collisions, invalid sweeps or gauge intersections fail the build instead of silently omitting the
requested passage.

Direct mating apertures can be checked against an optional, real plug STEP envelope. Set
`CRADL_MATING_MODEL` to a relative or absolute STEP path and, if necessary, set
`CRADL_MATING_ROLL` to rotate the plug about the connector axis. The plug model datum convention is
strict: local X=0 is the mating plane, the plug extends in +X, and the mating-plane centre is Y=Z=0.
CRADL aligns that datum to the connector's resolved outward STEP face, exports a separate gauge and
checks it against every completed case piece. Without a plug model the aperture remains unverified;
the connector shell's own outline is not treated as a substitute for the mating plug.

Local wall-thickness and structural adequacy around a generated passage also remain separate
verification gates; a geometrically clear tunnel or plug gauge is not proof of print readiness.


### Automatic first-pass case design

`cradl build BOARD.kicad_pcb CRADL.json OUTDIR` now runs the design workflow, not just the CAD
export. It reads explicit board markers and model references, adds only evidence-backed first-pass
features to a derived board manifest, and writes a derived config. Source PCB and source JSON are
never edited.

It automatically applies a connector opening only when the connector candidate has a model and
enough geometry evidence for the builder to cut from the exported STEP. It adds a button flap only
for a model-backed switch candidate; the case builder then checks the actual solids beneath the flap
and derives the hinge from the selected resin. Antenna pockets use footprint antenna keep-outs or a
named antenna rule area, never a radio module's courtyard. Existing explicit windows, pockets,
openings, tolerance fields, access fields and contact stops are preserved. A display courtyard is
not treated as the active screen area; add an explicit CRADL window marker for that.

When the user selects `fasten: snap`, CRADL fills missing lip dimensions from the versioned
GBAGate-derived starting profile (1.5 mm lip height, 0.1 mm lip clearance, 0.6 mm lip thickness and
radius) and selects the inside-tab style when no style is specified. This is provisional design
input, not a universal resin/strength guarantee; it remains visible in `OUTDIR/auto.json` for
review. An explicit wall-slit style is retained but flagged because the carrier's load iterations
showed the outer-wall weakness.

When `loads` are present in the config, CRADL runs the existing FEM sizing tool, applies the wall
and rib recommendations, rebuilds the case, and repeats for at most five iterations by default.
A non-changing config is the wall/rib sizing fixed point; it is not by itself proof of stress
convergence. After the geometry stops changing, CRADL runs up to three FEM mesh levels on the
same final geometry (the initial 1.4/0.6 mm mesh, then progressively finer levels by default) and
compares per-load peak stress and deflection. The default convergence tolerance is 10% between
successive levels and is adjustable with `--mesh-tolerance-percent`; use `--max-mesh-levels N`
to set the refinement bound. If stress/deflection still moves beyond tolerance, the load set
changes, the solver fails or the sizing loop reaches its limit, the generated case and all reports
are retained, but the command returns a non-zero result and does not claim strength convergence.
CRADL never invents application loads. Without configured loads, the geometry is still built and
verified, with strength left unverified.

The output workspace includes `board.source.json`, derived `board.json`, `CRADL.resolved.json`,
`synthesis.json`, `assessment.json`, each FEM iteration report, the normal builder report,
`verify.json`, and the top-level `auto.json` decision/handoff record. When no complete measured
calibration is present, it also generates `calibration/calibration.step`, `calibration.stl` and
`calibration.json` automatically. After the user fills in measured dimensions and applies the
calculated X/Y/Z scale, the next build automatically exports scaled `print/*_print.stl` and
`*_print.step` files. It never applies an unmeasured scale or labels the coupon as measured.
Use `--no-auto-features`
to build explicit markers/config only, `--max-strength-iterations N` to change the iteration
bound, `--size MM` and `--fine MM` to select the initial FEM mesh, `--max-mesh-levels N` and
`--mesh-tolerance-percent PCT` to control convergence, and `--render` to create an exploded
preview. `cradl build --manual` preserves the previous one-pass build path.

This is a deterministic geometry/sizing loop, not a proof of first-print fit. Mesh convergence,
minimum local wall thickness, full assembly/contact paths, fatigue, thermal/RF behaviour and
measured printer/resin calibration remain independent validation gates.

### Assess before building

Run `cradl assess BOARD.kicad_pcb [CRADL.json]` for a read-only design review before generating
the case. It reports hard blockers (invalid dimensions, unknown roles, missing required fastening
holes or unusable material data), review items (unmodeled components and heuristic feature
suggestions), and unverified gates (component model resolution, FEM results, process calibration
and final STEP geometry). Each item includes evidence and a next step. Use `--json` for automation
or `--strict` to return a non-zero status until build inputs and feature decisions are cleared.

The report deliberately does not claim that a successful CAD export makes a case printable.
Model paths still need resolving through KiCad, the built STEP parts need geometric checks, the
load cases need FEM results, and dimensional fit needs measurements from the intended print
process. The assessment is a conservative input gate, not a replacement for those checks.

### Verify after building

After `cradl build`, run `cradl verify OUTDIR [CRADL.json]`. CRADL re-imports every case STEP
piece through FreeCAD and compares solid validity, dimensions and volume against the builder
report. It also checks that requested connector openings have built spans, verifies optional cable
and physical plug gauges against every final case piece, checks that connector source/STEP port
coordinates agree with the recorded translation and that outward normals are finite unit vectors in
the case STEP axes, reports peg/component interferences, checks the recorded snap/button strain
limits, and identifies blocked service access or bounding-box recess approximations. Contradictory
port metadata is a blocker; incomplete legacy provenance stays unverified. If `strength.json` exists,
each port-targeted FEM result is cross-checked against the builder's source assembly-STEP point, final
case-STEP point, and outward normal including their explicit frame labels; stale or contradictory FEM
port provenance blocks that check. The version 5 verifier also compares cable-port FEM corridor gauge bounds,
analysis-region coordinates, exit-wall clipping, local tetrahedral stress/edge metrics, sampled ligament and
automatic local-stress convergence. Missing corridor evidence is unverified; contradictory geometry blocks;
coarse local mesh resolution is a review signal. The edge-to-sampled-ligament ratio is a resolution heuristic,
not a material strength limit or print-ready verdict. A bounded tessellated normal-ray screen
normal-ray screen records the minimum sampled wall thickness and its location for each case piece;
this is a sample, not a guaranteed global minimum.

Route-adjacent wall thickness is sampled at finer tessellation inside each imported cable-gauge corridor.
The verifier reports both all-surface tunnel-edge samples and a separate normal-aligned sample on the
selected exit wall, per connector and case piece. A case piece with no surface inside the corridor is
marked as such rather than treated as a failed measurement. The synthetic cable regression records an
approximately 0.301 mm tunnel-edge sample separately from the 1.600 mm selected-wall-normal sample.
Cable-port FEM refines a narrow region derived from the exact exported gauge STEP, records corridor peak
stress, tetra count and maximum tetra edge, and compares local stress across successively finer meshes.
Two local refinements after the sizing baseline are required before automatic convergence can be accepted.
These are local samples, not guaranteed minima or automatic strength verdicts. The complete result is
saved as `OUTDIR/verify.json`.

A missing, invalid or inconsistent STEP piece, a requested connector opening that was not built,
a peg clash, or a flexure over its recorded strain limit is a hard verification failure. Known
approximations and blocked service access remain explicit review items. The verifier does not claim
print readiness: minimum local wall thickness, assembly/contact paths, FEM strength, measured
printer/resin calibration, and thermal/RF behaviour remain separate checks. The route-local thickness report helps locate material thinned by a cable cut but does not certify a minimum ligament.

### Running it

KiCad 10 (`kicad-cli`, its Python) and FreeCAD (26.3 here). In a sandbox that
keeps `~/.config` read-only, point `KICAD_CONFIG_HOME`, `KICAD_CACHE_HOME`,
`FREECAD_USER_HOME` and `XDG_DATA_HOME`/`XDG_CONFIG_HOME`/`XDG_CACHE_HOME` at
writable folders. On the touch carrier (250 solids, 178 of them with extra
tolerance) the case takes about 5 minutes with shaped recesses, alongside a
Linux build on the same laptop, and 9 seconds with boxes. The cuts go in
batches of 150: one cut of thousands of tools ran out of memory.

### Things KiCad's export does that the tools allow for

- A model of several files is nested one level deeper, and a nested part's own
  shape is relative to its parent: parts are placed by their global placement.
- The board's body is a plain shape named `<board>_PCB`, thinner than the board
  (no copper or mask), not a part; a module of the same outline (the touch
  carrier's screen) is a part and one of the footprints' models.
- FreeCAD writes STEP without colour: renders show the case grey.

### Not yet

- Tolerance corners: between two axes the moved copies leave the corner a
  little short of a full box sum.
- The case is a plain box: no rounded corners, no draft angles, no snap fits.
- Openings are rectangular, sized by hand where a plug's overmold matters.
- The skin is the union of boxes round each part (grown by a wall), so its
  outside steps rather than following curves.
- Its wall thickness and ribs come from the material (Wall thickness from the material, below);
  heat, bosses, snap fits and fillets do not yet.

## Shrinkage: print it scaled, calibrate it once

Cured resin is smaller than its model: Siraya Tech gives about 6 % by volume, 1.5-2 % per axis,
for all its UV resins but Sculpt Ultra (`materials/resins.json` records it per resin). On a 90 mm
case that is 1.35-1.8 mm, far more than any clearance here, so a case is printed scaled up by
1 / (1 - s) per axis (the slicer's scale). The sheet's spread alone (0.5 % of 90 mm, +/- 0.2 mm) is
wider than a precise fit's gap: before a fit tighter than that, print one calibration part on the
printer and settings to be used, measure it cured, and set the scale from it.

### The calibration print (`cradl_calibrate.py`)

Made from the case's own board and config: a tray the board drops into (its walls the config's
edge clearance off the outline, the board resting on corner tabs), the board's mounting holes
where the board has them (insert holes along one long edge, screw clearance along the other), two
pillars as tall as the case's front piece, a comb of slots for the board's edge (its thickness plus
0-0.3 mm) and fins 0.6-1.6 mm thick. Print it unscaled, oriented and cured as the case will be;
measure it; `cradl_calibrate.py measure` fits each axis's shrinkage (least squares, the tray's
sizes and the holes' spans), gives the print scale, the holes' and fins' error beyond it and the
tightest slot the real board entered, and `--apply` writes `print_scale` into the config, so
`cradl_case.py` also exports each piece scaled for printing (`NAME_print.step`).

## Wall thickness from the material

`cradl_strength.py` answers how thick a case's walls must be: for its resin (from
`materials/resins.json`) and the loads it meets, the thinnest wall that carries each, and where
there is no room for that, a rib in its place.

- **Loads** are listed in the case's config (`loads`): a force (N) pushing on a patch of a piece's
  outer face, at a point on the board, a footprint, a pocket's centre or the middle of a side; optional
  `z_mm` sets the exact patch height for sidewall (+/-x, +/-y) loads in the exported case frame
  (z=0 at the board's front face); when the location is `port J10` or `port J11`, unset Z uses the
  measured STEP port height, otherwise it uses the piece's mid-height. `port REF` is available after
  the case build in the Loads tab and targets the actual resolved cable exit or mating face. Each
  governs one wall parameter (`back_wall`, `top_wall`, `wall`). `strength.json` retains the target
  `port REF`, its source assembly-STEP point, transformed final case STEP point, measured outward
  unit normal, applied patch height and force direction, separately from the peak-stress location.
  The Loads tab displays the outward normal as reference (for example, `outward +X`); it does not
  select the applied force direction. An optional `force_direction` supplies a finite unit XYZ vector in
  case STEP axes; it overrides the cardinal vector implied by `push`, while `push` continues to select the
  loaded face. Connector forces are not inferred: enter and validate insertion,
  withdrawal or cable-pull magnitudes from the actual application. `cradl verify` independently
  cross-checks every recorded FEM force vector against the originating load: unit length, finite
  components, the `case_step_axes` frame, explicit-versus-Push provenance, and agreement with the
  configured vector or cardinal Push direction. Missing legacy evidence remains unverified;
  contradictory vector provenance blocks verification. This is a traceability check, not a claim
  that the chosen force magnitude or mechanical model represents the real application. The touch carrier's: a thumb (20 N)
  on the back over the antenna's air pocket and over the Supermini, a finger (20 N) on the front's
  frame either side of the screen, a grip (30 N) squeezing the front's long side.
- **Solved** by finite elements (gmsh's mesh of each piece's STEP, quadratic tetrahedra in
  scikit-fem), the piece held at its screw and insert holes and resting, free to slide, on the board
  and the other piece.
- **Allowable**: the sheet's yield stress (else its tensile strength; the lower end of a range, the
  most-cured column) over a safety factor (3). **Deflection limit**: the clearance the skin keeps
  (past it, the wall touches what it clears).
- **Thickness**: a thin wall bends, so its stress goes as 1/t^2 and its deflection as 1/t^3: from one
  solve at the thickness the case has, each load's wall is t0 x max(sqrt(stress / allowable),
  cbrt(deflection / limit)), at least `min_wall` (0.8). Checked on a cantilever: twice the
  thickness, 4.08x less stress and 7.94x less deflection.
- **Ribs, when space is short**: each wall has a budget (`wall_max`; on the back and front every
  0.1 mm is 0.1 mm on the case's thickness). Past it the wall stays at its budget and takes a rib,
  sized by beam theory so a strip of wall (the load's patch wide) with one rib is as stiff and as
  strong as the thicker wall: as short as it can be, widened where height alone leaves its tip
  over-stressed. Checked on the cantilever: a 1 mm plate with the 3.8 x 1.2 mm rib it sizes for a
  2 mm wall carries 5.29 MPa at the root against the 2 mm plate's 5.16, and bends a third as much.
  Ribs run across a panel through the load's point (along the board's shorter side unless a load
  says), or stand in from a side wall; `cradl_case.py` builds them into the skin before the reliefs
  are cut, so a rib steps round every part with its clearance, and never takes the case past its
  own extent.
- **Boards as stops** (`stops`): a board inside a piece sits a gap (the edge clearance) from its
  walls; a wall pushed in further rests on the board's edge and goes no further, CRADL's direct
  contact used as a support. Solved by contact iteration at the chosen resin's modulus. Checked on
  the cantilever: a stop 1 mm under its tip holds it at 1.000 mm and takes its root stress from
  21.0 to 3.1 MPa.
- **Snaps inside** (`snap.style: "inside"`, the default): tabs rise from the lower piece's lip
  inside the upper piece's wall, in a groove half the wall's thickness; each tab's hook (flat
  below, sloped above) catches a small round-cornered window through the wall. The outer wall stays
  whole but for the windows, which also let a pin release the hooks. A tab is the lip's thickness;
  its length comes from the resin as a tongue's did. (`"wall"`: tongues slit in the upper wall,
  which the touch carrier showed weakens it: 48 MPa where the unslit wall carried 20.)
- **Snap together, no extra parts** (`fasten: "snap"`): pegs on the back piece rise through the
  boards' mounting holes, a collar between boards standing in for spacers and a pin through each
  board; bosses on the front press the top board onto them; tongues slit in the front's walls
  carry wedge hooks that drop into windows in the back's lip. A tongue's length comes from the
  resin: the hook bends it by its depth less the lip's clearance, and the root may strain to 0.6
  of the resin's yield strain (`snap.factor`) by 1.5 t y / L^2, so it opens and closes again. The
  report lists any part a peg runs into. No screws, inserts or spacers.
- **Button flaps** (`buttons`): a button under the case (a module's tactile switch) gets a
  trapezoidal flexure: slotted on three sides, hinged at its short end, its long free end towards
  the other button, thinned from outside in a dish to `flap` thick, with a clear space inside so it
  moves freely, and a doughnut cup on its inside that sits over the button, keeping the flap aligned
  and in touch when pressed. Its length comes from the resin (the hinge may strain to 0.4 of the
  yield strain, for frequent presses); its inside sits a clearance off the nearest part under it,
  and the cup reaches to just short of the button.
- **No standoffs**: with `peg.collar` unset, the pegs are locating pins only (the back's through
  the carrier, the front's down through the top board), and each board's height is its own.
- **Flush, solid pieces** (`skin: {"back": false}`): a piece solid with a flat outside, flush on
  the board's solder mask everywhere but each raised part's recess.
- **Lip joints** (`lip`): at each parting plane the lower piece's wall goes on up over the inner
  half of its thickness and the upper piece's wall is rebated to take it, so the upper wall's
  bottom edge cannot swing in when the case is squeezed (the touch carrier's front wall hung
  from its cap and swung in below the screen), and the pieces align as they go together. The
  upper piece's reliefs carve the lip round what stands at the edge. `cradl_strength.py` counts
  the lip as a stop on the rebate, at the lip's clearance.
- **Contact pads** (`pads`): a block on a wall's inside standing within a small gap of the board's
  edge (its outline), so the board stops the wall almost at once rather than after the whole edge
  clearance; built after the reliefs are cut (they would carve it back), and counted as a stop
  at its own gap. Mind the printer's accuracy: a gap under it is a press fit.
- **Rounded window corners** (`window_radius`, 1.5 mm): a window's inside corners are filleted;
  a sharp one gathers stress (the touch carrier's squeezed front peaked at its screen window's
  corner). Each rounded corner covers r(sqrt2 - 1) of the window along its diagonal.
- **One solve serves every resin**: stress does not depend on the modulus and deflection goes as 1/E,
  so `--all` gives each resin in the catalog its walls.
- **The loop**: `cradl_strength.py CONFIG OUT --apply` writes the walls (rounded up to 0.1 mm) and
  ribs into the config; `cradl.sh` builds the case again; `cradl_strength.py` again confirms it.
  Repeat until nothing changes: the 1/t scaling is a plate's, and corners, bosses and ribs make it
  approximate.

Needs gmsh, scikit-fem, meshio, scipy, numpy and pyamg (pyamg with the rigid-body modes as its
near-nullspace; without them it diverges). Not modelled yet: heat (HDT keep-outs), screw bosses'
hoop stress and inserts suited to a thermoset, snap fits, fillets in internal corners, drops.

## Next: the material's strength (planned)

A future CRADL should know what its material can carry, so it knows how thin
a skin can be before it fails, where it needs a rib (a cross beam), and where
it must keep away. The first material is recorded:
`materials/siraya-blu-clear-v2.json`, from Siraya Tech's own data sheet
(tensile 51 MPa at yield, modulus 1800 MPa, elongation 32 %, flexural modulus
1750 MPa, HDT 70 C at 0.455 MPa, notched Izod 45 J/m, Shore D80; units
inferred from the test methods, the sheet prints none).

What it would do:

- **Allowable stress, not yield.** Printed resin is weaker than its coupons:
  layers, orientation, voids, post-cure, UV and creep. Use the yield stress
  over a safety factor (about 3 for a resin part carrying load), and the
  modulus for stiffness.
- **Loads the case meets.** A plug pushed in and pulled out (USB-C: up to about
  20 N; the GBA link plug: to be measured), a finger on the screen (about
  10 N), screws clamping, a drop. The board's connectors take most of a plug's
  force through the board, which the case holds flat.
- **Thin where it can be.** Each skin panel between supports (the board it
  presses on, walls, bosses) is a plate: from its span, the load and the
  material, the thickness for an allowed stress and deflection. Where the
  minimum printable wall (about 0.8 mm) or the wall asked for is not enough,
  a rib across the span instead of a thicker panel.
- **Bosses and inserts.** Heat-set inserts are made for thermoplastics: a
  thermoset resin does not flow round them and can crack. For resin: glued-in
  or press-fit inserts, or screws into the resin with a boss sized from the
  hoop stress, the wall round the hole set by it.
- **Snap fits** sized from the elongation (32 % at break; design strain a
  fraction of it), if the halves are to clip instead of screw.
- **Keep-outs.** Areas the case must not touch or press (an antenna, a part that
  flexes, a button), and a temperature keep-out: HDT 70 C, so nothing hot
  against the resin (the regulator, the module under load).
- **Fillets** in internal corners, where a skin's stepped boxes now concentrate
  stress.
- **Checked, not assumed.** FreeCAD's FEM workbench (CalculiX) is on the laptop
  with FreeCAD: the case under those loads, with the material's numbers, before
  a print.

The resin catalog, `materials/resins.json`, holds the popular community resins
and those bundled with printers, each from its maker's own data sheet with the
date read: Siraya Tech, Resione, Formlabs, Anycubic, Sunlu and Phrozen (21
resins, three of them in part). Resins whose makers publish no figures (Elegoo
but its Plant-Based, Creality, Uniformation, Phrozen Onyx Impact Plus) are left
out until their figures can be had without asking the maker.
No maker publishes the RF properties (permittivity, loss tangent near 2.4 GHz)
that decide how far a resin detunes an antenna: the catalog keeps a bracket for
cured acrylates (3.0-3.6, 0.03) until a resin is measured.

Still missing from the material's sheet: flexural strength, the post-cure its
figures assume, shrinkage, creep, layer anisotropy, UV ageing. A coupon print
(tensile bars in two orientations, a bending bar) would fill the ones that
matter here.
