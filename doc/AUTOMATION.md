# CRADL design automation

Updated: 1 January 2027

## Objective

Automate the engineering of a case from a KiCad board, using consistent, explicit design rules so
that a generated case is mechanically coherent and usually needs little or no manual correction on
the first build.

This is **design automation**, not merely CI or release automation. CI is useful because every
design rule and geometry change needs a regression gate; it is not the product objective.

The unit of automation is a complete case design, not an isolated suggestion or CAD operation. CRADL
should read the board, infer what can be inferred from real geometry and metadata, apply the selected
material/process rules, construct the case, check it against geometric and mechanical constraints,
and iterate or ask for the missing information rather than silently invent it.

## Branch and baseline

- Working branch: `automation`
- Base: `main` at `ad91e571da774383cd6c80713e2676a5aaf06f78`
- Coordinate-frame correction is on the branch: connector source points are recorded in
  `assembly_step_mm`, translated points in `case_step_mm`; the FEM port resolver checks both
  against the recorded transform before placing a load patch.
- Root or nested `AGENTS.md`: none in the branch tree.
- Relevant documents reviewed: `README.md`, `doc/PLUGIN.md`, `.github/workflows/ci.yml`.
- The stale suggestion-mutation definitions were repaired without weakening the mutation gate.
  Connector source/STEP frames, outward normals, direct no-gauge mating faces and plug-gauged faces
  are covered by the FreeCAD/KiCad cable-route fixture.
- The version 6 `cradl verify` gate validates connector frames, port-targeted FEM provenance,
  independently cross-checks each applied FEM force vector against its configured load or cardinal
  Push default, and validates cable-gauge bounds and local cable-exit FEM corridor evidence. It checks the re-imported gauge,
  selected exit-wall boundary, affected-piece bounds, sampled local ligament, local tetra-edge size
  and three-level tunnel-stress convergence. Missing evidence is unverified; contradictory geometry
  blocks; coarse local mesh resolution is a review signal, not a material-strength limit.
- The solver refines a narrow exit-wall region derived from the exact exported gauge STEP and records
  local peak stress, element count and maximum tetra edge per cable-port load. Automatic mesh
  convergence compares local tunnel stress alongside global stress/deflection; cable-port cases
  require a sizing baseline plus two local refinements. Before solving, the FEM kernel checks that
  the assembled displacement constraints eliminate all six 3D rigid-body modes on every
  disconnected tetrahedral mesh component; a free or under-supported solid is rejected rather
  than emitting singular-solve displacements. A separately supported solid cannot mask a floating
  STEP component.
- The real FreeCAD/KiCad cable-route fixture adds a test-only 1 N cable-pull FEM probe over three
  mesh levels. That magnitude is a numerical regression input, not a presumed product load. The same
  FreeCAD probe checks a known 0.3 mm curved annular-wall sample against the normal-ray sampler.
- The Loads model keeps the selected face (`push`) separate from the applied force vector. An optional
  finite unit XYZ `force_direction` is expressed in final case STEP axes; blank retains the legacy
  cardinal Push direction. `strength.json` records the resolved vector, `case_step_axes` frame and
  `explicit`/`push` source. Verifier version 7 independently checks vector shape, finiteness, unit
  length, frame, source semantics and agreement with the exact configured load. It reports missing
  legacy evidence as unverified and contradictory provenance as a blocker. Version 7 adds per-solid
  case-STEP bounds, centres and volumes to each part record and the disconnected-solid review evidence;
  version 6 consumers should treat this as a newer additive report contract.
- CI provisions `CRADL_FEM_PYTHON` for the real-geometry job. Run #292 on `13443c2` confirmed both
  KiCad 9 and KiCad 10 jobs pass, while its unit-test job exposed a Loads-tab fixture calling
  `.item()` on CRADL's `Table` wrapper instead of its `.t` Qt widget. The real cable-route fixture also
  contained a brittle route lookup (`item['ref']`) and a redundant import after dynamically loading
  `cradl_verify`; both are corrected here. The same run's prior FEM evidence showed enormous
  displacement, zero stress in the selected exit corridor, and nonconverged mesh comparisons for the
  test-only 1 N probe. That result is not accepted as mechanically meaningful. The solver checks all six rigid-body modes
  separately on every connected mesh component. Run #294 reported three front-piece mesh components,
  one with rank 3/6, and correctly rejected the FEM solve. The next probe records each component's
  case-STEP bounds and imported STEP solid count to distinguish disconnected CAD solids from a
  meshing/topology split. Regression tests cover a free body, parting-plane-normal-only support, and a
  disconnected floating STEP solid. Run #294 also isolated the remaining frame-probe KeyError to the
  tunnel verifier's evidence formatter: route-load evidence records omitted the `ref` field that the
  formatter indexed. The result record now carries that reference, and the probe asserts that returned
  evidence is route-labelled. Run #295 verified that the front STEP has three solids: the main
  perimeter, the J10 conformal connector island (bounds x=15.15–24.85 mm, case y=-23.85 to -16.15 mm),
  and the H1 screw boss. The connector island had no physical support in the shell-only FEM model;
  the H1 boss was fully constrained by the actual mounting-hole fixture. The cable-route integration
  fixture now includes a deliberately explicit test-only 1.6 mm web from the J10 island to the right
  perimeter wall, offset from the 3.15 mm cable gauge by 0.45 mm nominally. The builder's existing
  exact cable-vs-protected-feature collision check must prove that web clear. This supplies a real
  geometric load path for the solver regression without adding an artificial FEM constraint or
  pretending this test rib is inferred production geometry. The probe now expects the J10 island to
  join the perimeter, leaving at most the independently supported H1 boss as a separate solid.
  The verifier's multi-solid review now includes an indexed case-STEP bounds, centre and volume
  record for every imported solid, so disconnected islands can be correlated with FEM mesh-component
  diagnostics without guessing which island is which. The pure helper has non-finite-bound coverage
  and a dedicated mutation check. Run #298 on `e28251a` passed the KiCad 9, KiCad 10 and real
  FreeCAD/KiCad cable-route jobs, including the test-only web joining the J10 shell island and finite
  three-level FEM solves. The FEM result was not accepted as converged: global/tunnel metric
  comparisons exceeded the 10 percent tolerance, and the finest measured tunnel edge was 1.5617 mm
  against a 0.3010 mm sampled ligament. Run #299 on `5cf726b` passed both KiCad jobs, the ordinary
  test suite and all ten mutation suites. Its real-case builder, exported cable gauge, collision checks
  and wall-thickness sampling also passed, but the FEM process timed out after 900 seconds at tunnel
  target 0.20 mm (level 1). The timeout handler did not preserve partial child output, so the stage
  (Gmsh meshing, stiffness assembly or algebraic multigrid) was not established. The next probe keeps
  the 2.5 mm analysis window for peak tunnel stress, but applies the fine mesh only around a
  gauge-derived 0.75 mm aperture/exit-wall resolution window plus a graded halo. The local maximum
  tetra edge is now computed in that resolution window, while the stress maximum remains measured
  across the broader context. The FEM test also captures partial output on timeout, and the solver
  emits mesh-generation, stiffness-assembly and AMG stage markers. Acceptance remains pending until
  an exact-head CI run completes all three levels, demonstrates 10 percent stress/deflection
  convergence, meets the half-sampled-ligament edge limit, and passes the mutation gate.


Run #302 (`ac9710f`) and #303 (`6a87ee6`) both failed before the bent-route regression was reached: the pre-existing generic case-access build ended with a geometry verifier report containing three blockers. The changed `cradl_case.py` `__main__` guard was incompatible with the established FreeCAD script-runner entrypoint; it has now been reverted. The production cable sweep is isolated in `cradl_cable.py`, and the PCM package manifest/test include it. The bent-route regression has not yet been validated in CI; keep its checklist item open until a full run passes.

Run #306 on `5db840b` caught a basis-indexing issue in the new component-local mode builder.
scikit-fem's empty `get_dofs()` call intentionally selects boundary DOFs, so it omitted interior
P2 edge DOFs on the volume cantilever mesh. The initial two-tetra probe passed because it had no
interior edges. The follow-up now uses scikit-fem's `Basis.split_indices()`, which returns complete
component index arrays including interior P2 DOFs, and refines the disconnected two-component test
mesh so interior edge DOFs are covered. The real FEM job in #306 also reached level 0 and stopped
at the same omitted-DOF check before the solve; this correction is committed separately so the next
exact-head run validates both the helper and the solver path.

Run #308 on `c3dec6c` passed KiCad 9, KiCad 10, the full test suite, all mutation
suites and package validation. The real builder, bent-route check, cable gauge export/re-import,
assembly/structural collision checks, and wall-thickness probes passed. The two disconnected FEM
mesh components each passed the independent 6/6 support-rank check, and the solver prepared 12
component-local rigid-body modes. The FEM regression then timed out at mesh level 1: 57,933 tets,
299,151 P2 DOFs and 22,291,605 stiffness nonzeros. The hierarchy was reported ready before CG;
the first CG callback arrived 862.7 s after entering `ml.solve()`, with true relative residual
4.053e+01. By iterations 10/20/30/40 the residual had fallen to 2.660e+00, 1.132e-01,
9.453e-03 and 1.870e-03 respectively, but the 900 s child timeout expired before convergence.
The timer starts immediately before `ml.solve()`, after hierarchy construction, so the long delay
is inside the initial solve call rather than mesh generation, stiffness assembly or hierarchy
construction. The current coarse-grid cap of 3,000 variables was a plausible cause of the long initial
solve call in #308, but the next runs show that reducing it is not sufficient. Run #309 on
`a5a981f` retained PyAMG's default pseudoinverse coarse solver and lowered `max_coarse` to 100.
The real builder, straight cable route, exported cable and plug gauges, exact STEP clearance,
structural-feature collision checks, wall-thickness samplers and bent-route geometry regression all
passed. The FEM solve still timed out at 900 seconds while running CG: the true relative residual
was 1.322e-2 at iteration 610 (536.9 s), then rose through 1.082e-1 at iteration 700,
1.607 at 760, 17.45 at 810 and 149.3 at iteration 900 (806.6 s). Thus the bounded coarse grid
removes the previous extreme first-application delay but does not yield a stable/acceptable CG
trajectory; the residual growth must be investigated rather than calling this a performance pass.
The unit-test step in #309 passed; mutation/package steps were still running when last checked.

