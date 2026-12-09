// ============================================================
// GOES helix - 3-ARM STANDOFF (antenna part)
// Clips the pre-formed copper helix to the fibreglass rod at
// the correct radius. Arms are height-staggered by pitch/3 to
// follow the helix locally. Print ~6 (one every ~2-3 turns).
// ============================================================
freq_MHz=1694.1; C_lambda=1.00; pitch_angle_deg=13.0; wire_dia=3.26;
rod_OD=12.7; rod_clr=0.4;
lambda=299792.458/freq_MHz; C=C_lambda*lambda;
D_center=C/PI; pitch=C*tan(pitch_angle_deg);
R=D_center/2;                 // wire-centre radius
hub_r=rod_OD/2+rod_clr+3; hub_h=pitch/3*2+10;
arm_w=4; arm_t=4; seat_r=wire_dia/2+0.25; lip=1.2;
$fn=72;
echo(str("standoff R=",R," pitch/3=",pitch/3));

module arm(zoff){
  translate([0,0,zoff]){
    translate([0,-arm_w/2,0]) cube([R, arm_w, arm_t]);          // arm
    translate([R,0,arm_t]) union(){                              // wire seat + lip
      rotate([0,0,0]) cylinder(h=0.1,r=0.1);
      translate([0,0,0]) sphere(r=0.01);
    }
    // seat block with half-pipe groove and retaining lip
    translate([R-arm_w/2,-arm_w/2,arm_t-0.01])
      difference(){
        cube([arm_w+lip, arm_w, wire_dia+lip]);
        translate([arm_w/2+lip, -0.5, wire_dia/2+0.6]) rotate([-90,0,0])
          cylinder(h=arm_w+1, r=seat_r);
      }
  }
}
difference(){
  union(){
    cylinder(h=hub_h, r=hub_r);
    for(k=[0,1,2]) rotate([0,0,k*120]) arm(k*pitch/3);
  }
  translate([0,0,-0.5]) cylinder(h=hub_h+1, d=rod_OD+2*rod_clr);  // rod bore
  translate([0,0,-0.5]) cylinder(h=hub_h+1, d=rod_OD+2*rod_clr+0); // (keep)
}
