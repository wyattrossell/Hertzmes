// GOES helix - ROD TOP CAP (antenna part, weather)
rod_OD=12.7; clr=0.4; wall=2.4; depth=16; $fn=96;
od=rod_OD+2*clr+2*wall;
difference(){
  union(){
    cylinder(h=depth+wall, d=od);
    translate([0,0,depth+wall-4]) sphere(d=od);   // 4mm overlap -> one body
  }
  translate([0,0,wall]) cylinder(h=depth+0.1, d=rod_OD+2*clr);
  translate([0,0,-0.5]) cylinder(h=1.0,d=2.5);     // tiny drain/vent
}
