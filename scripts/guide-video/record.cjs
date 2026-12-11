// Skærmbilleder og video til docs/foerste-opsaetning.da.md.
//
// Bruger eksempel-anlægget fra fake_backend.py (ingen rigtige data). Kør det hele med
//   scripts/guide-video/make.sh
// eller selv:
//   python3 -I scripts/guide-video/fake_backend.py --port 8765 &
//   node scripts/guide-video/record.cjs shots   # PNG'er i docs/images/foerste-opsaetning/
//   node scripts/guide-video/record.cjs video   # webm i OUT (standard: scripts/guide-video/out/)
// Start backend'en forfra før hver kørsel (den husker login og indstillinger).
//
// Miljø: PLAYWRIGHT_CORE (sti til playwright-core), CHROME (Chrome-binær), BACKEND (fx http://127.0.0.1:8765).
const path = require('path');
const fs = require('fs');
const pw = require(process.env.PLAYWRIGHT_CORE || '/home/donnii/work/dt-release/frontend-v2/node_modules/playwright-core');

const ROOT = path.resolve(__dirname, '../..');
const MODE = process.argv[2] || 'shots';
const VIDEO = MODE === 'video';
const SHOTS = path.join(ROOT, 'docs/images/foerste-opsaetning');
const OUT = process.argv[3] || path.join(__dirname, 'out');
const HOST = 'http://hch5-control.local:8080';
const BACK = process.env.BACKEND || 'http://127.0.0.1:8765';

// Overlay med undertekster, markering og en synlig musemarkør (kun i videoen).
const OVERLAY = () => {
  const css = `
  #gv-cap{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:2147483646;width:min(1040px,92vw);
    background:rgba(8,12,18,.94);color:#f4f7fb;border:1px solid rgba(90,200,250,.55);border-radius:14px;
    padding:14px 20px 15px;font:500 21px/1.38 system-ui,-apple-system,"Segoe UI",sans-serif;box-shadow:0 10px 40px rgba(0,0,0,.55);
    transition:opacity .25s;pointer-events:none}
  #gv-cap b{display:block;font-size:14px;letter-spacing:.06em;text-transform:uppercase;color:#5ac8fa;margin-bottom:4px}
  #gv-card{position:fixed;inset:0;z-index:2147483647;display:flex;flex-direction:column;align-items:center;justify-content:center;
    background:radial-gradient(circle at 50% 35%,#16324a,#070b10 70%);color:#f4f7fb;text-align:center;
    font:500 24px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;padding:0 120px}
  #gv-card h1{font-size:44px;margin:0 0 18px;color:#fff}
  #gv-card p{margin:6px 0;max-width:900px;color:#cfe3f2}
  #gv-card small{margin-top:26px;font-size:17px;color:#8fb3cc}
  #gv-hl{position:fixed;z-index:2147483645;border:3px solid #ff9f0a;border-radius:12px;pointer-events:none;
    box-shadow:0 0 0 4px rgba(255,159,10,.25),0 0 28px rgba(255,159,10,.55);transition:all .35s ease}
  #gv-cur{position:fixed;z-index:2147483647;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;
    background:rgba(255,255,255,.9);border:2px solid #0a84ff;box-shadow:0 2px 8px rgba(0,0,0,.6);pointer-events:none;
    left:-40px;top:-40px;transition:transform .12s}
  #gv-cur.down{transform:scale(.7);background:#0a84ff}
  .studio-main::after{content:"";display:block;height:280px}`;
  const ensure = () => {
    if (!document.getElementById('gv-style')) {
      const s = document.createElement('style'); s.id = 'gv-style'; s.textContent = css; document.head.appendChild(s);
    }
  };
  const el = (id, tag = 'div') => {
    ensure();
    let e = document.getElementById(id);
    if (!e) { e = document.createElement(tag); e.id = id; document.body.appendChild(e); }
    return e;
  };
  window.__gv = {
    cap(title, text) {
      const e = el('gv-cap');
      e.innerHTML = '';
      if (title) { const b = document.createElement('b'); b.textContent = title; e.appendChild(b); }
      e.appendChild(document.createTextNode(text));
      e.style.opacity = '1';
    },
    nocap() { const e = document.getElementById('gv-cap'); if (e) e.style.opacity = '0'; },
    card(title, lines, small) {
      const e = el('gv-card');
      e.innerHTML = '';
      const h = document.createElement('h1'); h.textContent = title; e.appendChild(h);
      for (const l of lines) { const p = document.createElement('p'); p.textContent = l; e.appendChild(p); }
      if (small) { const s = document.createElement('small'); s.textContent = small; e.appendChild(s); }
      e.style.display = 'flex';
    },
    nocard() { const e = document.getElementById('gv-card'); if (e) e.remove(); },
    hl(r) {
      const e = el('gv-hl');
      if (!r) { e.style.display = 'none'; return; }
      Object.assign(e.style, { display: 'block', left: `${r.x - 6}px`, top: `${r.y - 6}px`, width: `${r.width + 12}px`, height: `${r.height + 12}px` });
    },
    cur(x, y, down) {
      const e = el('gv-cur');
      e.style.left = `${x}px`; e.style.top = `${y}px`;
      e.classList.toggle('down', !!down);
    },
  };
};

