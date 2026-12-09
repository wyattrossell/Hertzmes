// ============================================================
// GOES helix - REFLECTOR HUB (antenna part)
// Bolts to the centre of the aluminium reflector plate; holds
// the fibreglass support rod upright and passes the feed wire
// down to the N connector. Print solid-ish, ASA.
// ============================================================
rod_OD   = 12.7;     // 1/2" fibreglass rod/tube (edit to your rod)
rod_clr  = 0.4;
base_r   = 24;  base_t = 5;
boss_r   = 11;  boss_h = 26;     // raises helix start above the plate
bolt_circle = 34;  bolt_d = 4.4; // M4 to the plate (3 bolts)
wire_slot_w = 5;                 // feed-wire pass-down slot
$fn = 120;

difference(){
  union(){
    cylinder(h=base_t, r=base_r);
    cylinder(h=boss_h, r=boss_r);
  }
  translate([0,0,-0.5]) cylinder(h=boss_h+1, d=rod_OD+2*rod_clr);   // rod bore
  for(a=[0:120:359])                                                // plate bolts
    rotate([0,0,a]) translate([bolt_circle/2,0,-0.5]) cylinder(h=base_t+1, d=bolt_d);
  translate([-wire_slot_w/2, boss_r-3, -0.5]) cube([wire_slot_w, 6, boss_h+1]); // wire slot
}