Run #310 on `9126882` used the same 100-variable cap and explicit symmetric pre/post
block-Gauss-Seidel smoothing, but selected `coarse_solver='cholesky'`. The generic build,
connector route/gauge, direct mating-gauge and wall-thickness geometry probes passed, as did both
KiCad jobs and the unit-test step. FEM failed at mesh level 0: SciPy's `cho_factor` raised
`LinAlgError: Internal potrf return info = [7]` on the PyAMG coarse matrix. This makes Cholesky
unusable for the current hierarchy; do not assume whether the underlying cause is singularity,
indefiniteness or numerical conditioning without measuring it. The current branch restores and
explicitly pins `coarse_solver='pinv'` with the 100-variable cap. Run #311 is validating that
exact configuration; its FEM result is pending.

Run #312 on `61963aa` repeated the capped-100, default-pseudoinverse CG path. Its real
builder, cable/plug gauges, STEP clearance, collision checks, wall sampling and bent-route regression
passed, but the three-level FEM step timed out after 900 seconds. In the captured level-1 trace the
true relative residual reached 1.432e-6 at iteration 360 (424.4 s), then rose to 1.149e-2 by
iteration 630 and remained near 9.5e-3 at iteration 650 (765.7 s). The solve did not establish
convergence. Run #312's ordinary unit-test step passed; the mutation stage was still active when
last checked.

The initial diagnostics implementation in `3e2780f` triggered run #313, whose unit-test step failed
immediately with a syntax error in the preconditioner-probe return expression. The expression was
corrected in `0be1777`; run #314 validates that corrected source. Run #314's KiCad 9 and KiCad 10
jobs have passed, its real case geometry build/probe has passed and its cable-route/FEM stage is
running. Its unit-test step is still running; no diagnostic FEM results are available yet.

The follow-up adds direct diagnostics for the constrained near-nullspace Gram rank/condition,
the small Galerkin coarse operator's symmetry defect and eigenvalue inertia, and two deterministic
V-cycle symmetry/quadratic-form probes. It selects CG only when the candidate columns remain full
rank, the coarse operator is numerically symmetric positive definite, PyAMG reports symmetric
smoothing, and the sampled V-cycle is finite, symmetric and positive on both probe vectors.
Otherwise it selects GMRES while retaining the single global matrix and solve. These finite probes
are screening evidence, not a mathematical proof that the complete preconditioner is SPD; the true
linear residual and all mechanical convergence checks remain decisive. If the diagnostic run
continues to show a poor coarse space or unstable convergence, prototype symmetric overlapping
additive Schwarz with element-adjacency halos and a global coarse correction; do not stitch
independent subdomain displacements. This is a solver experiment only: the 1e-8 tolerance, 1,500 iteration cap,
10 percent global/tunnel stress and deflection convergence limit, half-sampled-ligament local
tetra-edge limit, six-of-six rigid-body support requirement for every component, three mesh levels,
and geometry and mutation gates remain unchanged. The 1 N force remains a test-only numerical input,
not a product design load. Run #308 is not a passing FEM result.

Runs #314 (solver source 0be1777) and #315 (documentation-only follow-up cd24740) both restored the
same 728 MB FreeCAD AppImage cache, skipped the download, extracted FreeCAD 26.3.0, and passed the
real case build and STEP geometry probes. Both cable-route/FEM jobs completed all three levels but
failed unchanged acceptance: the finest measured tunnel edge was 0.261525 mm and 0.249821 mm
against the 0.1505 mm half-ligament limit; global/tunnel metric comparisons changed by 14.2132%
and 19.0965%, above the 10% tolerance. The test requested local Gmsh sizes 0.4, 0.2 and 0.1 mm,
but the realized maximum tetra edges were materially larger. The mesh path now measures the
realized longest edge in the exact resolution core after meshing and adaptively reduces only the
corresponding tunnel Box-field VIn before regenerating the mesh. This is bounded to three local
remesh attempts, records the final effective mesh_field_vin_mm, and fails before the expensive FEM
solve if the requested realized edge target still cannot be met. The unit/mutation, geometry,
half-ligament and 10% convergence requirements remain unchanged.

Run #316 on `4f2d214` passed KiCad 9, KiCad 10, all unit tests, every mutation test and package
generation. The FreeCAD cache restored successfully (download skipped), and the real geometry,
cable-route, STEP-gauge and clearance probes passed. The real-case Actions job then received a
runner shutdown signal and exited 143 during `test_cradl_cable_route.py`. That test had launched
the first FEM level with `subprocess.run(capture_output=True)`, so child mesh/remesh/Krylov progress
was buffered and unavailable when the runner stopped; the log does not establish whether adaptive
remeshing began or whether the process was externally interrupted. The harness now inherits the
solver's stdout/stderr, emits the global/patch/tunnel targets before each level, and records each
completed level's realized tunnel edge and effective Box-field VIn. This is observability only;
the next run must still prove the realized half-ligament target and 10% convergence without changing
any acceptance threshold.

Run #305 on `b23958d` passed KiCad 9, KiCad 10 and the full unit/mutation/package test
job. The real integration completed the ordinary generic case-access builder and verifier (zero
geometry blockers), and the straight J10 route, exact cable gauge, exported STEP clearance, and
structural-feature collision checks all passed. The separate bent-route regression exposed two test
defects: the planner correctly selected the top wall after initially leaving along the requested
rightward connector direction, while the test incorrectly required the right case wall; and one
call still referenced the now-extracted `cradl_case.cable_pipe` instead of `cradl_cable.cable_pipe`.
Those are test defects, not evidence that the production route or sweep failed. The same run reached
the finest FEM level but timed out after 640 CG iterations and about 774 seconds; the directly
recomputed true relative residual was still approximately 0.333 and fluctuated heavily. The run
therefore establishes weak/stalled convergence, not just a slow meshing or assembly stage.

Static review found that the mesh has two disconnected tetrahedral components, while the AMG basis
contained only six global rigid-body modes. Each disconnected component has six independent
pre-support rigid-body modes. The next solver probe builds six component-local translations and
rotations (12 modes for two components), centred and normalized per component, and keeps the
existing independent 6/6 support-rank checks. This is a targeted coarse-space correction to test
before introducing overlapping subdomain batching. It does not relax the 1e-8 solver tolerance,
1,500 iteration cap, 10 percent mesh convergence limit, half-sampled-ligament edge limit or support
checks.

Run #300 on `b215208` passed KiCad 9, KiCad 10, the ordinary unit suite and all mutation
suites. The real builder, exact exported cable gauge, collision checks and both wall-thickness
samplers passed. The FEM job timed out after 900 seconds at the finest mesh: Gmsh produced 249,289
tetrahedra; P2 assembly produced 1,127,337 DOFs and 90,575,919 nonzeros; both connected components
passed the six-of-six rigid-body support test; and the AMG hierarchy completed. The iterative solve
did not return before the timeout. The log therefore does **not** establish Krylov nonconvergence:
there was no iteration/residual telemetry in that attempt.

The follow-up adds a PyAMG CG callback that emits the first iteration and then every tenth iteration,
including the directly recomputed true relative residual and elapsed solve time. On return it records
the iteration count, PyAMG status, residual-history ratio and true relative residual. A focused fake-
hierarchy regression asserts that the live callback emits this telemetry. A static review also found that AMG hierarchy reuse was keyed only by the number of
constrained DOFs. Two contact/load cases can constrain different DOF indices with the same count,
which would reuse a hierarchy for a different free-DOF matrix. The cache now keys on the exact
constrained index set, with a regression that changes the indices without changing the count.
The solve tolerance (1e-8), 1,500-iteration cap, existing residual acceptance/fallback, mesh levels,
10 percent convergence limits, half-sampled-ligament edge threshold and per-component support
checks are unchanged. The next exact-head CI run should distinguish expensive iterations from
weak/stalled convergence before any solver or mesh strategy is changed. The 1 N force remains a
test-only numerical input, not a validated product load.

- CI changes already on this branch are supporting infrastructure, not the definition of this work.

## What CRADL already does

- `cradl_kicad.py` reads board outlines, mounting holes, footprint courtyards, models, keep-outs,
  CRADL fields (including the per-footprint `CRADL_ROLE` override), and rule areas from the KiCad
  board file without importing KiCad's deprecated SWIG `pcbnew` binding.
- `cradl_rules.py` now provides a versioned v1 registry for connector, button, radio/antenna and
  display interpretation, with explicit `CRADL_ROLE` values (`connector`, `button`, `radio`,
  `display`, `ignore`; empty means automatic). Unknown role values block inference for that part.
- `cradl_suggest.py` proposes connector mating apertures only for explicit exterior-access intent and
  the selected side near its matching board edge; recessed external connectors get cable-route
  candidates. Unspecified/internal connectors receive no automatic exterior cut. Other proposals
  include button flaps, antenna pockets and display windows with rule IDs, evidence, classification
  confidence, and review reasons. The Selected part panel captures connector exterior-access intent,
  cable profile, cable-exit direction and optional custom cable dimensions. Bulk acceptance is
  restricted to suggestions that do not require review; all current heuristics still require review.
- `cradl_access.py` plans a conservative board-space cable centerline to the requested case edge,
  preferring a straight exit and otherwise searching an orthogonal detour around inflated courtyard,
  component and keep-out bounds with minimum-bend-radius spacing. `cradl_plan.py` and the KiCad
  bridge draw this initial candidate as an open polyline labelled UNVERIFIED.
- `cradl_case.py` resolves the actual directional connector face from the exported STEP model,
  replans at its physical board position and Z height, creates a circular cable-envelope sweep with
  true-radius bends, and cuts the tunnel through the affected case piece(s). Exact solid checks reject
  component/PCB interference and collisions with ribs, contact stops, button flaps, pins, lips and
  snap features. The builder exports a gauge STEP for post-build verification.
- `cradl_verify.py` reimports each cable gauge and intersects it against every final case STEP piece;
  missing, invalid or intersecting gauges block geometry verification.
- `cradl_plan.py` previews the board-relative outline, openings, flaps, fasteners, access holes,
  pockets, and windows.
- `cradl_case.py` uses KiCad's STEP export and FreeCAD/OpenCASCADE to build the parts, conformal
  reliefs, skin, lips, snaps, pins, windows, openings, access holes, and other case geometry.
- `cradl_strength.py` meshes STEP parts and solves load cases with scikit-fem; it can size walls,
  ribs, stops, and snap/flap flexures from the material catalog.
- `cradl_calibrate.py` measures printed shrinkage and writes a print scale.
- The KiCad plugin exposes suggestions, part editing, case settings, loads, strength, build, and
  print/export workflows.
- `cradl_assess.py` provides a read-only pre-build assessment with stage-scoped blockers, review
  items and unverified gates; it does not claim print readiness before model resolution, FEM,
  measured process calibration and post-build STEP checks pass.

