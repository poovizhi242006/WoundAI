"""Generate the collagen-alginate scaffold artwork shown behind the sign-in pages.

    python scripts/make_scaffold_art.py

Deterministic (fixed seeds). Writes app/static/img/scaffold/:
  fibres-a.svg, fibres-b.svg, fibres-c.svg  three fibre-network clusters (edges fade out)
  pores.svg                                 seamless alginate pore texture tile

Fibres are drawn the way collagen looks under a microscope: long, gently
crimped fibres made of several parallel fibrils that splay apart at the ends,
with shallow-angle branches, faint periodic banding, a light-side highlight and
a soft shadow. Three depth layers (blurred back, mid, sharp front) give depth.
"""
import math
import os
import random

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "static", "img", "scaffold")
W = H = 900  # cluster canvas

CORAL, SUNSET, PEACH, TERRA, COCOA, SAGE, IVORY = "#FBA17E", "#E58A52", "#FFD0BA", "#C96B45", "#49352F", "#63978A", "#FFF8F1"


# ------------------------------------------------------------------ path helpers
def num(v):
    s = f"{v:.1f}".rstrip("0").rstrip(".")
    if s in ("-0", ""):
        s = "0"
    return s.replace("0.", ".", 1) if s.startswith(("0.", "-0.")) else s


def rel_path(pts, close=False):
    """Compact relative path: M x y l dx dy dx dy ... [z]."""
    px, py = round(pts[0][0], 1), round(pts[0][1], 1)
    out = [f"M{num(px)} {num(py)}l"]
    deltas = []
    for x, y in pts[1:]:
        rx, ry = round(x, 1), round(y, 1)
        deltas.append(f"{num(rx - px)} {num(ry - py)}")
        px, py = rx, ry
    return out[0] + " ".join(deltas) + ("z" if close else "")


def centreline(rng, mid, ang, length, curl=0.03, crimp=1.6, crimp_len=120):
    """Smooth random-walk curve through `mid`, with a gentle collagen crimp wave."""
    n = max(14, int(length / 16))
    step = length / (n - 1)
    x, y = mid[0] - math.cos(ang) * length / 2, mid[1] - math.sin(ang) * length / 2
    raw, dang = [], 0.0
    for _ in range(n):
        raw.append((x, y, ang))
        dang = dang * 0.8 + rng.gauss(0, curl)
        ang += dang
        x += math.cos(ang) * step
        y += math.sin(ang) * step
    phase = rng.random() * math.tau
    return [(x - math.sin(a) * crimp * math.sin(math.tau * i * step / crimp_len + phase),
             y + math.cos(a) * crimp * math.sin(math.tau * i * step / crimp_len + phase)) for i, (x, y, a) in enumerate(raw)]


def normals(pts):
    ns = []
    for i in range(len(pts)):
        a, b = pts[max(i - 1, 0)], pts[min(i + 1, len(pts) - 1)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy) or 1.0
        ns.append((-dy / d, dx / d))
    return ns


def ribbon(pts, widths, offsets=None):
    ns = normals(pts)
    left, right = [], []
    for i, ((x, y), (nx, ny), w) in enumerate(zip(pts, ns, widths)):
        o = offsets[i] if offsets else 0.0
        cx, cy = x + nx * o, y + ny * o
        left.append((cx + nx * w / 2, cy + ny * w / 2))
        right.append((cx - nx * w / 2, cy - ny * w / 2))
    return rel_path(left + right[::-1], close=True)


def taper(t, lo=0.05):
    return max(lo, math.sin(math.pi * min(max(t, 0.0), 1.0))) ** 0.55


def heading(pts, i):
    a, b = pts[max(i - 1, 0)], pts[min(i + 1, len(pts) - 1)]
    return math.atan2(b[1] - a[1], b[0] - a[0])


# ------------------------------------------------------------------ fibre builders
def bundle(rng, cl, wmax, k):
    """A fibre made of k fibrils that run together and splay apart at the ends."""
    n = len(cl)
    subpaths = []
    for j in range(k):
        base = (j - (k - 1) / 2) * wmax * 0.5 + rng.gauss(0, wmax * 0.08)
        splay = rng.uniform(1.2, 3.2)
        ph, fq = rng.random() * math.tau, rng.uniform(1.0, 2.4)
        wj = wmax / k * 1.45 * rng.uniform(0.8, 1.15)
        i0 = int(n * rng.uniform(0, 0.12))
        i1 = n - int(n * rng.uniform(0, 0.12))
        seg = cl[i0:i1]
        m = len(seg)
        ts = [i / (m - 1) for i in range(m)]
        offs = [base * (1 + splay * (2 * t - 1) ** 4) + 0.7 * math.sin(fq * math.pi * t + ph) for t in ts]
        subpaths.append(ribbon(seg, [wj * taper(t) for t in ts], offs))
    return "".join(subpaths)


