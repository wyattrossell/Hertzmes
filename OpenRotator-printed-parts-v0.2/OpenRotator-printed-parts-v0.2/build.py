"""Open Rotator - printed parts, v0.2 (rain-shedding joints, rounded edges).
Parametric CadQuery model. Run:  python3 build.py   -> stl/*.stl, checks, preview.
All dimensions in mm. Parts are modelled in assembled position (z up, azimuth
axis on the z axis, base bottom at z=0) and re-oriented for printing on export.
"""
import math, os, sys, itertools
import cadquery as cq

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stl")
os.makedirs(OUT, exist_ok=True)

# ------------------------------------------------------------ parameters
R_OUT, WALL = 93.0, 3.0                 # drum outer radius and wall
BRG_OD, BRG_W, BRG_FIT = 22.0, 7.0, 0.15   # 608 bearing, bore oversize
M8_CLR, M8_AF = 8.4, 13.4               # clearance hole, hex pocket across flats
NEMA = 42.3                             # NEMA 17 body
AZ_M, AZ_Z1, AZ_Z2, PIN_X = 1.5, 12, 72, 0.4   # azimuth gears: module, teeth, pinion shift
EL_M, EL_Z1, EL_Z2 = 1.0, 12, 60               # elevation gears
AZ_C = AZ_M * (AZ_Z1 + AZ_Z2) / 2 + PIN_X * AZ_M   # 63.6 centre distance
EL_C = EL_M * (EL_Z1 + EL_Z2) / 2 + PIN_X * EL_M   # 36.4

Z_PLATE, Z_FLOOR, Z_GEAR, Z_DECK = 8.0, 18.0, 30.0, 40.0   # tops of: base plate, base floor, gear; deck bottom
DECK_T, Z_HUB, Z_LID, LID_T = 4.0, 76.0, 110.0, 4.0
R_BASE = 89.0                           # base is smaller than the drum so the drum overhangs it (drip edge)
R_LID = 96.0                            # lid overhangs the drum the same way
R_HUB = 25.0
Z_TWR = Z_LID + LID_T                   # tower interior floor = lid top (114); lid and tower are one part
TWR_X0, TWR_X1, TWR_Y0, TWR_Y1, TWR_H = -48.75, 48.75, -9.0, 75.0, 72.0
EL_X, EL_Z = 12.75, Z_TWR + 33.0        # elevation axis (runs along y)
ELM_X = EL_X - EL_C                     # elevation motor axis
U = lambda u: TWR_Y1 - u                # depth into tower from the output wall -> global y
RIB_ANG = (30, 150, 210, 330)
BOLT_ANG = (45, 135, 225, 315)
DRAIN_ANG = (0, 120, 240)
WIRE_HOLE = (-25, 20)
SKIRT, SKIRT_T, SKIRT_GAP = 6.0, 2.0, 0.3   # tower roof overlaps the walls like a shoebox lid

# ------------------------------------------------------------ primitives
def cyl(r, z0, z1, x=0, y=0):
    return cq.Workplane("XY").workplane(offset=z0).center(x, y).circle(r).extrude(z1 - z0)

def box(x0, x1, y0, y1, z0, z1):
    return cq.Workplane("XY").box(x1 - x0, y1 - y0, z1 - z0, centered=False).translate((x0, y0, z0))

def hexz(af, z0, z1, x=0, y=0):
    return cq.Workplane("XY").workplane(offset=z0).center(x, y).polygon(6, af / math.cos(math.pi / 6)).extrude(z1 - z0)

def along_y(shape, x, y0, z):
    """Take a shape built along +z from z=0 and lay it along +y starting at y0."""
    return shape.rotate((0, 0, 0), (1, 0, 0), -90).translate((x, y0, z))

def ycyl(r, y0, y1, x, z):
    return along_y(cyl(r, 0, y1 - y0), x, y0, z)

def yhex(af, y0, y1, x, z):
    return along_y(hexz(af, 0, y1 - y0), x, y0, z)

def polar(r, deg):
    return (r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg)))

