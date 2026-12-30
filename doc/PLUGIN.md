# A KiCad plugin and UI for CRADL (plan)

Planned 29 December 2026; nothing here is built yet. CRADL today is four scripts run from a shell
against a board file and a JSON config, with its markers (footprint fields, named rule areas)
set by hand in KiCad. The plugin brings that into the PCB editor: mark the parts, set the case
up, build it, see it, check its strength, make the calibration print, export what to print.

## What KiCad offers (checked 29 December 2026)

- **IPC API plugins** are KiCad's way forward: a `plugin.json` names the plugin's actions, KiCad
  runs each in an external Python it manages (a virtual environment per plugin), and the plugin
  talks to the running PCB editor through `kicad-python` (`kipy`), the official bindings over a
  Protobuf API. [For add-on developers](https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/for-addon-developers/),
  [APIs and bindings](https://dev-docs.kicad.org/en/apis-and-binding).
- **The SWIG bindings** (`import pcbnew`, which `cradl_board.py` and gbagate's layout scripts use)
  are deprecated since KiCad 9; KiCad's docs plan their removal in KiCad 11
  ([PCB Python bindings](https://dev-docs.kicad.org/en/apis-and-binding/pcbnew/); a
  [developer-list note](https://groups.google.com/a/kicad.org/g/devlist/c/26mkQwTpJac) says
  plugins not moved to the IPC API will stop working then). Some third-party pages say KiCad 10;
  the official page says 11.
- **Limits of the IPC API in KiCad 9 and 10**: it talks only to a running KiCad GUI, and cannot
  plot or export (added in KiCad 11) ([CI write-up](https://adamws.github.io/using-the-new-kicad-ipc-api-in-a-ci-environment)).
  CRADL's STEP export already uses `kicad-cli`, which stays.
- Checked 30 December 2026 from KiCad 10.0.9's own schema (`/usr/share/kicad/schemas/api.v1.schema.json`)
  and kicad-python's sample plugins: `plugin.json` (identifier, name, description, runtime python,
  actions with entrypoint, scopes, show-button, light and dark icons), a `requirements.txt` beside
  it, KICAD_API_SOCKET and KICAD_API_TOKEN set for the plugin, `KiCad().get_board()` for the open
  board, `get_kicad_binary_path('kicad-cli')`; plugins in `~/.local/share/kicad/<version>/plugins`
  on Linux, the API server enabled in Preferences > Plugins.
- Still to verify: how a plugin declares its Python dependencies for the managed
  environment, the supported Python versions (a list post put them at 3.9-3.12), and whether
  `kipy` reaches footprint fields and rule areas (zones) for writing as well as reading.

## Shape

    KiCad PCB editor ── IPC (kipy) ──  CRADL plugin (its own window)
                                          │  reads the board, selection; writes fields, rule areas,
                                          │  a case footprint for the 3D viewer, result markers
                                          ▼
                                       `cradl` command line (subprocesses, JSON progress)
                                          ├─ board reader (no SWIG: parses .kicad_pcb)
                                          ├─ assess      (stage-specific design readiness gates)
                                          ├─ synthesize  (evidence-backed first-pass case config)
                                          ├─ kicad-cli  (board STEP export, renders)
                                          ├─ freecadcmd (case build, STEP verification, calibration print)
                                          └─ FEM loop    (wall/rib sizing → bounded rebuild → mesh convergence)
                                          └─ FEM Python (gmsh, scikit-fem, pyamg: strength)

- **Heavy work stays out of KiCad.** A case build takes minutes and gigabytes; the plugin starts
  `cradl` as a subprocess, streams its progress (already on stderr; to become JSON lines), and can
  cancel it. KiCad stays responsive; a crash in FreeCAD costs a run, not the board.
- **No SWIG anywhere.** `cradl_board.py` moves from `pcbnew` to reading the `.kicad_pcb` file
  (S-expressions: outline, holes, footprints with fields, positions, sides, 3D models, courtyards,
  rule areas). That works headless, in CI, and in KiCad 11.
- **One command line** first, which the plugin then drives: `cradl assess`, automatic `cradl build`
  (synthesis, configured-load sizing, bounded rebuilds, final-geometry mesh convergence and verification),
  `cradl verify`,
  `cradl strength`, `cradl calibrate make|measure`, `cradl render`,
  `cradl export` (scaled print files). The shell workflow and the plugin are then the same thing.

## The window

A native Qt window (PySide6, in the plugin's environment) from a PCB-editor toolbar button.

**Task first** (decided 30 December 2026). Nobody should need CRADL's field names, rule areas or
JSON: the person says what they want in plain words, CRADL proposes what it can see for itself, and
the window writes the markers and the config. Everything stays reachable as numbers for anyone who
wants them, and the files are unchanged, so the command line, reviews and version control work as
before.

1. **Suggestions** (`cradl_suggest.py`, done 30 December 2026). On opening, CRADL reads the board
   and proposes a case item by item, each with why and Accept or Skip: openings for connectors that
   reach an edge (moulded for shelled plugs), flaps over push switches (pairs facing each other), an
   air pocket over a radio's antenna (its own keep-out, else a rule area naming the antenna, else
   its courtyard), a window over a display. What is already set is listed. Skips are remembered.
2. **Selected part** (done 30 December 2026; role override added 30 December 2026). Click a
   footprint in KiCad and choose its interpretation (automatic, connector, push button, radio,
   display, or ignore), then what the case does there: cover it; an opening in a wall (shaped to the
   part or not); a window over it; an air pocket over it; press it through the case (a flap); how
   loose it fits (standard, +0.3 mm, +0.6 mm). The role is written to the hidden `CRADL_ROLE`
   footprint field; it overrides name heuristics but does not assert geometry certainty. Behind the
   scenes: footprint fields, a named rule area, and the config's buttons.
3. **The plan on the board** (`cradl_plan.py`, done 30 December 2026). The case's shapes drawn on a
   user layer in a second: outline, openings (as the last build cut them while unchanged, else an
   estimate, labelled), flaps sized from the resin, pins, pockets, windows; redrawn after each
   change, removed with one click, each draw one undo step in KiCad.
4. **Case** (done 30 December 2026): how it closes (snaps or screws), what it is printed in (the
   catalog's resins, each with its strength, stiffness, elongation and softening point), the three
   walls, and "Let CRADL size the walls" (saves, checks the strength, applies what it needs).
   **Advanced** below it: every setting, built from `cradl_schema.py` (each described once: label,
   help, kind, default), and tables for flaps, contact stops, pads and ribs. Only what differs from
   the defaults is written; notes and unknown keys are kept; a cell that does not read is named and
   nothing is saved.
5. **Loads** (done): a preset (a thumb on the back, a finger on the front, a grip on a long or short
   side, a pocket squeeze) at a place (the part selected in KiCad, a pocket, the board's middle, any
   part), then the numbers in a table.
6. **Strength** (done): Quick or Careful, a verdict per load in plain words with its fix ("Make the
   back 1.4 mm", "add a rib inside, 2.0 mm wide and 2.8 mm deep"), Apply (`cradl_verdict.py`, the
   same as `cradl strength --apply`). Still to come: the weak spot marked on the board.
7. **Build** (done): the case, its log, a render. It builds from the saved board file and offers to
   save first. The normal command now runs evidence-gated feature synthesis, preflight, CAD,
   configured-load wall/rib sizing with bounded rebuilds, and STEP verification; `--manual` retains
   the former one-pass geometry build.
8. **Print** (done): make the calibration print, a form for its measurements (the comb as a choice
   of slot), work out the scale and use it; write the print files (STL and STEP, scaled).
9. **Settings** (done): kicad-cli, FreeCAD and the strength check's Python chosen with a file picker
   where they are not found, and that Python installed with one click (a virtual environment with
   gmsh, scikit-fem and the rest).

Nothing an engineer does needs a file written by hand (decided 30 December 2026); the files stay
for review, versioning and the command line.

The config stays a JSON file beside the board (`<board>.cradl.json`), written by the window, so a
case is reviewable and versioned with the board, and the command line reads the same file.

## Setup it handles

**FreeCAD: an existing install wherever there is one** (decided 29 December 2026). CRADL needs
FreeCAD only for its geometry (OpenCASCADE booleans, fillets, STEP), run as `freecadcmd`; the
plugin never bundles or installs its own if one is there. It looks, in order: the path set in the
plugin's settings; `freecadcmd` (or `FreeCADCmd`) on the PATH; the usual install places per system
(Linux packages under `/usr/bin` and `/usr/lib/freecad*/bin`, the AppImage and Flatpak
(`flatpak run --command=FreeCADCmd org.freecad.FreeCAD`), Snap; macOS `/Applications/FreeCAD.app/
Contents/Resources/bin`; Windows `Program Files/FreeCAD */bin`, read from the registry where
recorded); and checks the version it finds (CRADL was made on FreeCAD 26.3; the oldest it works
with to be established). Only when none is found does it say so, with where to get FreeCAD, and
offer to use a folder the user points at. Then `kicad-cli` (beside the running KiCad first); making the FEM environment (`pip install gmsh scikit-fem
meshio scipy numpy pyamg`) on first use, with consent; the scratch and cache folders FreeCAD and
KiCad need when a home directory is read-only (as on the machine CRADL was made on). Memory: a
case build wanted about 10 GB free; the window says how much is free before a run, and that an
out-of-memory killer may stop it.

## Steps

1. **The command line and a SWIG-free board reader** (29 December 2026: `cradl`, `cradl_kicad.py`; on
   gbagate's touch carrier `cradl build` made the same case as the pcbnew path: the same sizes,
   volumes, cuts, pins, lip, snaps and buttons, both pieces valid; `cradl render` (front, back,
   exploded, through kicad-cli, the case written into a copy of the board) and `cradl export`
   (STL and STEP, scaled once calibrated) done the same day. **Step 1 done.**), with tests on gbagate's touch carrier (its
   board.json today as the reference), and JSON progress. Useful on its own; nothing else waits on
   KiCad.
2. **The plugin's skeleton**: `plugin.json`, the toolbar action, the window, reading the open
   board over IPC, running a build, showing its log and a render. (Started 30 December 2026:
   `kicad-plugin/`: plugin.json valid against KiCad 10.0.9's own schema, a Qt window that finds
   the open board through kicad-python, starts a config, builds and renders through `cradl --json`
   with a live log and Cancel; tested offscreen; run inside KiCad 10.0.9 on 30 December 2026.)
3. **Editing, task first**: suggestions, the selected part and the plan on the board (30 December
   2026: `cradl_suggest.py`, `cradl_plan.py`, `cradl suggest`, `cradl preview`, the window's
   Suggestions and Selected part tabs and its plan button, through `kicad-plugin/cradl_bridge.py`;
   tested offscreen with a stand-in for KiCad); the Case, Loads, Strength and Print tabs and
   Settings the same day, so nothing needs writing by hand (`cradl_schema.py`, `cradl_verdict.py`,
   `kicad-plugin/cradl_tabs.py`). Checked against a live KiCad 10.0.9 the same day (a scratch copy
   of gbagate's carrier): a field added, changed and removed (hidden, on F.Fab like KiCad's own),
   a rule area added and removed (every restriction allowed: a marker only), the plan drawn (17
   shapes, 63 items on User.4) and erased, the selection set and read, the board's other fields
   untouched. And unattended (`test/test_cradl_live.py`): KiCad's editor on Xvfb with a copy of
   the board and its own settings and socket, the window started as the button starts it and
   driven, a suggestion accepted, undone and redone with KiCad's own undo (one step each), the
   panel following a selection made in KiCad, the plan drawn and erased; all passing on the
   carrier the same day.
4. **Results in KiCad**: the case footprint in the 3D viewer, strength peaks as markers, the
   calibration workflow.
5. **Packaging** (30 December 2026): `tools/package.py` builds the Plugin and Content Manager
   archive (GPL-3.0, an IPC plugin for KiCad 9 and later, `testing`, Linux), the plugin and CRADL
   side by side in `plugins/` so the installed plugin finds CRADL beside itself; its metadata valid
   against KiCad's own pcm.v2 schema, reproducible, and with --url a repository entry with its
   checksum and sizes (`test/test_cradl_package.py`). CI (`.github/workflows/ci.yml`) runs every
   test and mutant suite, builds the package and keeps it, installs it as the Content Manager does
   and runs `test/test_cradl_live.py` against KiCad 9 and 10 in KiCad's own images. Still open:
   macOS and Windows (nothing is Linux-only, but nothing is tried there), a public repository for
   KiCad's official list (CRADL's repository is private).

## Decisions

- KiCad versions: **9 and 10** (decided 29 December 2026). Both have the IPC API; the plugin uses
  only what KiCad 9 offers, or checks the version and degrades where 10 adds something, and its CI
  smoke test runs against both. Neither can export over IPC, so `kicad-cli` does all export.
- The window: **a native Qt window** (PySide6, in the plugin's environment; decided 29 December
  2026).
- The per-part markers **stay on the board** (decided 29 December 2026): footprint fields
  (`CRADL_OPENING`, `CRADL_TOLERANCE`) and named rule areas (`CRADL pocket`, `CRADL window`) move,
  renumber and disappear with what they mark, and show in KiCad; the window shows
  them all in one table. Case-wide numbers stay in the config file beside the board.
- **Task first** (decided 30 December 2026): the window speaks in what the person wants (an opening,
  a flap, a window, how it is held), proposes what it can see, and writes the markers and config
  itself; the numbers stay reachable under Advanced.
