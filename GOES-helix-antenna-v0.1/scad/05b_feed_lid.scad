// GOES helix - FEED ENCLOSURE LID (mates with 05, O-ring seal)
ix=96; iy=46; wall=3.2; rim=4.0; lid_t=3.0; oring_w=2.6;
ox=ix+2*wall; oy=iy+2*wall; $fn=96;
difference(){
  cube([ox,oy,lid_t+2]);
  for(x=[6,ox-6]) for(y=[6,oy-6]) translate([x,y,-0.5]) cylinder(h=lid_t+3,d=3.4);
}
// sealing tongue that presses the O-ring
translate([wall+rim/2+oring_w/2+0.3, wall+rim/2+oring_w/2+0.3, lid_t+2-0.01])
  linear_extrude(1.4)
    difference(){
      square([ix-rim-oring_w-0.6, iy-rim-oring_w-0.6]);
      translate([2,2]) square([ix-rim-oring_w-4.6, iy-rim-oring_w-4.6]);
    }
