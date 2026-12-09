// ============================================================
// GOES 1694 MHz helix - WINDING MANDREL (reusable forming JIG)
// A smooth cylinder whose OD sets the helix DIAMETER exactly.
// Wind annealed copper around it; use JIG 02 (pitch comb) to
// set the turn spacing. JIG ONLY - not part of the antenna.
// Print 4 segments; stack with the boss/recess to align.
// ============================================================

// ---- DESIGN PARAMETERS ----
freq_MHz          = 1694.1;
C_lambda          = 1.00;
wire_dia          = 3.26;        // #8 AWG solid copper
turns_per_segment = 4;
pitch_angle_deg   = 13.0;

// ---- derived ----
lambda   = 299792.458 / freq_MHz;
C        = C_lambda * lambda;
D_center = C / PI;               // helix dia at wire centre
pitch    = C * tan(pitch_angle_deg);
mand_OD  = D_center - wire_dia;   // wire wraps surface -> centre at D_center/2
seg_h    = turns_per_segment * pitch;

wall  = 2.6;
boss_r= 8;  boss_h=6;  clr=0.35;
$fn   = 160;
echo(str("D_center=",D_center," mandrel_OD=",mand_OD," pitch=",pitch," seg_h=",seg_h));

difference(){
  union(){
    // closed hollow cylinder (watertight)
    difference(){
      cylinder(h=seg_h, d=mand_OD);
      translate([0,0,wall]) cylinder(h=seg_h-2*wall, d=mand_OD-2*wall);
    }
    // top alignment boss
    translate([0,0,seg_h-0.01]) cylinder(h=boss_h, r=boss_r);
  }
  // bottom alignment recess (blind pocket)
  translate([0,0,-0.01]) cylinder(h=boss_h+0.5, r=boss_r+clr);
}
