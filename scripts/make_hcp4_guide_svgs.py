#!/usr/bin/env python3
"""Draws the HCP 4 guide's schematic pictures (docs/images/hcp4-guide/*.svg).

The WebUI guide (frontend-v3, FanCommissioningGuide) and docs/hcp4-indregulering.da.md
use the same files. Run: python3 scripts/make_hcp4_guide_svgs.py docs/images/hcp4-guide
hcp4-rear.svg is the HCP 4's rear as seen on a real HCH 5 MK1 + HCP 4: two
16-position rotary switches (left extract, right supply) with the printed scale,
the label strip with arrows, the green terminal and the mini-USB. No branding.
The WebUI (Hcp4RearIllustration) turns the pointers with the data-* hooks below:
  [data-knob=extract|supply] [data-pointer]   transform="rotate(angle cx cy)"
  [data-knob=...] [data-value=N]              the printed number N (highlight circle + text)
  [data-readout=extract|supply]               the number in the line under the drawing
"""
import math
import sys
from pathlib import Path
out = Path(sys.argv[1])
FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, 'DejaVu Sans', Arial, sans-serif"
INK, MUTED = "#111827", "#4b5563"
ORANGE, BLUE, GREEN = "#ea580c", "#2563eb", "#16a34a"

def svg(w, h, title, desc, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-labelledby="t d" font-family="{FONT}">\n'
            f'<title id="t">{title}</title>\n<desc id="d">{desc}</desc>\n'
            f'<rect width="{w}" height="{h}" rx="16" fill="#ffffff"/>\n{body}</svg>\n')