These are important building blocks, but they do not yet constitute a complete rule-driven design
system. Interior cable egress now has a physical STEP-face-to-swept-gauge path and final case-piece
clearance verification. Direct mating-aperture candidates now require explicit external intent and a
selected side that matches a board edge; the actual mating-face normal, plug insertion envelope and
clearance gauge are not yet verified. A clear cable tunnel is not by itself proof of adequate local
wall thickness, strain relief, FEM strength
or print readiness. The initial registry still centralizes only a small part of the mechanical and
manufacturing rules. Some features intentionally start from courtyards and need measurements or
trimming; load cases are entered by the designer; the build does not yet guarantee that every
generated part is mechanically adequate, printable and serviceable as one checked design. A
high-confidence classification remains separate from confidence in resulting geometry.

## Design principles

1. **One source of truth for each rule.** Geometry, suggestions, validation, the preview, and the
   plugin must consume the same named rule and parameter definitions. Avoid duplicate magic
   constants and UI-only interpretations.
2. **Rules carry provenance.** Every parameter should be identifiable as a hard geometric constraint,
   a material data-sheet value, a printer/process limit, a calibrated measurement, a project
   requirement, or a provisional default. Never present a provisional default as measured fact.
3. **Separate hard constraints from preferences.** A design must not pass because a warning was
   hidden. Hard constraints include non-intersecting solids, valid assembly/removal paths, sufficient
   wall and feature thickness, accessible connectors and fasteners, and valid material/geometry.
   Preferences include compactness, fewer pieces, attractive proportions, and ease of printing.
4. **Treat connector access as a routed mechanical path.** An externally accessible connector needs a mating-side aperture when its actual interface can meet an exterior face directly; otherwise CRADL routes a cable passage to a suitable wall. Use the selected cable's diameter, fit clearance and minimum bend radius, and check its swept path against every solid and load-bearing feature. Do not substitute a generic opening or footprint courtyard for the physical mating envelope.
5. **Use geometry before labels.** Footprint names and references can nominate a candidate, but
   3D model extents, board keep-outs, pad locations, openings, measured stack-ups, and STEP geometry
   decide whether a feature actually fits. Missing geometry is an explicit unknown, not empty space.
6. **Make assumptions visible and reviewable.** Every inferred opening, recess, pocket, window,
   button, load, clearance, split, and fastening choice must include its evidence, rule, confidence,
   and any required human confirmation.
7. **Design as a constrained loop.** Generate, build, inspect, solve, adjust, and re-check. Stop only
   when all hard constraints pass, or return a precise blocker and the evidence needed to resolve it.
   Bound iteration and detect oscillation; never silently report success after an incomplete solve.
8. **Calibrate the real manufacturing process.** Printer, resin, orientation, wash/cure, layer
   settings, and measured shrinkage/fit belong to the design inputs. A generic resin default cannot
   promise a first-print fit.
9. **Keep the design reproducible.** Save the board, rule/profile identifiers and versions, input
   assumptions, derived configuration, build report, strength results, and calibration together.

## Rule layers to implement

### A. Board and component interpretation

- Recover the actual board outline, thickness, mounting holes, footprint transforms, pads, copper
  keep-outs, courtyard/model correspondence, and all available 3D model geometry.
- Classify functional features using explicit CRADL metadata first, library metadata and geometry
  second, and names/regex only as candidate evidence.
- Distinguish connector body, connector mouth, cable/plug envelope, switch actuator and travel,
  display active area, antenna region, jumper access, hot components, flexing parts, and service
  access. Do not substitute the courtyard for these functional envelopes without labelling the
  approximation.
- Record unknown/missing 3D models and ambiguous classifications as blockers or review items.

### B. Manufacturing and material profile

- Versioned profile for the manufacturing process and printer; resin/material profile remains a
  separate input.
- Define minimum printable wall, rib, slot, hole, fillet and flexure dimensions; XY/Z accuracy;
  clearance/fit classes; supported orientation and overhang rules; drain/vent needs; shrinkage and
  post-cure assumptions.
- Resolve values in order: measured calibration, verified machine/process data, manufacturer data,
  conservative provisional defaults. Keep provenance with each resolved value.
- Use the material catalog for strength, modulus, elongation, thermal limits and other published
  properties, and flag properties that are not known (including RF behaviour where relevant).

### C. Case topology and functional features

- Derive the case envelope and piece count/parting planes from the board and stacked-module geometry.
- Place reliefs from actual part geometry with clearance that reflects the selected fit class and
  process calibration.
- Place connector mating apertures from the resolved mating face and plug insertion envelope, not simply a courtyard.
- For connectors explicitly marked for external access, route a cable slot to a suitable wall when direct mating-face access is not geometrically available. Size it from a selected cable profile (or an explicit custom cable envelope) plus calibrated fit clearance, and preserve the cable's minimum bend radius.
- Place windows from active display dimensions; pockets from antenna/thermal/flexure keep-outs.
- Design mounting, inserts, pins, snap fits, lips, contact stops, button flexures, ribs and service
  access as interacting features, not independently accepted suggestions.
- Check assembly sequence, straight removal paths, tool access, fastening engagement and maintenance
  access.

### D. Verification and iteration

- Geometry: valid solids, expected connected components, no unintended intersections, no zero/
  negative wall regions, no cut-throughs outside their intended envelope, and no blocked openings.
- Fit: tolerance stack-up, model-to-board alignment, calibrated shrinkage, insertion/removal and
  clearance checks.
- Mechanical: explicit load cases and boundary conditions; stress, deflection, contact, snap/flexure
  strain and fastener/boss checks with an appropriate safety factor.
- Thermal/RF: keep-outs or explicit evidence for heat and antenna regions; do not infer unknown
  material RF properties from generic resin assumptions.
- Printability: minimum features, unsupported regions, drainage, orientation, supports, and
  post-processing access.
- Auto-correct only when a deterministic rule can produce a valid alternative; otherwise return a
  named blocker with a suggested measurement or design decision.
- Run checks again on the final geometry. A pre-build estimate is not a substitute for a post-build
  check.

## Implementation sequence

1. **Rule inventory and design contract** — map current defaults, heuristics, geometry operations and
   strength assumptions to one named rule inventory; mark each as hard, provisional, inferred, or
   calibrated. Keep units and provenance explicit.
2. **Deterministic board analysis** — return structured feature candidates with evidence and
   confidence; surface missing models and ambiguous feature envelopes before creating geometry.
3. **Rule/profile resolver** — load versioned process/printer and material profiles, merge measured
   calibration and project overrides predictably, and explain every resolved value.
4. **First-pass case synthesis** — derive configuration and topology from board geometry and profile;
   apply high-confidence features automatically and queue ambiguous decisions for review.
5. **Geometry quality gate** — verify the built STEP parts, feature clearances, interfaces, openings,
   assembly/removal and minimum printable geometry.
6. **Mechanical design loop** — add or infer a documented default load profile only when the user
   chooses an application class; run FEM, size walls/ribs/stops/flexures, rebuild and verify again.
7. **Manufacturing validation** — incorporate printer/resin calibration and printability checks,
   then compare measured prints with predicted fit.
8. **Regression corpus** — keep representative real boards and synthetic edge cases, golden rule
   decisions, geometric assertions, FEM verification cases and mutation tests.

## Progress and immediate next work

- [x] Define the initial versioned classification registry for connectors, buttons, radios/antennas,
  and displays; retain each rule's thresholds and provenance.
- [x] Define the per-footprint `CRADL_ROLE` override, an explicit ignore role, and fail-closed handling
  for unrecognized values.
- [x] Return evidence, classification confidence, geometry confidence, review reasons, and rule IDs
  from suggestions; show them in the plugin.
- [x] Add regression checks for overrides, fail-closed role handling, review gating and package
  installation of the shared registry.
- [ ] Extend the rule inventory from feature classification to all mechanical defaults, dimensions,
  fastening, topology, material limits and printer/process constraints.
- [ ] Identify every place where a bounding box/courtyard is currently used as a substitute for
  functional 3D geometry, and label it approximate or replace it with functional geometry.
- [x] Add a read-only pre-build report that distinguishes blockers, review items and unverified
  build/print gates, with evidence and a next step for each item. Build clearance requires valid mandatory inputs; optional features with insufficient geometry are
  left for review and do not get guessed. Print readiness remains false until model resolution,
  FEM, calibration and post-build geometry gates are verified.
- [x] Add `cradl verify`: re-import each STEP piece, validate solid geometry and builder metrics,
  verify connector-opening spans, and flag peg clashes, flexure strain failures, blocked access
  and box-recess approximations. Its report also samples normal-ray wall thickness on final STEP
  solids, records the sampled minimum and location, and explicitly does not claim a guaranteed
  global minimum or print readiness. Assembly interactions, FEM, process calibration and thermal/RF
  behaviour remain separate verification gates.
