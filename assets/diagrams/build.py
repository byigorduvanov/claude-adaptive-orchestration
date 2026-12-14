#!/usr/bin/env python3
"""Draws the README diagrams as SVG, one light and one dark file each. Usage: python3 assets/diagrams/build.py

Text is laid out by hand (an <img> SVG cannot load web fonts or measure text), so keep lines short.
"""
import os

OUT = os.path.dirname(os.path.abspath(__file__))
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif"
THEMES = {
    "light": dict(card="#FFFFFF", card2="#FBF4F0", border="#D0D7DE", title="#1F2328", text="#59636E",
                  line="#D97757", soft="#F3D3C4", shadow="#1F2328", shadow_op="0.08", chip="#FDF0EA"),
    "dark": dict(card="#161B22", card2="#1F1A18", border="#30363D", title="#E6EDF3", text="#9DA7B3",
                 line="#E0896A", soft="#5A3427", shadow="#000000", shadow_op="0.45", chip="#2A1D18"),
}


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def defs(c):
    return f'''<defs>
  <linearGradient id="acc" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#F2A27F"/><stop offset="0.55" stop-color="#D97757"/><stop offset="1" stop-color="#B4532F"/>
  </linearGradient>
  <filter id="sh" x="-10%" y="-10%" width="120%" height="140%">
    <feDropShadow dx="0" dy="3" stdDeviation="5" flood-color="{c['shadow']}" flood-opacity="{c['shadow_op']}"/>
  </filter>
  <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path d="M1 1 L9 5 L1 9 z" fill="{c['line']}"/>
  </marker>
</defs>'''


def card(c, x, y, w, h, n, title, lines, accent=False, tag=None):
    fill = "url(#acc)" if accent else c["card"]
    border = "none" if accent else c["border"]
    tcol = "#FFFFFF" if accent else c["title"]
    scol = "#FFF4EE" if accent else c["text"]
    s = [f'<g filter="url(#sh)"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="{fill}" stroke="{border}"/></g>']
    tx = x + 18
    if n is not None:
        bf = "#FFFFFF" if accent else "url(#acc)"
        nf = "#C0603C" if accent else "#FFFFFF"
        s.append(f'<circle cx="{x + 30}" cy="{y + 30}" r="13" fill="{bf}"/>')
        s.append(f'<text x="{x + 30}" y="{y + 35}" text-anchor="middle" font-size="13" font-weight="700" fill="{nf}">{n}</text>')
        tx = x + 52
    s.append(f'<text x="{tx}" y="{y + 35}" font-size="15.5" font-weight="650" fill="{tcol}">{esc(title)}</text>')
    for i, ln in enumerate(lines):
        s.append(f'<text x="{x + 18}" y="{y + 62 + i * 18}" font-size="12.5" fill="{scol}">{esc(ln)}</text>')
    if tag:
        tw = 9 + len(tag) * 6.6
        s.append(f'<rect x="{x + w - tw - 12}" y="{y - 11}" width="{tw}" height="22" rx="11" fill="{c["card"]}" stroke="{c["line"]}"/>')
        s.append(f'<text x="{x + w - tw / 2 - 12}" y="{y + 4}" text-anchor="middle" font-size="11" font-weight="600" fill="{c["line"]}">{esc(tag)}</text>')
    return "\n".join(s)


def path(c, d, dashed=False):
    dash = ' stroke-dasharray="5 5"' if dashed else ""
    return f'<path d="{d}" fill="none" stroke="{c["line"]}" stroke-width="2" stroke-linecap="round"{dash} marker-end="url(#arr)"/>'


def label(c, x, y, text, anchor="middle"):
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="11.5" font-style="italic" fill="{c["text"]}">{esc(text)}</text>'


def svg(w, h, body, c):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'font-family="{FONT}">\n{defs(c)}\n{body}\n</svg>\n')