let page;
let cursor = { x: 640, y: 360 };
const sleep = ms => page.waitForTimeout(ms);
const hold = ms => (VIDEO ? sleep(ms) : sleep(150));
const card = title => page.locator('.s-card').filter({ has: page.locator('h2', { hasText: title }) }).first();

async function cap(title, text) { if (VIDEO) await page.evaluate(([t, x]) => window.__gv.cap(t, x), [title, text]); }
async function nocap() { if (VIDEO) await page.evaluate(() => window.__gv.nocap()); }
async function hl(locator) {
  if (!VIDEO) return;
  if (!locator) return page.evaluate(() => window.__gv.hl(null));
  const box = await locator.boundingBox();
  await page.evaluate(r => window.__gv.hl(r), box);
}
async function moveTo(x, y) {
  if (!VIDEO) return;
  const steps = 14;
  const from = { ...cursor };
  for (let i = 1; i <= steps; i++) {
    const t = i / steps, e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    const px = from.x + (x - from.x) * e, py = from.y + (y - from.y) * e;
    await page.evaluate(([a, b]) => window.__gv.cur(a, b, false), [px, py]);
    await page.mouse.move(px, py);
    await sleep(28);
  }
  cursor = { x, y };
}
async function point(locator) {
  const box = await locator.boundingBox();
  await moveTo(box.x + box.width / 2, box.y + box.height / 2);
}
async function click(locator) {
  await locator.scrollIntoViewIfNeeded();
  if (VIDEO) {
    await point(locator);
    await page.evaluate(([a, b]) => window.__gv.cur(a, b, true), [cursor.x, cursor.y]);
    await sleep(140);
  }
  await locator.click();
  if (VIDEO) { await page.evaluate(([a, b]) => window.__gv.cur(a, b, false), [cursor.x, cursor.y]); await sleep(350); }
}
async function choose(select, value) {
  if (VIDEO) await point(select);
  await select.selectOption(value);
  await hold(500);
}
async function type(input, text) {
  await click(input);
  await input.pressSequentially(text, { delay: VIDEO ? 70 : 0 });
}
// Rul et element til midten med det samme (ingen mellemliggende billeder i videoen).
async function center(locator) {
  // scroll-margin-bottom flytter elementet op over underteksten.
  await locator.evaluate(e => { e.style.scrollMarginBottom = '150px'; e.scrollIntoView({ block: 'center', behavior: 'instant' }); });
  await sleep(250);
}
async function shot(name, target, clip) {
  if (VIDEO) return;
  await page.evaluate(() => document.activeElement && document.activeElement.blur && document.activeElement.blur());
  await sleep(300);
  const file = path.join(SHOTS, `${name}.png`);
  if (clip) await page.screenshot({ path: file, clip });
  else await target.screenshot({ path: file });
  console.log('billede', path.relative(ROOT, file));
}
// Klik på en fane uden at rulle forbi andre kort på vejen.
async function openTab(railLabel, tabLabel, scrollTo) {
  await click(page.locator('.studio-rail .rail-btn', { hasText: railLabel }));
  await sleep(500);
  if (tabLabel) {
    const btn = page.getByRole('tab', { name: tabLabel });
    if (VIDEO) await point(btn);
    await btn.evaluate((b, title) => {
      b.click();
      if (!title) return;
      const h = [...document.querySelectorAll('.s-card h2')].find(x => x.textContent.includes(title));
      if (!h) return;
      const c = h.closest('.s-card');
      c.style.scrollMarginBottom = '150px';
      c.scrollIntoView({ block: 'center', behavior: 'instant' });
    }, scrollTo || null);
    await sleep(600);
  }
}