- [x] Add bounded deterministic normal-ray sampling of final STEP surfaces and report local sampled wall thickness and the thinnest sampled location per case piece; keep it explicitly unverified and sample-limited.
- [x] Add finer route-local wall-thickness sampling within the imported cable-gauge corridor, reported per connector and case piece, without inventing a minimum-thickness pass/fail threshold; distinguish pieces with no surface in the corridor.
- [x] Separate all-surface tunnel-edge ligament samples from a normal-aligned thickness sample on the selected cable-exit wall.
- [ ] Validate thickness sampling against printed thin-wall coupons and resin/process anisotropy, shrinkage and surface finish; define calibrated limits before turning any measurement into a pass/fail gate.
- [ ] Pass the new controlled 0.3 mm curved annular-wall FreeCAD fixture in the FEM-enabled CI run, then add calibrated coupon comparisons before assigning material/process thresholds.
- [x] Compare the selected-wall-normal sample with the tunnel-edge sample near J10: the synthetic regression records a 0.301 mm tunnel-edge sample and a separate 1.600 mm normal-aligned sidewall sample matching its configured 1.6 mm wall. Keep both results; do not treat the tunnel-edge value as the wall thickness or discard it as harmless.
- [x] Add optional `loads[].z_mm` for sidewall FE patches so insertion/cable loads can act at the measured connector port height; the user still supplies force, direction, patch radius, deflection limit and governing wall parameter. Unset Z uses the resolved port height for `at: port REF`, otherwise the piece mid-height.
- [x] Add `at: port REF` as a sidewall load location, transforming source assembly-STEP coordinates by the recorded case STEP translation before exposing them to the Loads tab/FEM solver. `load_port_step()` is the frame-explicit API; `load_port_cad()` remains a compatibility alias. Unset `z_mm` uses transformed port Z; `strength.json` retains source and STEP-frame provenance.
- [x] Record each connector face's outward unit normal in final case STEP axes, show it beside the Loads-tab port, and include it in FEM provenance as geometry reference only; it does not silently set a force direction or invent a force magnitude.
- [x] Separate the load face (`push`) from the applied force vector with optional finite unit `loads[].force_direction` in final case STEP XYZ; preserve cardinal Push behavior when the field is blank and record resolved vector/frame/source in `strength.json`.
- [x] Independently verify FEM force-vector length, finiteness, case-STEP frame, explicit-versus-Push provenance, and agreement with the configured load; missing legacy records remain unverified and contradictions block verification.
- [x] Add focused verifier regressions for explicit oblique vectors, Push-derived cardinal vectors, malformed/non-unit vectors, frame/source mismatch, stale or missing records, and configured-load mismatches; add Loads-tab save/reload coverage for custom directions and mutation definitions for both gates.
- [x] Add an independent `cradl verify` gate for canonical connector port metadata: source-to-STEP point agreement, unique refs, explicit coordinate-frame labels, and measured outward-axis unit/frame consistency. Legacy or incomplete provenance stays unverified; contradictory metadata blocks verification.
- [x] Cross-check port-targeted `strength.json` records against the builder's canonical connector point and outward normal. Missing legacy provenance remains unverified; mismatched refs, source/final STEP coordinates, coordinate-frame labels or normals block the FEM port-provenance check. The version 4 `verify.json` schema exposes both checks.
- [x] Fail closed on older port reports that do not record the source-to-case-STEP translation; transform legacy per-feature points only when that metadata is present.
- [ ] Supply and validate real connector insertion/withdrawal and cable-pull forces from manufacturer/user evidence, using the resolved connector face, measured outward normal and cable-exit height. Do not use the test-only 1 N regression load as a product design force.
- [x] Record each translated cable-gauge STEP bounding box and frame; `cradl verify` independently compares all six bounds with the re-imported solid before using them as FEM refinement inputs.
- [ ] Extend the geometry verifier with assembly/contact-path analysis around cable passages.
- [x] Add evidence-gated first-pass synthesis: model-backed connectors/buttons, keep-out-backed
  antenna pockets, no courtyard-derived display openings, and an explicit snap/lip starting profile.
- [x] Make `cradl build` run synthesis, stage-specific preflight, CAD generation, bounded FEM
  wall/rib apply-rebuild passes when user load cases exist, and final STEP verification. Source
  board/config files are retained untouched; `auto.json` records the decisions and iteration trail.
- [x] Generate the calibration coupon and measurement template as part of every uncalibrated
  automatic build; after a complete measured X/Y/Z scale is applied, automatically export scaled
  STL and STEP print files.
- [x] Add a bounded post-sizing FEM mesh-convergence stage on the final fixed geometry. It
  compares per-load stress and deflection across successively finer global/local meshes and
  refuses to claim strength convergence when changes exceed the configured tolerance.
- [x] Key reusable AMG hierarchies by the exact constrained-DOF index set, not only the number
  of constrained DOFs; regression covers different constraint sets with equal cardinality.
- [x] Add a versioned connector-access rule and manufacturer-specific cable-envelope resolver for USB-C, USB-A-to-C, HDMI Type-A and RJ45 Cat 6 sample cables. The resolver adds radial fit clearance, carries minimum bend-radius evidence, and fails closed for unknown cable types or missing custom dimensions.
- [x] Add explicit `CRADL_ACCESS_INTENT` (`external`/`internal`), cable profile, exit-direction and optional custom cable-envelope fields; keep these separate from jumper/service `CRADL_ACCESS`.
- [x] Add a conservative 2D cable-route candidate planner using footprint/keep-out bounding boxes, a straight-path preference, and bend-radius-aware orthogonal detours; write routes into the derived board manifest and retain review evidence.
- [x] Keep exterior-access intent and cable routing separate from service/jumper access; invalid or incomplete connector access inputs fail closed.
- [x] Resolve the connector's directional planar exit/mating face from the actual STEP solid, not footprint direction or courtyard alone; replan at the measured model-space location and height.
- [x] Convert the route into a 3D circular cable-envelope sweep with the selected minimum bend radius; exact-check the envelope against all other STEP component solids and the PCB.
- [x] Protect ribs, contact stops, button flaps, locating/fastening pins, lips and snap features from cable cuts; reject structural-feature collisions.
- [x] Cut the swept cable passage through all intersected conformal case piece(s), export a gauge STEP, and reimport it to verify clearance against every final case STEP piece.
- [x] Require explicit `CRADL_ACCESS_INTENT=external` and a selected `CRADL_CABLE_EXIT` side before proposing any automatic connector exterior access; select a direct wall-aperture candidate only when that side is within the versioned edge-reach threshold, otherwise propose a cable route. Unspecified/internal connectors receive no automatic cut.
- [x] Accept an optional, user-supplied plug STEP envelope for direct mating apertures, align its documented datum to the resolved directional connector face, export a gauge, and verify its clearance against every final case STEP piece; missing plug geometry remains unverified.
- [ ] Extend plug-gauge validation with keyed-interface datum/roll checks and a representative connector library regression; do not treat courtyard proximity or cable OD as proof of mating clearance. Add a representative bent cable-route FreeCAD integration case as a separate regression.
- [x] Refine the selected cable-exit wall corridor from exact verified gauge bounds; record local peak stress, tetra count and maximum tetra edge per port load. Include tunnel stress in automatic mesh convergence and halve the local target at each level; cable-port cases require two refinements after the sizing baseline.
- [x] Independently verify tunnel gauge identity, case-STEP analysis frame, exit-wall clipping, piece bounds, sampled ligament, tetra-edge size and three-level tunnel-stress convergence. Coarse edge/sample ratios are review-only; they are not material-strength thresholds.
- [ ] Add calibrated passage stress-concentration criteria and resin/process-specific ligament limits before promoting tunnel measurements into structural pass/fail gates.
- [ ] Add a FreeCAD geometry regression that connects the orthogonal-detour planner to the production cable sweep: a synthetic 3D obstruction blocks the straight envelope, while the planner-generated rounded route produces a valid solid with no exact overlap. The 2 mm cable / 3 mm bend values are test geometry only, not a manufacturer profile or application design input.
- [ ] Add a representative obstructed KiCad/STEP assembly regression through the full builder, including cable-profile provenance, structural-feature collision checks, final case cuts and exported-gauge re-import. The current J10 physical integration fixture still verifies a straight route.
- [ ] Review run #314's candidate/coarse/V-cycle diagnostics. If the constrained space is rank-deficient or the V-cycle fails symmetry/positivity probes, improve the rigid-body candidate restriction/coarse hierarchy or proceed to symmetric overlapping additive Schwarz with element-adjacency halos and a global coarse correction. Keep the global Krylov solve and do not stitch independent subdomain displacements; validate interface equilibrium, true residual and the unchanged stress/deflection convergence gates.
- [ ] Validate bounded tunnel-mesh feedback on the next exact-head run: the measured longest tetra edge in each tunnel resolution core must meet its requested local target after no more than three local remeshes, then all three FEM levels must solve and pass the existing half-ligament and 10% convergence gates.
- [ ] Confirm run #316's interruption cause where possible and inspect live per-level Gmsh/remesh/Krylov telemetry from the streaming FEM harness; do not infer adaptive-mesh success from the prior runner shutdown.
- [ ] Extract contact stops/ribs and contact pads from actual module-PCB geometry, with geometric checks against component keep-outs and service openings.
- [ ] Extend the geometry verifier with full assembly/contact-path and insertion/removal kinematics around cable passages and direct mating apertures.
- [ ] Expand the regression corpus with a copy of the GBAGate touch-carrier board/config and assert
  feature decisions, wall/rib fixed-point results and model-resolution outcomes against it.

## Supporting CI: hosted-runner simulation profile

The workflow runs unit and mutation tests, the reproducible KiCad PCM package test, and live plugin
checks against KiCad 9 and 10. The FreeCAD 26.3 / KiCad 10 real-geometry job provisions an isolated
`CRADL_FEM_PYTHON` environment (Gmsh, scikit-fem, meshio, SciPy and PyAMG), builds the synthetic
case, probes its STEP geometry, and runs the cable-port FEM regression.

**The FEM fixture settings described here are for this CI regression on GitHub-hosted runners;
they are not desktop-use defaults or a recommended product simulation profile.** In
`test/test_cradl_cable_route.py`, the regression applies a test-only 1 N cable-pull load and runs
three prescribed mesh levels: global size `1.6 * 0.8^level` mm, load-patch size
`0.6 * 0.75^level` mm, and tunnel size `0.4 * 0.5^level` mm (levels 0, 1 and 2). Each solver
subprocess has a 900-second timeout; the enclosing real-case Actions job has a 45-minute timeout.
The workflow provisions its own FEM Python environment and FreeCAD/KiCad toolchain for repeatable
CI execution. These fixture mesh schedules, synthetic load, runner timeouts and hosted-runner
provisioning must not be copied into a user's project configuration as generic desktop settings.
The 1 N load is a numerical regression input, not a connector/cable product load.

For desktop runs, use the actual board, case configuration, material and evidenced design loads,
then choose supported mesh controls and resource limits appropriate to that model and the
workstation. Use `cradl tools` to inspect the local toolchain. The CI schedule is deliberately
owned by the test harness rather than being a universal setting in a project's `CRADL.json`.

This distinction applies to the fixture and resource profile, not to solver correctness policy:
the Krylov target, independently checked true-residual acceptance threshold, correction behavior
and iteration budget implemented in `cradl_strength.py` are shared by CI and ordinary CLI runs.
Do not describe those code-level solver gates as CI-only settings.

Keep this infrastructure because the design automation must be tested against real geometry; do
not let pipeline work displace the design-rule objective.

## 2027-01-01 run #317: adaptive mesh feedback and true-residual gate

Run #317 (`53185212296`, head `c8375bed04dd5468910a00b6c691666795de53bf`) confirmed
the adaptive tunnel mesh feedback at the first two FEM levels. Level 0 requested 0.400 mm and
measured 0.374312 mm after one feedback remesh (93,367 tetrahedra). Level 1 requested 0.200 mm
and met it after one feedback remesh, but the mesh grew to 828,146 tetrahedra / 3.462 million
P2 DOFs. The real-case job was interrupted by a runner shutdown during level 1 stiffness assembly;
the available Actions log does not establish who or what initiated the shutdown. Level 2 and the
three-level structural convergence gate remain unvalidated. Do not relax mesh-edge, half-ligament,
or 10% stress/deflection criteria to work around this resource limit.