def branch(rng, cl, wmax):
    """A thinner fibre leaving the parent at a shallow angle (fibre splitting)."""
    i = int(len(cl) * rng.uniform(0.25, 0.75))
    ang = heading(cl, i) + rng.choice((-1, 1)) * rng.uniform(0.28, 0.6)
    length = rng.uniform(140, 300)
    start = cl[i]
    mid = (start[0] + math.cos(ang) * length / 2, start[1] + math.sin(ang) * length / 2)
    pts = centreline(rng, mid, ang, length, curl=0.04, crimp=1.0)
    m = len(pts)
    ws = [wmax * 0.42 * max(0.06, 1 - i / (m - 1)) ** 0.6 * min(1.0, 0.45 + 4 * i / (m - 1)) for i in range(m)]
    return ribbon(pts, ws), pts


def fibre_mid(rng, spread=190):
    return (W / 2 + rng.gauss(0, spread), H / 2 + rng.gauss(0, spread))


def fibre_angle(rng, dominant):
    if rng.random() < 0.3:  # cross fibres make the interconnected mesh
        return dominant + math.pi / 2 + rng.gauss(0, 0.35)
    return dominant + rng.gauss(0, 0.24)


# ------------------------------------------------------------------ cluster
def cluster(seed, marker=False):
    rng = random.Random(seed)
    dom = rng.uniform(0, math.pi)
    defs, back, mid, thin, front, details = [], [], [], [], [], []

    # back layer: soft, out-of-focus fibres
    for _ in range(14):
        length = rng.uniform(380, 700)
        cl = centreline(rng, fibre_mid(rng, 230), fibre_angle(rng, dom), length)
        m = len(cl)
        wb = rng.uniform(3, 7.5)
        back.append(f'<path d="{ribbon(cl, [wb * taper(i / (m - 1)) for i in range(m)])}"/>')

    # fine fibrils: thin single strands, a few in muted sage
    for _ in range(26):
        cl = centreline(rng, fibre_mid(rng, 230), fibre_angle(rng, dom), rng.uniform(200, 520), curl=0.045, crimp=1.2)
        colour = SAGE if rng.random() < 0.18 else SUNSET
        op = 0.26 if colour == SAGE else 0.3
        thin.append(f'<path d="{rel_path(cl)}" stroke="{colour}" stroke-opacity="{op}" stroke-width="{num(rng.uniform(0.6, 1.15))}"/>')

    # mid layer: bundled fibres
    for _ in range(9):
        w = rng.uniform(6, 12)
        cl = centreline(rng, fibre_mid(rng), fibre_angle(rng, dom), rng.uniform(380, 640))
        mid.append(f'<path d="{bundle(rng, cl, w, rng.choice((2, 2, 3)))}"/>')
        if rng.random() < 0.55:
            d, _ = branch(rng, cl, w)
            mid.append(f'<path d="{d}"/>')

    # front layer: the hero fibres, with shadow, highlight and banding
    fronts = []
    for f in range(rng.choice((3, 4))):
        w = rng.uniform(15, 24)
        cl = centreline(rng, fibre_mid(rng, 150), fibre_angle(rng, dom), rng.uniform(480, 740))
        body = bundle(rng, cl, w, rng.choice((3, 4)))
        for _ in range(rng.choice((1, 1, 2))):
            d, _ = branch(rng, cl, w)
            body += d
        fid = f"f{f}"
        defs.append(f'<path id="{fid}" d="{body}"/>')
        m = len(cl)
        hi = ribbon(cl, [w * 0.2 * taper(i / (m - 1), 0.02) for i in range(m)], [w * 0.2] * m)
        core = ribbon(cl, [w * 0.16 * taper(i / (m - 1), 0.02) for i in range(m)], [-w * 0.26] * m)  # shadow side: rounded look
        i0, i1 = int(m * 0.16), int(m * 0.84)
        band = rel_path(cl[i0:i1])
        front.append(
            f'<use href="#{fid}" fill="{COCOA}" fill-opacity=".1" filter="url(#sh)" transform="translate(5 8)"/>'
            f'<use href="#{fid}" fill="url(#gf)"/>'
            f'<use href="#{fid}" fill="none" stroke="{TERRA}" stroke-opacity=".3" stroke-width=".6"/>'
            f'<path d="{core}" fill="{TERRA}" fill-opacity=".22"/>'
            f'<path d="{hi}" fill="{IVORY}" fill-opacity=".75"/>'
            f'<path d="{band}" fill="none" stroke="{IVORY}" stroke-opacity=".28" stroke-width="{num(w * 0.55)}" stroke-dasharray="1 3.2"/>'
        )
        fronts.append(cl)

    # a quiet "image analysis" accent: viewfinder brackets around one fibre junction
    if marker and fronts:
        cl = fronts[0]
        cx, cy = cl[len(cl) // 2]
        s, c = 46, 12
        corners = []
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            x, y = cx + sx * s, cy + sy * s
            corners.append(f"M{num(x - sx * c)} {num(y)}H{num(x)}V{num(y - sy * c)}")
        details.append(
            f'<g fill="none" stroke="{SAGE}" stroke-opacity=".55" stroke-width="1.1" stroke-linecap="round">'
            f'<path d="{"".join(corners)}"/>'
            f'<path d="M{num(cx - 6)} {num(cy)}h12M{num(cx)} {num(cy - 6)}v12" stroke-opacity=".45"/>'
            f'<path d="M{num(cx + s)} {num(cy - s)}l34 -34h46" stroke-dasharray="3 4" stroke-opacity=".4"/>'
            f"</g>"
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}">'
        "<defs>"
        f'<linearGradient id="gf" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{SUNSET}"/>'
        f'<stop offset=".45" stop-color="{CORAL}"/><stop offset="1" stop-color="{PEACH}"/></linearGradient>'
        f'<linearGradient id="gm" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{CORAL}"/>'
        f'<stop offset="1" stop-color="#FFE3D3"/></linearGradient>'
        '<radialGradient id="fade"><stop offset=".5" stop-color="#fff"/><stop offset="1" stop-color="#000"/></radialGradient>'
        f'<mask id="m"><rect width="{W}" height="{H}" fill="url(#fade)"/></mask>'
        '<filter id="bl" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="2.6"/></filter>'
        '<filter id="sh" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="5"/></filter>'
        + "".join(defs)
        + "</defs>"
        '<g mask="url(#m)">'
        f'<g fill="{CORAL}" fill-opacity=".34" filter="url(#bl)">{"".join(back)}</g>'
        f'<g fill="none" stroke-linecap="round">{"".join(thin)}</g>'
        f'<g fill="url(#gm)" fill-opacity=".62">{"".join(mid)}</g>'
        f'<g>{"".join(front)}</g>'
        + "".join(details)
        + "</g></svg>"
    )


