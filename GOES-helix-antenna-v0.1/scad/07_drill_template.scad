// ============================================================
// GOES helix - REFLECTOR DRILL TEMPLATE (JIG)
// Lay on the aluminium plate, centre-punch through the pilot
// holes. Guarantees the hub/connector/enclosure holes line up.
// JIG ONLY. Print flat, thin.
// ============================================================
plate=180; t=1.6; pilot=2.2;
bolt_circle=34; conn_d=16.2;
$fn=64;
difference(){
  translate([-plate/2,-plate/2,0]) cube([plate,plate,t]);
  cylinder(h=t+1, d=conn_d);                           // centre connector
  for(a=[0:120:359]) rotate([0,0,a]) translate([bolt_circle/2,0,0]) cylinder(h=t+1,d=pilot); // hub bolts
  for(x=[-40,40]) for(y=[-22,22]) translate([x,y,0]) cylinder(h=t+1,d=pilot);                // enclosure bolts
  // corner registration nicks
  for(x=[-1,1]) for(y=[-1,1]) translate([x*(plate/2-6),y*(plate/2-6),-0.5]) cylinder(h=t+2,d=3);
}