The completed level 0 log exposed a solver acceptance defect: PyAMG returned `info=0` with a
residual-history ratio of `8.673e-09`, while the independently recomputed equation residual
`||b - A x|| / ||b||` was `7.743e-05`, above the configured `1e-8` tolerance. The previous
acceptance condition used the residual-history ratio alone. The solver now uses SciPy's CG/GMRES iteration with the PyAMG V-cycle exposed as its
preconditioner. This avoids stopping on the PyAMG GMRES preconditioned-residual history: SciPy
checks the actual equation residual `||b - A x|| / ||b||` against an internal `1e-9` target,
while the independent post-solve acceptance gate remains `1e-8`. When recomputation shows
recurrence drift above the gate, a residual-correction solve uses the same preconditioner and
remaining portion of the 1,500-iteration budget. The corrected displacement is accepted only after
it passes the independent `1e-8` gate; otherwise the solve fails closed. GMRES uses callback `legacy` mode so the existing 1,500 limit
continues to count inner iterations, not restart cycles. The sparse direct fallback is retained only when PyAMG is unavailable and is subjected
to the same true-residual gate. A failed Krylov solve now stops with an explicit error instead of
launching a potentially memory-prohibitive sparse LU fallback on the large refined systems.
Regression coverage injects a misleading successful GMRES result and verifies that it is rejected
without invoking the direct solver. The cantilever regression also exercises the true-residual
correction path when Krylov recurrence residual and the recomputed equation residual diverge.

These changes establish numerical fail-closed behavior, not FEM convergence. Re-run the exact
real-geometry case to see whether the tighter Krylov target reaches the true residual gate without
direct fallback. Then address the measured level-1 mesh growth as a separate performance issue,
without reducing the target resolution. Keep the full three-level solve and existing 10% stress /
deflection convergence test as acceptance requirements. The FreeCAD 26.3 AppImage cache was hit
in #317, the download step was skipped, and FreeCAD extraction/version verification succeeded.

## 2027-01-01 run #322: residual-correction regression

Run #322 (`53189019076`, commit `4c431af040c54e3d5f16e9f31d28083b09604833`)
validated the bounded residual-correction path on the cantilever FEM probe. The first solve
returned `info=0` but its independently recomputed relative residual was `1.116e-08`, just
above the unchanged `1e-8` acceptance gate. One correction solve, using the same CG method and
AMG V-cycle preconditioner within the shared 1,500-iteration budget, reduced the true residual to
`5.070e-09` (216 total iterations). A second load solved in 94 iterations with true residual
`8.212e-10`. The beam checks passed: deflection `13.66 mm` against `14.22 mm` theory and
root stress `21.0 MPa` against `22.8 MPa` theory, both within 10%.

The strength-test script still exited nonzero because its progress assertion searched for the old
`CG iteration` / `GMRES iteration` labels. The solver now identifies phases as
`CG initial iteration` and `CG residual-correction iteration`; the assertion is updated to accept
those phase labels. The log contained this one failed assertion; the subsequent cantilever physics,
contact, support, and patch checks passed. The real-geometry job had not yet reached the cable FEM
step at the time this handoff was written. Do not consider the full project FEM gate passed: the
three real-geometry refinement levels and 10% stress/deflection convergence remain unvalidated.

## 2027-01-01 tunnel refinement field-padding regression and recovery

Run #317 (`c8375bed`) used a padded constant-VIn Box field around the independently measured
tunnel resolution core. Its level-0 mesh started at 25,226 tetrahedra; the first feedback pass
measured a 0.899195 mm maximum edge against the 0.400000 mm target, then reduced the Box VIn
scale to 0.400358. The remesh generated 93,367 tetrahedra and passed the unchanged core-edge
gate at 0.374312 mm (73,880 tetrahedra had centroids in the corridor). This is the last observed
level-0 success before the field-box geometry changed.

Commit `14f4583` removed the sizing-field halo and made the constant-VIn box identical to the
edge-acceptance core, retaining only the outward Box transition. The subsequent core-only run
#324 generated 21,424 tetrahedra initially but measured a 1.402532 mm maximum core edge. Its
feedback remesh measured 0.954593 mm after growing to 96,749 tetrahedra, then 1.398933 mm
after growing to 1,395,793 tetrahedra; the next meshing pass timed out at 900 seconds. Runs
#330 and #331 repeated the same failure pattern. No complete level-0 checkpoint was produced.

The timing and field-geometry change identify removal of the sizing halo as the first regression
to correct. Restore a padded Box field using `max(0.5, 2 * tunnel_target)` for both the field
padding and its outward transition. The padding changes only where the fine characteristic size
is prescribed: `tunnel_resolution_regions`, maximum-edge measurement, sampled-ligament checks,
and final structural convergence remain unchanged. The corresponding geometry test asserts the
field box extends beyond the acceptance core while the acceptance bounds remain narrow.

This restores the previously observed level-0 behavior; it does **not** solve the separate level-1
resource problem. In #317, level 1 met its 0.200000 mm edge target after refinement but grew to
828,146 tetrahedra / 3.462 million P2 DOFs and the runner shut down during stiffness assembly.
Reduce that cost only through a separately measured meshing/solver improvement; do not relax edge,
half-ligament, true-residual, or three-level 10% stress/deflection gates.

## CI FEM level checkpoints and interrupted-run recovery

The real-case cable FEM regression publishes a separate immutable GitHub Actions artifact after
each **complete and validated** mesh level. The checkpoint contains the level's \`strength.level-N.json\`
and a manifest recording the workflow run ID, commit SHA, level, exact CI mesh profile, input
fingerprint and report SHA-256. The version-2 identity fingerprint covers the regenerated case
fixture, FEM config, solver/verifier/test source files and FEM Python/runtime package versions.
It keeps each raw input SHA-256 for audit while canonicalizing only the current temporary-workspace
prefix in fixture JSON/STEP files and the ISO timestamp in STEP FILE_NAME headers. JSON keys are
sorted for canonical serialization; values and STEP entity content remain part of the identity.
The previous version-1 raw aggregate is retained as raw_fingerprint. Version-1 checkpoint artifacts
are not eligible for version-2 restore.

The harness uploads each checkpoint immediately from the live test process through the Actions
artifact service. It does not wait for an end-of-job artifact step. On a rerun of the same workflow
run, the harness looks only at artifacts from earlier attempts, downloads the matching level, and
revalidates its manifest, identity, input fingerprint, schema and report checksum before reuse.
A different commit, workflow run, fixture, configuration, solver source or FEM runtime makes the
checkpoint ineligible; the level is recomputed instead. The current attempt uploads new, uniquely
named artifacts so immutable artifact names are not overwritten. Checkpoints are retained for
seven days, subject to repository/organization retention limits.

To recover after a job interruption, use GitHub Actions **Re-run failed jobs** (or rerun the
failed real-case job) on that same workflow run. The case build and geometry preflight are repeated
to establish fresh inputs; verified earlier FEM levels are reused, and execution starts again at
the first missing or invalid level. A newly dispatched workflow run has a different run ID and
does not import checkpoints from an unrelated run.