# ------------------------------------------------------------------ pore texture
def clip_half_plane(poly, p, q):
    """Keep the part of `poly` closer to p than to q (one Voronoi bisector)."""
    mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
    nx, ny = q[0] - p[0], q[1] - p[1]
    side = [(x - mx) * nx + (y - my) * ny for x, y in poly]
    out = []
    for i in range(len(poly)):
        a, b, sa, sb = poly[i], poly[(i + 1) % len(poly)], side[i], side[(i + 1) % len(poly)]
        if sa <= 0:
            out.append(a)
        if (sa <= 0) != (sb <= 0):
            t = sa / (sa - sb)
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def pores(seed=11, tile=320, cells=7):
    """Seamless tile of interconnected pores with shared walls, like freeze-dried alginate under SEM."""
    rng = random.Random(seed)
    sp = tile / cells
    seeds = [((gx + 0.5 + (0.5 if gy % 2 else 0)) * sp + rng.gauss(0, sp * 0.18), (gy + 0.5) * sp + rng.gauss(0, sp * 0.18))
             for gy in range(cells) for gx in range(cells)]
    wrapped = [(x + ox, y + oy) for x, y in seeds for ox in (-tile, 0, tile) for oy in (-tile, 0, tile)]
    shapes = []
    for p in seeds:
        poly = [(p[0] - 2 * sp, p[1] - 2 * sp), (p[0] + 2 * sp, p[1] - 2 * sp), (p[0] + 2 * sp, p[1] + 2 * sp), (p[0] - 2 * sp, p[1] + 2 * sp)]
        for q in wrapped:
            if q != p and math.dist(p, q) < 2.6 * sp:
                poly = clip_half_plane(poly, p, q)
        shrink = rng.uniform(0.74, 0.84)  # the gap left between neighbouring pores is the wall
        verts = [(p[0] + (x - p[0]) * shrink, p[1] + (y - p[1]) * shrink) for x, y in poly]
        k = len(verts)
        for ox in (-tile, 0, tile):  # wrap copies make the tile seamless
            for oy in (-tile, 0, tile):
                xs = [x + ox for x, _ in verts]
                ys = [y + oy for _, y in verts]
                if max(xs) < 0 or min(xs) > tile or max(ys) < 0 or min(ys) > tile:
                    continue
                v = list(zip(xs, ys))
                mids = [((v[i][0] + v[(i + 1) % k][0]) / 2, (v[i][1] + v[(i + 1) % k][1]) / 2) for i in range(k)]
                d = f"M{num(mids[-1][0])} {num(mids[-1][1])}"
                for i in range(k):
                    d += f"Q{num(v[i][0])} {num(v[i][1])} {num(mids[i][0])} {num(mids[i][1])}"
                shapes.append(d + "z")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{tile}" height="{tile}" viewBox="0 0 {tile} {tile}">'
            f'<path d="{"".join(shapes)}" fill="{TERRA}" fill-opacity=".06" stroke="{TERRA}" stroke-opacity=".5" stroke-width=".7"/></svg>')


def main():
    os.makedirs(OUT, exist_ok=True)
    files = {
        "fibres-a.svg": cluster(3, marker=True),
        "fibres-b.svg": cluster(17),
        "fibres-c.svg": cluster(29, marker=True),
        "pores.svg": pores(),
    }
    for name, svg in files.items():
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
            fh.write(svg)
        print(f"{name}: {len(svg) / 1024:.1f} KB")


if __name__ == "__main__":
    main()
