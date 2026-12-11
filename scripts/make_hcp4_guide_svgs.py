#!/usr/bin/env python3
"""Draws the HCP 4 guide's schematic pictures (docs/images/hcp4-guide/*.svg).

The WebUI guide (frontend-v3, FanCommissioningGuide) and docs/hcp4-indregulering.da.md
use the same files. Run: python3 scripts/make_hcp4_guide_svgs.py docs/images/hcp4-guide
The HCP 4's rear with its two potentiometers is deliberately NOT drawn here
(placeholder Hcp4RearIllustration until a real panel has been photographed).
"""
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
    b = text(24, 36, "Tryk på trin 3 på HCP 4", 22, 700)
    b += text(24, 62, "Forenklet tegning. Knapperne kan se lidt anderledes ud på dit panel.", 15, 400, MUTED)
    b += '<rect x="170" y="84" width="300" height="330" rx="22" fill="#f3f4f6" stroke="#9ca3af" stroke-width="2"/>\n'
    b += '<rect x="200" y="112" width="240" height="70" rx="10" fill="#e5e7eb" stroke="#d1d5db"/>\n'
    b += text(320, 158, "Trin 3", 26, 700, INK, "middle")
    for n in range(4):
        col, row = n % 2, n // 2
        x, y = 200 + col * 128, 206 + row * 98
        active = n == 2
        b += (f'<rect x="{x}" y="{y}" width="112" height="82" rx="14" fill="{"#fff7ed" if active else "#ffffff"}" '
              f'stroke="{ORANGE if active else "#9ca3af"}" stroke-width="{4 if active else 2}"/>\n')
        b += text(x + 30, y + 52, str(n + 1), 30, 700, ORANGE if active else INK, "middle")
        for k in range(n + 1):
            h = 10 + k * 8
            b += f'<rect x="{x + 56 + k * 12}" y="{y + 58 - h}" width="8" height="{h}" rx="2" fill="{ORANGE if active else "#6b7280"}"/>\n'
    b += f'<path d="M60 345 L188 345" stroke="{ORANGE}" stroke-width="5" stroke-linecap="round" marker-end="url(#arrow)"/>\n'
    b += f'<defs><marker id="arrow" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="{ORANGE}"/></marker></defs>\n'
    b += text(24, 328, "Tryk her", 18, 700, ORANGE)
    b += text(24, 438, "Hent værdierne i Dantherm Control inden for et minut efter trykket.", 14, 600, INK)
    return svg(640, 456, "Tryk på trin 3 på HCP 4",
               "Forenklet tegning af et betjeningspanel med fire trinknapper, 1 til 4. Knap 3 er fremhævet med en pil og teksten Tryk her.", b)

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