def text(x, y, s, size=16, weight=400, fill=INK, anchor="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">{s}</text>\n'

PINS = ["12V", "0V", "⏚", "D+", "D-", "T"]
def cx(i): return 145 + i * 70

def terminal(with_hcp4):
    b = text(24, 36, "Den grønne RS485-klemme på anlægget", 22, 700)
    b += text(24, 62, "Sidder uden på HCH 5 MK1. Rækkefølge fra venstre: 12V, 0V, ⏚, D+, D-, T.", 15, 400, MUTED)
    b += '<rect x="105" y="92" width="430" height="92" rx="8" fill="#15803d" stroke="#14532d" stroke-width="2"/>\n'
    for i, name in enumerate(PINS):
        x = cx(i)
        b += f'<circle cx="{x}" cy="118" r="13" fill="#d1d5db" stroke="#6b7280" stroke-width="1.5"/><path d="M{x-8} 118h16" stroke="#4b5563" stroke-width="3"/>\n'
        b += f'<rect x="{x-17}" y="146" width="34" height="26" rx="3" fill="#052e16"/>\n'
    if with_hcp4:
        for i in (0, 1, 3, 4):
            x = cx(i) - 6
            b += f'<path d="M{x} 172 V245 Q{x} 262 {150 + i * 12} 300 L{150 + i * 12} 330" fill="none" stroke="{ORANGE}" stroke-width="5" stroke-linecap="round"/>\n'
        b += f'<rect x="120" y="328" width="100" height="22" rx="6" fill="{ORANGE}"/>\n'
        b += text(36, 378, "HCP 4-kablet (midlertidigt)", 17, 700, ORANGE)
        b += text(36, 400, "12V, 0V, D+ og D- i hullerne med samme navn", 14, 400, MUTED)
    for i, lead in ((3, "A"), (4, "B")):
        x = cx(i) + 6
        b += f'<path d="M{x} 172 V240 Q{x} 262 {470 + (i - 3) * 16} 300 L{470 + (i - 3) * 16} 330" fill="none" stroke="{BLUE}" stroke-width="5" stroke-linecap="round"/>\n'
        b += text(x + 10, 246, lead, 15, 700, BLUE)
    for i, name in enumerate(PINS):
        b += f'<rect x="{cx(i) - 24}" y="190" width="48" height="26" rx="6" fill="#ffffff" stroke="#d1d5db"/>\n'
        b += text(cx(i), 210, name, 18, 700, INK, "middle")
    b += f'<rect x="446" y="328" width="72" height="22" rx="6" fill="{BLUE}"/>\n'
    b += text(604, 378, "Pi'ens RS485-adapter", 17, 700, BLUE, "end")
    b += text(604, 400, "A i D+, B i D-. Bliver siddende.", 14, 400, MUTED, "end")
    b += text(24, 434, "Har HCP 4 et stik, kan det sættes i og tages ud, mens anlægget kører.", 14, 600, INK)
    note = ("Løse ledere i skrueklemmen: sluk anlægget først. To ledere i ét hul: sno dem sammen."
            if with_hcp4 else "HCP 4-kablet er taget af igen. Løse ledere: sluk anlægget, før du rører dem.")
    b += text(24, 456, note, 14, 400, MUTED)
    if with_hcp4:
        title = "RS485-klemmen med HCP 4 sat midlertidigt til"
        desc = ("Forenklet tegning af den grønne 6-polede klemme på HCH 5 MK1 med mærkningen 12V, 0V, jord, D+, D- og T. "
                "HCP 4-kablet (orange) sidder i 12V, 0V, D+ og D-. Pi'ens RS485-adapter (blå) sidder i D+ (A) og D- (B) sammen med HCP 4-lederne.")
    else:
        title = "RS485-klemmen med kun Pi'ens adapter"
        desc = ("Forenklet tegning af den grønne 6-polede klemme på HCH 5 MK1 med mærkningen 12V, 0V, jord, D+, D- og T. "
                "Kun Pi'ens RS485-adapter (blå) sidder i D+ (A) og D- (B). HCP 4-kablet er taget af.")
    return svg(640, 476, title, desc, b)

def panel():
    b = text(24, 36, "Tryk, til lampen for trin 3 lyser", 22, 700)
    b += text(24, 62, "Forenklet tegning. Knappen og lamperne kan se anderledes ud på dit panel.", 15, 400, MUTED)
    b += '<rect x="170" y="84" width="300" height="300" rx="22" fill="#f3f4f6" stroke="#9ca3af" stroke-width="2"/>\n'
    # One row of step lamps; lamp 3 is lit.
    for n in range(1, 5):
        x = 215 + (n - 1) * 70
        lit = n == 3
        if lit:
            b += f'<circle cx="{x}" cy="140" r="22" fill="{ORANGE}" opacity="0.18"/>\n'
        b += (f'<circle cx="{x}" cy="140" r="12" fill="{ORANGE if lit else "#d1d5db"}" '
              f'stroke="{ORANGE if lit else "#9ca3af"}" stroke-width="2"/>\n')
        b += text(x, 186, str(n), 22, 700, ORANGE if lit else MUTED, "middle")
    b += text(320, 216, "lamperne viser trinnet", 14, 400, MUTED, "middle")
    # The one button that steps through 0, 1, 2, 3, 4 and round again.
    b += f'<circle cx="320" cy="300" r="48" fill="#ffffff" stroke="{ORANGE}" stroke-width="4"/>\n'
    b += (f'<path d="M298 300 a22 22 0 1 1 8 17" fill="none" stroke="{ORANGE}" stroke-width="5" stroke-linecap="round"/>'
          f'<path d="M296 322 l12 -8 l-14 -6 z" fill="{ORANGE}"/>\n')
    b += f'<path d="M60 300 L262 300" stroke="{ORANGE}" stroke-width="5" stroke-linecap="round" marker-end="url(#arrow)"/>\n'
    b += f'<defs><marker id="arrow" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="{ORANGE}"/></marker></defs>\n'
    b += text(24, 284, "Tryk her", 18, 700, ORANGE)
    b += text(24, 414, "Hvert tryk skifter ét trin. Tryk, til lampen for trin 3 lyser.", 14, 600, INK)
    b += text(24, 438, "Vent 15 sekunder (HCP 4 skifter blødt), og tryk Hent i Dantherm Control.", 14, 400, MUTED)
    return svg(640, 456, "Tryk, til lampen for trin 3 lyser",
               "Forenklet tegning af et betjeningspanel med én knap og fire lamper for trin 1 til 4. Lampen for trin 3 lyser, "
               "og en pil med teksten Tryk her peger på knappen.", b)


KNOB_VALUES = list(range(46, 92, 3))  # printed clockwise; 46 at the bottom, 58 left, 70 top, 82 right


def knob_angle(value):
    """Degrees clockwise from straight up for a printed value."""
    return (180 + 22.5 * KNOB_VALUES.index(value)) % 360


def knob(side, cx, cy, chosen):
    b = f'<g data-knob="{side}">\n'
    for value in KNOB_VALUES:
        a = math.radians(knob_angle(value))
        x, y = cx + 88 * math.sin(a), cy - 88 * math.cos(a)
        tx, ty = cx + 62 * math.sin(a), cy - 62 * math.cos(a)
        on = value == chosen
        b += f'<circle cx="{tx:.1f}" cy="{ty:.1f}" r="2.2" fill="{MUTED}"/>\n'
        b += (f'<g data-value="{value}"><circle cx="{x:.1f}" cy="{y:.1f}" r="17" fill="#fff7ed" stroke="{ORANGE}" '
              f'stroke-width="2" opacity="{1 if on else 0}"/>'
              f'<text x="{x:.1f}" y="{y + 6.3:.1f}" font-size="18" font-weight="{800 if on else 600}" '
              f'fill="{ORANGE if on else INK}" text-anchor="middle">{value}</text></g>\n')
    # Square switch body, round dial, arrow pointing at the chosen number.
    b += f'<rect x="{cx - 46}" y="{cy - 46}" width="92" height="92" rx="10" fill="#374151" stroke="#1f2937" stroke-width="2"/>\n'
    b += f'<circle cx="{cx}" cy="{cy}" r="36" fill="#e5e7eb" stroke="#9ca3af" stroke-width="2"/>\n'
    b += (f'<g data-pointer="" transform="rotate({knob_angle(chosen):g} {cx} {cy})">'
          f'<rect x="{cx - 4}" y="{cy - 26}" width="8" height="52" rx="3" fill="#6b7280"/>'
          f'<path d="M{cx} {cy - 46} l-10 16 h20 z" fill="{ORANGE}"/>'
          f'<rect x="{cx - 3}" y="{cy - 32}" width="6" height="30" rx="2" fill="{ORANGE}"/></g>\n')
    b += f'<circle cx="{cx}" cy="{cy}" r="4" fill="#374151"/>\n</g>\n'
    return b


def rear(extract=85, supply=73):
    """The HCP 4's rear; the example pointers are the measured unit (extract 85, supply 73)."""
    left, right, cy = 220, 440, 282
    b = text(24, 36, "Bag på HCP 4: de to drejeknapper", 22, 700)
    b += text(24, 62, "Forenklet tegning. Aflæs tallet, som pilen på hver knap peger på.", 15, 400, MUTED)
    b += '<rect x="16" y="80" width="608" height="322" rx="14" fill="#f3f4f6" stroke="#9ca3af" stroke-width="2"/>\n'
    # The label strip above the switches, with an arrow down to each.
    b += '<rect x="112" y="92" width="436" height="56" rx="6" fill="#ffffff" stroke="#9ca3af"/>\n'
    b += '<path d="M330 98 V142" stroke="#d1d5db" stroke-width="2"/>\n'
    b += text(left, 116, "Udsugning", 17, 700, INK, "middle") + text(left, 137, "(Exhaust / Udblæsning)", 13, 400, MUTED, "middle")
    b += text(right, 116, "Indblæsning", 17, 700, INK, "middle") + text(right, 137, "(Supply)", 13, 400, MUTED, "middle")
    for x in (left, right):
        b += f'<path d="M{x} 152 V170" stroke="{INK}" stroke-width="3"/><path d="M{x - 7} 167 l7 10 l7 -10 z" fill="{INK}"/>\n'
    b += knob("extract", left, cy, extract)
    b += knob("supply", right, cy, supply)
    # Green screw terminal to the left, mini-USB to the right (simple shapes).
    b += '<rect x="34" y="236" width="42" height="92" rx="4" fill="#15803d" stroke="#14532d" stroke-width="2"/>\n'
    for y in (254, 282, 310):
        b += f'<circle cx="55" cy="{y}" r="9" fill="#d1d5db" stroke="#4b5563"/><path d="M49 {y}h12" stroke="#4b5563" stroke-width="2.5"/>\n'
    b += text(55, 352, "Klemme", 13, 600, MUTED, "middle")
    b += '<rect x="566" y="268" width="40" height="28" rx="4" fill="#d1d5db" stroke="#6b7280" stroke-width="2"/>\n'
    b += '<path d="M574 276 h24 l-4 12 h-16 z" fill="#4b5563"/>\n'
    b += text(586, 318, "USB", 13, 600, MUTED, "middle")
    b += (f'<text x="24" y="430" font-size="15" font-weight="600" fill="{INK}">Her peger udsugningens pil på '
          f'<tspan data-readout="extract" fill="{ORANGE}" font-weight="800">{extract}</tspan> og indblæsningens på '
          f'<tspan data-readout="supply" fill="{ORANGE}" font-weight="800">{supply}</tspan>.</text>\n')
    b += text(24, 454, "Tallene står kun for trin 3. Afstanden mellem trinene står ikke på HCP 4.", 14, 400, MUTED)
    return svg(640, 474, "Bag på HCP 4: de to drejeknapper",
               "Forenklet tegning af bagsiden af HCP 4. Øverst en mærkat med pile: venstre knap er udsugning (Exhaust / "
               "Udblæsning), højre knap er indblæsning (Supply). Hver knap er en firkantet drejeknap med 16 tal rundt om: "
               "46 nederst, 58 til venstre, 70 øverst og 82 til højre, med uret. Pilen på knappen peger på det tal, der skal "
               f"aflæses, her {extract} for udsugning og {supply} for indblæsning. En grøn klemme sidder til venstre og et "
               "USB-stik til højre.", b)

def bus(pi_master):
    def box(x, label, sub, color, fill, dashed=False):
        dash = ' stroke-dasharray="8 6"' if dashed else ""
        return (f'<rect x="{x}" y="120" width="170" height="110" rx="14" fill="{fill}" stroke="{color}" stroke-width="3"{dash}/>\n'
                + text(x + 85, 168, label, 20, 700, INK, "middle") + text(x + 85, 198, sub, 15, 600, color, "middle"))
    if pi_master:
        b = text(24, 36, "Pi'en styrer igen", 22, 700)
        b += text(24, 62, "Sådan skal det se ud, når HCP 4 er taget af igen.", 15, 400, MUTED)
        b += box(24, "Raspberry Pi", "styrer anlægget", GREEN, "#f0fdf4")
        b += box(235, "HCH 5", "kører", "#6b7280", "#f9fafb")
        b += box(446, "HCP 4", "taget af", "#9ca3af", "#ffffff", True)
        b += f'<path d="M194 175 H235" stroke="{GREEN}" stroke-width="5"/>\n'
        b += f'<path d="M405 175 H446" stroke="#d1d5db" stroke-width="4" stroke-dasharray="6 6"/>\n'
        b += f'<circle cx="109" cy="270" r="22" fill="{GREEN}"/><path d="M98 270 l8 8 l14 -16" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>\n'
        b += text(142, 277, "Dantherm Control viser: Pi'en styrer anlægget", 16, 700, INK)
        b += text(24, 330, "Det tager normalt under et halvt minut, efter at HCP 4 er taget af.", 14, 400, MUTED)
        title, desc = ("Pi'en styrer igen", "Skema med tre kasser: Raspberry Pi styrer anlægget (grøn), HCH 5 kører, HCP 4 er taget af (stiplet). Et grønt flueben viser, at Pi'en styrer.")
    else:
        b = text(24, 36, "HCP 4 er aktiv, Pi'en lytter", 22, 700)
        b += text(24, 62, "Sådan ser det ud, mens HCP 4 sidder på bussen.", 15, 400, MUTED)
        b += box(24, "Raspberry Pi", "lytter med", BLUE, "#eff6ff")
        b += box(235, "HCH 5", "kører", "#6b7280", "#f9fafb")
        b += box(446, "HCP 4", "styrer nu", ORANGE, "#fff7ed")
        b += f'<path d="M194 175 H235" stroke="{BLUE}" stroke-width="4" stroke-dasharray="6 6"/>\n'
        b += f'<path d="M405 175 H446" stroke="{ORANGE}" stroke-width="5"/>\n'
        b += f'<circle cx="109" cy="270" r="22" fill="{ORANGE}"/>' + text(109, 278, "!", 24, 800, "#ffffff", "middle")
        b += text(142, 277, "Dantherm Control viser: HCP 4 styrer anlægget", 16, 700, INK)
        b += text(24, 330, "Pi'en giver selv plads og skriver intet, så længe HCP 4 er aktiv.", 14, 400, MUTED)
        title, desc = ("HCP 4 er aktiv, Pi'en lytter", "Skema med tre kasser: Raspberry Pi lytter med (blå, stiplet forbindelse), HCH 5 kører, HCP 4 styrer nu (orange).")
    return svg(640, 350, title, desc, b)

files = {
    "terminal-hcp4.svg": terminal(True),
    "terminal-pi-only.svg": terminal(False),
    "press-step3.svg": panel(),
    "hcp4-rear.svg": rear(),
    "hcp4-active.svg": bus(False),
    "pi-master.svg": bus(True),
}
for name, content in files.items():
    # Unique ids: the WebUI puts these drawings inline in the page.
    prefix = "hcp4g-" + name.removesuffix(".svg")
    content = (content.replace('aria-labelledby="t d"', f'aria-labelledby="{prefix}-t {prefix}-d"')
               .replace('id="t"', f'id="{prefix}-t"').replace('id="d"', f'id="{prefix}-d"')
               .replace('id="arrow"', f'id="{prefix}-arrow"').replace("url(#arrow)", f"url(#{prefix}-arrow)"))
    (out / name).write_text(content, encoding="utf-8")
print(sorted(files))
