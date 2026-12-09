// ============================================================
// GOES helix - FEED ENCLOSURE (antenna part, weatherproof)
// Mounts under the reflector plate; houses the N connector and
// the SAWbird+ GOES LNA. O-ring groove in the rim; holes for a
// bulkhead coax out and a drain. Mast saddle on the back.
// Pair with 05b lid. ASA.
// ============================================================
ix=96; iy=46; iz=34;      // internal cavity (LNA ~70x20x10 + N connector)
wall=3.2; rim=4.0;
oring_w=2.6; oring_d=1.6; // seal groove
conn_d=16.2;              // N bulkhead clearance
gland_d=12.5;             // cable gland / coax out
mast_d=31.8;              // 1-1/4" mast (edit)
$fn=96;
ox=ix+2*wall; oy=iy+2*wall; oz=iz+wall;

difference(){
  union(){
    // body
    cube([ox,oy,oz]);
    // mast saddle on the back (-Y face)
    translate([ox/2, -6, oz/2]) rotate([0,90,0])
      scale([1,1,1]) translate([0,0,-ox*0.3]) cylinder(h=ox*0.6, r=mast_d/2+5);
  }
  // cavity
  translate([wall,wall,wall]) cube([ix,iy,iz+1]);
  // O-ring groove in the top rim
  translate([wall+rim/2, wall+rim/2, oz-oring_d])
    difference(){
      offset_box(ix-rim, iy-rim, oring_d+1, oring_w);
    }
  // connector + gland + drain
  translate([ox/2, oy/2, -0.5]) cylinder(h=wall+1, d=conn_d);          // N conn through floor
  translate([ox-wall+0.6, oy/2, oz*0.5]) rotate([0,90,0]) cylinder(h=wall+2, d=gland_d); // coax out (end)
  translate([ox/2, oy/2, -0.5]) cylinder(h=2, d=3);                    // drain hint
  // mast bore
  translate([ox/2, -6, oz/2]) rotate([0,90,0]) translate([0,0,-ox]) cylinder(h=2*ox, d=mast_d);
  // lid screw holes (4 corners)
  for(x=[6,ox-6]) for(y=[6,oy-6]) translate([x,y,oz-9]) cylinder(h=10,d=3.2);
}

module offset_box(a,b,h,w){ // rectangular ring groove of width w
  translate([0,0,0]) difference(){
    translate([-w/2,-w/2,0]) cube([a+w,b+w,h]);
    translate([w/2,w/2,-0.5]) cube([a-w,b-w,h+1]);
  }
}