def gear(m, z, h, shift=0.0, backlash=0.15, n=7):
    """Involute spur gear, 20 degree pressure angle, optional profile shift."""
    a = math.radians(20)
    rp, rb = m * z / 2, m * z / 2 * math.cos(a)
    ra, rf = m * (z / 2 + 1 + shift), m * (z / 2 - 1.25 + shift)
    s = m * (math.pi / 2 + 2 * shift * math.tan(a)) - backlash
    inv = lambda t: math.tan(t) - t
    half = lambda r: s / (2 * rp) + inv(a) - inv(math.acos(min(1.0, rb / r)))
    r0 = max(rb, rf)
    while 2 * half(ra) * ra < 0.3 * m:          # top the tooth slightly if the shift makes it pointed
        ra -= 0.01 * m
    pts = []
    for i in range(z):
        th = 2 * math.pi * i / z
        rs = [r0 + (ra - r0) * k / (n - 1) for k in range(n)]
        flank = [(r, half(r)) for r in rs]
        if rf < r0:
            flank = [(rf, half(r0))] + flank
        for r, hh in flank:
            pts.append((r * math.cos(th - hh), r * math.sin(th - hh)))
        for r, hh in reversed(flank):
            pts.append((r * math.cos(th + hh), r * math.sin(th + hh)))
    return cq.Workplane("XY").polyline(pts).close().extrude(h)

def d_bore(h, z0=0):
    """5 mm motor shaft with flat (0.2 mm clearance)."""
    return cyl(2.6, z0, z0 + h).intersect(box(-3, 2.2, -3, 3, z0, z0 + h))

def pinion(m, z, face, collar_d, collar_h=8.0):
    """Collar (with M3 nut trap and set screw) at z 0..collar_h, teeth above it."""
    p = cyl(collar_d / 2, 0, collar_h).union(gear(m, z, face, PIN_X).translate((0, 0, collar_h)))
    p = p.cut(d_bore(collar_h + face))
    zc = collar_h / 2
    screw = cyl(1.6, 0, collar_d).rotate((0, 0, 0), (0, 1, 0), 90).translate((0, 0, zc))   # along +x, hits the flat
    nut = box(3.6, 6.2, -2.9, 2.9, -0.01, zc + 2.9)                                         # M3 nut slides in from collar end
    return p.cut(screw).cut(nut)

# ------------------------------------------------------------ parts
P = {}          # name -> (solid in assembled position, function that re-orients it for printing)
flat = lambda s: s
flip = lambda s: s.rotate((0, 0, 0), (1, 0, 0), 180)
stand_y = lambda s: s.rotate((0, 0, 0), (1, 0, 0), 90)      # +y face down
lay_y = lambda s: s.rotate((0, 0, 0), (1, 0, 0), -90)       # -y face down

# 1 base plate: tripod T-nut in the centre, bolts up into the base
p = cyl(R_BASE, 0, Z_PLATE).edges("<Z").chamfer(2.0)
p = p.cut(cyl(4.0, 0, Z_PLATE)).cut(cyl(10.0, Z_PLATE - 1.6, Z_PLATE))        # 1/4-20 T-nut barrel and flange
for a in BOLT_ANG:
    x, y = polar(80, a)
    p = p.cut(cyl(2.2, 0, Z_PLATE, x, y)).cut(cyl(4.3, 0, 3.5, x, y))          # M4 with head counterbore
for a in DRAIN_ANG:
    p = p.cut(cyl(2.0, 0, Z_PLATE, *polar(83, a)))                             # drains
P["01_base_plate"] = (p, flat)

# 2 base: floor, fixed azimuth gear, guard rim, axle seat
p = cyl(R_BASE, Z_PLATE, Z_FLOOR)
p = p.union(gear(AZ_M, AZ_Z2, Z_GEAR - Z_FLOOR).translate((0, 0, Z_FLOOR)))
p = p.union(cq.Workplane("XY").add(cq.Solid.makeCone(13, 6.5, Z_DECK - Z_GEAR, pnt=cq.Vector(0, 0, Z_GEAR))))
p = p.union(cyl(R_BASE, Z_FLOOR, Z_DECK - 1).cut(cyl(R_BASE - WALL, Z_FLOOR, Z_DECK)))
p = p.cut(cyl(M8_CLR / 2, Z_PLATE, Z_DECK)).cut(hexz(M8_AF, Z_PLATE, Z_PLATE + 6))   # axle bolt, head trapped underneath
for a in BOLT_ANG:
    x, y = polar(80, a)
    p = p.cut(cyl(2.2, Z_PLATE, Z_FLOOR, x, y)).cut(hexz(7.2, Z_FLOOR - 3.5, Z_FLOOR, x, y))
