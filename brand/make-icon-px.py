#!/usr/bin/env python3
# Optic Retro icon: pixel-exact (whole-pixel dots, never resampled), in the Zero Net Mon family:
# dark panel, a bright frame with cut corners in two accent colours, bold pixel art inside.
#   make-icon-px.py <out_dir> [variant]   variant: pad (default) | word | both
import sys
from PIL import Image, ImageDraw
BG=(5,6,10); PANEL=(13,14,22); RED=(255,45,85); BLUE=(34,211,255); YEL=(248,231,28)
GRN=(57,255,140); MAG=(200,80,255); WHITE=(230,238,246); GREY=(120,128,140); DARK=(40,44,56)

# 21 x 11 pixel gamepad: '#' body, '.' hole, 'D' d-pad, letters = coloured face buttons
PAD = [
 "....###########....",
 "..###############..",
 ".#################.",
 "####D############Y##",
 "###DDD#########B###A#",
 "####D############X##",
 ".####################",
 "..#######...#######..",
 "...####.......####...",
]
PAD = [r.ljust(21, ".") for r in PAD]
# 5x7 font for RETRO
F = {
 "R": ["11110","10001","10001","11110","10100","10010","10001"],
 "E": ["11111","10000","10000","11110","10000","10000","11111"],
 "T": ["11111","00100","00100","00100","00100","00100","00100"],
 "O": ["01110","10001","10001","10001","10001","10001","01110"],
}
BTN = {"A": RED, "B": YEL, "X": BLUE, "Y": GRN, "D": WHITE}

def frame(d, S, fw, c):
    m = fw
    poly = [(m+c,m),(S-1-m,m),(S-1-m,S-1-m-c),(S-1-m-c,S-1-m),(m,S-1-m),(m,m+c)]
    d.polygon(poly, fill=PANEL)
    for k in range(fw):
        q = [(m+c-k,m-k),(S-1-m+k,m-k),(S-1-m+k,S-1-m-c+k),(S-1-m-c+k,S-1-m+k),(m-k,S-1-m+k),(m-k,m+c-k)]
        d.line(q+[q[0]], fill=BLUE)
    d.line([(m-fw+1,m+c),(m+c,m-fw+1)], fill=MAG, width=fw+1)
    d.line([(S-1-m+fw-1,S-1-m-c),(S-1-m-c,S-1-m+fw-1)], fill=YEL, width=fw+1)

def dot(d, x, y, p, col):
    inset = 1 if p >= 4 else 0
    d.rectangle([x, y, x+p-1-inset, y+p-1-inset], fill=col)

def pad(d, x0, y0, p):
    for r, row in enumerate(PAD):
        for k, ch in enumerate(row):
            if ch == ".": continue
            dot(d, x0+k*p, y0+r*p, p, BTN.get(ch, DARK if ch == "#" else GREY))
    # body outline colour: draw body cells lighter so it reads on the dark panel
def pad_body(d, x0, y0, p):
    for r, row in enumerate(PAD):
        for k, ch in enumerate(row):
            if ch == ".": continue
            col = BTN.get(ch, (70, 76, 96))
            dot(d, x0+k*p, y0+r*p, p, col)

def word(d, x0, y0, p, gap, split):
    cols = [RED, YEL, GRN, BLUE, MAG]
    for i, ch in enumerate("RETRO"):
        g = F[ch]; x = x0 + i*(5*p+gap)
        for r in range(7):
            for k in range(5):
                if g[r][k] == "1":
                    if split:
                        dot(d, x+k*p-split, y0+r*p, p, BLUE); dot(d, x+k*p+split, y0+r*p, p, RED)
        for r in range(7):
            for k in range(5):
                if g[r][k] == "1": dot(d, x+k*p, y0+r*p, p, cols[i])

def icon(S, variant):
    im = Image.new("RGB", (S, S), BG); d = ImageDraw.Draw(im)
    fw = max(2, S//50); c = S*12//100
    frame(d, S, fw, c)
    if variant == "pad":
        p = S//28; w = 21*p; h = len(PAD)*p
        x0 = (S-w)//2; y0 = (S-h)//2 - p
        pad_body(d, x0, y0, p)
        # rainbow scanline bar under it, like ZNM's signal bar
        by = y0 + h + 2*p; cols = [RED, YEL, GRN, BLUE, MAG]
        seg = (w - 4*max(1,p//2)) // 5
        for i, col in enumerate(cols):
            sx = x0 + i*(seg + max(1,p//2)); d.rectangle([sx, by, sx+seg-1, by+max(2,p)-1], fill=col)
    elif variant == "word":
        p = S//36; gap = p; tw = 5*(5*p)+4*gap
        word(d, (S-tw)//2, (S-7*p)//2, p, gap, max(1, p//3))
    else:
        p = S//40; w = 21*p
        pad_body(d, (S-w)//2, S*22//100, p)
        p2 = S//50; gap = p2; tw = 5*(5*p2)+4*gap
        word(d, (S-tw)//2, S*62//100, p2, gap, max(1, p2//3))
    return im

out = sys.argv[1] if len(sys.argv) > 1 else "."
v = sys.argv[2] if len(sys.argv) > 2 else "pad"
for S in (100, 256, 512):
    icon(S, v).save(f"{out}/icon-{S}.png")
