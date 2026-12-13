#!/usr/bin/env python3
# Optic Retro icon: an original 16x16 pixel sprite, "Opti", a one-eyed retro critter (a nod to the
# Optic eye logo), drawn pixel-exact in the Zero Net Mon family (dark panel, cut-corner frame).
#   make-icon-sprite.py <out_dir> [variant]   variant: a | b | c
import sys
from PIL import Image, ImageDraw
BG=(5,6,10); PANEL=(13,14,22); RED=(255,45,85); BLUE=(34,211,255); YEL=(248,231,28)
GRN=(57,255,140); MAG=(200,80,255); WHITE=(240,244,250); K=(5,6,10); ORG=(255,140,40)

# palette letters: B body, b body shade, W eye white, P pupil, H eye highlight, A antenna,
# T antenna tip, F feet, K outline/dark, R cheek, M mouth
SPRITES = {
 # round critter, one big eye, antenna, little feet
 "a": dict(px=[
  "......TT........",
  ".......A........",
  ".......A........",
  "....KKKKKKK.....",
  "..KKBBBBBBBKK...",
  ".KBBBBBBBBBBBK..",
  ".KBBBWWWWWBBBK..",
  "KBBBWWWPPWWBBBK.",
  "KBBBWWPPHPWBBBK.",
  "KBBBWWPPPPWBBBK.",
  "KBRBBWWWWWBBRBK.",
  "KbBBBBBMMBBBBbK.",
  ".KbbBBBBBBBbbK..",
  "..KKbbbbbbbKK...",
  "...KFFK.KFFK....",
  "...KKKK.KKKK....",
 ], pal=dict(B=BLUE, b=(20,140,190), W=WHITE, P=K, H=WHITE, A=WHITE, T=RED, F=YEL, K=K, R=RED, M=K)),
 # same critter in magenta with a cyan eye ring
 "b": dict(px=None, pal=dict(B=MAG, b=(130,40,180), W=WHITE, P=(10,40,60), H=WHITE, A=WHITE, T=YEL, F=BLUE, K=K, R=RED, M=K)),
 # green critter, red tip, yellow feet
 "c": dict(px=None, pal=dict(B=GRN, b=(20,160,80), W=WHITE, P=K, H=WHITE, A=WHITE, T=RED, F=YEL, K=K, R=RED, M=K)),
}
for v in ("b", "c"): SPRITES[v]["px"] = SPRITES["a"]["px"]

def frame(d, S, fw, c, col, ca, cb):
    m = fw
    poly = [(m+c,m),(S-1-m,m),(S-1-m,S-1-m-c),(S-1-m-c,S-1-m),(m,S-1-m),(m,m+c)]
    d.polygon(poly, fill=PANEL)
    for k in range(fw):
        q = [(m+c-k,m-k),(S-1-m+k,m-k),(S-1-m+k,S-1-m-c+k),(S-1-m-c+k,S-1-m+k),(m-k,S-1-m+k),(m-k,m+c-k)]
        d.line(q+[q[0]], fill=col)
    d.line([(m-fw+1,m+c),(m+c,m-fw+1)], fill=ca, width=fw+1)
    d.line([(S-1-m+fw-1,S-1-m-c),(S-1-m-c,S-1-m+fw-1)], fill=cb, width=fw+1)

def icon(S, v):
    # just the sprite on a transparent background, no frame (user: "no border")
    sp = SPRITES[v]; im = Image.new("RGBA", (S, S), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    p = S*92//100//16; w = 16*p
    x0 = (S-w)//2 + p//2; y0 = (S-w)//2 - p//2
    for r, row in enumerate(sp["px"]):
        for k, ch in enumerate(row):
            if ch == ".": continue
            d.rectangle([x0+k*p, y0+r*p, x0+k*p+p-1, y0+r*p+p-1], fill=sp["pal"][ch])
    return im

out = sys.argv[1] if len(sys.argv) > 1 else "."
v = sys.argv[2] if len(sys.argv) > 2 else "a"
for S in (100, 256, 512):
    icon(S, v).save(f"{out}/icon-{S}.png")