for a in DRAIN_ANG:
    p = p.cut(cyl(2.0, Z_PLATE, Z_FLOOR, *polar(83, a)))                       # anything that gets in runs out
P["02_base_gear"] = (p, flat)

# 3 drum: deck, wall, bearing hub, motor seat, battery fence, board posts
p = cyl(R_OUT, Z_DECK, Z_LID).edges("<Z").chamfer(1.5)
p = p.cut(cyl(R_OUT - WALL, Z_DECK + DECK_T, Z_LID))
p = p.cut(cyl(91.5, Z_DECK, Z_DECK + 1.2).cut(cyl(90.3, Z_DECK, Z_DECK + 1.2)))     # drip groove under the overhang
p = p.union(cyl(R_HUB, Z_DECK, Z_HUB))
inner = cyl(R_OUT - 0.5, Z_DECK + DECK_T, Z_LID)
fence = box(-64.5, -34.5, -50.5, 64.5, 44, 56).cut(box(-62.5, -36.5, -48.5, 62.5, 44, 56)).intersect(inner)
p = p.union(fence)
for sx in (-1, 1):
    post = box(45, 53, -62, -54, 44, 74).cut(box(44.9, 48.2, -59.7, -56.3, 44, 74))
    p = p.union(post if sx > 0 else post.mirror("YZ"))
for a in RIB_ANG:
    x, y = polar(86, a)
    p = p.union(cyl(5, Z_DECK + DECK_T, Z_LID, x, y).intersect(inner))
for a in RIB_ANG:
    x, y = polar(86, a)
    p = p.cut(cyl(1.4, Z_LID - 14, Z_LID, x, y))
p = p.cut(cyl(BRG_OD / 2 + BRG_FIT / 2, Z_DECK, Z_DECK + BRG_W))               # lower 608, from below
p = p.cut(cyl(8, Z_DECK, Z_HUB))
p = p.cut(cyl(BRG_OD / 2 + BRG_FIT / 2, Z_HUB - BRG_W, Z_HUB))                 # upper 608, from above
p = p.cut(cyl(11.5, Z_DECK, Z_DECK + DECK_T, AZ_C, 0))                          # azimuth motor pilot
for dx, dy in itertools.product((-15.5, 15.5), repeat=2):
    p = p.cut(cyl(1.7, Z_DECK, Z_DECK + DECK_T, AZ_C + dx, dy))
for sy in (-21, 21):
    p = p.cut(cyl(1.4, Z_HUB - 9, Z_HUB, 0, sy))                                # sensor cap screws
for sy in (-84, 84):
    p = p.cut(cyl(1.25, Z_DECK, Z_DECK + DECK_T, 0, sy))                        # weep holes for condensation
PORT_Z0, PORT_Z1 = 58.0, 72.0
p = p.cut(box(-13, 13, -R_OUT - 1, -R_OUT + WALL + 1, PORT_Z0, PORT_Z1))        # USB / charge port
hood = cq.Workplane("YZ").polyline([(-R_OUT + 1.5, 75), (-R_OUT - 9, 84), (-R_OUT + 1.5, 84)]).close().extrude(36).translate((-18, 0, 0))
p = p.union(hood.cut(cyl(R_OUT - WALL, 70, 90)))                                # rain hood over the port, 45 deg underside
P["03_drum"] = (p, flat)

# 4 lid and tower in one piece: output wall | gear chamber | motor wall | motor chamber | back wall
zt1 = Z_TWR + TWR_H
p = cyl(R_LID, Z_LID, Z_TWR).edges(">Z").fillet(3.0)
p = p.cut(cyl(95.2, Z_LID, Z_LID + 1.2).cut(cyl(94.0, Z_LID, Z_LID + 1.2)))     # drip groove outside the drum wall
p = p.union(box(TWR_X0, TWR_X1, TWR_Y0, TWR_Y1, Z_LID + 1, zt1).edges("|Z").fillet(8.0))
for a in RIB_ANG:
    x, y = polar(86, a)
    p = p.union(cyl(4.0, Z_TWR - 1, Z_TWR + 1.5, x, y)).cut(cyl(1.7, Z_LID, Z_TWR + 1.5, x, y))   # raised screw bosses