def task_flow(c):
    W, H, cw, ch = 920, 400, 190, 112
    xs = [20, 250, 480, 710]
    y1, y2 = 40, 268
    b = []
    # row 1, left to right
    b.append(card(c, xs[0], y1, cw, ch, 1, "Task", ["in plain words,", "no how-to needed"]))
    b.append(card(c, xs[1], y1, cw, ch, 2, "Task contract", ["a hook puts the rules", "next to every prompt"]))
    b.append(card(c, xs[2], y1, cw, ch, 3, "Look first", ["code · logs · memory · git", "before any question"]))
    b.append(card(c, xs[3], y1, cw, ch, 4, "Brief, ≤ 5 lines", ["goal · proof of done ·", "assumptions + source"]))
    for i in range(3):
        b.append(path(c, f"M{xs[i] + cw + 4} {y1 + ch / 2} L{xs[i + 1] - 6} {y1 + ch / 2}"))
    # side question, under card 3
    b.append(path(c, f"M{xs[2] + cw / 2} {y1 + ch + 4} L{xs[2] + cw / 2} {y1 + ch + 34}", dashed=True))
    qx, qy = xs[2] - 20, y1 + ch + 38
    b.append(f'<rect x="{qx}" y="{qy}" width="{cw + 40}" height="30" rx="15" fill="{c["chip"]}" stroke="{c["line"]}" stroke-opacity="0.5"/>')
    b.append(f'<text x="{qx + (cw + 40) / 2}" y="{qy + 20}" text-anchor="middle" font-size="11.5" font-weight="600" fill="{c["line"]}">only you know? asked once, up front</text>')
    # turn down from card 4 to card 5
    b.append(path(c, f"M{xs[3] + cw / 2} {y1 + ch + 4} L{xs[3] + cw / 2} {y2 - 6}"))
    # row 2, right to left
    b.append(card(c, xs[3], y2, cw, ch, 5, "Shape", ["one session by default,", "agents only when it pays"]))
    b.append(card(c, xs[2], y2, cw, ch, 6, "Small steps", ["each one followed", "by its own check"]))
    b.append(card(c, xs[1], y2, cw, ch, 7, "Blind review", ["two reviewers, two models,", "union of findings fixed"], tag="money"))
    b.append(card(c, xs[0], y2, cw, ch, None, "✓  Done = proof", ["command + output,", "record id or “not verified”"], accent=True))
    for i in (3, 2, 1):
        b.append(path(c, f"M{xs[i] - 4} {y2 + ch / 2} L{xs[i - 1] + cw + 6} {y2 + ch / 2}"))
    return svg(W, H, "\n".join(b), c)


def improve_loop(c):
    W, H, cw, ch = 920, 290, 190, 112
    xs = [20, 250, 480, 710]
    y = 30
    b = []
    b.append(card(c, xs[0], y, cw, ch, 1, "You correct it", ["the lesson is written", "in that same turn"]))
    b.append(card(c, xs[1], y, cw, ch, 2, "Skill or memory", ["the skill that misled is", "fixed, or a note is added"]))
    b.append(card(c, xs[2], y, cw, ch, 3, "Usage logged", ["which skills ran,", "which transcripts exist"]))
    b.append(card(c, xs[3], y, cw, ch, None, "Monday run", ["stale memory archived,", "skills updated, docs checked"], accent=True))
    for i in range(3):
        b.append(path(c, f"M{xs[i] + cw + 4} {y + ch / 2} L{xs[i + 1] - 6} {y + ch / 2}"))
    # return arc under the row
    x0, x1, yb = xs[3] + cw / 2, xs[0] + cw / 2, y + ch
    b.append(path(c, f"M{x0} {yb + 6} C{x0} {yb + 110}, {x1} {yb + 110}, {x1} {yb + 10}"))
    mx = (x0 + x1) / 2
    b.append(f'<rect x="{mx - 150}" y="{yb + 70}" width="300" height="32" rx="16" fill="{c["chip"]}" stroke="{c["line"]}" stroke-opacity="0.5"/>')
    b.append(f'<text x="{mx}" y="{yb + 91}" text-anchor="middle" font-size="12.5" font-weight="600" fill="{c["line"]}">this repo synced · next week starts smarter</text>')
    return svg(W, H, "\n".join(b), c)


for name, fn in (("task-flow", task_flow), ("improve-loop", improve_loop)):
    for theme, c in THEMES.items():
        with open(os.path.join(OUT, f"{name}-{theme}.svg"), "w") as f:
            f.write(fn(c))
print("ok")
