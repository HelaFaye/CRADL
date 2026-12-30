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
                                          ├─ kicad-cli  (STEP export, renders)
                                          ├─ freecadcmd (case, calibration print)
                                          └─ FEM Python (gmsh, scikit-fem, pyamg: strength)

- **Heavy work stays out of KiCad.** A case build takes minutes and gigabytes; the plugin starts
  `cradl` as a subprocess, streams its progress (already on stderr; to become JSON lines), and can
  cancel it. KiCad stays responsive; a crash in FreeCAD costs a run, not the board.
- **No SWIG anywhere.** `cradl_board.py` moves from `pcbnew` to reading the `.kicad_pcb` file
  (S-expressions: outline, holes, footprints with fields, positions, sides, 3D models, courtyards,
  rule areas). That works headless, in CI, and in KiCad 11.
- **One command line** first, which the plugin then drives: `cradl build`, `cradl strength`,
  `cradl calibrate make|measure`, `cradl render`, `cradl export` (scaled print files). The shell
  workflow and the plugin are then the same thing.

## The window

A native Qt window (PySide6, in the plugin's environment) from a PCB-editor toolbar button.
Tabs:

1. **Case.** Pieces and parting planes; walls (wall, back, top) with their budgets; clearances
   (`clear`, `edge_clear`); skin per piece; the lip (height, thickness, clearance, radius);
   fastening (snap: tabs inside or slit tongues; or screws and inserts); pins; window radius.
   The material, picked from the catalog with its figures shown (tensile, modulus, elongation,
   HDT, shrinkage, what the sheet lacks).
2. **Parts.** Every footprint with a 3D model: its side, whether the case relieves it, its opening
   (which wall, a size, or moulded to its shape and margin), its per-axis tolerance. Editing a row
   writes the footprint's `CRADL_OPENING` / `CRADL_TOLERANCE` fields; selecting a row selects the
   footprint in KiCad, and the reverse.
3. **Features.** Air pockets and windows (draw a box on the board, or take the selection's bounds:
   the plugin makes the named `CRADL pocket` / `CRADL window` rule area on the right layer);
   buttons (pick the switch's footprint or pad; the flap's free-end direction, widths); contact
   pads; ribs.
4. **Loads.** The load cases, from presets (a thumb, a finger, a grip) placed on a footprint, a
   pocket, a wall's middle or the cursor's position; force, radius, deflection limit, the wall
   parameter each governs.
5. **Run.** Build the case; check its strength (a table per load: stress against allowable,
   deflection against limit, the wall it needs, pass or fail; the mesh size and fine zones; a
   convergence check that runs two sizes and compares); the calibration print (make it, a form for
   the measurements, apply the scale); export the print files (scaled STEP and STL). Each with its
   progress and log.
6. **View.** The case in KiCad's own 3D viewer: the plugin adds a "CRADL case" footprint carrying
   the pieces' STEP models (excluded from fabrication, BOM and position files), as gbagate's
   `render_case.py` does by hand, exploded or in place; and renders from `kicad-cli` for the panel.
   Strength peaks drawn as markers on a user layer at their board coordinates, so a failing spot is
   found on the board, not read from a log.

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
   with a live log and Cancel; tested offscreen; not yet run inside KiCad.)
3. **Editing**: the Parts, Features and Loads tabs writing fields, rule areas and the config.
4. **Results in KiCad**: the case footprint in the 3D viewer, strength peaks as markers, the
   calibration workflow.
5. **Packaging**: a KiCad Plugin and Content Manager package (GPL-3.0); CI for the command line,
   and a smoke test of the plugin against a KiCad in CI (the IPC API needs a running GUI: a virtual
   display, as the write-up above does).

## Decisions

- KiCad versions: **9 and 10** (decided 29 December 2026). Both have the IPC API; the plugin uses
  only what KiCad 9 offers, or checks the version and degrades where 10 adds something, and its CI
  smoke test runs against both. Neither can export over IPC, so `kicad-cli` does all export.
- The window: **a native Qt window** (PySide6, in the plugin's environment; decided 29 December
  2026).
- The per-part markers **stay on the board** (decided 29 December 2026): footprint fields
  (`CRADL_OPENING`, `CRADL_TOLERANCE`) and named rule areas (`CRADL pocket`, `CRADL window`) move,
  renumber and disappear with what they mark, and show in KiCad; the Parts and Features tabs list
  them all in one table. Case-wide numbers stay in the config file beside the board.