This is **completed-level recovery**, not continuation of a process killed inside Gmsh meshing
or stiffness assembly. A partial level is never represented as a completed strength report.
The full existing mesh-edge, true-residual, half-ligament and three-level 10% stress/deflection
convergence gates still run after the three level reports are assembled. Reusing a level report
does not bypass final convergence or \`cradl verify\`.

For an expensive LGMRES solve, the cable-route harness also writes an **iterate checkpoint** at
completed outer-iteration boundaries (the first five cycles and then every fifth; after a restore,
the first two new cycles and then every fifth). The callback writes
a cycle-specific NumPy payload and atomically switches a checksum-bearing manifest only after the
payload is durable. The parent test process watches that directory and uploads each completed
snapshot immediately to an immutable, attempt-scoped Actions artifact; the numerical solver never
receives the Actions credentials.

An iterate snapshot contains the current solution, the LGMRES augmentation directions, the
completed outer-cycle count and independently recomputed true relative residual. The small cached `A @ v` products are omitted and safely recomputed by LGMRES after restore. Before resuming, the
test rebuilds the mesh, condensed stiffness system and AMG hierarchy, then requires exact matches
for the commit, workflow run, level profile, fixture/config/source fingerprint, FEM runtime,
solver settings, and a SHA-256 fingerprint of the canonical condensed CSR matrix plus RHS. It
also recomputes the iterate's true residual and compares it with the saved value. A mismatch or
invalid payload is rejected and that level starts from zero; no stale iterate is applied.

On a later attempt of the same workflow run, the newest valid earlier-attempt iterate is restored
with its remaining portion of the original 1,500-inner-iteration budget. This is **Krylov-iterate
recovery**, not process-image recovery: Gmsh meshing, stiffness assembly, condensation and AMG
construction are repeated. The restarted solve must still satisfy the existing independent
`1e-8` true-residual gate. The complete level report, all three refinement levels, half-
ligament edge checks and 10% stress/deflection convergence checks remain mandatory. These
snapshots do not count as completed FEM levels and cannot be used as strength reports.

## 2027-01-01 bounded P2 assembly and stress postprocessing

Run #332 restored the previously successful tunnel sizing field and completed level 0:
93,367 tetrahedra, a 0.374312 mm maximum tunnel edge against the 0.400000 mm target, a
true solver residual of 9.938e-10, and an uploaded level-0 checkpoint. Level 1 met its
0.200000 mm edge target with 828,162 tetrahedra (3,462,072 vector P2 DOFs), then the hosted
runner emitted a shutdown signal during stiffness assembly. The log does not identify whether
this was an OOM, an operator cancellation or a runner-service shutdown.

The all-at-once scikit-fem bilinear-form path stages local matrices and COO coordinates for every
element before CSR conversion. An earlier draft estimated 11.9 GB while describing the coordinate
arrays as 32-bit; those assumptions are arithmetically inconsistent (float64 plus two 32-bit
coordinates is 12 bytes per entry, not 16). Withdraw that estimate until the exact staging dtypes
and peak allocations are measured. The matrix and solver hierarchy are still large, but the earlier
shutdown was not proof of OOM.

The solver now retains global DOF metadata on a minimal basis and assembles the same global CSR
stiffness operator in 8,192-element batches. Stress quadrature is also evaluated in bounded batches.
The batches share the original global DOF map; they do not partition the structural problem, alter
the P2 element, change loads or boundary conditions, or stitch independent displacement fields.
A small-mesh regression compares the batched global matrix and per-element von Mises values with
the original full-basis results. CI must still establish the memory/time effect and complete the
three refinement levels; no performance improvement or end-to-end FEM pass is claimed yet.

The level-0 checkpoint from run #332 is retained under that same workflow run for the failed-job
retry. A retry must demonstrate checkpoint restoration before it can count as a recovery success.

## 2027-01-01 run #333: bounded assembly completes; AMG setup interrupted

Run #333 (53208023773, commit 2772d8d) provides the first real-case evidence that the bounded
P2 assembly gets through level 1. The level-1 mesh contained 828,146 tetrahedra and 3,462,000
vector P2 DOFs. The realized J10 tunnel edge met the unchanged 0.200000 mm target after feedback
remeshing, with effective Box VIn 0.059801 mm. All 102 stiffness batches completed and produced
a 3,462,000 x 3,462,000 global CSR matrix with 291,273,394 nonzeros. Both mesh components had
six supported rigid-body modes (12 near-nullspace vectors total).

The log then entered PyAMG smoothed-aggregation hierarchy construction for 3,454,192 free DOFs.
It ended at "Error: The operation was canceled." before the hierarchy-ready message, coarse-grid
diagnostics, V-cycle probe or Krylov iterations. This confirms that chunked assembly completes;
it does not establish a successful solve or identify why AMG setup was interrupted. No OOM event
counter or peak-memory measurement was available in this run. The configured 900-second solver
timeout and 45-minute Actions job timeout are distinct from this observed cancellation message.

One concrete memory amplifier to measure is Dirichlet condensation: solve_once receives the
assembled global matrix and condense creates the free-DOF operator while the original matrix is
still referenced by the caller. AMG hierarchy construction then adds strength graphs,
interpolation/coarse operators and work arrays. Do not label this OOM without telemetry and do not
change AMG coarsening, near-nullspace modes, boundary conditions or Krylov acceptance to guess
around it.

Commit ea9f8a8 added process RSS/HWM and cgroup memory snapshots after assembly and around
condensation, plus a 10-second monitor during AMG hierarchy construction. Run #334 (job
164780717376) showed level 1 with 828,438 tetrahedra and 3,463,302 P2 DOFs. The matrix had
291,375,597 nonzeros. Process RSS was 4,017.6 MiB after assembly, 8,366.3 MiB after condensation,
and peaked at 15,104.2 MiB during AMG hierarchy construction. The runner then reported a shutdown
signal, followed by "The operation was canceled." This is strong evidence that the memory pressure
is concentrated in condensation plus AMG; it is not a cgroup OOM confirmation. The first cgroup
probe returned unavailable counters because it assumed a fixed /sys/fs/cgroup path, and its parser
test failed for the same reason.

The diagnostic correction now resolves cgroup v1/v2 paths from /proc/self/cgroup and
/proc/self/mountinfo, captures ancestor limits and hierarchical/local OOM counters, and records
MemAvailable as well as process RSS/HWM. The parent harness uses the same discovery helper and
includes that helper's SHA-256 in checkpoint identity.

The solver also has a narrowly guarded matrix-lifetime improvement: for the final load in a
no-contact solve, it releases the caller's reference to the global stiffness matrix immediately
after Dirichlet condensation, before AMG hierarchy allocation. Multi-load and contact-iteration
solves retain the original matrix because later constrained systems may need to be condensed from
it. This does not alter A, b, the near-nullspace, AMG options, Krylov method or acceptance gates.
A regression checks that the release callback runs after condensation and before AMG creation;
the existing cantilever, contact and true-residual tests continue to exercise the numerical path.
The real-case next run must compare before/after-condensation and AMG peak RSS to establish the
actual saving. The mesh schedule, 8,192-element batches, 12 component-local rigid-body modes,
solver iteration budget, true-residual threshold and three-level 10% convergence gates remain
unchanged. The new commit's level-0 checkpoint is independent; earlier run artifacts are not
cross-imported across workflow runs.

## 2027-01-01 runs #338 and #340: matrix release, AMG memory and restarted GMRES

Run #338 (53213126130, commit 65e0974) and Run #340 (53213278073, commit dccaab2)
passed the Python test suite and both KiCad 9/10 jobs. The latest Run #340 also passed the
weak-reference regression proving the original global sparse stiffness matrix is freed before
AMG construction.

The released-matrix measurement is concrete: Run #338 level 1 fell from 8,369.2 MiB RSS
immediately after condensation to 5,035.4 MiB after releasing the original matrix (3,333.8 MiB
lower). Run #340 measured 8,319.2 MiB to 4,985.3 MiB (3,333.9 MiB lower). This reduces the
overlap between the full and condensed stiffness operators, but it does not remove the AMG peak.

In Run #340 level 1, AMG completed in 180.9 seconds for 3,454,192 free DOFs, with hierarchy
sizes [3,454,192, 127,476, 1,224, 48]. Process RSS peaked at 14,768.7 MiB; the runner service
cgroup peaked at 15,249.6 MiB. Host MemAvailable fell to 168.1 MiB, and process swap peaked at
about 1.8 GiB during setup. The discovered service cgroup exposed no finite memory.max and all
observed oom/oom_kill counters remained zero. This establishes severe host memory pressure and
swapping, not a recorded kernel/cgroup OOM kill.

The coarse operator was symmetric to 1.154e-15 and had 24 positive, 24 near-zero and no negative
eigenvalues (minimum -6.262e-19, within the numerical zero tolerance). The tested V-cycle had
symmetry defect 1.206e-13 and minimum sampled Rayleigh quotient 8.014. The selector conservatively
kept GMRES because the coarse matrix was not strictly positive definite. Do not switch to CG merely
from these sampled V-cycle probes.

The 900-second level-1 timeout was a solver-budget failure, not an AMG hang: after AMG and its
diagnostics completed, GMRES had only reached 50 inner iterations in 270.6 seconds, with
preconditioned relative residual 1.875e+01. Level 0 completed in the same run after 953 iterations
and 504.6 seconds, with independently recomputed true relative residual 9.321e-10. The default
SciPy GMRES restart was 20, causing frequent short restarted Krylov cycles on this poorly
preconditioned large system.

The next measured experiment sets an explicit GMRES restart of 100 while retaining the same
1,500 total inner-iteration budget, solver tolerances, true-residual acceptance gate, AMG
hierarchy, smoothing, near-nullspace and boundary conditions. This trades a bounded larger
Krylov basis for fewer restart losses; the solver must still return a successful status and pass
the independent true-residual check. CI will compare iteration progress, wall time and peak RSS.
No convergence or memory improvement is claimed until the real level-1 run demonstrates it.

## 2027-01-02 run #341: GMRES restart experiment and LGMRES follow-up

Run #341 (53228192503, commit feaedb4) passed the Python suite and both KiCad jobs. Level 0
improved from 953 GMRES iterations / 504.6 seconds at restart 20 (run #340) to 341 iterations /
164.2 seconds at restart 100, with true relative residual 6.576e-10. Level 1 still timed out:
after AMG setup, GMRES had completed only 50 iterations in 230.8 seconds and its preconditioned
residual was 9.47. The level-1 hierarchy used 3,454,192 free DOFs, and the runner cgroup peak
was about 15.3 GiB with host memory pressure and swapping. The larger restarted basis improved
the small level but did not solve the large case within the per-level timeout.

The next experiment is an explicit SciPy LGMRES fallback, enabled only for the real-case CI
step by `CRADL_FEM_KRYLOV_METHOD=lgmres`. The application default remains GMRES unless an
operator sets this environment variable. The strict CG path remains available only when the
existing measured SPD criteria all pass; no sampled V-cycle result overrides the coarse-operator
positive-definiteness check.

SciPy's LGMRES callback runs once per outer cycle and receives the current full solution vector.
Each outer cycle contains up to `inner_m=30` inner GMRES iterations; the experiment uses
`outer_k=3` augmentation vectors and at most 50 outer cycles. That bounds inner GMRES work to
1,500 iterations without allocating GMRES's 100-vector restart basis. The outer-cycle callback
and `info` semantics are accounted for separately from inner iterations. Any residual correction
reuses the original RHS, supplies the current full solution as `x0`, and carries the same
augmentation-vector bank, while sharing the remaining 1,500-inner-iteration budget.

The PyAMG hierarchy, smoothing, component-local near-nullspace, matrix-release boundary
conditions, force/load inputs, mesh targets, and 900-second level timeout are unchanged. The
SciPy true-residual check and independent `1e-8` acceptance gate remain mandatory. The
unit regression checks LGMRES configuration, outer-to-inner budget accounting, and correction
from the full solution. No LGMRES convergence, speed or memory improvement is claimed until the
real level-1 case completes and reports its residual and peak memory.

SciPy API reference: https://docs.scipy.org/doc/scipy/reference/generated/scipy.sparse.linalg.lgmres.html


## 2027-01-02 run #343: LGMRES level-0 result and level-1 runner shutdown

Run #343 (53232790931, commit e554c04) passed the Python test job, including mutation tests,
and both KiCad 9 and KiCad 10 jobs. The real cable-pull FEM job completed level 0 and uploaded
its checkpoint. The selected LGMRES solve used 17 outer cycles (at most 510 of the shared
1,500 inner iterations), took 240.4 seconds, and passed the independent true-residual gate at
9.573e-10. The requested 0.400 mm tunnel target realized a 0.374312 mm maximum element edge.
The run does not establish that LGMRES is faster than GMRES: run #341's corresponding level-0
GMRES solve took 164.2 seconds / 341 iterations with residual 6.576e-10.

Level 1 began at a 0.200 mm tunnel target and completed stiffness assembly and Dirichlet
condensation. Releasing the original stiffness matrix reduced process RSS from 8,284.8 MiB to
4,951.1 MiB before AMG allocation. AMG hierarchy construction was still running when the
hosted runner sent a shutdown signal. The last sample recorded process RSS 13,346.0 MiB, process
peak RSS 14,464.6 MiB, process swap 2,666.9 MiB, system available memory 137.9 MiB, and cgroup
peak 14,944.8 MiB. All visible cgroup OOM and OOM-kill counters remained zero. The job was
cancelled before level-1 Krylov iteration began; the log does not establish whether the shutdown
was caused by host pressure or an external cancellation. Level 1 convergence and level 2 remain
unverified.

The follow-up adds process/host/cgroup memory snapshots to LGMRES progress callbacks at cycle
0 and every five outer cycles, including residual-correction phases. The displayed phase budget
now uses the actual remaining outer-cycle allowance rather than the original 50-cycle maximum.
This is diagnostic only: it does not alter solver settings, iteration limits, or acceptance gates.

## 2027-01-02 run #344: AMG hierarchy memory and no-strength-copy experiment

Run #344 (53246019898, commit b170d3d) passed the Python suite including mutation tests and
both KiCad jobs. Its real level-1 case entered PyAMG hierarchy construction but was cancelled
before that stage completed or before any level-1 Krylov solve. At 84-114 seconds into hierarchy
construction, process RSS rose from 13,071.8 to 13,637.8 MiB, process peak RSS was 14,484.0 MiB,
swap remained about 2.1-2.5 GiB, and host-available memory fell from 380.5 to 264.3 MiB. The
cgroup recorded one `sock_throttled` event; visible OOM and OOM-kill counters remained zero.
This is severe host-memory pressure, not evidence of a cgroup OOM kill. Level 0 passed; level 1
and level 2 remain unverified.

The memory-focused change targets the explicit PyAMG strength graph. PyAMG 5.4.1's
`symmetric_strength_of_connection` allocates new CSR `indptr`, `indices`, and data arrays with
the same shape as the fine operator. At the previously measured level-1 scale of 291,273,394
nonzeros, a float64/int32 CSR copy alone is about 3.5 GiB, before temporary arrays. PyAMG's
`strength=None` mode is documented to treat all nonzero matrix entries as strong, and its
5.4.1 implementation sets the strength graph to `A.tocsr()` rather than constructing a separate
strength matrix. The existing symmetric strength threshold is zero, so it already retains all
nonzero connections; this experiment removes the redundant strength-graph allocation without
introducing a drop threshold.

`CRADL_FEM_AMG_STRENGTH=none` is enabled only on the real-case CI step. The application default
remains `symmetric`; invalid values fail explicitly. The near-nullspace, candidate improvement,
prolongation smoothing, pre/post-smoothers, coarse solver, Krylov method/budget, load, mesh and
independent true-residual gate are otherwise unchanged. The solver logs the selected strength
mode, and tests check option validation and that `strength=None` reaches PyAMG. The next run must
establish whether AMG setup completes, record hierarchy level sizes and memory peak, and then
verify level-1 solve residual/stress. This remains an experiment, not a default change.

## 2027-01-02 run #345: no-strength AMG completes; level-1 LGMRES stalls before an outer cycle

Run #345 (53249641453, commit `a957a3a1791c994f823a78ecb6d3a45f2eeca16e`) passed the
KiCad 9 and KiCad 10 live-plugin jobs. Its Python test job failed on a stale mock assertion:
the fixture explicitly sets `FEM_AMG_STRENGTH=None`, but the test still demanded
`strength='symmetric'`. The observed PyAMG calls contain `strength=None`; the separate
configuration test continues to assert that the ordinary application default is
`'symmetric'`. This is a test-expectation defect, not evidence of a production-default change.
Mutation and package steps were skipped because the test step failed.

The real cable-route builder and geometry preflight passed. Level 0 completed with LGMRES after
17 outer cycles (at most 510 of the shared 1,500 inner iterations), 247.1 seconds and an
independently recomputed true relative residual of `5.641e-10`. The realized tunnel maximum
edge was 0.374312 mm against the 0.400 mm target. This establishes the level-0 numerical solve,
not three-level mesh/structural convergence.

Level 1 completed mesh feedback, all 102 bounded stiffness-assembly chunks, and Dirichlet
condensation for 3,454,264 free DOFs and 291,279,068 stiffness nonzeros. The no-strength-copy
PyAMG hierarchy completed in 132.7 seconds with sizes
`[3454264, 127584, 1224, 48]`. Process peak RSS was 13,265.7 MiB, process swap remained
0 MiB during AMG, system-available memory after hierarchy construction was 5,952.4 MiB, and
the service cgroup peak was 14,635.4 MiB. This is a material improvement over run #344's
incomplete hierarchy (14,484 MiB process peak and roughly 2.1-2.5 GiB swap), although runner
conditions differ. The coarse operator symmetry defect was 1.314e-15, with 24 positive and
24 near-zero eigenvalues; the 8.1-second V-cycle probe had symmetry defect 2.433e-14 and
minimum sampled Rayleigh quotient 7.999. The conservative selector therefore used LGMRES,
not CG.

The level-1 LGMRES solve emitted its initial outer-cycle callback at 0/50, but the run
logged no five-cycle progress update before timeout. The progress logger intentionally emits
LGMRES residual snapshots only at cycle 0 and every five completed outer cycles; absence of a
five-cycle update is therefore not evidence that zero outer cycles completed. The run ended
without an OOM/OOM-kill event and without a level-1 checkpoint. Level 2 and final three-level
convergence remain unverified. The time budget includes mesh generation, assembly, condensation
and AMG; it must not be reported as 900 seconds spent solely inside LGMRES.

The follow-up adds a 10-second memory monitor around initial and residual-correction LGMRES
calls. It reports whether the process is inside an `A` sparse matvec, an AMG V-cycle, or
SciPy's inner GMRES/orthogonalization work. Lightweight per-call timing counters report the
first and every fifth completed operator application, including cumulative, mean and maximum
time. The instrumentation is confined to the configured LGMRES path and does not change
operator values, Krylov parameters, the production-default solver, the 1e-9 internal target
or independent 1e-8 true-residual acceptance gate. The stale mock assertion is corrected to
expect `strength=None` for this CI fixture while the separate default-mode assertion remains
in place. Run #347 supplies the first measured level-1 operator cost profile; the next diagnostic
must split the AMG V-cycle cost by hierarchy level and pre/post smoother before any
preconditioning, mesh or acceptance policy is changed.


## 2027-01-02 run #347: level-1 AMG V-cycle dominates the measured solve cost

Run #347 (53253546443, commit `65692f0a2b54652a2d2adb0c9812cc59f71b11f6`) passed the
Python test suite, all planted mutation checks, package creation, and the KiCad 9 and KiCad 10
live-plugin jobs. The real-case job passed cable routing, geometry preflight, and the level-0
FEM solve, then timed out in level 1. No level-1 checkpoint was produced; level 2 and the
three-level stress/deflection convergence gates remain unverified.

Level 0 assembled 93,367 tetrahedra and 444,690 vector DOFs. Its LGMRES solve completed in
192.1 seconds after 17 outer cycles (at most 510 of the shared 1,500 inner iterations), with
`info=0` and independently recomputed true relative residual `9.653e-10`, below the unchanged
`1e-8` gate. The measured connector-tunnel maximum element edge was 0.374312 mm against the
0.400 mm target. This is a successful level-0 solve and local mesh check, not a complete
three-level case acceptance.

Level 1 assembled 828,146 tetrahedra, 3,462,000 vector DOFs and 291,273,394 stiffness
nonzeros; Dirichlet condensation left 3,454,192 free DOFs. The no-strength-copy hierarchy
completed in 147.3 seconds with level sizes `[3454192, 127476, 1224, 48]` and 12
component-local rigid-body modes. The real-case job then entered LGMRES at 05:35:14Z. During
the 414 seconds of solver execution observed before the 900-second **whole-level** timeout,
the trace recorded 105 AMG V-cycle applications (372.7 seconds cumulative; 3.5 seconds mean;
3.7 seconds maximum) and 105 fine-operator matvecs (32.8 seconds cumulative; about 0.3 seconds
mean). For comparison, level 0 recorded 383 V-cycle applications in 155.9 seconds (0.4 seconds
mean; 0.5 seconds maximum) and 384 operator matvecs in 14.6 seconds. The large-level V-cycle,
not the outer sparse matrix product, is the dominant measured iterative cost.

At the last level-1 memory sample, process RSS was about 10.6 GiB, peak RSS 13,293.6 MiB,
service-cgroup peak 14,876.1 MiB, swap 0 MiB and host-available memory about 4.5 GiB. No
cgroup OOM or OOM-kill event was recorded. The level timeout is not evidence of an OOM kill.
The LGMRES progress logger emits full residual snapshots every five outer cycles; the lack of
a five-cycle update in this partial trace does not establish that no outer cycle completed.
The log does not provide a level-1 true residual at timeout, so convergence is unknown.

The next diagnostic instruments each hierarchy level's pre- and post-smoother separately and
reports how many condensed vector DOF groups retain all three displacement components. This is
needed before considering a vector-block smoother: the current `block_gauss_seidel` setup
receives CSR matrices without an explicit block size, and PyAMG's setup resolves that to
`blocksize=1` (pointwise Gauss-Seidel), not a physical three-component block. The boundary
conditions include component-selective normal constraints, so simply changing the block size
to three could combine unrelated free DOFs after condensation. No smoother, Krylov budget,
mesh, load or acceptance setting is changed by this diagnostic. PyAMG implementation reference:
https://github.com/pyamg/pyamg/blob/main/pyamg/relaxation/smoothing.py


## 2027-01-02 run #350: AMG smoother breakdown; level-1 cycle remains too expensive

Run #350 (53260877086, commit `98f86108d208596b40db980bff47043cec6a28fc`) passed the
Python suite, all planted mutation checks, package creation, and KiCad 9/10 live-plugin jobs.
The real cable-route/FEM job passed geometry preflight and the level-0 FEM solve, then timed
out in level 1. The run produced only the level-0 checkpoint; level 1, level 2, and three-level
stress/deflection convergence remain unverified.

Level 0 used 439,310 free DOFs and an AMG hierarchy of sizes
`[439310, 21624, 408]`, built in 15.5 seconds. LGMRES converged in 19 outer cycles
(570 upper-bound inner iterations) in 261.2 seconds with `info=0` and independently
recomputed true relative residual `9.814e-10`, below the unchanged `1e-8` gate.
Its 448 V-cycles took 213.9 seconds total; fine-level pre/post smoothing accounted for
97.0 seconds, and level-1 pre/post smoothing for 18.5 seconds. The 0.400 mm tunnel target
realized a 0.374312 mm maximum edge.

The level-1 mesh had 3,454,264 free DOFs and its hierarchy
`[3454264, 127584, 1224, 48]` completed in 132.4 seconds. The condensed DOF profile
contained 1,149,070 complete three-component groups, 3,527 two-component groups, no
one-component groups, and 1,427 fully constrained groups. This describes component
availability but does not establish a safe block ordering or justify changing smoothers.

During the available 366 seconds of the level-1 LGMRES phase, 80 V-cycle applications
completed; their cumulative duration was 321.8 seconds (about 4.0 seconds each). The 80
completed outer stiffness-operator matvecs took 32.3 seconds total. The hierarchy smoother
totals were 72.9 seconds pre + 71.9 seconds post on level 0, 16.9 seconds pre +
16.9 seconds post on level 1, and approximately 0.1 seconds on level 2. Thus the smoother
timings explain about 178.7 seconds of the 321.8-second V-cycle cost; roughly 143 seconds
remain attributable to residual products, restriction/prolongation, coarse solve, and
associated cycle work. No completed five-cycle progress callback or final true residual was
reported for level 1. The whole-level 900-second timeout includes mesh, assembly,
condensation, hierarchy construction, and solve time; it is not a 900-second Krylov timeout.
The final memory report showed no cgroup OOM or OOM-kill events, and swap remained zero.

The next diagnostic wraps only the multigrid restriction and prolongation operators and
coarsest solver with timing-preserving `LinearOperator`/callable adapters. It records their
per-level call counts and elapsed time without changing the underlying numerical actions.
The true-residual acceptance gate, solver choices, pre/post smoothers, iteration budgets,
mesh targets, loads, and boundary conditions remain unchanged. The next run should attribute
the missing V-cycle time before any transfer, coarse-solver, or smoother strategy is changed.

PyAMG 5.4.1 cycle implementation reference:
https://github.com/pyamg/pyamg/blob/v5.4.1/pyamg/multilevel.py

## 2027-01-02 run #3: level-1 solve reaches only two outer cycles before the whole-level timeout

Run #3 (`53269876679`, commit `1f45efefec999bc09557b498a69bdf51c127de00`) passed the
complete Python suite, all planted mutation checks, the PCM package build, and both KiCad 9/10
jobs. The cable-route/FEM job completed level 0, then timed out in level 1. The run produced two
level-0 iterate artifacts (outer cycles 5 and 10) and the completed level-0 strength checkpoint;
no level-1 iterate or level-1 strength report was produced.

Level 0 completed with the 0.400 mm corridor target realized at 0.374312 mm maximum edge and
73,880 corridor tetrahedra. Its immutable completed-level report was uploaded after validation.
The two intermediate iterate payloads were separately downloaded and checked against their
manifest SHA-256 digests; their solution and three augmentation vectors were finite and had the
expected vector size. The cycle-10 snapshot recorded a true relative residual of
`1.73e-8`, which is a resumable intermediate state and not a converged FEM acceptance.

Level 1 built 828,162 tetrahedra, assembled a 3,462,072-DOF P2 matrix with 291,279,068
nonzeros, condensed to 3,454,264 free DOFs, and built the AMG hierarchy. The 900-second
whole-level timeout started before meshing and therefore left roughly five minutes for the
LGMRES phase. In that solve, the trace recorded 70 AMG V-cycle applications (260.1 seconds
cumulative, 3.7 seconds mean, 3.8 seconds maximum) and 70 fine-operator matvecs
(26.7 seconds cumulative, 0.4 seconds mean). The finest-level pre/post smoother totals were
about 62.1/61.1 seconds; the next level's were about 13.0/12.9 seconds. Process RSS was
about 10.5 GiB, peak RSS 13.3 GiB, service-cgroup peak 14.86 GiB, swap 0, and host-available
memory about 4.54 GiB. No cgroup OOM or OOM-kill event occurred.

The timeout reported that the latest uploaded iterate was still outer cycle 0. This was a
checkpoint-cadence defect, not a missing solver callback: SciPy invokes the LGMRES callback at
the start of every outer cycle, while the implementation only logged cycle 0 and every fifth
completed cycle and only saved at cycles 5, 10, etc. With `inner_m=30`, 70 preconditioner
applications represent only about two completed outer cycles. The refined solve therefore
timed out before the previous save threshold could fire.

The cadence now reports the first five completed outer cycles and two new cycles after each
restore, then reports every fifth cycle. It checkpoints those same early-cycle boundaries, then
every fifth cycle. The test suite exercises the actual SciPy callback boundary and the fresh/
resumed cadence policy. This keeps a usable level-1 snapshot inside the observed whole-level
budget without changing `rtol=1e-9`, the independent `1e-8` true-residual gate, the shared
1,500-inner-iteration budget, mesh sizes, loads, or physical acceptance criteria. The uploader
also treats subprocess timeouts as retryable upload errors.


## 2027-01-02 run #355: early checkpoints work; retry identity mismatch blocks resume

Run #355 (`53272401608`, commit `3f7736ea3aeb6db00e8119c3f37ab54d75849a6d`,
attempt 2) passed the Python suite, all planted mutation checks, package creation, and the
KiCad 9.0 and 10.0 live-plugin jobs. The real cable-route/FEM job passed geometry preflight
and level 0, then timed out in level 1. The only failing CI gate was the real-case FEM job.

Level 0 completed in 179.3 seconds after 17 LGMRES outer cycles (at most 510 of the shared
1,500 inner iterations), with `info=0` and independently recomputed true relative residual
`9.696e-10`, below the unchanged `1e-8` acceptance gate. The solver's internal target
remains `rtol=1e-9`. This does not establish refined-level or three-level convergence.

The level-1 matrix had 3,454,192 free DOFs. Attempt 1 reached three outer cycles and a true
relative residual of `1.753e+00` at its last reported progress point; attempt 2 reached four
cycles and `4.581e-01` after 468.8 seconds of LGMRES execution. In attempt 2, 125 AMG
V-cycles consumed 422.1 seconds (3.4 seconds mean, 3.8 seconds maximum), while 125 fine
operator matvecs consumed 35.5 seconds. The whole-level 900-second limit expired before a
level-1 solve passed its residual gate. Level 2 and the three-level stress/deflection
convergence checks remain unverified.

During attempt 2 the process reached 13,293.3 MiB peak RSS and the service cgroup reached
14,874 MiB peak; swap remained zero and no cgroup OOM or OOM-kill event was recorded.
This remains a time/convergence problem, not evidence of an out-of-memory termination.

The early-cycle callback snapshots are now captured: attempt 1 produced level-0 cycles
1, 2, 5, 10 and 15 plus level-1 cycles 1–3; attempt 2 produced level-1 cycles 1–4. Their
payloads were separately checksum- and shape-validated. However, attempt 2 rejected the
prior completed level-0 checkpoint and prior level-0/level-1 iterate snapshots because the
aggregate `input_fingerprint` did not match. The attempt-1 and attempt-2 level-0 fingerprints
were respectively
`3536c06c39a850bdd0ded97dae5fd0e428f85b1c5060f76bb562653998cd4a17` and
`c3525f7420ee70df8943d2e94e0141e0f64e7208848f80f058ce4a3e946f6aed`. Commit, runtime
signature and pinned package versions matched, but the former inventory format exposed only
the aggregate hash. The specific differing file was therefore not established, and no
matrix/RHS equivalence claim is made.

The follow-up records a deterministic per-file inventory of every fingerprint contributor:
relative path, byte size and SHA-256 for copied case outputs, FEM configuration and each
pinned source file. The version-1 aggregate hash is deliberately computed from the same
path/SHA-256 pairs as before, so the diagnostic byte-size field does not change checkpoint
identity semantics. CI uploads this JSON inventory as a separate attempt-scoped artifact;
upload failure is diagnostic-only and never bypasses or weakens restore validation. The
next comparison must identify the changed path(s), then separately establish whether
differences are semantically relevant before any normalization is considered. Only after
matching source-input identity should the rebuilt condensed matrix/RHS fingerprint be
compared. Do not alter mesh generation, solver policy, timeouts, Krylov budgets or physical
acceptance gates on this evidence alone.


## 2027-01-02 run #359: fingerprint compatibility test oracle

The exact-head run `53281747096` passed the KiCad 9.0 and 10.0 jobs, but the Python
job stopped in `test_cradl_fem_checkpoints.py` at the new legacy-fingerprint equivalence
assertion. The inventory helper sorts every path/SHA-256 entry before hashing, matching
the original version-1 implementation's `sorted(entries, key=lambda item: item['path'])`.
The test's separately constructed legacy reference list was still in fixture/config/source
insertion order, so its expected payload was not canonical. The test now sorts its reference
entries by path before hashing. This changes only the test oracle; checkpoint inputs, version-1
fingerprint construction, restore identity checks and numerical acceptance gates are unchanged.

The real cable-route/FEM job is evaluated independently. Do not infer a checkpoint-resume or
three-level FEM pass from this test correction; compare the attempt-scoped input-inventory
artifacts and retain the existing strict identity checks.


## 2027-01-02 run #360 follow-up: canonicalize only generated workspace metadata

The per-file comparison across runs #356–#359 identified the same eight generated fixture outputs
changing hashes at constant byte lengths. Source inspection gives specific non-geometric causes:
cradl_kicad.read_board_text() records the absolute temporary board path in the source/derived
board manifests; cradl build records absolute workspace paths in auto.json; the verifier
can include full output paths in diagnostic evidence. The main front.step/back.step files
already replace the STEP FILE_NAME timestamp, while KiCad board export, calibration export,
and FreeCAD cable/mating gauge exports did not.

The checkpoint input identity now has a version-2 canonical digest alongside each untouched raw
SHA-256. Fixture JSON is normalized only by replacing this run's temporary workspace root and
sorting JSON keys. Fixture STEP files are normalized only by replacing that same workspace prefix
and the ISO timestamp in the FILE_NAME header. The previous version-1 aggregate is preserved
as raw_fingerprint; version-1 completed-level artifacts are not eligible for version-2 restore.
The regression tests use two different temporary roots and STEP timestamps, then change a STEP
geometry entity to prove that non-metadata geometry changes still invalidate identity. These
tests prove the canonicalizer's bounded behaviour, not that a particular CI run's generated
solids are otherwise identical.

The next same-workflow retry on one commit must compare raw and identity hashes for every file.
A path/timestamp-only raw difference with identical identity hashes is eligible for the existing
strict restore checks; the rebuilt condensed CSR matrix/RHS hash and independently recomputed
true residual are still mandatory for iterate resume. Do not bypass either check, alter mesh
generation or relax any physical/numerical acceptance gate.


## Working rules

- Keep work on `automation`; do not modify `main` or rewrite unrelated branches.
- Read repository guidance first on each fresh checkout; no `AGENTS.md` was present in the initial
  branch tree.
- Preserve current CLI/plugin compatibility unless a migration is deliberately tested.
- Avoid adding arbitrary numeric defaults without provenance and a test tied to the rule.
- Never call a case ready to print solely because CAD generation succeeded.
- Update this document with completed rules, evidence, tests, exact commits, and unresolved design
  risks.