p = p.cut(box(TWR_X0 + 3, TWR_X1 - 3, U(29), U(8), Z_TWR, zt1))                 # gear chamber
p = p.cut(box(TWR_X0 + 3, TWR_X1 - 3, U(76), U(34), Z_TWR, zt1))                # motor chamber
bf = BRG_OD / 2 + BRG_FIT / 2
p = p.union(ycyl(14, TWR_Y1 - 0.5, TWR_Y1 + 1.0, EL_X, EL_Z))                   # raised ring: water running down the wall goes round the bearing
p = p.cut(ycyl(bf, U(7), TWR_Y1 + 1.0, EL_X, EL_Z)).cut(ycyl(8.5, U(8), U(7), EL_X, EL_Z))     # bearing A, from outside
p = p.cut(ycyl(bf, U(84), U(77), EL_X, EL_Z)).cut(ycyl(8.5, U(77), U(76), EL_X, EL_Z))          # bearing B, from outside
p = p.cut(ycyl(8, U(34), U(29), EL_X, EL_Z))                                    # shaft through motor wall
p = p.cut(ycyl(11.5, U(34), U(29), ELM_X, EL_Z)).cut(box(ELM_X - 11.5, ELM_X + 11.5, U(34), U(29), EL_Z, zt1))  # motor drops in
for dx, dz in itertools.product((-15.5, 15.5), repeat=2):
    p = p.cut(ycyl(1.7, U(34), U(29), ELM_X + dx, EL_Z + dz))
    p = p.cut(ycyl(3.0, U(8), U(0), ELM_X + dx, EL_Z + dz))                     # screwdriver access, plugged afterwards
    p = p.cut(ycyl(4.7, U(1.2), U(0), ELM_X + dx, EL_Z + dz))                   # plug heads sit flush
p = p.cut(cyl(7, Z_LID, Z_TWR, *WIRE_HOLE))                                     # cables down into the drum
for x in (-30, 30):                                                             # roof screws go in sideways, through the skirt
    p = p.cut(ycyl(1.4, U(8), U(0), x, zt1 - SKIRT / 2)).cut(ycyl(1.4, U(84), U(76), x, zt1 - SKIRT / 2))
for dz in (-21, 21):
    p = p.cut(ycyl(1.4, U(84), U(78), EL_X, EL_Z + dz))                         # sensor cap screws
p = p.cut(ycyl(2.5, U(84), U(76), EL_X, EL_Z - 14.5))                           # sensor cable, inside the cap footprint
P["04_lid_tower"] = (p, flat)

# 5 tower roof: cap with a skirt that overlaps the walls
g = SKIRT_T + SKIRT_GAP
p = box(TWR_X0 - g, TWR_X1 + g, TWR_Y0 - g, TWR_Y1 + g, zt1 - SKIRT, zt1 + 3).edges("|Z").fillet(8.0 + g)
p = p.faces(">Z").edges().chamfer(2.0)
p = p.cut(box(TWR_X0 - SKIRT_GAP, TWR_X1 + SKIRT_GAP, TWR_Y0 - SKIRT_GAP, TWR_Y1 + SKIRT_GAP, zt1 - SKIRT, zt1).edges("|Z").fillet(8.0 + SKIRT_GAP))
for x in (-30, 30):
    p = p.cut(ycyl(1.7, TWR_Y0 - g - 1, TWR_Y0 + 1, x, zt1 - SKIRT / 2)).cut(ycyl(1.7, TWR_Y1 - 1, TWR_Y1 + g + 1, x, zt1 - SKIRT / 2))
P["05_tower_roof"] = (p, flip)

# 6 plugs for the four screwdriver holes
plug = cyl(4.5, 0, 1.0).union(cyl(2.95, 1.0, 6.5))
P["06_access_plug"] = (along_y(plug, ELM_X + 15.5, 0, EL_Z + 15.5).rotate((ELM_X + 15.5, 0, EL_Z), (ELM_X + 15.5, 0, EL_Z + 1), 180).translate((0, 2 * 0 + TWR_Y1, 0)), stand_y)

