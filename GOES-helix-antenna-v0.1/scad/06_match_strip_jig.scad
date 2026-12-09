// ============================================================
// GOES helix - MATCHING-STRIP JIG + GAP SHIM (forming JIG)
// Sets the width of the flattened quarter-turn matching strip
// and its height (gap) above the reflector while you solder.
// The rail height = the air gap that sets ~50 ohm. Tune later.
// JIG ONLY.
// ============================================================
freq_MHz=1694.1; strip_w=12; gap=4.0;  // starting gap; tune with VNA
lambda=299792.458/freq_MHz; qw=lambda/4;
base_l=qw+30; base_w=strip_w+16; base_t=3;
$fn=48; echo(str("quarter-wave(air)=",qw," strip_w=",strip_w," gap=",gap));
// base
difference(){
  cube([base_l, base_w, base_t]);
  translate([base_l/2, base_w/2, -0.5]) cylinder(h=base_t+1, d=3.2); // pin hole
}
// height rail that holds the strip at 'gap' above the plate
translate([6, base_w/2 - strip_w/2 - 2, base_t-0.01]) cube([qw, 2, gap]);
translate([6, base_w/2 + strip_w/2, base_t-0.01])     cube([qw, 2, gap]);
// strip-width channel marker
translate([6, base_w/2 - strip_w/2, base_t-0.01]) cube([qw, strip_w, 0.8]);
