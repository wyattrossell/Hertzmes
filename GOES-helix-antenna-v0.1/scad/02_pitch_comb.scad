// ============================================================
// GOES 1694 MHz helix - PITCH COMB (forming JIG)
// Lay straight along the mandrel; seat each wire turn in the
// next slot to set turn spacing (pitch). Covers one 4-turn
// mandrel segment; reuse/re-register for the next segment.
// JIG ONLY. Print flat.
// ============================================================
freq_MHz        = 1694.1;
C_lambda        = 1.00;
pitch_angle_deg = 13.0;
wire_dia        = 3.26;
turns           = 4;          // matches one mandrel segment
slots           = turns+1;    // reference slots

lambda = 299792.458 / freq_MHz;
C      = C_lambda * lambda;
pitch  = C * tan(pitch_angle_deg);

bar_t   = 4;      // Z thickness (printed height)
bar_h   = 16;     // Y height (teeth direction)
spine_h = 6;      // continuous spine kept at the base of Y
slot_w  = wire_dia + 0.6;
end_pad = 12;
len     = pitch*(slots-1) + 2*end_pad;
$fn     = 48;
echo(str("pitch=",pitch," comb_length=",len));

difference(){
  cube([len, bar_h, bar_t]);
  // teeth gaps: cut from top of Y down to the spine, full Z
  for(i=[0:slots-1])
    translate([end_pad + i*pitch - slot_w/2, spine_h, -0.5])
      cube([slot_w, bar_h, bar_t+1]);
  // turn-count index holes through Z every 4th slot
  for(i=[0:4:slots-1])
    translate([end_pad + i*pitch, spine_h/2, -0.5]) cylinder(h=bar_t+1, r=1.4);
}