# 7, 8 pinions (collar toward the motor)
az_pin = pinion(AZ_M, AZ_Z1, 11.0, 23.0)                       # z 0..8 collar, 8..19 teeth
P["07_az_pinion"] = (flip(az_pin).translate((AZ_C, 0, 38.5)), flip)
el_pin = pinion(EL_M, EL_Z1, 10.0, 16.0)
P["08_el_pinion"] = (along_y(el_pin, ELM_X, U(28.2), EL_Z), lay_y)

# 9 elevation gear with trapped M8 nut
U_G = 10.2                                                     # two M8 washers between bearing A and gear
g = gear(EL_M, EL_Z2, 10.0).union(cyl(12, 10, 17)).cut(cyl(M8_CLR / 2, 0, 17)).cut(hexz(M8_AF - 0.1, 10.2, 17))
P["09_el_gear"] = (along_y(flip(g), EL_X, U(U_G), EL_Z), lay_y)

# 10, 11 bearing spacers
P["10_az_spacer"] = (cyl(6.5, Z_DECK + BRG_W, Z_HUB - BRG_W).cut(cyl(M8_CLR / 2, 0, 200)), flat)
P["11_el_spacer"] = (ycyl(6.5, U(77), U(U_G + 17), EL_X, EL_Z).cut(ycyl(M8_CLR / 2, -50, 150, EL_X, EL_Z)), lay_y)

# 12 magnet cup: presses over the M8 lock nut, carries the AS5600 magnet on the axis
def magnet_cup():
    return cyl(10, 0, 13.8).cut(hexz(13.3, 0, 6)).cut(cyl(4.6, 6, 10)).cut(cyl(3.1, 13.8 - 2.6, 13.8))
# 13 sensor cap: closed cup; the AS5600 board is glued inside its end, chip facing the magnet
CAP_DEPTH, CAP_H = 19.8, 21.4
def sensor_cap(notch):
    c = cyl(25, 0, 3).union(cyl(19, 0, CAP_H).edges(">Z").fillet(3.0)).cut(cyl(17, 0, CAP_DEPTH))
    for sy in (-21, 21):
        c = c.cut(cyl(1.7, 0, 3, 0, sy))
    return c.cut(box(16, 26, -2.5, 2.5, 0, 2)) if notch else c   # cable notch only on the azimuth cap (inside the drum)
P["12_magnet_cup_az"] = (magnet_cup().translate((0, 0, Z_HUB + 2)), flat)
P["12_magnet_cup_el"] = (along_y(flip(magnet_cup()), EL_X, U(84) - 2, EL_Z), lay_y)
P["13_sensor_cap_az"] = (sensor_cap(True).translate((0, 0, Z_HUB)), flat)
P["13_sensor_cap_el"] = (along_y(flip(sensor_cap(False)), EL_X, U(84), EL_Z), lay_y)

# 14 receiver: turns with the elevation shaft, dovetail channel for the antenna plate
RY0, RY1, CH = TWR_Y1 + 1.6, TWR_Y1 + 28.6, 6.0                 # one M8 washer between bearing A and receiver, over the raised ring
yf = RY1 - CH
HEAD = 15.0                                                     # depth of the bolt-head pocket below the channel floor
def dovetail(y_floor, y_open, half_floor, length, x0):
    half_open = half_floor - (y_open - y_floor) / math.tan(math.radians(60))
    pts = [(y_floor, EL_Z - half_floor), (y_floor, EL_Z + half_floor), (y_open, EL_Z + half_open), (y_open, EL_Z - half_open)]
    return cq.Workplane("YZ").polyline(pts).close().extrude(length).translate((x0, 0, 0))