(async () => {
  fs.mkdirSync(SHOTS, { recursive: true });
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await pw.chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome' });
  const ctx = await browser.newContext({
    viewport: { width: 1280, height: 720 },
    deviceScaleFactor: 1,
    locale: 'da-DK',
    ...(VIDEO ? { recordVideo: { dir: OUT, size: { width: 1280, height: 720 } } } : {}),
  });
  await ctx.addInitScript(OVERLAY);
  await ctx.route(HOST + '/**', async r => {
    const resp = await r.fetch({ url: r.request().url().replace(HOST, BACK), maxRedirects: 0 });
    return r.fulfill({ response: resp });
  });
  page = await ctx.newPage();
  page.on('pageerror', e => console.log('SIDEFEJL', String(e).slice(0, 200)));

  // 0. Titel (på en tom mørk side, så videoen ikke starter hvidt; make.sh klipper de første 2,5 s fra)
  if (VIDEO) {
    await page.setContent('<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;background:#070b10"></body></html>');
    await page.evaluate(OVERLAY);
    await page.evaluate(() => window.__gv.card('Dantherm Control: første opsætning',
      ['De indstillinger du skal igennem første gang,', 'så anlægget kører mindst lige så godt som med HCP 4.'],
      'Eksempel-anlæg på 150 m² · tallene er ikke fra et rigtigt hus'));
    await sleep(9000);
  }
  await page.goto(HOST + '/setup');
  await page.waitForSelector('#username');

  // 1. Opret ejeren
  await cap('1 · Opret ejeren', 'Første gang du åbner siden, laver du selv brugernavn og adgangskode. Der findes ingen standardkode.');
  await hold(2500);
  await type(page.locator('#username'), 'ejer');
  await type(page.locator('#password'), 'Eksempel-kode-123');
  await type(page.locator('#confirm'), 'Eksempel-kode-123');
  await shot('01-opret-ejer', null, { x: 400, y: 0, width: 480, height: 720 });
  await hold(1200);
  await click(page.locator('#submit'));

  // 2. Husets indregulering
  await page.waitForSelector('.fc-guide', { timeout: 15000 });
  await sleep(800);
  await cap('2 · Husets indregulering', 'Guiden kommer selv frem. Pi\'en skal have de tal, installatøren stillede ventilatorerne på. Ellers bruger den fabrikkens tal, som sjældent passer.');
  await hold(6500);
  await shot('02-indregulering-valg', page.locator('.modal-card'));
  await cap('2 · Husets indregulering', 'Vej A: aflæs de to drejeknapper bag på HCP 4. Vej B: sæt HCP 4 til et par minutter, så henter Pi\'en selv tallene.');
  await hold(2500);
  await click(page.getByText('A. Skriv tallene ind selv'));
  await hold(1200);
  const sels = page.locator('.fc-fields select');
  await cap('2 · Husets indregulering', 'Venstre knap er udsugning, højre knap er indblæsning. Vælg det tal, pilen peger på. Afstanden mellem trinene er 25, hvis ingen har ændret den.');
  await hold(2500);
  await choose(sels.nth(0), '79');
  await choose(sels.nth(1), '73');
  await hold(2500);
  await hl(page.locator('.fc-ladder-row').first().locator('..'));
  await cap('2 · Husets indregulering', 'Nederst ser du de fire trin, Pi\'en vil bruge. Udsugningen er lidt højere end indblæsningen, ligesom før.');
  await hold(4500);
  await hl(null);
  await shot('03-indregulering-knapper', page.locator('.modal-card'));
  await click(page.locator('.modal-card').getByRole('button', { name: 'Gem', exact: true }));
  await sleep(900);
  await cap('2 · Husets indregulering', 'Gemt. Nu kører anlægget med husets egne tal. Guiden kan åbnes igen under Indstillinger → Indregulering.');
  await hold(5000);
  await click(page.locator('.modal-card').getByRole('button', { name: /Næste/ }));
  await hold(3500);
  await shot('04-indregulering-gemt', page.locator('.modal-card'));
  await click(page.locator('.modal-card').getByRole('button', { name: 'Færdig' }));
  await nocap();
  await sleep(600);

  // 3. Pi'en styrer
  await openTab('System', 'Pi, Services & Genstart');
  const conn = card('Forbindelser, 1-Wire');
  await conn.waitFor();
  await cap('3 · Tjek at Pi\'en styrer', 'Under System & Adgang → Pi, Services & Genstart skal der stå "Sund og aktiv" og "Raspberry Pi". Står der "HCP4-panel", er HCP 4 stadig koblet til.');
  const cb = await conn.boundingBox();
  const cpu = await conn.getByText('Pi CPU-temperatur').boundingBox();
  const rs = await conn.getByText('RS485-forbindelse').boundingBox();
  const bm = await conn.getByText('Aktiv busmaster').boundingBox();
  const top = { x: cb.x, y: cb.y, width: cb.width, height: cpu.y - cb.y - 6 };
  if (VIDEO) await page.evaluate(r => window.__gv.hl(r), { x: cb.x + 10, y: rs.y - 8, width: cb.width - 20, height: bm.y + bm.height - rs.y + 16 });
  await hold(7500);
  await hl(null);
  await shot('05-pi-styrer', null, { x: Math.round(top.x), y: Math.round(top.y), width: Math.round(top.width), height: Math.round(top.height) });

  // 4. Anlæggets udstyr
  await openTab('Indstillinger', 'Komfort & Luft', 'Anlæggets udstyr');
  const hw = card('Anlæggets udstyr');
  await center(hw);
  await hl(hw);
  await cap('4 · Anlæggets udstyr', 'Lad "Find selv" være valgt. Efter ca. 10 minutter skal linjerne passe til dit anlæg: med eller uden eftervarme (HAC 1).');
  await hold(7500);
  await hl(null);
  await shot('06-udstyr', hw);

  // 5. Eftervarme
  const ah = card('Eftervarme måltemperatur');
  await center(ah);
  await hl(ah);
  await cap('5 · Eftervarmen', 'Skriv den temperatur, luften skal have ind i rummene. Brug samme tal som før. 20 °C er standard. Har dit anlæg ingen eftervarme, ses kortet ikke.');
  await hold(3500);
  if (VIDEO) {
    // I eksemplet stod eftervarmen på 21 °C før; skærmbilledet viser standarden 20 °C.
    const ahInput = ah.locator('input[type="number"]').first();
    await click(ahInput);
    await ahInput.fill('21');
    await hold(2500);
  }
  await hl(null);

  // 6. Grundtrin
  const aq = card('Luftkvalitet & ventilationstrin');
  const base = aq.locator('.field', { hasText: 'Grundtrin' }).first();
  await hl(base);
  await cap('6 · Grundtrin', 'Grundtrin 3 er husets egen luftmængde fra indreguleringen. Lad det stå på 3. Et lavere grundtrin giver for lidt luft, og så kan der komme fugt.');
  await hold(7000);
  await hl(null);
  await shot('07-eftervarme-og-grundtrin', null, await (async () => {
    const a = await ah.boundingBox(), b = await aq.boundingBox();
    const x = Math.min(a.x, b.x), y = Math.min(a.y, b.y);
    return { x, y, width: Math.max(a.x + a.width, b.x + b.width) - x, height: Math.max(a.y + a.height, b.y + b.height) - y };
  })());
  if (VIDEO) {
    await cap('5–6 · Gem', 'Når du har rettet noget, kommer der en bjælke nederst. Tryk "Gem ændringer".');
    await hold(2500);
    await click(page.locator('.save-bar').getByRole('button', { name: /Gem ændringer/ }));
    await hold(2500);
  }

  // 7. Blæsertrin og luftbalance
  await openTab('Teknik', 'Controller & Hardware', 'Blæsertrin & Luftbalance');
  const fans = card('Blæsertrin & Luftbalance');
  await center(fans);
  await hl(fans);
  await cap('7 · Blæsertrin og luftbalance', 'Lad "4 trin (Dantherm)" være valgt. Lad "Automatisk luftbalance" være slået fra i starten, så bruges den balance, installatøren har lavet.');
  await hold(8000);
  await hl(null);
  await shot('08-blaesertrin', fans);

  // 8. Frostlås
  const frost = card('Frostlås');
  await center(frost);
  await hl(frost);
  await cap('8 · Frostlås (kun vandvarmeflade)', 'Har eftervarmen en vandvarmeflade (fjernvarme eller fyr), så lad frostlåsen være slået til og lad tallene stå.');
  await hold(7500);
  await hl(null);
  await shot('09-frostlaas', frost);

  // 9. 1-Wire-følere
  const ow = card('1-Wire-følere');
  await center(ow);
  await hl(ow);
  await cap('9 · Følere på Pi\'en', 'Har du sat ekstra temperaturfølere på Pi\'en, så giv hver føler sin rolle. Tip: hold om en føler et øjeblik og se, hvilken temperatur der stiger.');
  await hold(5000);
  const owSel = ow.locator('select');
  await choose(owSel.nth(0), 't2');
  await choose(owSel.nth(1), 'water_flow');
  await choose(owSel.nth(2), 'water_return');
  await choose(owSel.nth(3), 'attic');
  await hold(1500);
  await hl(null);
  await cap('9 · Følere på Pi\'en', 'Tryk "Gem ændringer". Har du ingen ekstra følere, springer du dette trin over.');
  await hold(1500);
  await click(page.locator('.save-bar').getByRole('button', { name: /Gem ændringer/ }));
  await hold(2500);
  await center(ow);
  await shot('10-foelere', ow);

  // 10. Auto
  await click(page.locator('.studio-rail .rail-btn', { hasText: 'Overblik' }));
  await sleep(900);
  const dock = page.locator('.s-card').filter({ hasText: 'Styring & Hurtig-tilstande' }).first();
  await center(dock);
  const autoBtn = dock.getByRole('button', { name: 'Auto', exact: true });
  await cap('10 · Auto', 'Tjek at "Auto" er valgt (det er det fra start). Så styrer Pi\'en selv efter luftens CO₂ og fugt, også uden Home Assistant.');
  await hold(3000);
  if (VIDEO) await point(autoBtn);
  await hl(dock);
  await hold(5500);
  await hl(null);
  await shot('11-auto', dock);

  // Slut
  if (VIDEO) {
    await nocap();
    await page.evaluate(() => window.__gv.card('Færdig',
      ['Anlægget kører nu med husets egne tal.',
        'Valgfrit bagefter: Home Assistant, rum, ugeplan, nat, frikøling og e-mail-alarmer.'],
      'Læs mere: docs/foerste-opsaetning.da.md og docs/kom-godt-i-gang.da.md'));
    await sleep(6500);
  }
  const video = VIDEO ? page.video() : null;
  await ctx.close();
  if (video) console.log('video', await video.path());
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
