GOES 1694 MHz Helix Antenna - 3D-printable parts + forming jigs
================================================================
All OpenSCAD files are parametric: edit the DESIGN PARAMETERS block
at the top of each .scad (freq_MHz, wire_dia, rod_OD) and re-export.
All STLs verified as single watertight solids. Print in ASA.

PARTS (stay in the antenna)
  03_reflector_hub        x1   holds the support rod on the plate
  04_helix_standoff       x6   clips the helix to the rod
  05_feed_enclosure       x1   weatherproof box for N connector + LNA
  05b_feed_lid            x1   lid, seals on an O-ring
  08_top_cap              x1   weather cap for the rod top

JIGS (used while building, not part of the antenna)
  01_winding_mandrel_segment x4  OD sets the helix diameter (wind on it)
  02_pitch_comb            x1   slots set the turn spacing
  06_match_strip_jig       x1   sets matching-strip width + gap
  07_drill_template        x1   reflector hole positions

Key dimensions: helix dia 56.33 mm (wire centre), mandrel OD 53.07 mm,
pitch 40.86 mm, 16 turns, reflector >= 142 mm. Aim GOES-19 East:
az 162.8 deg true, el 44.7 deg (fixed mount - not the rotator).

Full build guide: the GOES Helix Antenna - Build Guide doc.