rc = cyl(31, 0, RY1 - RY0)
rc = rc.edges("<Z").chamfer(1.5).edges(">Z").fillet(2.5)
p = along_y(rc, EL_X, RY0, EL_Z)
p = p.cut(dovetail(yf, RY1 + 0.01, 19.2, 80, EL_X - 40))
p = p.cut(ycyl(M8_CLR / 2, RY0, RY1, EL_X, EL_Z)).cut(yhex(M8_AF, yf - HEAD, yf, EL_X, EL_Z))   # bolt head
p = p.cut(cyl(2.7, EL_Z + 14, EL_Z + 32, EL_X, yf + 3))                                         # M5 clamp screw
p = p.cut(box(EL_X - 4.15, EL_X + 4.15, yf + 3 - 4.7, RY1 + 0.01, EL_Z + 22, EL_Z + 26.4))      # M5 nut slot
P["14_receiver"] = (p, lay_y)

# 15 antenna plate: slides into the receiver; two slots take M6 bolts for the antenna clamp
PY0, PY1 = yf + 0.2, RY1
slab = box(EL_X - 55, EL_X + 55, PY1, PY1 + 8.2, EL_Z - 22, EL_Z + 22).edges("|Y").fillet(6.0)
p = dovetail(PY0, PY1 + 0.01, 19.0, 110, EL_X - 55).intersect(box(EL_X - 55, EL_X + 55, 0, 300, EL_Z - 22, EL_Z + 22).edges("|Y").fillet(6.0)).union(slab)
for sx in (-30, 30):
    p = p.cut(box(EL_X + sx - 15, EL_X + sx + 15, PY0 - 1, PY1 + 9, EL_Z - 3.25, EL_Z + 3.25))
    p = p.cut(box(EL_X + sx - 17, EL_X + sx + 17, PY0 - 1, PY0 + 4.5, EL_Z - 5.2, EL_Z + 5.2))  # M6 hex heads ride here
P["15_antenna_plate"] = (p, stand_y)

# 16 electronics plate: drops into the two slotted posts
p = box(-47, 47, -59.5, -56.5, 44.2, 102)
for ix in range(-4, 5):
    for iz in range(5):
        p = p.cut(ycyl(1.6, -60, -56, ix * 10, 52 + iz * 10))
P["16_electronics_plate"] = (p, lay_y)

# 17 port plug: push-fit cover for the USB / charge opening when it is not in use
p = box(-12.8, 12.8, -R_OUT - 0.2, -R_OUT + 4, PORT_Z0 + 0.2, PORT_Z1 - 0.2).union(box(-15, 15, -R_OUT - 1.8, -R_OUT - 0.2, PORT_Z0 - 2, PORT_Z1 + 2).edges("|Y").fillet(2.0))
P["17_port_plug"] = (p, lay_y)

# ------------------------------------------------------------ bought parts (for checks and preview only)
def nema(axis_pt, face_normal):
    body = box(-NEMA / 2, NEMA / 2, -NEMA / 2, NEMA / 2, 0, 40).union(cyl(11, -2, 0)).union(cyl(2.5, -24, 0))
    return body
H = {}
H["az_motor"] = nema(None, None).translate((AZ_C, 0, Z_DECK + DECK_T))
H["el_motor"] = along_y(flip(nema(None, None)), ELM_X, U(34), EL_Z)
H["battery"] = box(-62, -37, -48, 62, 44.2, 107)
for n, z in (("brg_az_lo", Z_DECK), ("brg_az_hi", Z_HUB - BRG_W)):
    H[n] = cyl(11, z, z + BRG_W).cut(cyl(4, z, z + BRG_W))
H["brg_el_a"] = ycyl(11, U(7), U(0), EL_X, EL_Z).cut(ycyl(4, U(7), U(0), EL_X, EL_Z))
H["brg_el_b"] = ycyl(11, U(84), U(77), EL_X, EL_Z).cut(ycyl(4, U(84), U(77), EL_X, EL_Z))
H["az_axle"] = cyl(4, Z_PLATE + 6, Z_PLATE + 6 + 70).union(hexz(13, Z_PLATE + 0.5, Z_PLATE + 5.8))      # M8x70
H["el_axle"] = ycyl(4, yf - HEAD - 100, yf - HEAD, EL_X, EL_Z).union(yhex(13, yf - HEAD, yf - HEAD + 5.3, EL_X, EL_Z))  # M8x100

# ------------------------------------------------------------ export and checks
def bbox(s):
    b = s.val().BoundingBox()
    return b.xlen, b.ylen, b.zlen, b

if __name__ == "__main__":
    ok = True
    print(f"{'part':24s} {'print size (mm)':>24s} {'volume cm3':>11s}  valid")
    total = 0
    for name, (solid, orient) in P.items():
        pr = orient(solid)
        dx, dy, dz, b = bbox(pr)
        pr = pr.translate((-(b.xmin + b.xmax) / 2, -(b.ymin + b.ymax) / 2, -b.zmin))
        v = pr.val().Volume() / 1000
        total += v
        valid = pr.val().isValid() and len(pr.solids().vals()) == 1
        fits = max(dx, dy) <= 220 and dz <= 220
        ok &= valid and fits
        print(f"{name:24s} {dx:7.1f} x{dy:7.1f} x{dz:6.1f} {v:11.1f}  {'ok' if valid else 'INVALID'}{'' if fits else '  TOO BIG'}")
        cq.exporters.export(pr, os.path.join(OUT, name + ".stl"), tolerance=0.02, angularTolerance=0.15)
    print(f"total printed volume {total:.0f} cm3 (solid; about {total * 1.25 * 0.45:.0f} g of PETG at 3 walls / 25% infill, rough)")

    print("\nInterference check (assembled position), overlaps above 1 mm3:")
    allp = {k: v[0] for k, v in P.items()}
    allp.update(H)
    names = list(allp)
    boxes = {n: allp[n].val().BoundingBox() for n in names}
    def bb_overlap(a, b):
        return not (a.xmax < b.xmin or b.xmax < a.xmin or a.ymax < b.ymin or b.ymax < a.ymin or a.zmax < b.zmin or b.zmax < a.zmin)
    gear_pairs = {("02_base_gear", "07_az_pinion"), ("08_el_pinion", "09_el_gear"),
                  # the stand-in motor shaft is round, the pinion bore has the D flat
                  ("07_az_pinion", "az_motor"), ("08_el_pinion", "el_motor")}
    bad = 0
    for a, b in itertools.combinations(names, 2):
        if not bb_overlap(boxes[a], boxes[b]) or (a, b) in gear_pairs:
            continue
        try:
            inter = allp[a].intersect(allp[b])
            v = sum(s.Volume() for s in inter.solids().vals())
        except Exception as e:
            v = -1
        if v > 1 or v < 0:
            bad += 1
            print(f"  {a} x {b}: {v:.1f} mm3")
    print("  none" if not bad else f"  {bad} overlapping pairs")
    ok &= bad == 0

    print("\nGear mesh (best pinion phase, overlap should be 0):")
    for label, gz2, m, c, face in (("azimuth", AZ_Z2, AZ_M, AZ_C, 11.0), ("elevation", EL_Z2, EL_M, EL_C, 10.0)):
        g2 = gear(m, gz2, face)
        best = 1e9
        for k in range(24):
            ang = 360 / 12 * k / 24
            p1 = gear(m, 12, face, PIN_X).rotate((0, 0, 0), (0, 0, 1), ang).translate((c, 0, 0))
            v = sum(s.Volume() for s in g2.intersect(p1).solids().vals())
            best = min(best, v)
        print(f"  {label}: {gz2}:{12} = {gz2 / 12:.2f}:1, centre distance {c:.2f} mm, residual overlap {best:.3f} mm3")
        ok &= best < 0.01

    # swept clearance of the antenna plate and receiver against everything fixed below them
    print("\nElevation sweep, full turn in 15 deg steps (plate + receiver against drum, lid, tower):")
    worst = 0
    moving = P["14_receiver"][0].union(P["15_antenna_plate"][0])
    fixed = P["03_drum"][0].union(P["04_lid_tower"][0]).union(P["05_tower_roof"][0]).union(P["02_base_gear"][0]).union(P["01_base_plate"][0])
    for el in range(-180, 180, 15):
        m_ = moving.rotate((EL_X, 0, EL_Z), (EL_X, 1, EL_Z), el)
        v = sum(s.Volume() for s in m_.intersect(fixed).solids().vals())
        worst = max(worst, v)
    print(f"  worst overlap {worst:.2f} mm3")
    ok &= worst < 1
    print("\nRESULT:", "ALL CHECKS PASS" if ok else "PROBLEMS FOUND")
    sys.exit(0 if ok else 1)
