# Changelog

## 1.14.0-beta.57 — 2026-12-25
- Styringsmotor og prioriteter: BR18-minimumstrin (`sizing_enabled`) kan ikke længere underskrides af `local_max_level`, aktiv badeværelsesudtørring og fugtbehov bevarer fuld forrang selv når et andet rum samtidig har højere CO₂, trådsikker låsning i `ControllerEngine._call()`/`apply()`, låst seriel master-observation og ingen blæserskrivning under pejse-backoff.
- Eftervarme og Shelly 0–10 V: Shellyens løbende åbning fodrer ikke længere HAC 1's diskrete ping-pong-vagt, pumpehvile bevares sikkert over genstart og nulstiller først pumpe-tvivl når pumpen melder drift igen, hurtigere genforsøg i cooldown under frostlås uden HAC 1, og Shellyens 1 %-kapabilitet huskes på disk over genstarter (nulstilles automatisk ved ny Shelly-firmware).
- RS485, Pi-drift, SD-kort og sikkerhed: afventende RS485-kommandoer tømmes rent før nedlukning ved genstart, SQLite-historik skiftet til `WAL` + `synchronous=NORMAL` for markant mindre SD-kort-slid, `update.sh` opdaterer og genstarter nu også eksisterende `dantherm-passivelink-onewire.service`, færre baggrunds-`systemctl`-kald og sikker procesoprydning, 2FA-gendannelseskoder kontrolleres uden global lås med forsøgsgrænse pr. login-udfordring, samt udvidet `API_ADMIN_ONLY_KEYS`.
- WebUI Studio v3: rettet feltnavne i HCH5 3D og Komfort-kortet for varmefladetype, aktiv pejs, sommerstop og veksler-frostsikring, tilføjet hustryk-kompensationsfelter til formularvalidering, sikret mod flex-scroll-klipning på iPhone/WebKit inkl. landskabs-safe-area samt tydeligere forbindelsesstatus.

## 1.14.0-beta.56 — 2026-12-25
- Nyt app-ikon med varmegenvinding (hus med krydsende kold og varm luftstrøm) på telefonens hjemmeskærm, i browserfanen, på loginsiden, i push-beskeder og øverst i venstremenuen. Tilføjet 192×192 og 512×512 PWA-ikoner i `manifest.webmanifest`.

## 1.14.0-beta.55 — 2026-12-25
- iPhone: Intet ligger længere skjult bag klokkeslættet og Dynamic Island. Siden begynder nu under dem, og det, der rulles op, forsvinder under en tæt stribe i stedet for at skinne igennem. Det gælder alle sider, skuffer med detaljer, menuen og telefonen på langs. På computer er alt som før.

## 1.14.0-beta.54 — 2026-12-25
- Ventilen hviler, når varmens cirkulationspumpe er stoppet (valgfrit). Uden vand i bevægelse kan ventilen ikke varme luften, og styringen kunne før åbne helt op, så luften blev alt for varm, når pumpen startede igen. Vælg pumpens sensor i Home Assistant-integrationen (0.9.0-beta.41 eller nyere). Uden sensor ændres intet. Ved frostfare hviler ventilen aldrig, og siger sensoren "stoppet", mens luften bliver ved med at være for varm, ses der bort fra den.
- Varmefladens model lærer ikke, mens pumpen står stille, og de første 7 minutter efter, at den er startet.
- Fremløbstemperaturen: Bliver vandet varmere, mens ventilen næsten er lukket, ser styringen det nu med det samme (før kunne det tage en halv time). Modellen lærer med fremløbet fra vand i bevægelse og ikke fra afkølet vand i et stillestående rør.
- Nye felter i `/api/controller/state`: `afterheat_heating_pump_running` og `afterheat_valve_pump_pause`.

## 1.14.0-beta.53 — 2026-12-25
- Ventilens skift tælles rigtigt: "Eftervarme skift pr. time" viste 0, når Shelly-ventilen kørte med korte varmestød, fordi tallet kom fra den gennemsnitlige åbning én gang i minuttet. Nu tælles hver gang, ventilen får besked på en ny åbning, så et varmestød giver to skift (op og ned). Tallet huskes over en genstart og er tomt, indtil der er målt i et kvarter.
- Roligere ventil: Styringen kan nu selv vælge, hvor ofte varmestødene kommer (*Opsætning → Eftervarme & ventil → Vælg selv, hvor ofte varmestødene kommer*). Den bruger den samme lærte model af varmefladen som MPC'en og måler det rigtige udsving undervejs. Ventilen hviler så længe som muligt (20-60 sekunder), uden at luften efter fladen svinger mere end ca. 0,6 grader. Kommer luften langt fra målet, eller er der fare for frost, går den straks tilbage til 20 sekunder. Slået fra som standard, og så virker alt som før.
- Nyt felt i `/api/controller/state`: `afterheat_valve_pulse_period_now_s` (den periode, der bruges lige nu). Ny indstilling: `afterheat_valve_pulse_auto`, kun for administratorer.

## 1.14.0-beta.52 — 2026-12-25
- Frostsikring og eftervarme: direkte Shelly-styring holder nu frostbeskyttelsen aktiv, hvis HAC 1 er fraværende eller offline, forsøger igen ved tidligere Shelly-fejl-latch under frostlås, undgår 30 minutters spærre på et enkelt koldt måledyk (60 s debounce) og overgiver ikke ventilen til HAC 1, mens Shelly allerede står fuldt åben og dokumenteret varmer luften.
- Monoton tid overalt i styringen: `ValveLaw`, `ControllerEngine._call()`, `AfterheatPilot`, `WaterSide`, `CoilModel` og `MpcWatch` er beskyttet mod baglæns NTP-urspring.
- Eftervarme-telemetri overlever genstart: 24-timers prøver gemmes kompakt i `afterheat-algorithm.json`, så `skift pr. time` og statistik fortsætter uden 15 minutters hul efter genstart. Vandtemperatur-signaler accepteres nu ned til −20 °C.
- Bus, pejs, standby og enhedsfrost: normal blæserprofil overskriver aldrig aktiv pejs, bypass lukkes før pejsestart, auto-pejs pauses under standby og rydder bål-timer, efterladt register 76 ryddes sikkert, standby bevares korrekt over bus-udfald/HCP4-skifte, tabte skrivninger til register 67 skelnes fra ægte enhedsfrost, hurtig genstart ved tabt USB-RS485-adapter (2 s), MKII-watchdog og sikker nedlukning samt atomar master-evaluering.
- Styringskerne og elpris: elpris-dæmpning bevarer nu elprisen gennem kontrol-ticks, manuel bypass lukkes under aktiv frostlås, og overtryksregulering fra trin 1 kan regulere helt tilbage ned under 20 %.
- Drift, sikkerhed og opdatering: `.bak`-sikring og korruptionsbeskyttelse på `controller.json` og `filter-state.json`, skærpet `API_ADMIN_ONLY_KEYS` og rate-limit på `/api/auth/forgot`, skriveadgang til state-mappe uden token-eksponering på `dantherm-webui-onewire.service`, samt oprydning af forældede `.py`-filer i `update.sh`.

## 1.14.0-beta.51 — 2026-12-25
- Frostbeskyttelse uden HAC 1: direkte Shelly-styring sættes ikke længere på 30 minutters pause ved kold frostføler eller kold luft, når der ikke findes en HAC 1 til at overtage.
- Vandføler ved frostfare: koldt vand under 5 °C vises nu direkte i stedet for at blive skjult bag en gammel varm værdi.
- Frikøling blokeres nu under både aktiv frostlås og pejsefunktion, og konfigurationen afviser skift væk fra vandflade under aktiv frostlås (medmindre administrator eksplicit slår frostlåsen fra).
- Eftervarmens måltemperatur til telemetri opdateres nu ved Køl, natkøling, frikøling og forsøgs-override, og fraktionelle setpunkter afrundes ikke længere væk i gatewayen.
- Fejlsikring og drift: beskyttet pejse-/standby-skrivninger ved bus-overtagelse, seriel fejlhåndtering i hovedløkken, aktiv MKII-watchdog, friskhedstjek før temperaturer sendes til HAC 1, låst master-skifte, overtryksnedregulering på trin 1 samt håndtering af baglæns urspring i telemetri.

## 1.14.0-beta.50 — 2026-12-25
- HCH5 MK1 læser den relative luftfugtighed direkte fra register 4. Den tidligere omregning med afkasttemperaturen gav for lave værdier i kulde. Kontrollér eventuelle fugtgrænser efter opdatering.
- Filtervagten venter på stabil drift og sammenligner strømforbrug ved samme blæserprocenter. En sent indlært reference viser kun relative ændringer. Mætningen er ukendt, indtil en ren reference er tilgængelig.
- Varmegenvindingens tendens tæller kun sammenlignelige dage, når luftbalancen kendes.
- Direkte Shelly-styring rapporterer sin reguleringsmetode til Home Assistant. Ved vedvarende ekstra varme kan tillægget reduceres med højst 0,10 °C efter mindst 60 stabile målinger ved samme tilluft. Frostbeskyttelse og grundmål er uændrede.
- Rettet validering af grænse og maksimaltrin ved høj elpris.

## 1.14.0-beta.49 — 2026-12-21
- **Skorstenseffekt- og nulpunktskompensation for hustrykmåleren:** Når indeslangen sidder oppe under loftet, skaber varm luft-opdrift (skorstenseffekt, beregnet løbende ud fra inde- og udetemperatur) et naturligt overtryk ved loftet i koldt vejr. To nye valgfrie indstillinger under *Opsætning → Luftbalance & indregulering → Trykmåler & styret overtryk* (**Skorstenshøjde over nulplan** og **Nulpunktsjustering**, begge `0` som standard) gør det muligt at vise det faktiske beregnede hustryk på Overblik, i 30-dages grafen, i filtervagten, ved styret overtryk og i Home Assistant — samtidig med at den rå måling og selve kompensationen stadig vises gennemsigtigt.
- **Tydeligere små trykvisninger:** Hustryk under `1 Pa` vises nu med 2 decimaler (`−0,04 Pa`) og skarpere retningstekst (*Svagt undertryk / Undertryk / I balance / Svagt overtryk / Overtryk*).

## 1.14.0-beta.48 — 2026-12-21
- **HCH5 3D Ventilator-kort rettet for tekst-overlap:** Procent-pillen (`39%` / `40%`) sidder nu rent på øverste linje ud for *Tilluft* / *Fraluft*, så 4-cifrede omdrejningstal (`1.494 RPM`) har fuld bredde på nederste linje uden at overlappe procenten.

## 1.14.0-beta.47 — 2026-12-21
- **Filter- og balancevagt på hustrykket (`pressure_drift.py`):** Overvåger stille-drift-medianen (7 dage) mod et gemt eller automatisk 14-dages udgangspunkt og advarer, hvis undertrykket kryber dybere (indblæsningsfilter sætter sig) eller stiger mod overtryk (udsugningsfilter / ubalance). Inkl. knappen *Gem nuværende tryk som udgangspunkt* i kortet *Trykmåler & styret overtryk*.
- **Sommer-natkøling (DMI-prognose) i Studio v3:** Nyt funktionskort under *Komfort → Sommer-natkøling (DMI-prognose)* med live visning af DMI's prognose for næste døgn, 5-dages sæsonsnit, natvindue, startgrænser, minimum rumtemperatur og blæsertrin.
- **Elpris-dæmpning i spidstimer (`peak_price_limit_*`):** Nyt funktionskort under *Komfort → Elpris-dæmpning i spidstimer*, der blidt begrænser mild CO₂/fugt-opjustering til et valgt maks.-trin når elprisen fra Home Assistant overstiger en grænse og/eller i et fast spids-tidsrum (fx 17:00–20:00). Badeværelsestørring, kraftig fugt (+10 %-point), meget høj CO₂ (+300 ppm), pejsefunktion og manuelt boost har altid fuld forrang.

## 1.14.0-beta.46 — 2026-12-21
- **Hustryk (inde − ude) på Overblik og med graf i Historik:** Når en Sensirion SDP-trykmåler er tilsluttet på I2C, logger Pi'en nu både hustryk (`house_pressure_pa`) og målerens temperatur (`house_pressure_temperature`) i 30-dages historikken.
  - **Overblik:** Nyt klikbart nøgletal-kort **Hustryk (inde − ude)** med live tryk i Pa, retning (*Undertryk / Næsten i balance / Overtryk*), 10 s-middel og målerens temperatur; klik åbner en live 6t/24t/7d/30d graf-modal med `0 Pa`-balancelinje og blæsere til sammenligning.
  - **Historik:** Nyt synkroniseret grafpanel **Hustryk (inde − ude)** med `0 Pa`-balancelinje og måler-temperatur (skjules automatisk på anlæg uden trykmåler).

## 1.14.0-beta.45 — 2026-12-21
- **Trykmåler inde/ude (valgfri):** En lille trykmåler fra Sensirion (SDP3x eller SDP8xx) kan nu sættes på Pi'ens I2C-stifter. Pi'en finder den selv, læser den cirka én gang i sekundet i sin egen tråd (styringen af anlægget venter aldrig på den) og viser trykket inde minus ude over 1 minut og 10 sekunder samt målerens temperatur. Plus er overtryk i huset. Sidder slangerne omvendt, rettes det med **Slangerne sidder omvendt**. Uden I2C eller uden måler sker der ingenting: én linje under *System → Værktøjer*, ingen nye enheder i Home Assistant. Guide til ledninger, slanger og I2C: [Trykmåler inde/ude](docs/trykmaaler.da.md).
- **Styret overtryk under pejsefunktion (slået fra, til afprøvning):** Mens pejsefunktionen kører, kan Pi'en holde et lille overtryk i huset (mål 1–5 Pa, normalt 3 Pa), så røg ikke suges ind. Den skruer kun for luften ind i pejsefunktionen, langsomt og roligt: et halvt minut mellem ændringerne, højst 2 procent ad gangen, aldrig under laveste eller over højeste trin. Over 5 Pa skrues der altid ned. Den skruer aldrig op under frostsikring eller med kold luft ind, og den stopper efter den valgte tid (normalt 30 min), når pejsefunktionen slutter, uden frisk måling, ved standby, bål i haven, eller når panelet bruges. Kortet **Trykmåler & styret overtryk** under *Opsætning → Luftbalance & indregulering* viser med almindelige ord, hvad den gør og hvorfor. Kun HCH5 MK1.
- **Kalibrér balance bruger trykket:** Har Pi'en en trykmåler, bruger balancekalibreringens rapport dens tryk i stedet for et tryk fra Home Assistant.
- **Opdateringen gør Pi'en klar:** Programmets bruger sættes i gruppen `i2c`, og Python-modulet `smbus2` installeres, hvis det mangler (uden internet springes det over; måleren er så bare slået fra).

## 1.14.0-beta.44 — 2026-12-21
- **Ny menuopbygning i Studio v3:** Hovedmenuen er delt i *Hverdag* (Overblik, Historik, Ugeplan & ferie, Komfort, Beskeder) og *Administration* (Adgang, Opsætning, System). Almindelige brugere ser kun hverdagsdelen; rettighederne på Pi'en er uændrede.
- **Adgang › Fjernadgang:** Tailscale HTTPS har fået sin egen fane med en tjekliste trin for trin (HTTPS → to-trins-login udefra → push på telefonen) og genveje til hvert punkt. Login & to-trin, Brugere samt Nøgler & Home Assistant har hver sin fane.
- **Beskeder samlet ét sted:** Alarmer & hændelseslog, Push til telefon og E-mail ligger nu under Beskeder med en fælles kanaloversigt. Advarselsknappen i toppen og tallet i menuen fører direkte til Alarmer.
- **Komfort på én side:** Luft & trin, Eftervarme, Tør luft om vinteren, Badeværelsestørring, Frikøling og Automatisk pejsefunktion med én gem-knap. Montør-indstillinger (udstyr, eftervarme & ventil, frostlås, luftbalance & indregulering, rum & følere) er flyttet til Opsætning.
- **Funktionskort med tænd/sluk i toppen:** Natsænkning, Ugeplan, Ferie, Eftervarme, Tør luft, Frikøling, Pejs, Frostlås, Automatisk luftbalance og E-mail foldes sammen, når de er slået fra; "Vis indstillinger" åbner dem uden at tænde funktionen.
- **Ryddet op:** Systemtest og diagnosefil findes nu kun ét sted (System › Værktøjer). Gamle links (fx `#/settings?tab=account`, `#/technique?tab=hardware`) sendes automatisk videre til den nye placering. Mobilmenuen har fået en "Mere"-knap med Log ud.
- Ingen ændringer i styringen, API'et eller gemte indstillinger.

## 1.14.0-beta.43 — 2026-12-19
- **Indbygget Tailscale HTTPS (valgfrit, admin-styret):** Selvstændig userspace-Tailscale-node (`tailscaled --tun=userspace-networking --port=0` + `tailscale serve --bg --https=443`) for `amd64`, `arm64` og `arm`/`armv7l` (Raspberry Pi 3B), SHA-256-verificeret. Styres under *System & Adgang → Home Assistant & Adgang* med engangs-loginlink og automatisk `https://<navn>.<tailnet>.ts.net`-certifikat.
- **To-faktor-login (TOTP 2FA, RFC 6238):** Opsætning med Base32-nøgle + `otpauth://`-link, 8 engangs-gendannelseskoder og valg mellem *Kun udefra (Tailscale/proxy)* eller *Altid ved login* under *Indstillinger → Konto, Brugere & E-mail*, samt 2FA-trin direkte på login-siden og admin-nulstilling.
- **PWA + Web Push-notifikationer (VAPID / AES-128-GCM):** Tilføjet `manifest.webmanifest`, `sw.js` og `webui_push.py` koblet på alarmmotoren (`AlarmMailer`), så frostlås, eftervarme, blæserfejl og føleralarmer sendes direkte som push-notifikationer til iPhone/Android (uden Home Assistant eller SMTP-mail).

## 1.14.0-beta.41
- **Nyt valgfrit 3D HCH5-diagram i Studio v3 (samlet i ét område):** Anlæggets Overblik har nu fået det nye 2.5D animerede HCH5-diagram med 60 FPS luftstrømspartikler, 4-ports varmekort på veksleren, 2,6 s bypass-overgang, filter-slid/puls, animeret blæserkort øverst, symmetriske 3×3 temperaturkort med diagramstreger og stor overlejret eftervarmeventil med aktivt puls-spænd (`low–high %` på zoomet ring + live-prik). Alt vises samlet i ét område både på PC og mobil, med klikbare sensor-grafer og inspektør-zoner samt `Røntgen` / `Prøv Bypass` / `Prøv Pejs` / `Prøv Filter`.
- **Skift mellem `HCH5 3D` og `Klassisk` ved tema-skifteren:** I venstre sidepanel lige over tema-skifteren (`Lys | Mørk | Auto`) — samt som kompakt skifteknap på mobil — kan man nu frit skifte mellem det nye samlede `HCH5 3D`-diagram og den hidtidige `Klassisk`-tegning (huskes i browseren).

## 1.14.0-beta.40
- **Tydelig visning af aktiv eftervarmestyring i Studio v3:** Overblik, topbar, sidebar, anlægstegning (desktop og mobil), termostat, inspektør og graf-popup skifter nu dynamisk overskrift og farve efter hvem der faktisk styrer eftervarmefladen lige nu — **`0–10 V Shelly`** (grøn/teal) når din egen 0–10 V-styring driver ventilen, **`HAC 1 (reserve)` / `HAC 1 har overtaget`** (rav advarsel) hvis HAC 1 har overtaget som reserve, og **`HAC 1`** når HAC 1 er valgt.

## 1.14.0-beta.39
- **Stabil 1-Wire-læsning uden model-nulstillinger:** Ekstra DS18B20-følere læses nu i en fast 10-sekunders cyklus med tidsstempel efter hver måling, og en enkelt CRC-fejl bevarer den seneste friske måling i stedet for straks at droppe den. På delte 1-Wire-busser med flere følere forhindrer det hyppige korte udfald over 25 s, som tidligere nulstillede eftervarmemodellens filter.
- **Frostsikring og blæserovervågning:** Anlæggets egen frostreduktion (statuskode 5) ved højere ønskede blæsertrin vurderes nu mod blæserens faktiske minimumshastighed i stedet for et fast procentunderskud, så høj boost i frostvejr ikke giver falsk blæserfejl. Samtidig fanges en helt stoppet indblæsningsblæser (`0 rpm`) under statuskode 5 nu altid som en fejl.
- **Studio v3 hurtigknapper & frostlås:** Quick Boost (15 min), Standby, Pejs/Brændeovn og Køl (Bypass) sender nu de rigtige felter og tillades for almindelige brugere; frostlås-badge, termostatlås og Køl-spærring læser nu den rigtige nøgle (`afterheat_frost_lock`) overalt i Studio v3.
- **Studio v3 forbedringer:** Eftervarmepanelet bruger live-data frem for forældet engangs-fetch, ferietilstand sender kun eftervarme-felter ved ændring (løser 403 for brugere), grafer falder tilbage til anlæggets T2 uden HAC 1, 6-trins indregulering gemmer nu også måletrin 5 og 6, og 1-Wire-rollerne indsugning/afkast vises med korrekte navne under System.
- **Shelly-ventil uden HAC 1 & MKII:** Shelly-ventilen kan nu overtage og styre uden HAC 1 på bussen (og skriver ikke længere til HAC 1 ved stop); MKII opdaterer nu HAC 1-svarstempel, har watchdog/eksklusiv serielport og hærdet Modbus-proxy.
- **Trådsikkerhed, sikkerhed & admin-helper:** Rettet race condition i `weather_snapshot()` og omkring `BalanceCalibration`, ryddet aktiv frostlås når eftervarme slås fra, udeladt frostperioder fra `recovery_mismatch`, tilføjet manglende sikkerhedsnøgler i `API_ADMIN_ONLY_KEYS`, håndhævet scope-tjek i legacy API-nøgle-mode, rettet `/api/live` CSRF-fallback, øget timeout ved opdateringstjek og hærdet admin-helperen (tar-symlink-tjek, sikker cpufreq-læsning og negativ Content-Length).

## 1.14.0-beta.38
- **Samme varmegenvinding overalt:** Grafen under Historik og i genvindingens popup viser nu det samme tal som overblikket, altså hvor meget den friske luft varmes op (indblæsningssiden). Før viste grafen afkastsiden, som lå omkring 90 %. Ældre punkter i grafen er stadig afkastsiden.

## 1.14.0-beta.37
- **Varmegenvindingens median og reference følger den varme, der kommer ind i huset:** "Varmegenvinding 7 dages median", "30 dages reference" og tendensen regnes nu på indblæsningssiden (hvor meget den friske luft varmes op) i stedet for afkastsiden. Afkastsiden blev pustet op af utætheder og en føler i kold luft. De gamle dage starter forfra, så medianen er tom de første timer og tendensen først kan advare efter to uger.
- **Ingen målinger under frostsikring:** Mens anlæggets frostsikring skruer ned for indblæsningen, ser genvindingen bedre ud, end den er. De minutter tæller ikke med.

## 1.14.0-beta.36
- **Frostsikring er ikke et stoppet filter:** Når anlæggets egen frostsikring skruer ned for indblæsningen, bruger blæserne mindre strøm ved samme trin. Det blev læst som et filter, der stoppede til ("Ventilatorernes strøm ved samme gear afviger fra rene filtre"). Filterberegningen holder nu pause, mens frostsikringen kører.

## 1.14.0-beta.35
- **Frostrisiko i veksleren er nu kun info:** Anlægget klarer selv frost i veksleren ved at skrue ned for indblæsningen. Beskeden om, at afkastluften (T4) er nær 0 °C, sendes derfor ikke længere som mail og gør ikke status gul. Den kan stadig ses under Diagnose. Frostfare i eftervarmefladen er uændret en kritisk alarm.

## 1.14.0-beta.34
- **Kalibrér balance (valgfrit):** Styringen kan selv måle, om der er lige meget luft ind og ud gennem veksleren. Når luften ind varmes lige så meget op, som luften ud køles ned, er der lige meget luft begge veje.
  - **Kun når det er koldt nok:** Kortet under Teknik → Blæsertrin & Luftbalance vises kun, når der er mindst 10 grader forskel på luften inde og ude (og forsvinder først igen under 8,5 grader, så det ikke blinker). Ellers vises intet, og API'et afviser start med en dansk forklaring.
  - **Sådan kører den (ca. 1–1½ time):** Normaltrinnet holdes med fast udsugning, og kun indblæsningen flyttes skridt for skridt, til luften ind og ud mødes. Derefter måles lidt på hver side af mødepunktet. Hvert skridt venter, til temperaturerne er faldet til ro. Kortet viser skridt, tid tilbage, luft ind/ud lige nu og en lille graf af punkterne med linje og mødepunkt.
  - **Ingen indstillinger ændres undervejs:** Stop, en ændring af trin eller tilstand (WebUI, Home Assistant, HCP 4), pejs, bypass, frost, Boost, ferie, en manglende føler eller en genstart afbryder, og anlægget kører videre præcis som før. Den starter ikke, hvis pejs eller brændeovn har været i brug de sidste 3 timer, og stopper, hvis føleren ved brændeovnen bliver varmere, hvis afkastet nærmer sig frost, eller hvis indblæsningen bliver for lav for længe.
  - **Rapport med dato:** "Kun justering" (knappen *Ret det* skriver det nye forhold ind og regner alle trin om; *Fortryd* sætter det gamle tilbage), "Mulig fejl" (hvad der blev set, hvad det kan skyldes, mest sandsynligt først, og hvordan man finder ud af det) eller "Intet resultat". Rapporten viser før/efter for normaltrinnet og husets luftbehov, og en tjekliste over tegn på over- og undertryk (fx en yderdør, der er svær at lukke).
  - **Den passer på:** Rapporten advarer, når udsugningskanalen ser ud til at få loftluft ind (så kan veksleren være i balance, mens huset ikke er), og tilbyder ikke *Ret det*, når anlæggets udeluftføler (T1) afviger mere end 1 grad fra husets egen udeføler og der ikke er en 1-Wire-føler i indsugningen. En stor forskel fra installatørens indregulering er ikke i sig selv en fejl (fx efter tætning af anlægget).
  - **Varmetab gennem kabinettet:** Står anlægget på et koldt loft, taber luften inde i det varme gennem kabinettet, og det ligner mere luft ind end ud. Med en 1-Wire-føler med rollen Loft regner kalibreringen tabet fra (ud fra alle skridtene på én gang). Kan tabet og en skæv balance ikke skilles sikkert ad, siger rapporten det og tilbyder ikke *Ret det*. En trykføler mellem inde og ude (kommer senere) er det sikreste mål og går forud for temperaturerne.
  - **Kondens og blæservarme regnes med:** Om vinteren tæller den varme, der frigives, når fugten fra udsugningen bliver til vand i veksleren. Blæsernes varme trækkes fra.
  - **Grænsen på 35 procentpoint:** Kalibreringen må flytte indblæsningen frit. Viser den, at balancen kræver mere end 35 procentpoint mellem udsugning og indblæsning, hæver *Ret det* grænsen til det nødvendige, højst 50.
  - **Valgfri månedlig kørsel** om natten, når det er koldt nok (fra som standard), og *brug resultatet automatisk* kun for "Kun justering" med høj sikkerhed (også fra som standard).
- **Nye 1-Wire-roller "Udeluft ind (før veksleren)" og "Afkast (efter veksleren)":** Når de måler rigtigt, bruges de i stedet for anlæggets T1 og T4 i kalibreringen og i genvindingen på begge sider. Ingen rettelser lægges til.
- Nye felter og handlinger: se [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#balance-calibration-11400-beta34).

## 1.14.0-beta.33
- **Frostlåsen virker nu også på nye anlæg med vandflade:** Frostlåsen virker kun, når eftervarmefladen står som vandflade, men standarden var elflade, og Studio v3 havde intet felt til at vælge det. Et nyt anlæg viste derfor "Frostlås slået til", uden at låsen kunne virke.
  - **Nyt felt "Eftervarmeflade"** øverst i kortet *Frostlås (vandflade)* under Teknik & Styring → Controller & Hardware: *Automatisk*, *Vandflade* eller *Elflade*.
  - **Automatisk finder vandfladen selv:** Er der set en HAC 1, har en 1-Wire-føler rollen vandets fremløb eller retur, eller er en Shelly-ventil sat op, skifter fladen til vand og gemmes. Automatisk går aldrig selv tilbage til el (en føler, der falder ud, må ikke slå frostlåsen fra). Kortet viser, hvad der blev fundet.
  - **Et valg bliver ikke overskrevet:** Har man valgt vand eller el, bliver det stående. Et gemt "vand" fra før bevares som valg. Et gemt "el" var kun standarden og bliver til *Automatisk*.
  - **Ærlig tekst ved elflade:** Står fladen som elflade, vises "Ikke i brug (elflade)" i stedet for en kontakt, der ikke gør noget.
  - Nyt felt `afterheat_coil_choice` (`auto`, `water`, `electric`) i `/api/controller/config` og `/api/controller/state`; `afterheat_coil` er nu den flade, styringen bruger, og tager også `auto`. Nyt felt `hw_water_coil_evidence`. Kun administratorer kan ændre det.
- **Pænere WebUI med liv i tegningen (telefon, iPad og PC):**
  - **Mobilen har hele anlægstegningen igen:** Siden 1.14.0-beta.5 viste en smal skærm kun en forenklet tegning af aggregatet og ingen tegning af eftervarmen, vandkredsen og boligen. Nu vises den rigtige tegning i to udsnit, der passer i bredden: aggregatet (veksler, bypass, filtre, blæsere) og eftervarmen med ventil, vandkreds og bolig. Temperaturerne i tegningen kan trykkes på som før.
  - **Levende tegning:** Blæserne drejer efter de målte omdrejninger, luften flyder med flere lysende partikler i takt med blæserne, varmefladen gløder kraftigere, jo mere ventilen er åben, vandet i kredsen løber hurtigere med ventilen, og den varme luft efter fladen bliver orange.
  - **Nøgletal:** Farvet glød, ikon i felt og en lille måler (blæsere, CO₂ med farve efter niveau, genvinding, ventil eller filter). Tallene glider blødt til nye værdier. Teksten under tallet ombrydes på mobilen i stedet for at blive skåret af.
  - **Bløde overgange:** Sider, faner og kort glider let ind, når de vises.
  - **Grafer:** Tegnes i deres rigtige bredde, så tal og streger er lige store på telefon og PC (før var aksernes tal meget små på mobilen). Bløde farveforløb under kurverne, og linjerne tegnes ind.
  - **Bred skærm:** Teknik & Styring viser kortene i to kolonner fra 1360 punkter, og indholdet må fylde mere på meget store skærme.
  - **Mobil:** Fanerne under Indstillinger, Teknik og System ligger side om side i stedet for under hinanden, tegningen går ud til kortets kanter, og den aktive knap i bundmenuen løfter sig.
  - **Det skårne er tilbage:** Eftervarmens læretekst ved termostaten vises helt (før højst to linjer), og ventilens forklaring vises også på en smal skærm (før skjult).
  - **Lange tekster uden mellemrum** gør ikke længere siden bredere end skærmen (topbjælken, kortenes overskrifter, værdilister).
  - **Ydelse:** Kun lette animationer (CSS-transform/opacity og lidt SVG), ingen sløring bag kortene på mobilen. Alt står stille, når fanen er skjult, og ved "Reducer bevægelse" i telefonens indstillinger. Bundtet er kun ca. 3 kB større (gzip).
- **Kom godt i gang** anbefaler ikke længere automatisk luftbalance (lad den være slået fra, så installatørens balance bruges, som i Første opsætning) og bruger Studio v3's navne på sider og knapper.

## 1.14.0-beta.32
- **Kanalføleren er nu udsugningstemperaturen overalt:** Når føleren i udsugningskanalen måler rigtigt, bruger og sender Pi'en den i stedet for anlæggets egen T3. Det gælder styringen (rumtemperatur til frikøling, natkøling og eftervarme, når der ikke er rum fra Home Assistant, sommerlåsen på eftervarmen og fugten inde), luftbalancen, genvindingen, kanaltabet, diagnosen, historikken, MQTT, API'et og WebUI'et. Udeluften (T1), afkastet (T4) og frostsikringen i eftervarmefladen er som før. T2 før eftervarmen kom i forvejen fra 1-Wire-føleren med rollen T2.
  - **Ingen rettelser:** Hverken kanalføleren eller T3 får lagt noget til. T3-rettelsen bruges ikke længere, og knappen "Brug forslag" er fjernet. Forskellen mellem kanalføleren og T3 vises stadig, kun til oplysning.
  - **Anlæggets egen T3 kan stadig ses:** Den gemmes som rå værdi (`extract_temp_raw`), også i historikken, og vises ved siden af kanalføleren.
  - **Tilbagefald synes:** Svarer kanalføleren ikke, er målingen for gammel, urimelig eller mere end 5 grader fra T3, bruger Pi'en anlæggets egen T3. Det står under Teknik → 1-Wire-følere og i Indeklima, og diagnosen giver en advarsel efter 5 minutter. Når føleren måler igen, venter Pi'en 2 minutter, før den bruges igen, så den ikke skifter frem og tilbage.
  - **Luftbalancen springer ikke:** Målinger lavet med kanalføleren blandes ikke med målinger lavet med T3. De gamle bruges, indtil kanalføleren selv har 8 gode målinger over 2 nætter, så luftbalancen hverken hopper eller bliver usikker ved skiftet.
  - **Eftervarmen (HAC 1) får stadig anlæggets egen T3,** fordi Pi'en læser den værdi tilbage som T3.
- Nye felter: `extract_air_status`, `extract_air_fallback`, `extract_air_source`, `extract_air_from_duct` og `extract_duct_t3_difference_k`; ny alarm `extract_duct_fallback`. Home Assistant skal vise `extract_air_temperature`, når `extract_air_temperature_source` er `onewire_extract_duct` (se [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#the-extract-temperature-1140-beta32)).

## 1.14.0-beta.31
- **Ny føler i udsugningskanalen:** En 1-Wire-føler (DS18B20) kan nu få rollen "Udsugningskanal". Den sidder i udsugningskanalen lige før anlægget og måler den luft, anlægget suger ind, uden den fejl anlæggets egen T3 har. Rollen vælges under Teknik → Controller & Hardware → 1-Wire-følere, hvor alle følere nu kan få deres rolle. Kun én føler kan have rollen.
  - **Bruges i kanaltab og genvinding:** Når føleren måler fornuftigt (ny måling, rimelig værdi og højst 5 grader fra T3), bruges den i stedet for T3 med rettelse, når kanaltabet og genvindingen regnes ud. Kanaltabet er så rummene minus kanalføleren. Måler den ikke, er alt som før.
  - **Ingen rettelse på 1-Wire-følere:** Kanalføleren vises og bruges, som den måler.
  - **Forslag til T3-rettelsen:** Pi'en sammenligner kanalføleren med anlæggets T3 uden rettelse, en gang i minuttet, når anlægget kører roligt (ingen bypass, standby, frostsikring, pejs eller blæserskift i 15 minutter, og begge temperaturer står stille). Efter 2 timers målinger vises midterværdien som forslag. Forslaget bruges ikke af sig selv: tryk "Brug forslag" eller skriv rettelsen selv. Målingerne gemmes over genstart.
  - **Vises i oversigten:** Under Indeklima står kanalføleren, hvad kanaltabet måles med, og T3-rettelsen med forslaget.
- Nye felter: `extract_duct_onewire_temperature`, `extract_duct_onewire_age_seconds`, `extract_duct_onewire_status`, `extract_air_temperature`, `extract_air_temperature_source`, `duct_t3_offset_suggested_k`, `duct_t3_offset_samples`, `duct_t3_offset_samples_needed` og `duct_t3_offset_learning`. Ny handling `{"duct_t3_offset_use_suggestion": true}` (se [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#extract-duct-sensor-1-wire-role-extract_duct)).

## 1.14.0-beta.30
- **Guiden til husets indregulering er færdig:** Tallene er nu målt på et rigtigt HCH 5 MK1 med HCP 4.
  - **Drejeknapperne bag på HCP 4:** To knapper med 16 stillinger hver. Venstre knap er udsugning ("Exhaust / Udblæsning" på mærkaten), højre knap er indblæsning ("Supply / Indblæsning"). Rundt om står 46, 49 … 91 med uret, 46 nederst og 70 øverst. Guiden har nu en tegning af bagsiden, hvor pilene drejer med de tal, man vælger, så man kan sammenligne med sit eget panel.
  - **Vej A (skriv selv):** Vælg tallet, som pilen på hver knap peger på, i to lister. Afstanden mellem trinene er 25, medmindre en HRC 2 har ændret den (den står ikke på HCP 4). De fire trin vises, før man gemmer. Gear-tal fra en rapport kan stadig skrives direkte.
  - **HCP 4 sender tallet plus 1:** Med knapperne på udsugning 85 og indblæsning 73 skrev HCP 4 gear 86 og 74 til anlægget. Det er målt på ét panel, og guiden regner sådan. Trin 3 kan derfor være gear 46 til 92.
  - **Trin 4 som på HCP 4:** Den hurtigste ventilator går på fuld fart, og den anden holder samme forskel som på trin 3. Målt med afstand 30: trin 1 = 14/26, trin 2 = 44/56, trin 3 = 74/86, trin 4 = 88/100 (indblæsning/udsugning). Før gik begge på 100 på trin 4. Det gælder, når indreguleringen gemmes, og også for trin 6, når de 6 trin bygges ud fra den.
  - **Vej B (hent fra HCP 4):** HCP 4 har én knap, der skifter et trin ad gangen, og lamper, der viser trinnet. Guiden siger nu: "Tryk på knappen, til lampen for trin 3 lyser, vent 15 sekunder, og tryk Hent". HCP 4 skifter blødt (10 ad gangen, cirka hvert 30. sekund), så Pi'en tager først tallene, når de har ligget stille i 15 sekunder, og 45 sekunder, hvis det sidste skift var et blødt skridt. Er det for tidligt, siger guiden, hvor længe man skal vente. Trin 1, 2 og 4 kan hentes på samme måde. Afstanden regnes af trin 3 minus trin 2, og et hentet trin 4 bruges, som det er.
- Nye felter i `fan_commissioning`: `bus.stable_seconds`, `bus.previous`, `capture_stable_seconds`, `settle_seconds_left` og `captured.step4`. Ny handling `fan_commissioning_capture: "step4"` og `"input": "knobs"` med `supply_knob`/`extract_knob` i `fan_commissioning_save` (se [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#fan-commissioning)). Vejledningen [docs/hcp4-indregulering.da.md](docs/hcp4-indregulering.da.md) har tegningen, aflæsningen og den målte tabel.

## 1.14.0-beta.29
- **Shelly-ventilens firmware følges:** Pi'en husker, om Shellyen kun tager hele procent (firmware 2.x) eller også tiendedele (1.x), men huskede det, til Pi'en blev genstartet. Rulles Shellyen tilbage til 1.x, eller opdateres den, mens Pi'en kører, blev det aldrig set. Nu læser Pi'en firmwareversionen (`Shelly.GetDeviceInfo`) første gang den når Shellyen, derefter højst en gang i timen og når Shellyen ser ud til at have genstartet. Skifter versionen, glemmes "kun hele procent", og næste åbning prøver tiendedele igen. Afviser Shellyen dem, lærer Pi'en hele procent på ny. Kan versionen ikke læses, er den bare ukendt (ingen fejl). Ny linje i loggen: "Shelly firmware X -> Y; resolution will be re-learnt". Nyt felt `afterheat_shelly_firmware` i `/api/controller/state` (også kompakt) ved siden af `afterheat_shelly_resolution`.
- **Historik passer på mobilen:** Lange ord i ændringsloggen gjorde siden 3 px bredere end en 393 px skærm. Nu ombrydes de.
- **Anlæg uden HAC 1:** Ikke alle HCH 5 har eftervarmens styreboks HAC 1. Uden den er der ingen eftervarmeflade, ingen føler efter fladen, ingen frostføler og ingen ventil, og som regel heller ingen vandfølere (1-Wire) eller Shelly-ventil. Før spurgte Pi'en alligevel efter HAC 1 flere gange i sekundet (med gentagelser, der optog bussen), prøvede at styre eftervarmen, og WebUI'en viste tomme felter og knapper til eftervarme. Nu finder Pi'en selv ud af, hvad anlægget har:
  - Har HAC 1 svaret én gang på installationen, huskes det. Holder den op med at svare i 3 minutter, mens bussen ellers er sund, er det en **fejl**: alt bliver vist som før, og der kommer en ny advarsel, "Eftervarmens styreboks (HAC 1) svarer ikke længere", som også sendes på mail. Intet bliver skjult.
  - Har HAC 1 aldrig svaret i ca. 10 minutter med sund bus, regnes anlægget som uden eftervarme. Det huskes over en genstart. Derefter spørges HAC 1 kun én gang hvert 10. minut (uden gentagelser, og det tæller ikke med i bussens tal), så en HAC 1, der monteres senere, bliver fundet af sig selv.
  - Under **Indstillinger → Anlæggets udstyr** står, hvad Pi'en har fundet, og installatøren kan vælge *Find selv* (standard), *Ja* eller *Nej*. Ved *Nej* spørges HAC 1 aldrig.
  - Uden eftervarme skriver Pi'en intet til HAC 1 (ingen temperaturer, intet setpunkt, ingen T2 til anlægget), og der køres ingen eftervarmestyring, model, Shelly-ventil eller frostlås. Advarslerne om eftervarme og frost i vandfladen kommer ikke. Ventilation, bypass, filter, Smart Auto, frikøling, natkøling og anlæggets egen frostsikring virker som før. Rumtemperaturen tages fra rummene, Home Assistant eller T3, aldrig fra HAC 1.
  - En Shelly-ventil uden HAC 1 styrer stadig eftervarmen, men HAC 1 skrives ikke til. Vandfølere og ventil skjules kun, når de aldrig er sat op.
  - **WebUI:** Uden eftervarme skjules termostaten for eftervarme, linjen om modellens indlæring, ventilmåleren, delen "HAC 1 Eftervarme & Vandkreds" af anlægstegningen, eftervarmen i feltet "Eftervarme & Filter" (der så kun hedder "Filter"), eftervarmens kurver, fanen *Eftervarmens styring* og indstillingerne for eftervarme. Siderne lukker pænt sammen, også på en telefon.
  - Et anlæg med HAC 1, Shelly-ventil og 1-Wire-følere (som det, der er testet på) bliver fundet som det, det er, og intet ændres eller skjules.
- Nye felter i `/api/controller/state` (også kompakt) og `/api/live`: `afterheat_installed`, `hw_hac1`, `hw_afterheat`, `hw_water_sensors`, `hw_afterheat_valve`, deres `*_text`, `hw_profile_text`, `hw_profile_source`, `hac1_ever_seen` og `hac1_absent_confirmed`, og diagnosekoden `hac1_lost` (se [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#hardware-profile)). Vejledning: [Anlæg uden HAC 1](docs/installation.da.md#anlæg-uden-hac-1).
- **Registerliste:** Ny side [docs/REGISTERS.md](docs/REGISTERS.md) samler alle Modbus-registre for HCH5 MK1, HAC1 og HCH5 MKII, hvad de betyder, og om de er bekræftet live, kun sniffet, kun står i koden eller stadig er usikre.

## 1.14.0-beta.28
- **Husets egne tal for ventilatorerne, før HCP 4 kobles fra:** Installatøren indstiller ventilatorerne til huset med to drejeknapper bag dækslet på HCP 4. De bestemmer trin 3 for indblæsning og udsugning hver for sig (gear 46 til 91). Trin 2 og 1 ligger en og to afstande under (25 fra fabrikken, kun en HRC 2 kan ændre den), og trin 4 er fuld fart. Tallene ligger i HCP 4, så uden den kørte Pi'en med fabrikkens tal (gear 64 på begge), som sjældent passer. Nu kommer guiden **Husets indregulering** frem, første gang Dantherm Control åbnes efter installationen, og igen ved hver åbning, indtil tallene er gemt. Der er to veje: **A. Skriv tallene ind selv**, eller **B. Sæt HCP 4 til midlertidigt, mens Pi'en kører**. Ved B henter Pi'en tallene fra HCP 4 over ledningen: tryk på trin 3 på HCP 4 og så på *Hent værdierne* inden for et minut. Trin 2 og 1 kan også hentes, hvis en HRC 2 har ændret afstanden. Guiden viser de fire trin, før de gemmes, og viser live, hvornår HCP 4 styrer, og hvornår Pi'en har taget over igen. Med stik kan HCP 4 sættes i og tages ud, mens anlægget kører. Kun løse ledere i skrueklemmen kræver, at anlægget slukkes. Man kan også beholde de nuværende tal (med en advarsel, hvis det er fabrikkens), eller vælge *Jeg skriver tallene ind senere*, som skjuler guiden resten af browsersessionen. Under **Indstillinger → Indregulering** står, om tallene mangler, og guiden kan åbnes igen. Hvert trin i guiden har en tegning. Tegningen af HCP 4's bagside og aflæsningen af drejeknapperne følger, når et rigtigt panel er fotograferet.
- **6 trin bygges ud fra husets indregulering:** Skifter man fra 4 til 6 trin, bygges de 6 trin nu af de 4 trin for hver ventilator: trin 1 og 2 som før, et nyt trin midt mellem trin 2 og 3, trin 3 (nu trin 4), et nyt trin midt mellem trin 3 og 4, og fuld fart. De 4 punkter beholdes præcist, indblæsningen bliver aldrig højere end udsugningen, og tabellen vises, før man gemmer. Valgte trin flyttes med, så det normale trin 3 bliver trin 4. Man kan i stedet vælge den gemte 6-trins-tabel. Tilbage på 4 trin bruges indreguleringen igen. Gemmer man nye tal i guiden, mens anlægget kører 6 trin, spørger guiden, om de 6 trin også skal bygges om (standard nej). En 6-trins-tabel, der allerede er i brug, ændres ikke af opdateringen.
- **Eksisterende anlæg bliver ikke spurgt:** Har et anlæg allerede andre tal end fabrikkens, eller kører det med 6 trin, regnes tallene som gemt ("de nuværende tal beholdt").
- Ny vejledning med billeder: [docs/hcp4-indregulering.da.md](docs/hcp4-indregulering.da.md).
- Nyt felt `fan_commissioning` i `/api/controller/state` og handlingerne `fan_commissioning_capture` og `fan_commissioning_save` (se [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#fan-commissioning)).

## 1.14.0-beta.27
- **Find ventilens åbningspunkt beholder resultatet, når luften bliver for varm til sidst:** Målingen den 11. december fandt, at vandet begynder at løbe mellem 12 og 13 % (12 %: luften blev ikke varmere, 13 %: 1,8 grader varmere). Bagefter blev luften for varm, og så blev hele målingen kasseret uden forslag. Har et trin allerede tydeligt varmet luften, slutter målingen nu med forslaget i stedet. Forslaget fra den måling (vandet løber fra ca. 12 %, varmestød mellem 11 og 13 %) er sat ind.

## 1.14.0-beta.26
- **Mobilvisningen kunne skubbes fra side til side:** Linjen om eftervarmens indlæring under termostaten stod på én linje uden ombrydning. Når teksten var lang ("Næsten klar: styrer nu i normalt tempo · venter på at kunne tjekke sine gæt"), gjorde den panelet bredere end skærmen i Safari og iPhone-appen (517 px på en 393 px skærm). Nu ombrydes teksten på højst to linjer, og siden passer igen.
- **Find ventilens åbningspunkt kan nu gennemføres om vinteren:** Målingen stoppede efter 6 minutter med "Frostsikring: luften efter fladen blev for kold", fordi luften efter fladen skulle holde sig over frostlåsens 18 °C plus 1 grad. Med lukket ventil falder luften mod luften fra veksleren (ca. 18-19 °C om vinteren), så målingen kunne aldrig blive færdig. Under målingen skal luften nu kun holde sig over 14 °C. Frostføleren på vandet og kravet om en varm flade gælder uændret.

## 1.14.0-beta.25
- **En genstart gør ikke længere en færdiglært model "Usikker":** Lige efter opdateringen til beta.24 den 11. december kl. 06:15 havde eftervarmens model lært i 342 minutter og tilpasset sig 4 gange, men den viste "Usikker: rammer luften inden for 1,5 °C". Grunden var ikke modellen: Efter hver genstart styrede Pi'en de første 5 minutter efter HAC1's føler i stedet for den egne føler efter fladen, fordi den egne føler ikke var nået at blive læst ved første kig. Det blev regnet som en fejl ved føleren, og så venter Pi'en 5 minutter, før den stoler på den igen. HAC1's føler viste ca. 1,2 grader mindre, så luften "faldt" 1,2 grader ved genstarten og "steg" igen 5 minutter senere. Det skete ved alle genstarter siden den 10. december kl. 20:47. Modellens første seks tjek af sig selv efter genstarten ramte netop de to spring. Nu gælder: En egen føler, der bare ikke er læst endnu lige efter start, er ikke en fejl, og den bruges, så snart den svarer. Skifter luften alligevel føler, starter modellen forfra fra den nye måling, og springet tæller ikke som modellens fejl. De første 2 minutter efter en start tjekker modellen ikke sig selv. Modellens tjek fra den sidste time gemmes, så de er med over en genstart. Og en model, der er "Klar", bliver først "Usikker", når mindst 10 tjek siger det. En model, der virkelig rammer forkert, bliver stadig "Usikker" efter ca. 10 minutter.
- **Modellen lærer, hvor meget blæseren betyder, af de gange blæseren skifter fart:** Når ventilen kun lige er åben, er det vandet, der bestemmer varmen. Så bliver luften næsten dobbelt så varm, når der kommer halvt så meget luft igennem. Det sker især, når anlæggets frostsikring holder tilluften nede. Modellen regnede med, at blæseren betød meget lidt. Dens egne tilpasninger fandt et langt større tal (0,63, 0,81 og 0,99 i nat), men det blev afvist, fordi det samlet set næsten ikke gav bedre gæt: Blæseren skifter jo sjældent. Nu prøver modellen tallet for blæseren for sig, på minutterne lige før og efter hvert skift. Det tages i brug, når det tydeligt rammer luften bedre lige dér, og kun et stykke af vejen, når forbedringen er lille. Der skal mindst to skift til. Efter *Lær forfra* starter modellen nu fra et mellemtal.
- **Prøv-af-styringen regner med den luft, der faktisk blæses ind:** Når man prøver styringen af på gemte minutter, bruges nu også den lavere tilluft under anlæggets frostsikring, ligesom den rigtige styring gør siden beta.24.
- **Egen advarsel, når tilluftsblæseren kører forkert:** Siger anlægget frostsikring, men kører tilluften langt langsommere end selv frostsikringen giver, er det blæseren, der er noget galt med. Det giver nu efter 5 minutter sin egen advarsel: "Tilluftsblæseren kører langt langsommere end den skal, og det skyldes ikke anlæggets frostsikring: tjek blæseren". Den kommer med omdrejningerne og sendes på mail som de andre advarsler. Den generelle ventilator-advarsel kommer ikke oveni. Der kommer ingen nye beskeder på telefonen.
- **Mindre støj i loggen:** Linjen om, at eftervarmen skiftede frem og tilbage, kom hvert 5. minut hele natten. Nu skrives den højst én gang i timen, med hvor mange gange det er sket.
- **Find ventilens åbningspunkt holder blæseren stille:** I nat stoppede målingen efter 100 sekunder med "Ventilatoren skiftede hastighed", fordi Smart Auto skiftede fra trin 4 til 3 kl. 06:44. Mens målingen kører, bliver blæseren nu på det trin, den kørte på, da målingen startede, i højst 45 minutter. Det gælder kun den daglige automatik (Smart Auto, egen automatik, nat og tør luft). Det, man selv vælger (manuelt trin, Quick Boost, Køl, ferie, pejs, slukket), frikøling og natkøling går igennem. Det samme gør mere luft, når luften er dårlig (Home Assistant beder om fuld kraft, badeværelset tørres ud, eller fugt eller CO₂ er over grænsen). Skifter trinnet alligevel, stopper målingen som før. Bagefter, eller hvis målingen stoppes, går blæseren tilbage til automatikken. Under målingen står der "Blæseren holdes på trin N under målingen".
- **WebUI:** Ved anlæggets frostsikring står der nu, hvad der udløste den: "anlæggets egen melding" eller "ud fra blæserens omdrejninger". Kører tilluftsblæseren forkert, står det der også. Kan knappen "Find ventilens åbningspunkt" ikke bruges lige nu, står der hvorfor, fx at anlæggets frostsikring skruer ned for tilluften, eller at Shellyen ikke styrer ventilen.
- **Pausen ved genstart er altid kort:** Shelly'en holder sin åbning i højst 3 minutter over en planlagt genstart. Pi'en har intet ur, der går, når den er slukket. Hvis uret efter en genstart står for tidligt, kunne Pi'en tro, at pausen varede meget længere. Nu er den altid højst 3 minutter. Shelly'ens egen tidsgrænse sluttede den i forvejen, så ventilen var aldrig fanget.
- Nye felter: `afterheat_valve_crack_test.blocked_reason`, `fan_hold_level` og `fan_hold_text`, i `afterheat_model.refit_last` også `fan_exp_fit`, `fan_rmse_prior`, `fan_rmse_fitted`, `fan_accepted` og `fan_segments`, og diagnosekoden `supply_fan_fault`.

## 1.14.0-beta.24
- **Anlæggets frostsikring kendes på statuskoden:** Natten til den 11. december stod anlæggets statuskode (register 8) på 5 hele natten, mens anlægget holdt tilluften nede, og den skiftede til 2 kl. 04:08 i samme minut, som tilluften kom op i fart igen. I alle varme målinger fra september og oktober stod den på 2. Statuskoden er nu det første tegn på anlæggets frostsikring. Den slår til og fra med det samme, hvor omdrejningerne først gav besked efter 2-3 minutter (og efter en genstart først efter 3 minutter). Omdrejningerne bruges stadig som reserve, hvis statuskoden mangler eller viser noget, vi ikke har set før. Kører tilluften langt under selv frostsikringens fart, er det stadig en fejl ved ventilatoren og giver en advarsel, uanset hvad statuskoden siger.
- **Ingen varmebølge ved genstart (rettelsen i beta.21 havde et hul):** Da beta.23 blev lagt på den 11. december kl. 00:04, blev Shelly'en som planlagt stående på 11 % under genstarten. Men de første ca. 10 sekunder efter starten lytter Pi'en på bussen, før den tager styringen. I det øjeblik slukkede den Shelly'en, fordi "Pi'en ikke var styring endnu", og så åbnede HAC1 ventilen til sit eget trin 4 (40 %). Luften efter fladen steg fra 22,0 til 25,6 °C. Nu bliver Shelly'en stående på sin åbning, mens Pi'en lytter. Den slukkes kun, hvis et andet panel faktisk styrer anlægget, og frostreglerne slutter stadig pausen med det samme.
- **Eftervarmen regner med den luft, der faktisk blæses ind:** Natten til den 11. december bad Pi'en om 34 % tilluft, men anlæggets frostsikring holdt den på ca. 15 %. Eftervarmens model regnede med 34 %, så hver lille åbning af ventilen varmede luften langt mere, end modellen ventede. Styringen åbnede, luften skød op, styringen lukkede, luften faldt igen, og sådan gik det hvert 5. minut mellem ca. 22 og 26 °C. Mens anlæggets frostsikring holder tilluften nede, får eftervarmen og dens model nu den tilluft, omdrejningerne viser. Det var ikke en utæt ventil: luften faldt hver gang tilbage til ca. 22 °C med ventilen lukket.
- **Find ventilens åbningspunkt virker også om vinteren:** Målingen blev afvist med "Ikke mens frostsikringen er i gang", fordi Pi'ens frostsikring af eftervarmen er slået til hele vinteren, når det er koldt ude. Nu må den køre under frostsikringen, når både luften før fladen og vandsiden er varme, og frostføleren er godt over sin grænse. Målingen åbner aldrig ventilen under den laveste åbning for varmestød. Den stopper med det samme, hvis fladen eller frostføleren bliver kold, eller hvis luften efter fladen kommer tæt på frostgrænsen. Den kører stadig ikke, mens anlæggets egen frostsikring skruer ned for tilluften, for så passer målingen ikke. Det står der nu i klart sprog.
- Nye felter i `/api/controller/state`: `actual_unit_frost_status_flag` (statuskoden alene: sand, falsk eller tom), `actual_unit_frost_by_rpm` (omdrejningerne alene) og `actual_unit_frost_fan_fault`. `actual_unit_frost_source` kan nu også være `status`. Registerlisten er rettet: register 8 er bekræftet (2 = normal drift, 5 = anlæggets frostsikring).

## 1.14.0-beta.23
- **Se hvor langt eftervarmens model er med at lære:** Under *Eftervarme-termostat* på forsiden, lige under knapperne, hvor man skruer op og ned for temperaturen, står der nu én linje om modellen. Mens den lærer, står der fx "Lærer 40 %" med en tynd bjælke under, og at den skruer forsigtigt op imens. Når den er færdig, står der roligt "Klar", og hvor tæt den rammer luften. Er den usikker, står der "Usikker" i gult, og at den lærer videre. Tryk på linjen for at åbne detaljerne under *Teknik & Styring → Eftervarme*, hvor den samme linje og bjælke står ved *Lær forfra*, sammen med hvor mange af de 30 minutters rolig drift den har lært, og hvor længe den har fulgt anlægget siden *Lær forfra*.
- **Sådan regnes procenten:** Modellen er færdig med at lære, når den har lært en halv time i rolig drift og har tjekket sine egne gæt af luften. Shelly-styringen åbner kun halvt så hurtigt imens, men højst den første time efter *Lær forfra*, hvis gættene er gode. Procenten følger det af de to ure, der er længst, og når 100 %, præcis når modellen ikke længere lærer, eller når den halve fart slutter. Indtil da står der højst 99 %. Efter *Lær forfra* starter den igen fra 0.
- Nye felter i `/api/controller/state` (og i eftervarmens visning under `now`): `afterheat_model_state` (`learning`, `uncertain` eller `ready`), `afterheat_model_progress_percent` (0-100), `afterheat_model_learned_minutes`, `afterheat_model_needed_minutes` (30), `afterheat_model_since_relearn_minutes` (tom før første *Lær forfra*), `afterheat_model_prediction_error_k`, `afterheat_model_pace_limited` (sand, mens Shelly-styringen åbner med halv fart), `afterheat_model_text` (linjen på dansk), `afterheat_model_relearn_at` og `afterheat_model_relearn_reason`. De kan bruges til sensorer i Home Assistant.

## 1.14.0-beta.22
- **Anlæggets statuskode gemmes i historikken:** Statuskoden (register 8) viste 5 under frostsikringen i aften mod 2 i alle målinger fra september og oktober. Den gemmes nu hvert minut, og hvert skift skrives i loggen med tilluftens omdrejninger og afkastluftens temperatur. Så kan vi se, om den skifter, når frostsikringen slipper.
- **Anlæggets frostsikring giver ikke længere en ventilator-advarsel:** Den 10. december om aftenen (ude -0,5 °C, afkastluften T4 ca. 1,5-2,4 °C) kørte indblæsningen fast på ca. 885 omdrejninger, uanset om Pi'en bad om 17, 19 eller 29 %. Udsugningen fulgte som normalt. Det er anlæggets egen frostsikring, der holder tilluften nede, så veksleren ikke fryser til. Pi'en kendte den kun, hvis anlægget også satte sit indblæsningstal ned, men det gør dette anlæg ikke: tallet står på det, Pi'en skrev, og kun omdrejningerne falder. Derfor kom advarslen "En ventilators omdrejninger passer ikke til trinnet", og historikken viste ingen frostsikring. Nu ser Pi'en det på omdrejningerne: Når T4 er højst 5 °C, udsugningen kører som den plejer, og indblæsningen i 3 minutter kører mindst 6 % (og 40 omdrejninger) langsommere end normalt ved samme %, regnes det som anlæggets frostsikring. Den slutter, når indblæsningen igen kører som normalt i 2 minutter, eller med det samme, når T4 når 6 °C. Det normale tal regnes ud fra udsugningens lærte omdrejninger (begge ventilatorer følger samme kurve), så frostsikringen ikke kan flytte målestokken.
- **Det vises og gemmes:** Mens frostsikringen er i gang, står der "Anlæggets frostsikring skruer ned for tilluften, så veksleren ikke fryser til. Tilluften kører nu ca. 14 % i stedet for 19 %" under Ventilatorer, og feltet med blæsere viser "Frostsikring skruer ned for tilluften". Historikken gemmer frostsikringen og den omtrentlige % igen, så minutterne tælles i analysen. Indblæsningens omdrejninger tjekkes ikke imens, men udsugningen tjekkes som før.
- **Luftbalancen flytter ikke tilluften på grund af frosten:** Den 10. december hævede luftbalancen tilluften fra 17 til 19 %, fordi den så de lave omdrejninger. Mens frostsikringen er i gang, lærer hverken luftbalancen eller ventilatorkurven af indblæsningen. Omdrejninger, som Pi'en tidligere har lært under frostsikringen (fx 19 % = 772 omdrejninger, normalt ca. 1010), glemmes ved start og læres forfra.
- **Modellen lærer nu rigtigt under korte varmestød (rettelsen i beta.21 virkede ikke live):** Efter *Lær forfra* kl. 22:23 den 10. december havde modellen efter 28 minutter med varmestød mellem 11 og 16 % hvert 20. sekund stadig lært 0 minutter, og den havde ikke prøvet at tilpasse sig én eneste gang. Grunden: Modellen bedømte, om åbningen stod stille, ud fra hvor meget varme den troede, en lille flytning gav. Mellem 10 og 20 % regnede den med, at varmen steg meget brat (fra 0,1 til 8,6 grader), så selv den normale lille svingning i gennemsnittet (0,3-0,6 %) så ud som en ny åbning, og den begyndte at vente forfra igen og igen. Nu bedømmes det på selve åbningen: Den glattes ud over 2 minutter, og først når den har flyttet sig mindst 0,5 % (eller tydeligt mere, end den plejer at svinge), tæller det som en ny åbning. Glider åbningen langsomt, lærer modellen stadig langsommere imens. Med de samme svingninger som live lærte den gamle regel 1-2 minutter på 45 minutter, den nye ca. 37 minutter.
- **En rigtig ændring af åbningen gør ikke modellen blind for sig selv:** Hvor meget åbningen plejer at svinge, måles nu kun på de små svingninger. Før talte selve ændringen med, så grænsen voksede, lige når åbningen flyttede sig 1,5-3,5 %. Ændringen blev så først opdaget ca. 6 minutter senere eller slet ikke, og modellen lærte imens af luften, der stadig var på vej. Nu opdages en ændring på 2,5-3 % inden for ca. 2 minutter, og modellen venter, til fladen har nået at svare. Grænsen er højst 2 %, også når åbningen svinger meget.
- **Modellen kender ventilens sæde:** Ved varmestød mellem 11 og 16 % giver ventilen ingen varme ved 11 % (lukket) og stiger derefter brat op til 16 %. Modellen havde kun punkter for hver 10 % (10, 20, 30 % osv.) og kunne ikke vise det: Når den tilpassede sig, satte den 10 % til ca. 0 grader og 20 % til ca. 14 grader, så HAC1's trin 2 og alle åbninger over 16 % blev alt for varme i modellen. Nu får modellen et ekstra punkt ved varmestødenes øverste åbning: Fra 10 % til "lukket" (11 %) er varmen den samme, derfra stiger den til punktet ved 16 %, og så videre til 20 %. Punktet følger indstillingerne for varmestød (og "lukket", hvis den er sænket). Sænkes "lukket" under 10 % (fx 9-16 %), starter stigningen ved 10 % i stedet for at blive stående ved 11 %. Passer varmestødene ikke inden for ét 10 %-stykke, fjernes punktet, og linjen går igen lige fra 10 til 20 %. Hele trin på HAC1 bruger de samme tal som før, så HAC1 alene virker som før. Shelly-styringen bruger samme linje som modellen. En gemt model fra før virker som før, til varmestødene kører igen.
- **Modellen prøver at tilpasse sig tidligere efter Lær forfra:** Før kom det første forsøg tidligst en time efter *Lær forfra*. Mens modellen lærer ved varmestød (under en halv times lært tid), prøver den nu hvert 10. minut, når den har en halv times målinger. Den nye tilpasning bruges stadig kun, hvis den forudser de nyeste minutter bedre. Kun med HAC1 er alt som før.
- Nye felter i `/api/controller/state`: `actual_unit_frost_source` (`readback`, `rpm` eller tom), `unit_frost_expected_supply_rpm` og `unit_frost_protection_text`. `afterheat_model.seat` viser varmestødenes åbninger og varmen ved den øverste (tom uden varmestød). Diagnosen har `fan_check_note`. Registerlisten er rettet: register 67 sænkes ikke af denne MK1.

## 1.14.0-beta.21
- **Modellen lærer igen, mens Shelly'en giver korte varmestød:** Efter *Lær forfra* kl. 20:52 den 10. december havde modellen efter 37 minutter med varmestød hvert 20. sekund stadig lært 0 minutter og stod fast på "Lærer". Modellen fik den åbning, styringen ønskede, og den flyttede sig en lille smule næsten hvert sekund. Modellen lærer kun af en åbning, der har stået stille et stykke tid, så hver lille flytning fik den til at vente forfra. Nu gælder to ting: Ved korte varmestød (perioden højst halvt så lang, som fladen er om at reagere) lærer modellen af den åbning, ventilen faktisk gav i gennemsnit over den sidste periode, regnet ud fra ventilmotorens vej. Fladen jævner jo selv stødene ud. Gennemsnittet glider jævnt fra sekund til sekund, og når stødene holder op, ender det på den åbning, ventilen står på. Ved længere perioder er alt som før. Små flytninger af åbningen, der højst ændrer luften 0,5 grader, regnes ikke længere som en ny åbning, og efter en lille ændring venter modellen kun, til det meste af ændringen er nået frem. Hele trin på HAC1 virker som før. I testen med samme ventil og varmestød hvert 20. sekund er modellen "Klar" ca. 32 minutter efter *Lær forfra*, og den forventer luften inden for 0,1 grad. Gennemsnittet over en periode svarer til varmen midt i perioden, altså et halvt varmestød tidligere. Modellen gemmer det derfor på det tidspunkt. Ellers ville den lære en ventetid, der er ca. 10 sekunder for kort, og styringens forudsigelse af luften ville komme forkert ud. Når åbningen glider langsomt, uden at det tæller som en ny åbning, lærer modellen langsommere, jo længere den er gledet. Efter en afbrudt måling af åbningspunktet starter gennemsnittet forfra.
- **Halv fart opad slutter senest efter en time:** Mens modellen lærer forfra, åbner Shelly-styringen kun halvt så hurtigt. Det stopper nu, når modellen har lært en halv time, som før, men også senest en time efter *Lær forfra*, hvis modellen forudser luften bedre end 2 grader. Så kan styringen aldrig blive hængende i halv fart.
- **Ingen varmebølge efter genstart af Pi'en:** Da beta.20 blev lagt på den 10. december kl. 21:23, genstartede styringen. Lige før gav Shelly'en korte varmestød mellem 11 og 16 %, og luften efter fladen lå på målet (22,5 °C). Efter genstarten startede styringen forfra fra HAC1's trin (3-4, altså 30-40 %), fordi modellen lige var lært forfra og endnu ikke måtte bruges. Luften efter fladen steg til 30,9 °C på 3 minutter. Nu gælder tre ting: Mens Shelly'en styrer, gemmer Pi'en ventilens åbning hvert halve minut. Starter styringen igen inden for 15 minutter med de samme indstillinger, fortsætter den fra den gemte åbning ("fortsætter efter genstart"). Ellers bruges HAC1's trin aldrig som start. Kan modellen ikke bruges, og har HAC1 ikke styret længe nok til et gennemsnit, starter ventilen lukket (varmestødenes laveste åbning) og åbner derfra i sit normale tempo, hvis luften er for kold ("starter lukket og åbner roligt"). Er luften allerede på eller over målet, starter den også lukket i stedet for fra HAC1's gennemsnit eller en model, der ikke er sikker endnu. Frostsikringen gælder fra første sekund: ved kold flade under frostlåsen er ventilen mindst 10 % åben, og når frostføleren er kølig, mindst 20 %, også når den gemte åbning var lavere. Når HAC1 tager ventilen tilbage, slettes den gemte åbning.
- **Shelly'en holder ventilen under selve genstarten:** Før slukkede Pi'en Shelly'en, når styringen blev stoppet. Så styrede HAC1 ventilen med sit eget trin (30-40 %) i de 1-2 minutter, genstarten tager, og luften kunne nå at blive flere grader for varm, før Pi'en tog over igen. Nu bliver Shelly'en ved et planlagt stop stående på styringens åbning (aldrig mere end den havde), og dens egen sikkerhedstimer sættes til 3 minutter. Den nye styring slukker den ikke ved opstart, men venter på sin første beslutning og fortsætter derfra. Kommer styringen ikke tilbage, slukker timeren Shelly'en, og HAC1 tager over. Frost går altid forud: ved frostlås med kold flade, kold frostføler eller for kold luft slutter holdet med det samme. Det samme sker, hvis eftervarmen er slukket, HAC1 er valgt, eller Pi'en ikke er master. Shelly'en holder ikke ventilen, mens den lige er ved at tage over, under måling af åbningspunktet, eller når frostreglerne har hævet den laveste åbning.
- **Ingen stor startåbning fra en usikker model:** Er modellen lært, men endnu ikke sikker nok, starter Shelly-styringen højst 5 procentpoint over den laveste åbning, når den tager over, og åbner derfra i sit normale tempo. Før kunne den starte direkte på modellens bud, fx 35 %, selvom luften kun lå lidt under målet. HAC1's gennemsnit bruges stadig, når HAC1 selv har styret ventilen de sidste minutter, for der står ventilen allerede.

## 1.14.0-beta.20
- **Popup-vinduer kan lukkes på telefonen:** Titel og luk-knap lå skjult bag telefonens statuslinje øverst. Popup-vinduerne holder nu afstand til statuslinjen og bunden af skærmen.
- **Rigtig forklaring på eftervarmefladen:** Når Shelly'en styrer, står der nu, at Pi'en styrer ventilen med korte varmestød, i stedet for at HAC 1 gør det.
- **Eftervarmen reagerer med det samme, når fjernvarmens fremløb ændrer sig:** Styringen regner allerede med, at varmt vand giver mere varme end koldt (fremløbet målt med egen føler ved fladen). Når fremløbet faldt, fx fra 48 til 40 °C, åbnede ventilen dog kun i det tempo, styringen må flytte luften med, så luften nåede at falde først. Nu flytter ventilen sig inden for ca. et halvt minut til den åbning, der giver samme varme med det nye fremløb, før luften når at blive meget koldere. I testen bliver dykket i luften ca. halvt så stort. Det gælder begge veje: stiger fremløbet, lukker ventilen tilsvarende. Føleren ved fladen tæller kun, mens vandet løber (ventilen over åbningspunktet). Står ventilen lukket, også i pausen mellem to varmestød, står vandet stille i røret og køler af. Så bruges den seneste måling fra løbende vand, ellers ville ventilen jagte sin egen rørtemperatur. Målingen glattes lidt, så én skæv måling højst flytter den 0,8 grader. Skifter kilden (fx fra føleren til fjernvarmeunitten), eller mangler fremløbet, sker der intet pludseligt.
- **Mangler fremløbsføleren et øjeblik, bruges den seneste måling:** Før regnede styringen straks, som om vandet altid var lige varmt, når føleren på fremløbet ikke svarede. Nu bruges den seneste måling i op til 10 minutter. Sender Home Assistant fjernvarmeunittens eget fremløb (se nedenfor), bruges det i stedet, trukket fra det, vandet plejer at miste på vej til fladen (Pi'en lærer det selv, når begge målinger findes, og først efter 10 minutter). Ellers regnes der med luften alene som før.
- **Fjernvarmeunittens fremløb fra Home Assistant (valgfrit):** Med integrationen 0.9.0-beta.26 kan du vælge fjernvarmeunittens målte og ønskede fremløb (fx Wavin Calefa). Vælger du intet, sker der intet nyt. Målingerne bruges kun, hvis de er under 2 minutter gamle. Det ønskede fremløb vises kun. Det bruges ikke til at gætte fremtiden: målingerne her viser, at føleren ved fladen ser ændringen ca. 1 minut efter unitten, så der er ikke meget at vinde, og unittens egen regulering følger ikke altid sit ønske.
- **Returvandet hjælper med at finde ventilens åbningspunkt:** Returvandet bliver varmt få sekunder efter, at vandet begynder at løbe, længe før luften når at reagere. Målingen af åbningspunktet noterer nu for hvert trin, hvor meget varmere returvandet blev. Blev returvandet varmt på samme trin som luften eller et trin før, holdes punktet mellem det sidste trin uden og det første trin med varmt returvand, og sikkerheden sættes et trin op. Står der "Returvandet bekræfter punktet", er de enige. Bliver kun returvandet varmere, vises punktet, men der kommer ikke noget forslag til varmestød.
- **Ventilen lukker ikke helt:** Har ventilen stået helt lukket (på "lukket" under varmestød, ellers mindst 1 % under åbningspunktet) i et kvarter, og er returvandet stadig mindst 6 grader varmere end luften før fladen, mens fremløbet er varmt nok til, at det kan ses, vises "Ventilen lukker ikke helt" med returvandets temperatur. Når frosten holder ventilen åben med vilje, vurderes det ikke. Det er kun en besked. Den eneste automatiske handling er stadig, at "lukket" sænkes 1 %, hvis luften bliver ved med at være for varm.
- **Vandet ved fladen vises:** Under Shelly-ventilen vises nu fremløb og retur ved fladen, hvor mange grader vandet afkøles i fladen, hvilket fremløb styringen regner med og hvorfra, og fjernvarmeunittens fremløb, hvis det sendes.
- **Ingen spærre for korte fald på den egne føler:** Spærren, der holder luften fast i op til 15 sekunder, når den falder mere end 0,3 grader på én gang, blev lavet til HAC1's føler, som laver korte forkerte dyk. Når den egne føler styrer, bruges spærren ikke længere. Med varmestød hvert 20. sekund er et hurtigt fald jo luften, der svarer på ventilen. Med HAC1's føler virker spærren som før.
- **Skarpe varmestød:** Shelly'en gled før langsomt fra én åbning til den næste (dens standard er 3 sekunder fra 0 til 100 %). Nu sendes hver åbning med en kort overgang på et halvt sekund, så korte stød bliver skarpe. Afviser Shelly'en det, sendes åbningen igen uden, og det huskes. Ventilens motor er stadig det langsomste led (ca. 0,3 sekunder pr. %).
- Nye felter i `/api/controller/state`: `afterheat_water_flow_c`, `afterheat_water_return_c`, `afterheat_water_delta_k`, `afterheat_water_used_c`, `afterheat_water_source` (`coil`, `district`, `held` eller tom), `afterheat_heating_supply_c`, `afterheat_heating_supply_wanted_c`, `afterheat_heating_supply_loss_k`, `afterheat_valve_seat_leak` og `afterheat_valve_seat_leak_text`. Hvert trin i `afterheat_valve_crack_test.results` har nu `return_k`. `/api/controller/signals` tager `heating_supply_c` og `heating_supply_wanted_c`.

## 1.14.0-beta.19
- **Varmestødene kan nu være meget kortere:** "Varmestød hvert" kan sættes ned til 20 sekunder (før mindst 60). Så kommer varmen som mange små stød i stedet for få store. Med 120 sekunder kunne et stød skubbe luften efter fladen fra 21 til 26,5 °C, hvorefter den faldt igen i fem minutter. Standarden er stadig 120 sekunder.
- **Korte stød virker også ved korte perioder:** Før blev et stød altid mindst 5 sekunder, og en pause under 10 sekunder blev lavet om til, at ventilen stod åben hele tiden. Ved 20 sekunder betød det, at ventilen stod helt åben, så snart der skulle mere end halvt så meget varme til. Nu bliver de mindste stød og pauser kortere, når perioden er kortere end 2 minutter (ved 20 sekunder: 2 sekunder), og ved 2 minutter og derover er alt som før. Pi'en ser på ventilen ca. hvert andet sekund, så et stød bliver tit lidt længere end beregnet. Den forskel trækkes nu fra næste stød, så varmen passer over tid.
- **Stødene passer til ventilens motor:** Pi'en holder styr på, hvor ventilens motor er, og gør hvert stød så langt, at det giver præcis den varme, der skal til, også mens ventilen åbner og lukker. Ny indstilling *Ventilens motor (sek. pr. %)*, standard 0,3 sekunder pr. %: ventilmotoren bruger ca. 30 sekunder fra lukket til helt åben (målt 10. december: fra 11 til 16 % på ca. 1,5 sekund). 0 betyder, at ventilen flytter sig med det samme, og så virker stødene som før. Ny indstilling *Vandet begynder at løbe ved (%)*, standard 0 = automatisk (1 % over lukket). Når der skal meget varme til, åbner ventilen helt som før. Grænsen ved 29 °C, frostsikringen, sommerspærren og reglen om for varm luft virker som før.
- **Find ventilens åbningspunkt:** Ny knap under Shelly-indstillingerne. Motoren er hurtig, så det vigtige er, ved hvilken åbning vandet begynder at løbe. Ventilen holdes på "lukket", til luften er rolig. Derefter åbner den 1 % ad gangen (fx 12, 13, 14 %) og bliver på hvert trin, til luften efter fladen er faldet til ro, mens den egne føler måler, hvor meget varmere luften er blevet. Fladen svarer sent (først efter ca. et minut, og så stiger luften langsomt), så hvert trin holdes mindst så længe, fladen er om at svare (ca. 3 minutter, før modellen har lært fladen at kende), og højst 6 minutter. Et trin bedømmes kun på luften, efter varmen er nået frem, og den sidste lille stigning, der stadig er på vej, regnes med. Luften måles i forhold til luften før fladen, så det ikke tæller med, hvis udeluften langsomt bliver varmere eller koldere undervejs. Ud fra det viser Pi'en, ved hvilken åbning vandet begynder at løbe, hvor mange grader luften stiger for hver % over det, og et forslag til "lukket" og "åben under varmestød" (åben = den åbning, der giver ca. 3-4 grader ved den nuværende ventilation). Intet ændres af sig selv: tryk *Brug forslaget* og gem. Målingen stopper tidligt med et resultat, når luften er steget 4 grader, eller når den er 2 grader over målet. Den kører kun, når Shellyen styrer ventilen, den egne føler er i brug, det ikke fryser, anlægget kører, og luften ikke er for varm. Den starter ikke og stopper med det samme, hvis sommerlåsen gælder, eller hvis "Åben under varmestød" ligger over den højeste tilladte åbning. Den stopper også, hvis en sikkerhedsregel slår til, luften bliver mere end 2,5 grader for varm, føleren ikke svarer, indstillingerne ændres, ventilationen skifter hastighed, eller den har kørt en halv time. Forslaget til "åben" er aldrig højere end den højeste åbning, der faktisk blev målt. Bagefter fortsætter styringen, hvor den slap. Var luften for varm, eller gjaldt sommerlåsen, åbner den ikke igen til den gamle åbning. Gemmes nye værdier for lukket/åben under varmestød, så et gemt åbnepunkt falder uden for dem, sættes åbnepunktet tilbage til automatisk.
- **Lær forfra:** Ny knap ved *Fælles dynamisk model* under *Eftervarmens styring*. Pi'en glemmer, hvad den har lært om eftervarmefladen, og begynder forfra. Det er til, når målingen af luften er ændret: Modellen blev lært, mens T2 havde en korrektion på +1,5 grader og HAC1's føler efter fladen blev brugt. Nu er korrektionen 0 og den nye hurtige egne føler bruges, så modellen passer ikke længere (forskydning -3 grader, fejl 1,9 grader, "Usikker"). Det, der slettes, er alt, der er lært ud fra lufttemperaturen: modellen, det de valgbare styringer har lært, standardpilotens varme pr. trin og Shelly-styringens sænkede "lukket". Energitallene og HAC1's faste takt bevares, for de har ikke noget med temperaturen at gøre. Mens den lærer forfra, står der "Lærer forfra siden HH:MM", og Shelly-styringen åbner kun halvt så hurtigt som ellers (den lukker lige så hurtigt som før, og frostsikringen er uændret). Styringen fortsætter hele tiden uden hop. Giver Shellyen styringen tilbage til HAC1 (fx fordi der skiftes til HAC1, eller ved en fejl), starter den næste gang den tager over forfra og aldrig fra den gamle åbning.
- **Lærer selv forfra, når målingen ændres:** Pi'en husker, hvad modellen er lært på: korrektionen af T2, hvilken føler efter fladen der er valgt (den egne føler gemmes kun som et kort fingeraftryk), og om HAC1 eller Shellyen styrer ventilen. Ændres en af dem, begynder den selv forfra. Når beta.19 installeres, gemmes det nuværende grundlag uden at slette noget, så første gang trykker du selv *Lær forfra*. Skifter Pi'en kun midlertidigt til HAC1's føler, fordi den egne ikke svarer, begynder den ikke forfra.
- Nye felter i `/api/controller/state`: `afterheat_valve_motor_position_percent`, `afterheat_valve_pulse_on_s`, `afterheat_valve_pulse_crack_percent`, `afterheat_valve_crack_test` samt `relearn_at` og `relearn_reason` i `afterheat_model`. Nye indstillinger: `afterheat_valve_motor_s_per_percent`, `afterheat_valve_crack_percent` og handlingerne `afterheat_valve_crack_test` (`"start"`/`"stop"`) og `afterheat_model_relearn` (`true`), begge kun for administratorer.

## 1.14.0-beta.18
- **Den egne føler efter eftervarmefladen bliver den, der vises overalt:** Når "Luft efter flade måles med" står på *Egen føler (1-wire)*, viser oversigten, tegningen af anlægget, termostaten, *Eftervarmens styring*, inspektøren og graferne nu den egne føler som indblæsningstemperatur. Før viste de altid HAC1's føler, også når styringen brugte den egne. HAC1's føler laver korte forkerte dyk (fx 22,5 → 20,5 °C i én måling), så kurverne blev urolige uden grund.
- **Anlægget og Home Assistant får samme tal:** Pi'en giver nu anlægget (HCH5) den egne følers værdi som indblæsningstemperatur (T2) i stedet for HAC1's. Derfor viser anlæggets T2, MQTT, historikken og Home Assistant det samme.
- **HAC1's føler er kun reserve:** Svarer den egne føler ikke, er den over et minut gammel, eller viser den noget umuligt, bruges HAC1's føler automatisk, både til styring og visning, som hidtil. HAC1's måling gemmes stadig og kan ses som "HAC1 (reserve)" i grafen for indblæsningen.
- Den egne føler måler ca. 1,5 grad mere end HAC1's. Når der skiftes mellem dem, laver kurverne derfor et lille hop.
- Ny kolonne i historikken: `supply_air_temperature` (den viste luft efter fladen). Nye felter i `/api/controller/state`: `actual_supply_air_temperature_source` kan nu være `onewire_after_coil`, `hac1_t2ah` eller `hac1_t2ah_fallback`, og `hac1_t2ah_temperature` er HAC1's egen måling.

## 1.14.0-beta.17
- **Eftervarmen lukker nu hurtigt, når luften bliver alt for varm:** Efter en kold start (fx når anlægget har været slukket, og fladen er kølet af) åbner ventilen hurtigt for at få varmen op. Før lukkede den bagefter kun langsomt igen, så luften efter fladen kunne løbe op til 29 °C, før grænsen stoppede den (set 10/12: 6,5 grader over målet). Nu gælder: Er luften mere end 1 grad over det, styringen sigter efter, lukker ventilen lige så hurtigt, som den åbner, når det er for koldt. Luften skal have været for varm i et halvt minut, så én forkert høj måling ikke lukker ventilen. Derefter stopper de korte varmestød med det samme, og det ekstra, styringen havde lagt til under den kolde start, aftager i løbet af et par minutter. Det fjernes ikke på én gang, for så falder luften for langt under målet bagefter. Tæt på målet, ved frostsikring og ved grænsen på 29-30 °C virker alt som før.

## 1.14.0-beta.16
- **Korrektion T3 udsugning gælder nu alle steder:** Anlæggets føler for udsugningsluften (T3) måler lidt for lavt. Den indstillede korrektion (nu +0,35 °C) lægges nu til T3 alle steder: genvinding, bypass, natkøling, oversigten, tegningen af anlægget, graferne og Home Assistant. Før blev den kun brugt i beregningen af tab i udsugningskanalen. Den målte værdi uden korrektion gemmes stadig som "extract_temp_raw", og HAC1 får stadig den målte værdi, så eftervarmen opfører sig som før.
- Graferne for T3 får et lille hop på ca. 0,35 °C ved opdateringen, fordi de gamle målinger er gemt uden korrektion.

## 1.14.0-beta.15
- Bluetooth-reserven til Shelly-ventilen: opdateringen holder nu Bluetooth-pakken installeret på Pi'en, når reserven er slået til. Styringen bruger Wi-Fi og skifter selv til Bluetooth, hvis Wi-Fi svigter.
- **Anlæg & Luftstrømme fylder nu hele højden:** Panelet er lige så højt som *Styring & Hurtig-tilstande*. Den smalle linje i bunden af tegningen er skiftet ud med store felter for genvinding, blæsere, vandets afkøling, loftrum, elforbrug og bussen, og temperaturerne i tegningen er skrevet større.

## 1.14.0-beta.14
- Eftervarme kan nu stilles i trin på 0,5 °C i web-siden (Shelly styrer efter halve grader; HAC1 bruger stadig hele grader som reserve).
- **Ventilbjælken under termostaten på oversigten:** I *Styring & Hurtig-tilstande* står "Forudseende (MPC)" nu lige under temperaturen mellem − og +, og under termostaten vises ventilen som en bjælke (fx "Ventilen virker som 12,1 % åben" med varmestødet 11-16 % og prikken for lige nu), grøn når Shelly'en styrer, gul når HAC1 har overtaget og blå når HAC1 styrer uden Shelly. Overskriften viser kun, hvem der styrer, og hvor mange watt.

## 1.14.0-beta.13
- **Egen føler efter eftervarmefladen (beta, slået fra):** HAC1's føler efter fladen hakker (korte dyk og spidser på op til 2 grader). Nu kan en ekstra 1-wire-føler (DS18B20) sidde i kanalen 20-30 cm efter fladen. Under *Controller & Hardware → Ventilstyring med Shelly* vælger man føleren (den får rollen "Efter eftervarmeflade") og "Luft efter flade måles med: HAC1 / Egen føler (1-wire)". En ny føler, der ligner luften efter fladen, bliver foreslået, men aldrig valgt af sig selv. Begge målinger vises side om side.
- **HAC1's føler er stadig med som kontrol:** Svarer den egne føler ikke, er dens måling over et minut gammel, viser den noget umuligt, eller er de to følere mere end 3 grader fra hinanden i over 2 minutter, skifter Pi'en selv tilbage til HAC1's føler og skriver hvorfor. Den egne føler bruges igen, når den har været i orden i 5 minutter. Grænsen ved 29-30 °C bruger altid den varmeste af de to målinger, og frostsikringen på luften den koldeste, så en føler aldrig kan skjule for varm eller for kold luft.

## 1.14.0-beta.12
- **Kun Shelly'en vises, når den styrer:** Mens Shelly'en styrer eftervarmeventilen, viser WebUI'en ikke længere HAC1's trin ("Trin 2/10", "HAC1 trin") eller "HAC1 styrer selv". HAC1 regner stadig sit trin ud i baggrunden, men det bruges ikke, og det var let at tro, at HAC1 styrede. Overalt står der nu "Shelly styrer", "Shelly tager over" eller "HAC1 styrer". Når HAC1 styrer, ser alt ud som før.
- **Ny ventilmåler:** Ventilåbningen vises som ét stort tal ("Ventilen er 13,4 % åben") og én bjælke, der går fra 0 til 30 % (står der "af 100 %"), så små åbninger kan ses. Under korte varmestød står der "Ventilen virker som 12,1 % åben", bjælken viser det skraverede område, ventilen skifter imellem (fx 11-16 %), og en prik viser, hvor den står lige nu. En kort tekst forklarer, at det er helt normalt. Måleren findes under *Eftervarmens styring* og *Controller & Hardware → Ventilstyring med Shelly*; oversigten, termostaten og inspektøren viser det samme i kort form.
- **Shelly'en er det normale, HAC1 er reserven:** Når Shelly'en styrer, vises det i en rolig grøn farve. Har HAC1 overtaget, selv om en Shelly er sat op, vises en gul advarsel med grunden, fx "HAC1 har overtaget: Shellyen svarer ikke" og "Shelly'en prøver igen om lidt" eller "Slået fra indtil indstillingerne gemmes igen". Uden Shelly ser HAC1 ud som før (ingen advarsel).
- **Se præcis hvad Shelly'en gør:** Mens Shelly'en styrer, åbner *Eftervarmens styring* og inspektøren af sig selv en udvidet visning med åbning, varmestød (fx 11-16 %), stødets længde, hvor stor en del af tiden den er åben, hvorfor, om relæet trækker og om Shelly'en svarer. Lukker man den, forbliver den lukket, til siden åbnes igen. Oversigten viser en kort linje, fx "Shelly styrer · Varmestød 11-16 % · 27 sek. hver 2 min · Shelly'en svarer".
- **Træk ned for at opdatere:** På telefonen og i hjemmeskærm-appen kan man trække siden ned fra toppen for at hente nye tal med det samme. En lille cirkel viser, hvornår man kan slippe. Almindelig rulning, felter, skuffer og lister med egen rulning virker som før, og computeren mærker ingen forskel.

## 1.14.0-beta.11
- **Korte varmestød ved ventilens lukkepunkt (beta, slået fra):** Eftervarmeventilen sidder fast i sit sæde og har lidt slør. Når der kun skal lidt varme til, kan den derfor ikke stå stille lige over lukkepunktet: den åbnede pludselig, luften steg 2-3 grader, og så lukkede den igen (luften svingede mellem 20,5 og 23,5 °C hvert 10-14. minut). Med den nye indstilling åbner Pi'en i stedet ventilen helt kort (fx 16 %) og lukker den igen (fx 11 %) hvert 2. minut, så længe der skal lidt varme til. Jo mere varme, jo længere varmestød. Varmefladen jævner stødene ud. I simulatoren svinger luften nu kun cirka ±0,3 grader. Skal der mere varme til, styrer Pi'en ventilen som før, så der er lige så meget varme til rådighed, når det er koldt. Frostsikring, loftet på 29-30 °C og sommerspærren virker som før og slår varmestødene fra. Under loftet og sommerspærren må ventilen også lukke længere end til "lukket"-indstillingen.
- **Hellere lidt over end under målet:** Sammen med "Eftervarme: lige over målet" på 0,15 grader ligger luften i gennemsnit cirka 0,15 grader over målet, og den er under målet en sjettedel af tiden mod over halvdelen før (simulator).
- **Små dyk i målingen ignoreres:** Falder lufttemperaturen mere end 0,3 grader på én gang, venter Pi'en op til 15 sekunder, før den tror på det. Luftføleren laver nemlig korte dyk. Under frostlåsen gælder det ikke.
- **Lukker ventilen ikke helt:** Står ventilen på "lukket" i 10 minutter, og er luften stadig tydeligt for varm, lukker Pi'en 1 % mere næste gang (højst 3 %), og det står i begrundelsen.
- **Indstillinger (kun administratorer):** *Controller & Hardware → Ventilstyring med Shelly → Korte varmestød ved lukkepunktet* med lukket (11 %), åben (16 %) og hvor tit (120 sekunder). Nye statusfelter `afterheat_valve_pulse_*`, `afterheat_valve_equivalent_percent` og `afterheat_valve_air_glitches` er beskrevet i [CONTROLLER_API.md](docs/CONTROLLER_API.md).

## 1.14.0-beta.10
- **Shelly med ny firmware:** Shellyen til eftervarmeventilen blev opdateret fra firmware 1.2.99 til 2.2.0, og den tager kun imod hele procent. Pi'en sendte åbningen med én decimal (fx 14,6 %), så Shellyen afviste hver eneste besked, og HAC1 tog ventilen tilbage ("Shellyen svarer ikke" og til sidst "Slået fra til næste gem"). Nu sender Pi'en samme besked igen med det samme i hele procent, når Shellyen siger nej til decimaler, og husker det. Det gælder både over WiFi og Bluetooth.
- **Begge slags firmware virker:** Med firmware 1.x stilles ventilen stadig i 0,1 %. Med 2.x stilles den i hele procent (det nærmeste hele tal og aldrig under 1 %), og den skifter først til en ny hel procent, når styringen ønsker mindst 0,65 % fra den nuværende, så ventilen ikke hopper frem og tilbage mellem to tal.
- **Afvisning er ikke "svarer ikke":** Når Shellyen afviser en besked, har den jo svaret. Det tæller nu som, at den ikke gør som den får besked på, og ikke som en forbindelsesfejl.
- **Kan ses i status:** Det nye statusfelt `afterheat_shelly_resolution` er `0.1` eller `1` (hele procent).

## 1.14.0-beta.9
- **Blødere overtagelse af eftervarmeventilen:** Når Shellyen overtager ventilen fra HAC1, starter den nu ved den åbning, som Pi'ens indlærte model regner ud passer til målet, i stedet for HAC1's trin lige nu. HAC1's trin svinger mellem 0, 10 og 20 % og kan løbe op, når HAC1 ikke selv styrer ventilen (første overtagelse startede ved 40 %, og luften efter fladen steg til 27 °C). Er modellen ikke god nok endnu, bruges HAC1's gennemsnit de sidste 10 minutter, hvor HAC1 selv styrede ventilen efter målet (ikke under Køl, frikøling eller et forsøg), og ellers HAC1's trin som før. Frostsikringens mindste åbning og sommerspærren gælder stadig fra start.
- **Kan ses i status:** Begrundelsen viser, hvor starten kom fra (fx "Overtager fra HAC1 ved 12,4 % (beregnet)"), og det nye statusfelt `afterheat_valve_start_source` er `model`, `hac1_avg` eller `hac1_level`.

## 1.14.0-beta.8
- **Trinløs eftervarmeventil gennem en Shelly (beta, slået fra):** Pi'en kan nu styre eftervarmeventilen direkte og trinløst gennem en Shelly Dimmer 0/1-10V PM Gen3 og et skifterelæ, i stedet for kun HAC1's hele trin. Ventilen stilles i 0,1 %, og Pi'en sørger for, at indblæsningen ikke dykker under målet og aldrig kommer over 30 °C. Den virker kun med Pi-styring af eftervarmen og vælges under *Controller & Hardware → Ventilstyring med Shelly* (`afterheat_actuator`: `hac1` som standard eller `shelly`).
- **HAC1 tager altid over, hvis noget går galt:** Slukker Shellyen, falder relæet, og HAC1 styrer ventilen igen. Det sker, når Shellyen ikke svarer eller ikke gør som den får besked på, når relæet ikke trækker, når målingerne er for gamle, når frostføleren er kold eller luften efter fladen er for kold, når Køl eller frikøling er slået til, når Pi'en ikke er master, og når Pi'en stopper. Går Pi'en ned, slukker Shellyens egen sikkerhedstid den. Mens Shellyen styrer, får HAC1 hele tiden et fornuftigt mål, så den lander blødt, hvis den overtager. Tre fejl inden for 2 timer slår Shellyen fra, til indstillingerne gemmes igen.
- **Relætjek:** Pi'en måler relæspolens strøm i Shellyen. Trækker relæet ikke (under 0,8 W, kan ændres eller slås fra med 0), giver den ventilen tilbage til HAC1.
- **Bluetooth som reserve (valgfrit, slået fra):** Svarer Shellyen ikke over WiFi, kan Pi'en prøve det samme kald over Bluetooth. Kræver Shellyens Bluetooth-adresse og en parring én gang; se [installationsvejledningen](docs/installation.da.md).
- **Ventilen vises præcist:** Ventilåbningen vises med én decimal (fx "14,6 %") i Controller & Hardware, på anlægget og i historikken, og `actual_afterheat_valve_percent` (Home Assistants "Eftervarme ventil") er Shellyens egen åbning, mens den styrer. Nye statusfelter `afterheat_valve_*` og `afterheat_shelly_*` er beskrevet i [CONTROLLER_API.md](docs/CONTROLLER_API.md).
- **Kun administratorer:** Ventilstyringens indstillinger kan kun ændres i WebUI'en eller med en administratornøgle, ikke med Home Assistants styrenøgle.

## 1.14.0-beta.7
- **Klassisk v2 WebUI deaktiveret:** `/classic`, `/classic.html` og `/v2` viderestiller nu til Studio v3 (`/`), knapperne til Klassisk v2 er fjernet fra interface/sidebar, og de gamle `v2-*` bundles samt `classic.html` ryddes automatisk af `update.sh`.
- **Ny README & billeder:** Opdateret `README.md` med friske billeder af Dantherm Control Studio v3 (mørkt/lyst tema, 24t graf-popup, mobil to-korts visning, indstillinger, historik og system) samt fuld funktionsoversigt.

## 1.14.0-beta.6
- **Fuld v2-indstillingsparitet i Dantherm Control Studio v3:** Alle menuer og funktioner fra Klassisk v2 er nu bygget ind i v3 i tre overskuelige, fane-opdelte hovedvisninger med 6-punkts navigation (inkl. 6-knaps mobil-dock):
  - **Indstillinger (`#/settings`):** *Komfort & Luft*, *Rum & Følere* (fuld HA-rumredigering, auto-import fra HA, sensor-pickers), *Indregulering* (4-trins BR18-beregning, måling og PDF/Pi-rapporter) og *Konto, Brugere & E-mail* (egen konto, brugerroller, SMTP-alarmer & testmail).
  - **Teknik & Styring (`#/technique`):** *Eftervarmens styring* (live regulator/algoritme, modelindlæring, 1t/24t/7d sammenligning og 72t/168t trinstørrelsesskala), *Controller & Hardware* (MPC/PID/TPI-regulatorvalg, frostlås, blæsertrin/luftbalance, frikøling/pejs/T2-kalibrering) og *Diagnostik & Alarmer* (aktive alarmer, filtrerbar hændelseslog, systemtest, rapportdownload og rå JSON).
  - **System & Adgang (`#/system`):** *Sundhed & Ugerapport*, *Opdateringer* (kanalskift stable/beta, tjek/installér med live fremdrift og før/efter-sammenligning), *Home Assistant & API* (HA-status, opret/kopiér/slet API-nøgler, Kontrolrum-SSO) og *Pi, Services & Genstart*.

## 1.14.0-beta.5
- **To-korts mobilvisning for anlæg & eftervarme:** På mobil (`<= 720px`) deles det store anlægsdiagram nu automatisk op i to skarpe, letlæselige kort oven over hinanden: (1) zoomet **Dantherm HCH 5 MK1 · Veksler** med store klikbare temperatur-/blæserpiller og (2) **HAC 1 Eftervarme & Vandkreds** med klikbare temperaturfliser for flade, vandkreds, udsugning og bolig samt loftrum/RS485/effekt. Desktop-tværsnittet er uændret.

## 1.14.0-beta.4
- **Mobil-fix for gem-bjælken:** `.save-bar` i Komfort & Teknik løftes nu automatisk fri over mobilens faste bundmenu (`bottom: calc(74px + env(safe-area-inset-bottom))`, `z-index: 55`) med ekstra bundmargin på `.studio-main`, så man altid kan trykke på "Gem ændringer" på mobilen.

## 1.14.0-beta.3
- **Korrekt kryds-/modstrømsveksler og blæserretning i anlægsdiagrammet:** Luftstrømmene krydser nu fysisk skråt igennem veksleren i et rent X (`T1 Udeluft` bund-venstre → `F7` filter → skråt op mod højre til `Indblæs`-blæser → `HAC 1` → `T2AH`, og `T3 Udsugning` bund-højre → `G4` filter → skråt op mod venstre til `Udsug`-blæser → `T4 Afkast`), begge filtre sidder før veksleren, og de to sneglehus-blæsere roterer nu hver sin vej i overensstemmelse med deres udblæsningsstuds.

## 1.14.0-beta.2

Ændret af Antigravity.

- **Meget mere detaljeret HCH 5 + HAC 1-animation i Studio (`v3`):** Dobbeltisoleret kabinet, kondensbakke med dråbe i koldt vejr, to plisserede filtre (F7 indblæsning + G4 udsugning) farvet efter belastningsmætning, 9-pladers modstrømsveksler, bevægeligt bypass-spjæld, sneglehus-blæsere med RPM-skaleret rotation, 1-Wire T2-føler, vandbåren varmeflade med 0–10 V aktuatorbar og vandside-frostføler, Danfoss RLV 15, loftrum, elforbrug/SFP og levende RS485-datapuls.
- **Klikbare temperaturer med 24-timers graf-popup:** Tryk på enhver temperatur eller måling direkte på anlægget (T1, T2, T2AH, T-frost, Fremløb, Retur, ΔT afkøling, T3, T4, Genvinding, Blæsere eller Bolig CO₂/fugt) for at åbne en interaktiv graf-popup med 6 timer / 24 timer / 7 døgn / 30 døgn, nøgletal og hover-markør.

## 1.14.0-beta.1

Ændret af Antigravity.

- **Nyt Dantherm Control Studio-interface (`frontend-v3`) i både mørkt og lyst tema.** Et komplet nybygget, overskueligt og hurtigt hovedinterface med:
  - **Interaktivt HCH 5 + HAC 1-tværsnit:** levende luftstrømme, bevægelig bypass-klap, blæserhjul, eftervarmeflade og 1-Wire-vandkreds – med klikbare zoner, der åbner en slide-over inspektør med live-detaljer og forklaringer.
  - **Direkte styringsdock & rum-ringe:** taktilt valg af Auto og trin 1–6, eftervarme-termostat med frostlås-sikring, hurtig-tilstande (Quick Boost, Pejs, Køl, Bål i haven, Standby, Ferie) samt komfortringe for alle rum.
  - **Synkroniserede historikgrafer & beslutningstidslinje:** fire interaktive kurvepaneler med fælles markør samt tidslinjen *"Hvorfor skiftede anlægget?"* i almindeligt sprog.
  - **Visuel ugeplan & opdelt Komfort / Tekniker-visning:** hverdagens få vigtige valg adskilt fra tekniker- og indreguleringsparametre, med diff-baseret gemmebjælke der kun sender ændrede felter.
  - **Hurtigt `/api/live`-endpoint med ETag (`304 Not Modified`)** for lavere belastning på Raspberry Pi'en.
- **Det tidligere Klassisk v2-interface er fuldt bevaret** og kan altid åbnes direkte fra menuen eller på `/classic` (`/v2`).

## 1.13.0-beta.32

Ændret af Antigravity.

- **Rettet: begge brugerfil-tjek i `update.sh` bruger nu det normaliserede fingeraftryk.** Også tjekket før genstart bruger nu `auth_fingerprint` (uden `last_login`), så opdateringen gennemføres rent med aktivt Kontrolrum-SSO.

## 1.13.0-beta.31

Ændret af Antigravity.

- **Rettet: opdatering rullede tilbage efter soak, når Kontrolrum loggede ind undervejs.** Efter en genstart fornyer Kontrolrum automatisk sin SSO-session inden for de 5 minutters indkøring, hvilket opdaterer `last_login` i `webui-auth.json`. Opdateringsscriptet sammenlignede filens rå SHA-256 og tolkede det nye login-tidsstempel som en ændret brugerfil. Nu verificeres alle konto- og adgangskodefelter uændret, mens `last_login`-tidsstemplet ignoreres.

## 1.13.0-beta.30

Ændret af Antigravity.

- **Tør luft: blid trinvis frigivelse arbejder nu rigtigt sammen med dynamisk fugtbeskyttelse og blød CO₂-grænse.** Når CO₂ passerer frigivelsesgrænsen, løftes ventilationen ét enkelt trin ad gangen pr. CO₂-interval over frigivelsesgrænsen i stedet for at springe direkte til fuldt trin, og trapper roligt ned igen ved fald. Status i WebUI viser det aktuelle trinloft.
- **Filter- og varmegenvindings-tendensvagt.** Beregner filterets faktiske belastningsmætning (0–100 %) ud fra blæserstrøm (med fysisk skalering til nærmeste rene-filter-reference, så små justeringer fra luftbalancen ikke skjuler tilstopning) samt ventilator-omdrejninger ved fast styre-% på anlæg uden effektmåler. Viser desuden løbende tendensstatus og eventuelt fald for varmegenvindingen (7 dage mod 30 dage) i både Klassisk, Glas og Diagnostik.
- **Login fra Kontrolrum (SSO) finpudset.** SSO-kortet viser tilladte Kontrolrum-adresser og advarer tydeligt, hvis nøglen mangler adresse eller brugervalg; den bruger, der opretter første SSO-nøgle, tilvælges automatisk, og opdateringsscriptet tager særskilt backup af SSO-opsætningen.

## 1.13.0-beta.29

Ændret af Claude AI.

- **Rettet: "Eftervarme energi i dag" faldt efter en genstart.** Dagens tal blev kun gemt hvert 10. minut, så en opdatering eller genstart kunne hente et lidt ældre tal frem, og Home Assistant så tælleren falde (fx 1,77 → 1,754 kWh). Nu gemmes tallet også, når Pi'en stopper, så det kun stiger inden for døgnet. Styringen af eftervarme og ventilation er ikke ændret.

## 1.13.0-beta.28

Ændret af Claude AI.

- **Udseendet Glas: hilsenen er fjernet.** Nøgletal og måleren står nu øverst på forsiden, så anlægget kommer højere op på skærmen. Klassisk er ikke ændret.

## 1.13.0-beta.27

Ændret af Claude AI.

- **Udseendet Glas: ny forside.** Hilsen, nøgletal med små kurver, måleren "Anlægget lige nu" og rummene som kort med ringe. Kortene er hvidere og står hver for sig i lyst tema, og sidste ord i overskrifter med flere ord er i kursiv. Menuen er uændret.
- **Udseendet Perle er fjernet igen.** Det er blevet en del af Glas. Har du valgt Perle, får du Glas. Klassisk er ikke ændret.

## 1.13.0-beta.26

Ændret af Claude AI.

- **Nyt valgfrit udseende: Perle.** Lyst og luftigt med en smal, mørkeblå ikonmenu, hilsen, nøgletal med kurver, en mørk måler "Anlægget lige nu" og rummene som kort med ringe. Findes også i mørkt. Vælges under Udseende; Klassisk og Glas er ikke ændret, og Klassisk er stadig standard.
- **Rettet: rummets egen CO₂-grænse vises nu.** "Luften i rummene" viste den fælles grænse, også for rum med deres egen. Selve styringen brugte hele tiden den rigtige.

## 1.13.0-beta.25

Ændret af Claude AI.

- **Udseendet Glas: blødere menu.** Det valgte punkt flyder nu jævnt over i striben langs kanten.
- **Grupperne i menuen er lukkede fra start.** Tryk på en gruppe for at se siderne i den. Menuen husker, hvad der er åbent. Klassisk er ikke ændret.

## 1.13.0-beta.24

Ændret af Claude AI.

- **Udseendet Glas har fået dybde.** Det valgte menupunkt, striben langs kanten og de valgte knapper er hvælvede med lys foroven og skygge under. Knappen til at hente nye data er rund. Klassisk er ikke ændret.

## 1.13.0-beta.23

Ændret af Claude AI.

- **Udseendet Glas er roligere.** Den hvide form i menuen, striben langs kanten og de valgte knapper er nu mørkegrå. I lyst tema er de valgte knapper på selve siderne stadig hvide. Klassisk er ikke ændret.

## 1.13.0-beta.22 — Nyt udseende: Glas

Nyt udseende: **Glas**. Ændret af Claude AI.

### Nyt
- **Hele WebUI'en har fået et nyt udseende, "Glas", som du kan slå til og fra.** Klassisk er stadig standard og ser ud præcis som før. Skift under Udseende (sol/måne-knappen), i "Mere" på telefonen eller under Indstillinger → Brugerflade. Siden skal ikke genindlæses, og andre åbne faneblade følger med.
- Glas har sit eget valg af lyst, mørkt eller som systemet. Går du tilbage til Klassisk, får du din stil, dit tema og din menuplacering igen, som de var.
- **Svævende glasmenu:** den valgte side er en hvid form, der glider med, når du skifter side. Menuen kan foldes sammen til en smal bjælke, og grupperne kan lukkes. Det bliver husket. Siderne, rettighederne og søgningen er de samme som før.
- **Nederst i menuen:** en ring med det aktuelle trin, og om der er advarsler eller en opdatering klar. Knappen øverst i den hvide skinne henter nye data og ændrer intet på anlægget.
- **Telefon:** bundbjælken og "Mere" har samme glasudseende.
- Loginsiden følger det valgte udseende.

### Godt at vide
- Glas henter trin og advarsler til menuen hvert 15. sekund, kun på en computer eller tablet og kun mens siden er fremme.
- Siden til opsætning af login fra Kontrolrum (den enkle side uden menu) har stadig det gamle udseende.
- Se [release notes](docs/releases/1.13.0-beta.22.md).

## 1.13.0-beta.21

Ændret af Claude AI.

## Rettet
- **Fugtstigning i rummene kunne få styringen til at springe en beregning over.** Historikken over luftfugtighed blev skrevet fra Home Assistant-forbindelsen, mens styringen læste den samtidig. Det gav fejlen "deque mutated during iteration" omkring 8 gange i døgnet, og så blev blæserens behov ikke regnet ud den runde. Historikken er nu beskyttet med en lås, og styringen læser en kopi.

## 1.13.0-beta.20 — Eftervarmens MPC: ingen dyk under "Aldrig mere end"

- **Modellen lærer trinene rigtigt:** før troede den, at trin 1 giver ca. 2 grader varme. Live giver trin 1 næsten intet (ca. 0,1 grad). Trin 1 bruges kun et minut ad gangen mellem pust på trin 2, og så fik trin 1 æren for varmen, der stadig var på vej fra trin 2. Nu finder Pi'en varmen fra hvert trin ud fra de sidste timers minutter på én gang. Trin 1 lærer ikke længere af korte besøg. En model, der er gemt fra før, starter forfra på trin 1.
- **Sikkerheden ser selv, hvor hurtigt luften falder:** falder luften så hurtigt, at den kommer under "Aldrig mere end", før mere varme kan nå frem, giver Pi'en varme med det samme, uanset hvad modellen siger. Den regner også med, at det tager et minut mere fra trin 0, fordi trin 1 ikke varmer.
- **"For mange skift" holder ikke længere et nødvendigt skridt op tilbage.** Live 26/11 holdt den trin 0 ved 22,0–22,2 °C, selv om luften faldt ca. 1 grad i minuttet, og luften kom ned på 20,6 °C.
- **HAC1 må ikke selv gå ned fra trin 1 til 0**, når luften falder hurtigt, og Pi'en tager ikke længere et skridt ned, der får luften under "Må gerne gå ned til".
- Simuleret på spolen fra live-målingerne ved 26, 36 og 50 % blæser: luften kommer aldrig under "Aldrig mere end", og der er ingen tid under 21 °C. Spredningen er mindre, men luften ligger lidt varmere i snit (0,1–0,6 grad), og der er lidt flere skift ved lav blæser. Standardstyringen er uændret. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.20.md).

## 1.13.0-beta.19 — Eftervarmens MPC: tættere på målet, og dine egne grænser

- **Tre nye indstillinger** under Indstillinger → Eftervarme → Regulering (kun tekniker og administrator, og kun når en anden styring end Standard er valgt):
  - **"Må gerne gå ned til"** (standard 0,6 grader under målet): så langt ned må luften gerne komme en gang imellem.
  - **"Aldrig mere end"** (standard 1,0 grad under målet): den faste grænse. Ser det ud til, at luften kommer længere ned, giver Pi'en altid mere varme i tide.
  - **"Lige over målet"** (standard 0,3 grader): så meget varmere end målet tæller næsten ikke.
- **MPC'en sigter tættere på målet:** et lille dyk ned til "Må gerne gå ned til" koster næsten intet, mellem de to grænser koster det meget, og under "Aldrig mere end" er det udelukket. Varme over "Lige over målet" koster dobbelt så meget som før, og et skift koster lidt mere, så der ikke kommer flere skift.
- **Sikkerheden ser også selv, hvor hurtigt luften falder:** før gav den kun mere varme, når modellen sagde det. Nu giver den også varme, når luften falder så hurtigt, at den ellers ville komme under "Aldrig mere end", også selv om der lige har været mange skift.
- Simuleret på spolen fra live-målingerne (36 % blæser): middel +1,21 °C over målet (før +1,31), næsten ingen tid under 21 °C (0,2 %), samme antal skift. Ved lav blæser (17 %) er tiden under 21 °C faldet fra 12 % til 5 %. Standardstyringen er uændret. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.19.md).

## 1.13.0-beta.18 — Eftervarmens MPC: roligere end HAC1 og færre kolde dyk

- **Intet ekstra trin oven i et løft på vej:** når luften stadig er under målet − 0,5 °C lige efter et skridt op (varmen er på vej), lægger sikkerheden ikke længere et trin mere ovenpå, så længe trinnet ender over målet. Live 26/11 gav det trin 3 og luft på 26–28,6 °C.
- **Et kort pust må slutte igen:** sikkerheden holder ikke længere trin 2 et minut ekstra, når varmen allerede er på vej og et skridt ned ikke gør dykket dybere. Grænsen "for mange skift" lader også et pust slutte, når modellen viser, at luften bliver for varm.
- **Ned ad trappen i ét stræk:** efter et skridt ned må MPC'en gå videre ned med det samme (2 → 1 → 0, ét trin pr. minut, som HAC1 selv gør). Den korte ventetid holder kun et skridt tilbage op igen.
- **HAC1's egen trappe som mulighed:** MPC'en kan nu også vælge HAC1's mønster (op ét trin ad gangen, blive lidt, ned ét trin ad gangen, blive lidt) og selv vælge, hvornår og hvor længe. Den bruger hele området 0–10; trin 0 kun mens frostlåsen tillader det (luft før fladen og frostføleren begge mindst 12 °C, som før).
- **Varme toppe koster mere:** MPC'en regner luft mere end 2,5 °C over målet som klart dårligt, så den undgår de store pust.
- **MPC-vagt:** hver halve time sammenlignes MPC'ens egne sidste 2 timer med HAC1 alene (spredning 1,27 °C og 24 % af tiden under målet − 0,5 °C). Er MPC'en dårligere, står det tydeligt i loggen. Der skiftes ikke noget automatisk.
- Simuleret på en model af spolen lavet ud fra live-målingerne 26/11 (36 % blæser): spredning 1,01 °C (HAC1 1,27), 1,5 % af tiden under 21,5 °C (HAC1 24 %), 33 skift i timen (HAC1 36), højeste 25,9 °C (HAC1 25,6). Standardstyringen er uændret. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.18.md).

## 1.13.0-beta.17 — Egen CO₂-grænse pr. rum

- **Nyt felt på siden Rum: "CO₂-grænse".** Tomt felt betyder husets grænse (800 ppm) som før. Skriv fx 1200 i køkkenet, så skruer rummet først op ved 1200 ppm. Tilladt er 600–2000 ppm.
- **Kun det rum flytter sig:** trinene ovenover er de samme som for huset (+1 trin over grænsen, +2 trin 200 ppm højere osv.). Andre rum styres som før.
- **Gælder overalt, hvor rummets CO₂ bruges:** Smart Auto, natten og beskyttelsen mod tør luft (også CO₂-hensynet om natten og genstart). Et rum med egen grænse tæller som sin CO₂ minus forskellen til husets grænse; med 1200 i køkkenet slipper fugtbeskyttelsen derfor først ved 1200 ppm (eller 1600 ppm med CO₂-hensynet slået til) i køkkenet.
- **Rummet, hvor anlæggets egen føler sidder** (fx Spisestue), bruger også sin grænse for anlæggets CO₂-måling i Smart Auto, om natten og i fugtbeskyttelsen. Anlæggets egen automatik (Lokal auto) er uændret.
- **Teksterne viser grænsen**, fx "CO2 Køkken 1250 (grænse 1200)". Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.17.md).

## 1.13.0-beta.16 — Dynamisk fugtbeskyttelse

- **Ny, valgfri dynamisk fugtbeskyttelse** (slået fra, til den bliver slået til): under 32 % fugt inde kører anlægget højst trin 2, mellem 32 og 36 % højst trin 3, og over 36 % styres det som normalt. Et trin slutter først 2,5 procentpoint over grænsen. Alle grænser og trin kan ændres.
- **Kun når udeluften faktisk tørrer huset:** fugten regnes om til gram vand pr. m³ inde og ude. Har udeluften lige så meget vand som indeluften (eller mere), begrænses intet. En lille margen (0,5 g/m³) og hysterese (0,3 g/m³) holder den rolig. Dette afløser "koldt ude under 3 °C", mens den dynamiske beskyttelse er slået til, og vinterfunktionen holder pause imens.
- **Sikkerhed først:** høj CO₂, badeværelse der tørres ud, høj fugt i et rum, anlæggets egen fugtstyring og manglende eller gamle målinger (fugt og temperatur inde og ude) slipper begrænsningen med det samme. Den går aldrig under husets mindste ventilation (mindst trin 2).
- **Valgfrit CO₂-hensyn om natten** (slået fra): under 1200 ppm må CO₂ kun løfte ét trin over fugttrinnet; over 1200 ppm vinder CO₂ altid.
- **Tal og historik:** vand i luften inde og ude, fugttab gennem ventilationen, fugt holdt inde og sparet varme (alle skøn), og hvorfor den er til eller fra. Historikken gemmer, hvornår den holdt ventilationen nede, og på hvilket trin; Ugerapporten viser timerne.
- **Alt om fugt og tør luft samlet ét sted:** Indstillinger → "Fugt og tør luft" har nu ét kort med tænd/sluk, trin, udeluft, hvad der altid vinder, avanceret og tallene. De gamle indstillinger virker som før. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.16.md).

## 1.13.0-beta.15 — Siderne passer på telefonen

- **Ventilationstilstand klippes ikke mere af:** på en smal skærm (fx iPhone) stod den tredje knap, "Manuel", delvist uden for kortet "Drift og styring". Valgknapperne kan nu blive smallere, og teksten på dem fylder flere linjer, så alle tre er helt synlige. På computer ser de ud som før.
- **Før og efter opdatering (Ugerapport):** valget af opdatering stak ud over kanten på en smal skærm. Det fylder nu højst bredden af kortet.
- Alle sider er gennemgået på 320, 375 og 587 px bredde (Chrome og Safari-motoren), også med knapper og faner åbnet, uden at siden kan flyttes sidelæns. Ingen tekster eller funktioner er ændret. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.15.md).

## 1.13.0-beta.14 — Eftervarmens MPC skifter roligere

- **Ingen skift frem og tilbage hvert minut:** MPC'en bliver nu mindst 2 minutter på det nederste trin, før den går op igen, og den planlægger skiftene som en rolig takt (et kort pust på trin 2, så flere minutter på trin 1). Før kunne den kun planlægge et pust "nu", så den pustede for tidligt, mens luften stadig var varm.
- **HAC1's egne trin:** setpunktet, der skal holde trinnet, vælges nu ud fra modellens bud på luften ved HAC1's næste tick, og den fejl, buddet plejer at have, læres. Hvor intet helt setpunkt holder sikkert, vælges det trin, der gør mindst skade. Et trin, HAC1 tager af sig selv, tæller ikke som MPC'ens eget, og sikkerhedens ping-pong-vagt tvinger ikke længere selv et skift igennem.
- **Bedre model:** varmen fra et trin afhænger kun lidt af blæseren (målt 26, 36 og 50 %), ikke omvendt proportionalt. Genberegningen kan også lære det, og en lille, men reel forbedring flytter nu modellen en tredjedel af vejen (før blev den forkastet). Sikkerhedsmargen over gulvet er det halve af modellens fejl, højst 0,3 °C.
- Standardstyringen er uændret. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.14.md).

## 1.13.0-beta.13 — Driftssikkerhed, alarmer, brugerflade og udbygninger

- **Driftssikkerhed (fase 2):** eftervarme og pejs sættes tilbage hver gang tjenesten stopper, også i styringstilstand og ved vagthundens genstart (HCP4 som master vinder stadig). Ny vagthund på RS485-løkken (90 s), gamle styrekommandoer udføres ikke for sent, og blæsere og bypass skrives igen, hvis anlægget mister dem. Loggen har rigtige alvorsgrader, frostlåsens tider følger ikke uret, HA's nøgle kan ikke ændre sikkerhedsindstillinger, login og WebUI er bedre beskyttet, og opdateringer ruller rigtigt tilbage, venter mens det fryser og tjekker SHA256SUMS. Ny indstilling (slået fra): trin 6 slutter efter 4 timer.
- **Alarmer og data (fase 3):** "Korrektion T2" går fra 0,4 til 1,5 (kun løft, kWh og diagnostik, aldrig eftervarmens styring). Nye alarmer for frost i vandfladen, kold vandflade, manglende rummålere, tilbagefald og hyppige trinskift i eftervarmen, ventilatorer og trin der ikke følger, stillestående målere og Pi'ens disk, spænding og ur. Alarmer svinger ikke frem og tilbage, og mails gentages ikke. Nye historikkolonner, urimelige temperaturer gemmes ikke, og ugerapporten får blokken "Komfort".
- **Brugerfladen (fase 5):** almindelige sætninger i "Hvad bestemmer blæseren", "Hvorfor skiftede blæseren?" i Historik, "Luften i rummene" under Rum, ingen sommertidsfejl i graferne, færre opslag hos GitHub, og "Ingen kontakt til anlægget" når forbindelsen er tabt.
- **Udbygninger (fase 6), slået fra som standard:** koldere indblæsning under ferie, ingen eftervarme under frikøling, og tør luft skruer kun op ét trin ad gangen. Anlæggets egen frostsikring gemmes i historikken (`unit_frost_protection`). Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.13.md).

## 1.13.0-beta.12 — Luftstyringen gør det rigtige

- **PM2.5:** stemmer kun over grænsen (ren luft holder ikke længere trin 4), kan altid hæve mindst ét trin over normaltrinnet, og der skrues ikke op, når udeluften har mere fint støv end rummet.
- **Pejs:** brændeovnens og udsugningens rum findes igen via rumtypen, og siden siger tydeligt, når rummet mangler. Gatewayens 15-minutters-timer slutter ikke controllerens pejs, og en genstart efterlader ikke anlægget i pejsemønster. Ny indstilling (slået fra): stop pejsen ved for kold indblæsning.
- **Natsænkning** virker, når luften er god (CO₂ 701–800 ppm sprang den over).
- **Ro på blæseren:** rigtig hysterese i Smart Autos trin, ned i trin kun efter vedvarende lavere behov, korte HA-huller skifter ikke blæseren, og lokal reserve arver ikke Smart Autos trin i timevis. Ny indstilling (0 = fra): vent før ét trin op.
- **Badeværelse:** udtørringen låses ikke ude efter maksimal tid, CO₂ slår ikke natlig udtørring ud, og ny indstilling (0 = fra) så en fugtstigning i tør luft ikke skruer op.
- **Rum:** friskhed pr. måling (CO₂ 30 min, PM2.5 op til 12 t), prioritet giver kun ekstra trin ved behov, og begrundelserne er rigtige.
- **Indstillinger:** gem sender kun ændrede felter og overskriver ikke ændringer fra HA eller Oversigten. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.12.md).

## 1.13.0-beta.11 — Eftervarmens model og ydelse som data til Home Assistant

- **Nyt, kompakt datablok `afterheat_ha`** i controllerens tilstand (`/api/controller/state`, læsenøglen kan hente den): hvilken styring der kører, om modellen stadig lærer, hvor meget varme hvert trin giver, hvor hurtigt luften reagerer op og ned, forsinkelsen, rettelsen, hvad luften forventes at være om 1 og 10 minutter og den laveste forventede luft, forudsigelsesfejlen, seneste genberegning, varmen fra fladen i kW og i dag i kWh, PID-udgang og -afvigelse samt ydelsen for seneste time og døgn (middelafvigelse, laveste luft, tid under bunden, skift pr. time). Det er kun aflæsning: styringen er uændret.
- Varmen i kW regnes af luftmængden, der allerede beregnes, og temperaturstigningen over fladen. Kendes luftmængden ikke, vises ingenting. kWh i dag gemmes sammen med det lærte og nulstilles ved midnat.
- **WebUI:** siden "Eftervarmens styring" viser nu også varmen fra varmefladen lige nu (kW) og i dag (kWh). Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.11.md).

## 1.13.0-beta.10 — Vælg eftervarmens styring og sammenlign dem

- **Seks styringer at vælge imellem:** Under Indstillinger → Regulering kan Pi-styringen nu bruge *Standard (Pi-pilot)* (som i dag, standardvalget), *Forudseende (MPC)*, *Forudseende enkel*, *Klassisk regulator (PID)*, *Tidsdeling (TPI)* eller *Varmeeffekt*. De er bygget efter styringerne i Better Thermostat og tilpasset vandfladen. Uden ændret indstilling kører alt præcis som i beta.9.
- **Fælles sikkerhed:** Ingen styring kan gå uden om frostsikringen, den bløde bund (luften må ikke på vej under målet − 0,5 °C), pingpong-stoppet, grænsen for skift og grænserne for trin. Fejler en styring, tager standardstyringen over.
- **Klar til 0–10 V-ventil:** Styringerne vælger "hvor meget varme", og en særskilt del sørger for at få ventilen derhen: i dag via HAC1's setpunkt, senere direkte 0–100 %.
- **Ny side "Eftervarmens styring":** viser beslutningen lige nu (og hvad MPC venter de næste 12 minutter), resultater pr. styring for seneste time, døgn og uge, hvad modellen har lært, og historik med markering af, hvornår sikkerheden greb ind.
- Historikken gemmer pr. minut hvilken styring der styrede, hvad den ønskede, og om sikkerheden greb ind. Ugerapporten og sammenligningen kan filtrere pr. styring. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.10.md).

## 1.13.0-beta.9 — Eftervarme uden kolde dyk og uden trin-pingpong

- **Ingen kolde dyk:** Når Pi'en skifter mellem to trin, går den nu et trin op, før den faldende luft kommer mere end 0,5 °C under målet. Pi'en lærer selv, hvor langt luften falder efter et skift op ved hver blæserhastighed. Luften ligger derfor lidt over målet i snit frem for at dykke.
- **Stop for trin-pingpong:** Når HAC1 og Pi'en skifter trin frem og tilbage hvert minut, holder Pi'en trinnet på den rigtige side et par minutter. Et skift, som HAC1 selv tager lige før tid, tæller som Pi'ens skift og bliver ikke rettet tilbage.
- **Rettet fejl:** Det øverste trin kunne blive holdt i en halv time ved +4 °C, fordi Pi'ens egne tilbagerettelser nulstillede ventetiden. Ventetiden regnes nu fra det sidste rigtige skift.
- **Rettet fejl:** "Controller write failed: deque mutated during iteration" kunne springe et styringsminut over, når WebUI eller HA hentede data samtidig.
- Diagnostik får `afterheat_unasked_step`, `afterheat_unasked_steps_hour` og `afterheat_pingpong_guard`. Ingen nye indstillinger; setpunkter og frostsikring er uændrede. Ændret af Claude AI.
- Se [release notes](docs/releases/1.13.0-beta.9.md).

## 1.13.0-beta.8 — Mobil topbjælke og opdateringsbadge

- På telefoner viger vejrvisningen, når en opdatering er klar eller installeres. Opdateringsknappen får en kort tekst, så søgning, HA-status og konto bliver inden for skærmen uden at overlappe sidetitlen.
- Den røde opdateringsbadge på **Mere** er nu forankret ved ikonet og bliver inden for bundbjælken.
- Desktopvisning og regulering er bevaret. Se [release notes](docs/releases/1.13.0-beta.8.md).

## 1.13.0-beta.7

- Sammenlign reguleringskvalitet før og efter opdateringer fra Ugerapporten med valg af driftstilstand, periode, datadækning og vejrforhold.
- Registrér versionsskift og genfind tidligere installationer fra updater-backups med afgrænset køretid.
- Bevar eksisterende eftervarmestyring og indstillinger; alt nyt er læsning og visning.

Se [release notes](docs/releases/1.13.0-beta.7.md).

## 1.13.0-beta.6 — Pull to refresh keeps edits made while it waits

- **Pull to refresh:** the page now decides whether to keep its draft when the answer arrives, not when the pull starts. An edit made while the refresh waited for the Pi is kept (Rooms, Week plan, Settings, Balancing). `PullRefreshContext.keepDraft` is now a function asked at apply time.
- Release notes: [1.13.0-beta.6](docs/releases/1.13.0-beta.6.md).

## 1.13.0-beta.5 — Review fixes: history resume, missing HA sensors, drafts on pull to refresh, weekly mode filter

- **History resumes by itself:** a failed write to the minute history (`HistoryStore`) no longer switches it off until restart. Recording pauses and is retried with backoff (1 min doubling to 30 min, as the room recording); only the first failure and the recovery are logged, a deleted database file gets its table back, and a failed read never pauses recording. Stored minutes stay readable while paused. Status in `history_recording` (controller state) and `recording` (`/history.json`); Diagnostik shows "Historik (minutdata)" and the History page says when recording is paused.
- **Weekly report data basis:** `/api/health/weekly` returns `data_basis` (`ok`, `paused`, `unreadable`, `missing`, with `gaps_known`). The page shows "Historikken optager ikke – tallene mangler data" (or the matching text) and "Mangler data" for gaps instead of 0 gaps.
- **Selected HA sensor without data:** the room message may carry a per-room `missing_sensors` list (`temperature`, `humidity`, `co2`, `pm25`; HA integration 0.9.0-beta.15). It is validated (list of known kinds, `pm2_5` accepted, at most 8 items read, a kind with a value is not missing) and kept apart from the room values the control reads. Rooms set up on the page Rum with selected sensors that HA left out entirely (HA sends no room whose selected sensors all lack data) count as missing too; rooms switched off or excluded do not, and a room without selected sensors stays neutral. `ha_rooms` gets `missing_count`, `missing_rooms_count` and `missing`; a missing sensor is never fresh: state `missing` when it is the only problem, otherwise `mixed`. Counted only while HA is connected. The WebUI shows e.g. "4 friske · 1 mangler" in Diagnostik, Home Assistant and the weekly report; older integrations without the field read as none missing.
- **Pull to refresh keeps drafts:** a page with unsaved changes reports `dirty` to the pull-refresh hook, which then asks it to refresh only what is not the draft and shows "Ugemte ændringer er bevaret". Applied to Rum, Ugeplan (week plan and holiday form), Indstillinger (unsaved fields kept, the rest refreshed) and Indregulering.
- **Weekly report lists:** recent command errors and watchdog restarts are the ten newest, newest first.
- **Gaps over midnight:** a gap between samples, and the open gap up to now, is split over the days it spans (23:50–00:20 = 10 + 20 min). The weekly total is unchanged.
- **Operating-mode filter in the weekly report:** "Vurder driftstilstand" (as on History, from the recorded `afterheat_context`) filters the afterheat precision (spread, min/max, in band, over/undershoot, afterheat level changes); default "Alle driftstilstande". Samples, gaps, fan changes, stale minutes and alarms are never filtered. `GET /api/health/weekly?context=0..8|unknown|all` (400 for another value); the report returns `context` and `total.context_minutes`.
- No change to the control, settings, the afterheat regulation, Modbus writes or HA entity IDs.
- Release notes: [1.13.0-beta.5](docs/releases/1.13.0-beta.5.md).

## 1.13.0-beta.4 — Honest HA-room freshness status

- **HA-room status:** `data_health.sensors.ha_rooms` no longer says fresh just because HA sent something recently. The combined status is built from `smart_room_quality` (per measurement) and keeps the connection separate: `connection_online` (= `smart_inputs_online`), `state` (`fresh`, `mixed`, `stale`, `unknown`, `offline`, `no_rooms`, `no_measurements`), `fresh_count`, `stale_count`, `unknown_age_count`, `used_count`, `measurements` and `rooms`. `fresh` is `true` only when every measurement is fresh, `false` for old measurements or no connection, and `null` for unknown age or no rooms/measurements. Missing optional sensors (a room without CO2) are not counted; rooms disabled in HA are left out. `available` and `value` keep their meaning for older clients.
- **WebUI:** Diagnostik and Home Assistant show the counts in Danish (e.g. "5 friske · 1 for gammel · 2 ukendt alder"); the Home Assistant page's "Smart inputs" pill now says "Modtages"/"Mangler" (connection) instead of "Friske". The weekly report names "HA-rum" under "For gamle lige nu" and repeats the counts (`stale.ha_rooms`).
- No change to the HA protocol, the per-measurement filtering (clients without age metadata still count) or the afterheat control; this is status display only.
- Release notes: [1.13.0-beta.4](docs/releases/1.13.0-beta.4.md).

## 1.13.0-beta.3 — Mobile layout, safe areas and pull to refresh

- **Mobile layout:** no page is wider than the screen at 360–430 px. The page grid uses `minmax(0, 1fr)`, so a wide table (afterheat scale, weekly report) scrolls inside its own frame instead of stretching the whole page; the History period tabs, KPI tiles and cards fit. The top bar keeps its buttons on screen: the page title is shortened with "…", the weather chip shows only the temperature on a phone (and drops "T1" below 380 px), the HA chip only its dot and name. The "Mere" tab label lines up with the other tabs.
- **Safe areas:** the top bar extends behind the status bar/notch (`env(safe-area-inset-top)`), left/right insets apply in landscape (also to the side menu), and the bottom inset is kept. `html` gets the theme background. The status-bar colour (`theme-color`) follows the active theme instead of a fixed light colour, and the theme is applied before the first paint. Home-screen app meta tags added (`apple-mobile-web-app-capable`, `mobile-web-app-capable`, status bar `black-translucent`). Desktop is unchanged.
- **Pull to refresh:** on a touch screen, pulling down at the top of a page shows "Træk for at opdatere" / "Slip for at opdatere" / "Opdaterer…" and refetches the page's data after about 70 px (pages without a refetch reload). It also works as a home-screen app. It does not start on charts, tables or other scroll areas, fields, sliders, dialogs or the menu, or when the page is not at the top. Chrome's own pull to refresh is turned off with `overscroll-behavior-y`.
- **Review fixes on beta.2:** the watchdog arms its hard exit before writing the restart log (a hung disk can no longer keep the process alive); a T1 missing from start raises the stale-sensor alarm after 10 min; the weekly report counts a gap still open up to now (`open_gap_minutes`, `last_sample_age_minutes`) and never shows a negative overshoot/undershoot; room recording recreates its table when the database file was deleted.
- Release notes: [1.13.0-beta.3](docs/releases/1.13.0-beta.3.md).

## 1.13.0-beta.2 — Afterheat scale, afterheat replay, weekly health report

- **History:** new view-only afterheat scale: air after the coil, lift, step size (K per HAC1 level), return and flow water per level 0–10 (0–100 % valve) and supply fan level, from minutes held at least 3 min on the same level and fan. The 1-Wire T2 (before the coil) is now recorded in the history (`afterheat_before_temperature`); older minutes fall back to a T1/T3/T4 estimate. The measured RLV scale from November 2026 is shown as reference. `GET /api/afterheat/scale`.
- **Replay:** new `afterheat` mode replays the Pi afterheat control (fresh `AfterheatPilot` objects, HAC1 tick model, frost lock minimum level 1) on up to 12 h of stored minutes with a target offset, comfort band and minimum dwell, and compares level changes and deviation with the current settings and the recorded run. The coil is the recorded air plus the effect of the simulated levels (heat per level from the live pilot's learned model, else the history, else the prior). Same login/CSRF/configure checks and single-replay lock (429); the replay's pilot log lines are suppressed per thread. No config or hardware is touched.
- **Weekly health report:** new page Teknik og drift → Ugerapport and `GET /api/health/weekly` (diagnostics): supply-air spread/min/max vs target, afterheat level changes per hour and max per hour, fan changes, history gaps, command-failure alarms, pending commands, watchdog restarts and stale-measurement minutes, per day and for the week. Watchdog restarts are kept 8 days instead of 24 h.
- **Room recording resumes:** a failed write (or a failed start) of the optional room observation database pauses recording and retries with backoff (1 min doubling to 30 min) instead of stopping until restart. Only the first failure and the recovery are logged. Diagnostics shows the state (recording, paused with next retry, resumed).
- Release notes: [1.13.0-beta.2](docs/releases/1.13.0-beta.2.md).

## 1.13.0-beta.1 — First public beta

- Publish the validated RC1–RC3 changes on the existing beta channel. The updater and installers recognize `beta.N` tags. The compiled frontend is unchanged from RC3.
- Fixes after review (A–J): the frost lock cannot release while outdoor T1 is unknown (no attic value); a watchdog exit arms a 20 s hard exit and the afterheat restore takes the engine lock with a timeout; the stale local sensor alarm only covers sensors seen since start (no permanent alarm without a CO2 sensor); watchdog restarts are recorded and three within 30 min raise a critical alarm; the startup watchdog uses a monotonic start time with a 300 s first-cycle grace; `update.sh` polls up to 60 s for a healthy controller; an already scheduled retry is capped (60 s under frost, 300 s otherwise); pending command failures are cleared when the Pi releases master and the alarm only applies while writes are allowed; one replay at a time (HTTP 429) with a yield every 50 points; a CO2 offset change re-publishes only a fresh reading and keeps its sample time.
- Complete cumulative release notes, update requirements, validation and known issues: [1.13.0-beta.1](docs/releases/1.13.0-beta.1.md).

## 1.13.0-rc.3 — Room measurement ages and Smart Auto demand replay

Complete notes, including the RC1/RC2 changes since 1.12.3: [1.13.0-rc.3 release notes](docs/releases/1.13.0-rc.3.md).

- Check the age of each HA temperature, humidity, CO2 and PM2.5 measurement independently of HA's transport heartbeat. Measurements older than three hours are excluded; newer age-aware clients also exclude unknown ages. Older clients remain compatible and show an explicit unknown-age badge. Requires HA integration 0.9.0-beta.13 for all four ages.
- Show rejected/unknown measurements on the Rooms page. A stale RH reading cannot leave a rise-based ventilation boost active through its previous history.
- Record raw room observations once a minute on the dashboard history thread in an optional, bounded three-day database. Recording failure cannot stop the regulator. Replay up to 24 hours of Smart Auto demand with proposed thresholds and room priorities, bathroom drying, PM2.5 and hold times. Neither live settings nor hardware are changed.
- Label afterheat history as normal operation, frost protection, startup, boost, cooling, recent fan changes, temporary override or external master. Filter the existing performance analysis by those labels; mixed/old buckets stay unknown rather than inventing an averaged state.
- The existing HAC1 manipulation, afterheat pilot, setpoint/timing rules, master arbitration and frost protection are unchanged. No direct 0–10 V output is added. Replay does not predict thermal response or reconstruct schedules/night/winter/dry-air overlays. See [measurement quality and replay](docs/control-quality.da.md).

## 1.13.0-rc.2 — Controller recovery, measurement quality and analysis

- Recover the controller loop after cycle errors, expose a monotonic success heartbeat, and restart the gateway if the regulator dies or cannot complete a cycle for 120 seconds. Update health checks now require a working regulator.
- Stamp local temperature, humidity and CO2 samples individually, including unchanged samples; expire them after 45 seconds. Explicit missing/invalid engine measurements clear old values. Temperature/control diagnostics share the same freshness rules.
- Continue failed hardware commands with exponential backoff capped at five minutes (the frost retry cap remains shorter). Pending failures remain visible even when another command succeeds, and raise an alarm after 60 seconds.
- Bound history to exactly 720 points even when a range includes two partial edge buckets; verified against the live 24-hour replay.
- History now records humidity with per-measurement quality markers while retaining older history. The History page analyses observed afterheat target error, time in band, excursions, valve changes and settling after target changes.
- Diagnostics shows regulator health, pending commands and sensor freshness. Its isolated Local Auto replay compares CO2/RH thresholds against up to 24 hours of history without applying settings or calling hardware. It does not reconstruct Smart Auto, schedules, winter overlays or thermal response; missing RH history is reported explicitly.
- Replay inputs retain their DOM nodes, focus and unsaved edits during live polling. No Home Assistant dashboard or custom card was changed.

## 1.12.3

- **Afterheat Pi control:** level 0 is never part of the turns between two levels. HAC1 going below the pair while the
  air is colder than the band ends the turns at once, so the Pi steps up (it held level 0 for 15 min at 19.6 °C with
  the target 22 °C, waiting for a summed error capped at 4× the switch threshold; the cap is now 1.5×).
- **Natkøling efter vejrudsigt** is off by default; switch it on in the WebUI when the cooling season comes.

## 1.12.2 – Tilstedeværelse fjernet

- **Tilstedeværelse removed:** the ventilation after occupancy from 1.12.0 is gone again (the settings page Ventilation →
  Tilstedeværelse, the presence picker and the presence chip on the page Rum, the lines on Oversigt and Teknik, and the
  Pi's occupancy rules, hold times and home/away). Old settings (presence_*), a stored presence sensor per room and
  presence or home/away still sent by an older HA integration are ignored silently; nothing is refused.
- Kept from 1.12.0: Mål fra rummene (with dead band and duct offset), Natkøling efter vejrudsigt (forecast highs from
  HA and the 5-day outdoor mean) and the room type "Kun kanalmåling (udsugning)"; the 1.12.1 afterheat fix is unchanged.

## 1.12.1

- **Afterheat Pi control:** with the air more than 1 K above the target, a hold setpoint never sits above the air HAC1
  reads now (the rising air's guess at the tick was not enough: "hold" at 24 with 23.5 °C and at 26 with 25.2 °C made
  HAC1 step up from level 2 to 4 at 25–26 °C).

## 1.12.0

- **Mål fra rummene (eftervarme, kaskade):** the room-based afterheat target now uses the rooms on the page Rum: the
  average of the enabled normal rooms, bedrooms and kitchens with control on (bathrooms, measuring and excluded rooms
  left out; a temperature HA has not had a report for in 3 hours is skipped; optionally weighted by priority). A slow
  outer PI (gain, integral time) moves the supply target between the lowest and highest supply (17–24 °C) toward the
  room target (22 °C) in steps of at most 0.2 K per 10 minutes, with a dead band (±0.3 K) and a duct loss offset
  (Kanaltab / forskydning, added at the unit). No wind-up: it stops while the afterheat is saturated or locked
  (frost lock, Køl, night cooling, off); the frost lock floor still wins. Off by default. Shown on Oversigt and Teknik
  ("Mål fra rummene: 22,4 °C i rummene → indblæsning 21,6 °C"). An unused older setting gets the new defaults.
- **Natkøling efter vejrudsigt** (Varme og køl → Frikøling og bypass): in the cooling season (5-day outdoor mean above
  12 °C) and before a hot day (HA forecast high ≥ 24 °C) or after one (today's high ≥ 22 °C), the bypass opens, the
  level goes to 4 (never above the night mode's limit) and the afterheat is held down during 23–07 while outdoor air
  is at least 2 K cooler than the rooms and the rooms are above 20.5 °C. Fireplace, standby, bonfire, vacation,
  manual level and the frost lock win. On by default; inactive outside the cooling season.
- **Tilstedeværelse** (Ventilation → Tilstedeværelse): a presence sensor per room (picked automatically from the HA
  area, "Ingen" respected) and home/away from HA. Two separate switches, both off by default: nobody home → at most
  step 2 unless CO₂/humidity demand needs more; 4 or more rooms in use (after 5 min presence, released after 15 min)
  → one step above the base level, except in the night mode window.
- **Rumtype "Kun kanalmåling (udsugning)":** the extract type is renamed and explains that such rooms do not take part
  in the control (stored id unchanged).

## 1.11.3

- **Rum:** the weather service's sensors (DMI current temperature and humidity, sent by the HA integration as
  "Vejr (DMI)") are listed first in the sensor pickers of outdoor rooms, and last for indoor rooms. They never become
  a room of their own with "Tilføj alle rum fra HA".

## 1.11.2

- **Rum:** the room cards no longer overflow into each other when a field holds a long sensor name (fields shrink and
  cut long names with "…").
- **Anlæggets egen føler:** the unit's RH (reads about 13–15 %) and a missing HRC2's 0 °C no longer fill in a room's
  values; only plausible readings (RH 20–100 %, 5–40 °C) are used.

## 1.11.1

- **Afterheat low end under the frost lock:** when the air into the coil and the water-side frost sensor are both at
  least 12 °C, nothing can freeze, so the frost floor no longer blocks steps down at all (it held level 2 at 24–25 °C
  because the air into the coil was 17.8 °C, just under the 18 °C floor). With a cold coil the old rules apply.

## 1.11.0

- **Rum sættes op på Pi'en (Opsætning → Rum).** Home Assistant sends a catalogue of its areas and their temperature,
  humidity, CO₂ and PM2.5 sensors; each room gets a type (normal, soverum, badeværelse, køkken, kilde, ude,
  udsugningsrum, ikke ventileret), priority, control on/off, one sensor per kind and "Anlæggets egen føler sidder her".
  "Tilføj alle rum fra HA" adds every area with sensors (Garage as not ventilated). All enabled rooms take part in the
  control; not ventilated rooms are ignored everywhere. The rooms from the HA integration move over once.
- **Menus regrouped:** Opsætning (Indstillinger, Rum, Indregulering), Teknik og drift, System og adgang; Indstillinger
  grouped as Ventilation, Luftkvalitet, Varme og køl, Følere, Konto og system. Old links still work. Settings that only
  existed in the HA options flow (level limits, delays, humidity/CO₂ per level) are now in the WebUI.
- New API: `POST /api/controller/ha-catalog`, `GET /api/controller/rooms`, `room_setup` in the controller config.

## Unreleased

- **Rooms are set up on the Pi: new page Opsætning → Rum.** Home Assistant sends all its areas with temperature,
  humidity, CO₂ and PM2.5 sensors (`POST /api/controller/ha-catalog`); the page lists every room with live values, a
  control toggle, room type (normal, bedroom, bathroom, kitchen, stove, outdoor, extract room, not ventilated),
  priority, sensor pickers grouped by area, per-bathroom limits and the room the unit's own sensor sits in. "Tilføj alle
  rum fra HA" adds every area with temperature or humidity (a garage as not ventilated). All enabled rooms now take part
  in CO₂/RH control, bathroom drying, the dry-air RH average and the indoor temperature average; excluded rooms are
  ignored everywhere and measuring rooms (stove, outdoor, extract) only serve as sources. The rooms from the HA options
  flow move to the Pi once. HA reads the setup back (`GET /api/controller/rooms`).
- **Menus regrouped.** Main menu: Opsætning (Indstillinger, Rum, Indregulering), Teknik og drift (Teknik, Diagnostik),
  System og adgang (Home Assistant, Adgang for programmer, System, Opdateringer). Indstillinger is grouped into
  Ventilation, Luftkvalitet, Varme og køl, Følere and Konto og system. The lowest/highest automatic level, the wait
  before stepping down, the hold time for high levels and the RH/CO₂ per level – until now only in Home Assistant – are
  on Indstillinger. The per-room bathroom table moved to Rum.

## 1.10.2

- **Afterheat under the frost lock: on/off and cycling at the low end.** The coil never cools the air, so with the air
  into it (1-Wire T2) above the floor HAC1 can hold, no level can take the air below it: the Pi may step down to and
  cycle between low levels again (it held level 2 at 25 °C with the target 22 °C). Level 0 is allowed under the lock
  while the air into the coil and the water-side frost sensor are both at least 12 °C, so the Pi can switch 0/1 on
  mild days. The frost lock still keeps the setpoint floor and blocks turning the afterheat off.

## 1.10.1

- **Afterheat frost rule uses what each level really gives.** A level held for 5 minutes is remembered (the lowest
  air seen on it, kept 2 hours). Under the frost lock a step down to it is allowed when it was seen at least 0.3 K
  above the floor HAC1 can hold, and the fan has not gone up since. Last night level 1 gave about 20.5 C, yet the
  old rule (all heat above level 0 lost) kept the Pi on level 2.

## 1.10.0

- **Adgang for programmer: named API keys.** A new page under Opsætning (administrators only) puts *Login fra
  Kontrolrum (SSO)* and the API keys side by side. Every program gets its own key with a name and a scope: *Kun
  læse* (`GET /api/controller/state`), *Læse og styre* (also heartbeat, inputs, signals and command) or
  *Administrator* (also `POST /api/controller/config`). A key is shown once when it is made, then only its last four
  characters; it is stored as a SHA-256 hash. The list shows when each key was made and by whom, when and from where
  it was last used, a "Flyttet" badge on the moved key and an "Ubrugt i 90 dage" badge. Keys can be deleted one at a
  time, can expire after 30, 90 or 365 days, and are limited to the home network by default (calls from outside or
  through a proxy or tunnel are refused). New keys look like `dth_` + 43 characters.
- **The old key keeps working.** At the first start the token Home Assistant uses today (from the WebUI or the
  installer) is moved in as the key *Home Assistant* with *Læse og styre*, so the integration needs no change. The
  move never edits the old file, writes the new file atomically and reads it back; if anything fails, the old token
  keeps working exactly as before. The old file stays until the moved key is deleted, so going back to 1.8.x is safe.
- "Vis nøgle" and "Generér ny nøgle" on the Home Assistant page are gone (a hash cannot be shown); the card now links
  to the new page. The old `/api/integration/token/*` endpoints answer 410.
- Keys go only in `Authorization: Bearer`, never in the URL. Per key: 120 reads, 240 heartbeat/inputs/signals and 60
  command/config calls a minute; an address that sends 10 wrong keys in 5 minutes must wait (`Retry-After`), but a
  valid key is never held back. Usage is written at most once a minute. The log and the change log show the key's
  name, never the key; the diagnostics report masks `dth_` keys.
- `update.sh` no longer reads a key in plain text. Its health check makes a one-off read key (only the hash is written,
  127.0.0.1 only, 15 minutes), checks that the API keys survived and that Home Assistant still has a key that can
  control the unit, and backs up the key files with the rest of the update backup. `install.sh` no longer creates a
  new plain-text token; an existing one is kept.

- **Afterheat Pi control, fixes from the live night trial.** Never sends HAC1 a setpoint above the air while the air is
  more than 2 K too warm (it held level 2 at +5 K for 80 min and then forced a step up); under the frost lock a step
  down is allowed after 10 min far too warm when the lower level is expected to stay at least 0.5 K above the floor.
- **Valve opening in %.** HAC1 level x 10 % as `actual_afterheat_valve_percent` (Oversigt, Teknik, level bar).
- **Afterheat graph.** The setpoint line is the user's target again (flat); the setpoint sent to HAC1 is its own thin
  line; the actual valve opening (filled) and the control's decision (dashed) are drawn in the same plot on a 0-100 %
  scale at the right; the tooltip shows all of them. History records `afterheat_level_wanted`.

## 1.9.1

- **Calmer Pi afterheat control.** The first trial changed level about 30 times an hour. Now:
  - a comfort band (`afterheat_pi_band`, 0.1–1.5 K, default 0.5) where the level is left alone, and a minimum time per
    level (`afterheat_pi_min_dwell_ticks`, 1–10 ticks, default 3; whole numbers only);
  - heat learned per level, at most one step up within the dead time, anti-windup while a gate holds the level;
  - persistent cold (outside the band for 4 min, or past the urgent level for 1 min) always gets more heat; when no
    level fits, it takes turns between the two neighbouring levels with a long period (PWM).
- **Frost lock in Pi mode.** The target is raised to at least the HAC1 frost floor (whole degree) + 1 K, and the reason
  says so; air below the floor is urgent and never shown as "in the band"; HAC1's own frost steps up are not reverted;
  no step down to a level that would settle below the floor, one down step at a time, and a level that settles below
  the floor is left again at the next tick. A half-degree floor (e.g. 17.5) no longer makes the Pi and HAC1 pull
  against each other. In a 3000-scenario simulator sweep, minutes below the floor fell from 1308 to 141.
- **Dry-air limit uses the rooms' humidity from HA** instead of the unit's own sensor (which reads far too low), with
  hysteresis and `dry_hold_minutes` (1–240, default 10, Indstillinger). It never blocks bathroom drying, HA humidity
  demand or the local humidity demand; the first start needs only CO2 ≤ setpoint, a restart after a CO2 stop waits for
  setpoint − hysteresis (state `co2_wait`). Indoor absolute humidity uses the same rooms' temperature.
- **New alarm "Automatikken skifter trin for tit"** (`level_flapping`): more than 12 automatic level changes in an hour;
  clears at ≤ 8 or after 15 quiet minutes, and re-arms only on a fresh burst. Manual, boost, Køl, standby, bonfire,
  vacation, schedule and night boundaries are not counted. New snapshot field `level_changes_last_hour`.
- Settings that must be whole numbers are now rejected when they carry decimals instead of being cut.

## 1.9.0

- **Pi afterheat control (Eftervarme · Pi-styring).** Measurements showed the HAC1 is a floating step controller: one
  output level (0..10) per 60 s tick, decided on its own after-coil sensor against the whole-degree setpoint with a
  ~1 K deadband, so it always overshoots and cycles. In the new mode `afterheat_control_mode = "pi"` the Pi becomes the
  regulator and the HAC1 the actuator: each tick the Pi sends the whole-degree setpoint that makes the HAC1 step up,
  hold or step down, toward the level its own controller wants.
  - PI with a Smith predictor (dead time ~60 s, lag ~120 s), heat per level learned online and scaled by supply fan %
    and the water temperature, feed-forward on fan and water changes, sigma-delta between neighbouring levels, at most
    one step per tick, decision 15 s before the learned tick, few setpoint changes.
  - Your target may have decimals; only the command to the HAC1 is whole degrees.
  - Safe: HAC1 controls by itself (native) whenever data is stale, the Pi is not master, Køl/free cooling, standby or
    bonfire is active, the afterheat is off or a supervised override is running; three ignored ticks hand control back
    for 30 minutes; under the frost lock the level never goes below 1 and the setpoint never below the frost floor; on
    stop the plain target is written.
  - Default stays "native" (HAC1 as before); switch in Indstillinger → Eftervarme.
- **See what happens:** Oversigt shows the HAC1 level as a 0..10 bar with the wanted level, who controls, the target,
  the next action with a countdown and the reason; Teknik has rows for it; Historik has a "HAC1-trin" chart under the
  afterheat chart; history records the level, target level and target.
- Afterheat setpoint accepts 0.1 °C steps.
- Tested against a simulator fitted to supervised measurements (tests/afterheat_sim.py, tests/data).

## 1.8.2

- **HAC1 output level.** The gateway now reads HAC1 register 101 every master poll. It is the afterheat output level
  (0..n), which the HAC1 moves one step per ~60 s controller tick: up while its own after-coil sensor (T2AH, register
  205) is below the setpoint, down when T2AH is about 1 K above it, otherwise it holds. Shown as actual_afterheat_level.
- **Setpoints with decimals.** Register 186 is the setpoint in 1/256 °C, so the afterheat command may now carry fractions.
- **Supervised afterheat experiments.** A short-lived setpoint in /var/lib/dantherm-hch5-ha/afterheat-override.json
  ({"setpoint": 21.5, "expires_at": <unix time>}, at most 15 minutes ahead) replaces the afterheat command while the
  afterheat is on. The frost floor still applies and nothing changes without the file. This is groundwork for a Pi-side
  afterheat controller that steers the HAC1 step by step.

## 1.8.1

- **HAC1 measurement glitches are hidden.** The HAC1 sometimes reports the air after the afterheat coil (register 205)
  and the water-side frost sensor (206) several degrees too warm for 3-9 s, often both at once and several times a
  day (CRC-valid replies, so not a decoding error). Both values are now published as the lowest reading of the last
  15 s: a glitch never shows, a real drop (e.g. towards frost) shows at once, and a real rise is delayed by at most 15 s.
  The filter is on by default and covers the WebUI history, Home Assistant, the frost lock, the unit's T2 feed and the
  value written to the HAC1. Suppressed readings are counted (t2ah_/frost_rejected_samples).
- The 10 s HAC1 snapshot now applies the same plausibility windows to registers 205/206 as the 3 s block read.

## 1.8.0

- **Afterheat frost lock (Frostlås).** A water afterheat coil in a cold attic can freeze when its valve closes. While the
  outdoor air or the attic is at or below 3 °C, or the water-side frost sensor is at or below 8 °C (for 2 minutes, so a
  single glitched reading does not count), the afterheat cannot be switched off or set below 18 °C. The lock overrides a
  stored "off", a low setpoint, room-follow, Køl (which cannot start and ends when the lock engages), standby and
  "Bål i haven" (the coil keeps its setpoint while the fans stand still). It releases only after every known value has
  been 2 °C above its limit for 30 minutes, survives restarts, and is written to the change log.
- While locked, the outdoor value the Pi gives the HAC1 is capped at 10 °C, so a wrong T1 cannot trigger the HAC1's
  own 15 °C summer stop. The afterheat command is written first, so a failing fan or bypass write cannot skip it.
- Refusals come back with Danish reasons, for example "Frostsikring: eftervarmen kan ikke slukkes, mens det fryser."
- WebUI: the thermostat's off button is disabled with an explanation and the dial stops at the floor; Køl is blocked;
  Indstillinger → Eftervarme has the frost lock settings (on/off, limits, floor) for administrators; Teknik shows a
  "Frostlås" row and the unit drawing a badge.
- New settings: frost_lock_enabled, frost_lock_outdoor_c, frost_lock_coil_c, frost_lock_min_setpoint_c. New state keys:
  afterheat_frost_lock, afterheat_frost_lock_reason, afterheat_frost_lock_floor, afterheat_frost_lock_enforced.
  Works with HA integration 0.9.0-beta.5 and Smart Home Cards 0.5.276.

## 1.7.7

- **History redesigned.** Every chart now has a real time axis and clean value ticks, lines break at gaps instead of
  bridging them, and one crosshair follows the same moment in all charts on the page, with the values in each chart's
  legend. Arrow keys step through the samples, and every chart has a table view.
- **Afterheat at a glance.** A new main chart shows the air after the coil (T2AH) against the setpoint, the spread of
  T2AH inside each point, and a strip with how much of the time the valve was open. Water flow, return and the frost
  sensor, outdoor/exhaust, fans (% with rpm), CO₂ with a 1,000 ppm guide and heat recovery follow. Key figures for the
  period sit above the charts.
- **Sensor graphs from the overview drawing** open a larger dialog with 6 h / 24 h / 7 d / 30 d, now/low/average/high
  and related lines (flow with return, exhaust with outdoor air; T2AH with spread, setpoint and valve).
- **History data:** points are now averages per time bucket instead of every n-th sample, so short swings are no longer
  dropped; T2AH also carries its min/max per bucket, and the afterheat setpoint and valve state are recorded.
  Old decode errors (e.g. 655 °C) are kept off the charts.
- Colours come from a palette checked for colour blindness and contrast in both themes.

## 1.7.6

- **Smooth airflow animation in the overview.** The animated unit drawing is now a stack of SVG layers with the same
  viewBox: the cabinet, the blurred fog, the moving parts (fans, damper, bus, water) and the wisps each get their own
  compositor layer, so a frame only repaints the small moving layers instead of the whole drawing with its blur
  filters, masks and drop shadow. The fog breathes on its own layer, the route the air is not taking stops animating,
  everything pauses while the tab is hidden or the card is off screen, and the drawing no longer re-renders on every
  2 s poll when nothing has changed. Measured on an iPad-sized screen with a 6x slower CPU: about 41 to 60 fps with
  GPU, 19 to 46 fps without; WebKit without GPU about 4 to 10 fps.
- **Restart buttons on the System page.** "Genstart Dantherm-styringen" restarts the control services (gateway and
  1-Wire) and "Genstart Pi'en" reboots the Pi. Both ask for confirmation first, are only offered to roles with the
  system permission (administrator and technician), need the CSRF token and go through the existing allowlisted admin
  helper (new target `all` for `restart_service`; no new privileges). The page then waits and reloads by itself when
  the Pi answers again, and the restart is written to the event log with the user's name. Nothing restarts on its own.
- **Netboot-only helpers stay quiet on SD/disk.** The NetworkManager netboot preparation now only moves profiles to RAM
  when `/` is really mounted over NFS. The new `scripts/netboot/hch-root-is-nfs` exits 0 only on an NFS root and is meant
  as `ExecCondition=` for other netboot-only units (for example an NFS-root watchdog), so they are skipped without failing,
  restarting or warning once the Pi boots from a local SD card or disk.
- **Updates: an old failure no longer hangs around.** The failsafe card shows when the last attempt ran, from which
  version to which and on which channel. A failure clears itself once the installed version is the attempt's target or
  newer (also after a manual `update.sh`), and a "Skjul" button hides it. The output of `update.sh` is kept in
  `/var/lib/dantherm-admin/update-last.log` (the previous run in `.1`, at most about 200 KB each), and the last lines are
  shown on the page when an attempt fails. The attempt survives a restart of the admin helper. An update never installs
  a build that is not newer than the running one, and a manual `update.sh` now restarts the admin helper, so it no longer
  keeps running old helper code and an old status until the next reboot.
- **NFS-root watchdog only on a netbooted Pi.** When a leftover `hch5-nfs-watchdog.service` exists, `update.sh` installs
  `hch-root-is-nfs` and a drop-in with `ExecCondition=`, so the watchdog only starts while `/` is on NFS, and stops it
  if the root is not NFS. It is not enabled, disabled or deleted, and nothing is touched when the unit does not exist.
  A problem here never fails the update.

## 1.7.5

- **Diagnostics: read-only register scan.** A JSON request in `/var/lib/dantherm-hch5-ha/register-scan.json`
  (slave, function 3 or 4, ranges, block size) makes the gateway read one block per master poll and append the answers,
  with the after-heat state, to `register-scan.result.jsonl`. It only ever sends read requests and never interrupts
  control. Used to find unnamed registers, e.g. a valve position on the HAC1.

## 1.7.4

- **Overview: a fixed, symmetric grid.** The front page is laid out on 12 equal columns that follow the card's own width, so
  it looks the same with the side menu and the top menu. On portrait screens the drawing spans the full width, "Control now"
  sits as a bar below it instead of covering a tile, and Operation and After-heat stand side by side at the same height.
  The five functions share one layout with equal buttons (3 + 2), and the key figures stand in pairs. Wide screens keep the
  drawing on the left, phones get one column. No control logic changed.

## 1.7.3

- **The unit's own frost protection is shown, not treated as an error.** When the exchanger risks icing, the HCH5 lowers
  the supply fan below the value the Pi wrote. Before, the Pi logged "fan readback mismatch" and retried. Now it reports
  `actual_unit_frost_protection` and `actual_unit_frost_supply_percent` in the controller state, logs the start and the
  end once each, and leaves the unit to defrost. Any other readback difference is still an error.
- **Every temperature is read with a sign.** The last readings that only accepted +5..40 °C now use the shared signed
  decoder with a window per sensor:
  - Outdoor air (T1) and exhaust (T4) no longer disappear below +5 °C when the HCP4 panel is master.
  - The air after the coil (T2AH) and the coil's water-side frost sensor stay visible down to −35 °C, because a low value
    there is exactly the frost danger.

## 1.7.2

- **Fix: the Pi could not send minus temperatures to HAC1.** The T1..T4 refresh of the after-heat module failed with
  "can't convert negative int to unsigned" as soon as it froze. HAC1 then kept 0.0 °C as the outdoor temperature, and the
  outdoor reading flickered between the real value and 0.0. The words are now sent as signed 16-bit values.

## 1.7.1

- **Fix: minus temperatures on the unit's own sensors.** In the active (FC04) and passive readings, the outdoor, supply,
  extract and exhaust temperatures were read as unsigned numbers. When it froze, −0.01 °C became 655.35 °C, the value
  was rejected, and the after-heat control and the winter logic lost the outdoor temperature. All temperatures now use
  one signed decoder (`decode_temperature`), which also rejects the sensor's "not connected" codes and values outside
  −35..100 °C.

## 1.7.0

- **Winter: dry air protection (optional, off by default):** when the outdoor air is cold and the rooms are dry, the
  ventilation keeps a lower base level, so the house dries out less. CO2, humid bathrooms and rooms, boost, manual control
  and all safety rules (frost, bypass, after-heat) still win. All limits are settings, with hysteresis and a minimum hold
  time, and "Active decision" shows when it is working.
- **New look:** the WebUI uses the same design system and menu as Fleetdeck, with two styles to choose from (Command with
  a side menu, or Aurora with a top menu) and light or dark theme. No coloured left borders. All pages and functions are kept.
- The update page now says when the running version is newer than the latest release instead of showing the older one
  as the newest.
- **Sign in from Kontrolrum without a stored password:** `POST /api/auth/kontrolrum` accepts a signed one-time assertion (HMAC-SHA256, at most 120 seconds, single-use). It works only from the configured Kontrolrum address and only for users who have opted in, and the session stops working from any other address.
- New page `/kontrolrum-sso` for administrators: make, replace or delete the key, set the address, tick the users, and see the last refused attempt.
- New command `kontrolrum_sso.py kontrolrum-sso <user>` makes the key and prints only the key.
- The sign-in code runs in the web layer only. A fault in it refuses that one sign-in and leaves the ventilation control alone.
- Changes by Claude AI.

## 1.6.1

- **Fewer false "afterheat calls but the air does not get warmer" warnings:** the alarm is no longer raised while the air after the coil is already within 1 K of the afterheat setpoint (HAC1 keeps its call flag on in its duty cycle, so no lift is wanted or possible then). Real faults with cold air still raise it after 30 minutes.
- Changes by Claude AI.

## 1.6.0

- **HCH5 MKII (beta):** HCH5 Control can now run an HCH5 MKII. Set `unit: generation: mk2` and the Pi polls the unit over Modbus (the Pi's RS485 adapter or Modbus TCP) instead of listening to an MK1 bus. Smart Auto, rooms, the week planner, holidays, quick boost and the WebUI work as on an MK1; fan steps become the unit's steps 1–4, OFF step 0, fireplace and manual bypass use the unit's own modes. The afterheat card is hidden on an MKII.
- Optional read-only Modbus TCP proxy on the Pi (`proxy_port`) so Home Assistant can read an MKII that is only wired to the Pi.
- The WebUI shows the connected model (HCH5 MK1 or MKII).
- MK1 installations are unchanged.
- The register map follows Tvalley71/dantherm (Apache 2.0); see NOTICE.
- Changes by Claude AI.

## 1.5.3

- **Maximum level for general air quality:** *Settings → Luftkvalitet* now has a separate maximum step for CO₂ and ordinary humidity in Local Auto and Smart Auto. The limit takes effect immediately when lowered, including during an existing boost hold. The normal base level may still be higher; bathroom drying and PM2.5 keep their own maximum settings. Existing installations default to their current top step, preserving prior control.
- The new choice follows the closest fan gears when switching between four and six steps.

## 1.5.2

- **Bathroom control in one place:** *Indstillinger → Fugt og tør luft* now holds everything for the bathroom (before, three of the settings were hidden under *Luftkvalitet*).
  - Common limits: humidity start, hysteresis and the highest fan level while drying.
  - **Shower detection** can be tuned: how many %-points humidity must rise within how many minutes (before it was fixed at 7 in 10).
  - **Dry at night** can be switched off, so night reduction also keeps ventilation down after a shower (default is on, as before).
  - **Longest drying time** stops drying if a sensor sticks high, until humidity has been below the end point once (0 = no limit, as before).
- **Settings per room:** a table of the rooms Home Assistant sends. For each room choose *Automatisk (efter navn)*, *Badeværelse* or *Normalt rum*, and optionally its own humidity limit, hysteresis and highest level; empty fields use the common values. What you set in the WebUI wins over what Home Assistant sends, so a room mapped wrongly in Home Assistant can be corrected on the Pi.
- The table shows what the control sees right now per bathroom: humidity, *Normal*, *Tørrer ud* (with minutes) or *Tid udløbet*.
- Changes by Claude AI.

## 1.5.1

- **Stop for Køl right in the row:** while *Køl* runs, a *Stop* button sits next to it in the free-cooling row, like the one for Hurtig boost, so it can be ended early without opening the popup.
- Changes by Claude AI.

## 1.5.0

- **Køl:** a new *Køl* button in the free-cooling row on the overview. A popup lets you pick 30 minutes, 1 hour or 2 hours. While it runs, the bypass is open, the unit runs the top step (also above the Auto maximum) and the afterheat is held at 10 °C so it does not warm the outdoor air up again. Afterwards everything returns to normal by itself; your own bypass choice is not changed. It stops for fireplace mode, bonfire and standby. Command: `cool_boost_minutes` (0, 30, 60 or 120); state: `cool_boost_active`, `cool_boost_remaining_seconds`.
- Changes by Claude AI.

## 1.4.13

- Add an optional T2AH spike filter (`serial.t2ah_spike_filter_enabled`, off by default). It holds isolated jumps of at least 0.8 °C until a second reading confirms the change. Rejected samples do not refresh freshness or reach the unit's T2 feed, MQTT, WebUI, or history. Keep the last raw T2AH sample and rejection count in gateway diagnostics. This removes brief spikes but does not calibrate a mismatched physical sensor.

## 1.4.12

- Add a configurable T2-only offset for the derived exchanger percentage and coil difference. The user's measured +0.4 °C correction reduces the displayed T2AH−T2 difference by 0.4 °C. T2AH, raw sensor telemetry and heating control remain unchanged. Mark corrected T2 readings in the overview.

## 1.4.11

- Correct the exchanger's main reading to use the measured T2 immediately after the unit, before the heating coil. T2AH is a metre downstream of the coil and can read warmer even while afterheat is commanded off, so it cannot isolate the exchanger. Show the T2-based result as approximate; flag a difference of at least 0.5 K with afterheat off so sensor bias and passive heating are not mistaken for exchanger performance. Keep the T3/T4 exhaust-side percentage separate. Raw temperatures remain unchanged.

## 1.4.10

- The exchanger diagram now shows the temperature gain measured at T2AH as its main percentage, using T1 and T3 for comparison. It shows no exchanger percentage while afterheat is active or its state is unknown, during bypass, or when the temperature span is too small. The old T3/T4 percentage remains visible as the extract-side measurement and keeps its own 24-hour graph. The separate T2 probe reading is labeled as a reference.

## 1.4.9

- **Corrections for the duct cooling:** room sensors and T3 can both be a little off, and on a well-sealed duct those errors are as large as the loss itself. *Indstillinger → Følere* now has *Korrektion udsugningsrum* and *Korrektion T3* (−3 to +3 K). They are added to the rooms and T3 in the duct cooling only; regulation, the house average and the T3 shown elsewhere are unchanged. Measure them against a reference thermometer, e.g. a probe held next to T3.
- Changes by Claude AI.

## 1.4.8

- **Extract duct cooling on the overview:** choose an HA room with the average temperature of the rooms with an extract valve (*Indstillinger → Følere → Udsugningsrum*). The overview then shows the rooms, T3 at the unit, how much the extract air cools on its way through the loft and that loss as a share of the difference between the rooms and the loft. The share does not change with the weather, so a leak or a poorly insulated duct shows as a steady number. The values are also in the controller state for Home Assistant (`extract_rooms_temperature`, `extract_duct_loss_k`, `extract_duct_loss_percent`). The extract room is a measurement only and is left out of the house average.
- Changes by Claude AI.

## 1.4.7

- **The Auto range survives a switch between 4 and 6 steps:** switching set *Auto minimumsniveau* back to 1. It now moves to the step with the nearest fan gears like every other step choice, and an Auto maximum at the top step stays at the top step.
- Changes by Claude AI.

## 1.4.6

- **Updates install again after users were added:** `update.sh` only accepted the old single-owner login file and refused to update once the WebUI had stored it in the multi-user format ("webui-auth.json is incomplete"). It now accepts both formats and still requires at least one complete login. Includes 1.4.5.
- Changes by Claude AI.

## 1.4.5

- **Free cooling uses the real room temperature:** it took the room temperature from T5, the HRC2 remote's own sensor. Without an HRC2 the unit only repeats its last T5 word (seen stuck at 22.42 °C for days) and reports 0 after a power cut, so free cooling compared the outdoor air with 0 °C and never started. Free cooling now uses the same room temperature as the afterheat: by default the average of the Home Assistant rooms, else the extract air (T3). T5 only counts between 5 and 40 °C.
- Changes by Claude AI.

## 1.4.4

- **No more "missing FC16 acknowledgement" for the afterheat:** a capture of 457 setpoint writes on 2026-10-02 showed that HAC1 always answers after about 51 ms, but in about 5 % of the answers the first bytes are garbled when the bus turns around (`10 00 B9 …`, `40 41 00 B9 …`, `C0 10 00 B9 …`). The Pi required a perfect start, so it repeated the write, and when both answers were garbled it logged the error (about 50 times a day) and left a late answer on the bus that master arbitration could mistake for another master. The acknowledgement is now also recognised by its register, count and CRC; replayed against the capture, all 914 writes to registers 180 and 185 are acknowledged at the first try.
- Changes by Claude AI.

## 1.4.3

- **Filter status from the unit itself:** HAC1 keeps its own filter counter in block 1024 (slave 1), which the Pi already read without naming it: period in months (3–12), remaining life as 0–255 and hours since the filter was reset. Verified on 2026-10-02 with the filter reset button on the unit (from 249/235 h to 255/0 h, with nothing on the bus); a power cut leaves the counter alone. *Filter*, days left, status and the change date in the WebUI, MQTT and Home Assistant now come from it, also passively while the HCP4 is master, instead of the Pi's own timer, which now follows the unit.
- **Clogging measured at the same fan gears:** the fans hold their speed per gear whatever the filter (washed and new filters were within 0.5 % in rpm and watts at all four steps), so the clean reference is now the mean power per gear pair during the first 72 hours after a filter change, and *Filter · strøm* shows how far the power at the running gears has moved from it. The old per-level minimum gave nonsense at low steps (11.9 at step 1) and no longer matched after the change to four steps. The alarm is raised at ±15 % until dirty filters have been measured.
- Changes by Claude AI.

## 1.4.2

- **A step chosen by hand is used as chosen:** *Auto minimumsniveau* and *Auto maksimumsniveau* also clamped manual mode, so with the minimum at step 2 manual step 1 ran step 2. The Auto limits now only apply to automatic control (Local Auto, Smart Auto, schedule, night and the timed functions on top of them).
- Changes by Claude AI.

## 1.4.1

- **Vacation runs its own step:** *Auto minimumsniveau* is meant for an occupied house, so vacation is no longer lifted to it. With the minimum at step 2 and the vacation step at 1, vacation now runs step 1; the house-size minimum (*Reduceret minimum*) still applies. Home Assistant can switch vacation on and off (integration 0.8.1-beta.12), for example from the house mode.
- Changes by Claude AI.

## 1.4.0

- **Dantherm's four steps (new default):** the controller now runs the fan steps the way Dantherm's HCP4 panel and HRC 2 do (HCH 5 installation and service manual). Step 3 is the nominal airflow the house is commissioned to: supply and extract each get their own gear 46–91. Steps 2 and 1 lie one and two offsets below step 3 on both fans (factory 25 gears, 10–30 like the HRC 2), and step 4 is the maximum, per fan from step 3 up to gear 100. Step 4 chosen by hand runs for four hours and then returns to step 3, as on Dantherm's panel. Supply may never run a higher gear than extract.
- **Choose 4 or 6 steps:** *Indstillinger → Hus og luftmængde → Trinstyring* switches between the four Dantherm steps and the free six-step table of earlier releases. The switch happens at once, and every step choice (normal level, night, vacation, week plan, bathroom drying, free cooling, dry air, PM2.5, Quick Boost, Local and Smart Auto limits) moves to the step with the nearest fan gears. The other model's values and measured airflows are kept, so switching back restores them exactly.
- **Balance like on Dantherm's panel:** with *Luftbalance → Manuel* the balance is set with the supply and extract gears separately at step 3 (and step 4), like the HCP4's two potentiometers. A new *Balance* column shows at once how much more air extract gives on every step. *Auto* still solves the supply on every step so extract stays the chosen share above supply in m³/h.
- **Upgrade keeps the unit running as before:** an installation on six steps moves to four steps on the first start. The fan pair it ran (the manual step, else the normal step) becomes step 3, so the fans do not change; old step 4 becomes step 3, old step 6 becomes step 4, and every other stored choice follows the nearest gear pair. The old file is kept as `controller.json.six-steps.bak`, the six-step table stays stored for *6 trin*, and measured airflows stay with the steps they were measured at.
- **All control follows the step count:** Local Auto, Smart Auto (room priorities, CO₂/RH/PM2.5 steps, 10-minute RH rise, bathroom drying), night ceiling, week plan, vacation, free cooling, dry-air limit, house sizing (base and lowest step) and the air balance all work on the chosen steps. A Home Assistant integration that still asks for step 5 or 6 gets the highest step.
- **WebUI:** *Oversigt* shows 4 or 6 step buttons (with the step names and step 4's four hours), *Ugeplan* and *Indregulering* offer the steps that exist, and *Indregulering* suggests measuring at step 3 with four steps, like Dantherm's commissioning. The controller state has `fan_step_count`, `fan_settings`, `fan_levels`, `max_level` and `max_level_remaining_seconds`.
- Changes by Claude AI.

## 1.3.4

- **The WebUI no longer drops the connection:** every ten seconds one `/state.json` request waited for the 1-Wire service (1.7–6 s, because it read the DS18B20 sensors on every call) and for a dozen `systemctl`/`ip` calls. That was longer than the WebUI's 2.5 s poll timeout, so the top bar switched to *Afventer* and *Styring nu* went empty until the next poll. The 1-Wire and system values are now refreshed by a background thread, and a request only reads what it has cached. A 1-Wire service that has not answered for a minute is shown as unreachable.
- **1-Wire service reads in the background:** the DS18B20 service reads the sensors every 10 s and answers every request from the latest reading at once (Home Assistant, the WebUI and the controller asked it about 15 times a minute). A reading older than 60 s is reported as missing. The controller now takes the water flow/return temperatures from the service instead of reading those two sensors a second time, which halves the time the shared bus is busy.
- **One slow answer is not "offline":** the top bar, *Oversigt*, *Teknik* and *Home Assistant* only show *Afventer* after several failed polls in a row, and a poll is skipped while the previous one is still waiting.
- **Ended sessions go to the login page:** after a restart of the Pi service a login without *Husk mig* has ended. The Pi now answers data requests with 401 and `login_required`, and the WebUI opens the login page; before, it got the login page as data and stayed on *Afventer*.
- **Smaller and faster answers:** `/api/controller/state?compact=1` leaves out the decision and change logs (about 90 % of the 87 kB answer); the pages that poll every few seconds use it. JSON and text are gzip-compressed when the browser asks for it, and the content-named `v2-*.js`/`v2-*.css` files may be cached by the browser, so the 700 kB bundle is not downloaded on every page load.
- **Faster history:** 7- and 30-day history is thinned out in SQLite instead of in Python (1.2 s → 0.4 s for 7 days on a Pi 3), with the same points as before.
- Changes by Claude AI.

## 1.3.3

- Show the HCH5 measured outdoor T1 in the top bar instead of an Open-Meteo browser temperature.
- Accept an optional leased Home Assistant weather entity for condition display and, when explicitly selected, outdoor humidity control. Reject stale readings and weather temperatures that differ more than 6 °C from T1.
- Refresh the documentation and illustrated WebUI preview.

## 1.3.2

- **"Styring nu" stands straight:** the panel with the controller's current decision was part of the unit drawing, which is turned in perspective, so it leaned with it. It is now a flat label over the drawing in the same corner, with text that never gets smaller than a readable size. When the drawing is narrow (for example on a 1440 px screen, where the overview has two columns) it becomes a straight bar just under the drawing. On phones the same decision stays in the *Drift og styring* card.
- Changes by Claude AI.

## 1.3.1

- **Update check compares version numbers:** the beta channel offered 1.2.1-beta.13 to an installation already on 1.3.0, because any different version counted as an update. Versions are now compared by number (1.3.0 is newer than 1.2.1-beta.13 and 1.3.0-beta.x), and only a newer version is offered, on both channels.
- **API key for Home Assistant in the WebUI:** *Home Assistant → Forbindelse fra Home Assistant* shows the controller address and the API key, with buttons to show, copy and generate a new key (technicians and administrators). A new key stops the old one at once and is stored on the Pi (`controller-token.json`, mode 0600); `update.sh` uses it for its health check. Generating a key is logged in the alarm history.
- **Clear Home Assistant status:** the Pi records every request from Home Assistant and every request with a wrong API key. The top bar shows an *HA* chip (green when connected, red with *Ingen kontakt* or *Forkert API-nøgle*); with Smart Auto chosen and no data from Home Assistant, the Drift card says so and that the unit runs on its own sensors. The Home Assistant page shows the real status, the last contact and rejected attempts with the sender's IP; before, "Integration: Forbundet" only meant that the browser could reach the Pi. After five minutes without Home Assistant in Smart Auto an *ha_offline* alarm is logged and mailed like the other alarms.
- **The beta channel also follows stable releases:** a stable release newer than every beta is offered on the beta channel too, and the next beta after it (for example 1.3.1-beta.1) is offered once it exists.
- Changes by Claude AI.

## 1.3.0

Stable release. Everything from 1.2.1-beta.1 to 1.2.1-beta.13 (the details are in the beta notes below):

- **Users and roles:** several logins with the roles *Administrator*, *Tekniker* (everything technical, optionally time-limited) and *Bruger* (daily controls). Rules are enforced by the Pi on every request; the existing owner becomes administrator.
- **Mail service:** SMTP with provider presets and a test mail, fault mails for diagnostics alarms (severity, repeat and resolved mails) and *Glemt adgangskode?* links from the login page.
- **Ugeplan:** a week planner with several periods per day, drag to move and resize, *Grundtrin* periods that can lower the base level and *Mindst* periods as a floor, templates, copy to weekdays/weekend and holiday with a planned start and end.
- **Indregulering:** rooms with type, m², ceiling height and supply/extract; design airflow per valve after BR18 balanced against extract; recommended level; measuring mode with l/s per valve and deviation; a printable A4 report saved on the Pi.
- **Alarm history:** alarms and HCP4 takeovers logged when they start and clear, plus sign-ins and user changes for administrators.
- **PM2.5 (optional):** Smart Auto can raise the level on fine dust from Home Assistant room sensors, with a limit, step, maximum level and per-room opt-out.
- **Overview:** compact and symmetric, controls on the right and information on the left, one *Funktioner* card; *OFF* with presets, *Bål i haven* and afterheat changes confirmed in a popup.
- **Air balance:** extract a chosen share above supply in m³/h, a duct ratio learned from the exchanger heat balance, airflow following real fan speed, and an overpressure alarm.
- **Control and bus:** the Pi no longer hands the bus to HCP4 by mistake, the HAC1 connection no longer flickers, the temperature block to HAC1 keeps going, afterheat off while the unit is off, bathroom drying at night and stronger bathroom drying, and every setting change logged with who made it.
- **Larger text** in the whole WebUI, a neutral weather picker without a default location, and the project renamed to Dantherm HCH5 Control.
- Changes by Claude AI.

## 1.2.1-beta.13

- **Ugeplan (new page):** draw the week on a 24-hour timeline per day. Click a day to add a period, drag it to move it, drag its edges to change the length (15-minute steps), and click it to edit name, time, level and type. Up to 8 periods per day, and a period may run past midnight (for example Friday 21:00–01:00).
- **Two kinds of period:** *Grundtrin* replaces the normal base level, so "Ude · trin 1" can lower the ventilation while CO₂ and humidity can still lift it. *Mindst* is a floor that automation can only go above (what the old schedule did). Where periods overlap, the highest level wins; night reduction and the house minimum still apply.
- Copy a period or a whole day to weekdays, weekend or all days, or start from a template (*Arbejdsdage ude*, *Hjemmearbejde*). Changes are a draft until **Gem ugeplan**; **Fortryd** throws them away.
- The page shows what the schedule does right now, when it next changes and to which level, the night reduction as a hatched band and a line for the current time.
- **Holiday with a planned start:** choose from/to (or start now), the holiday level and quick lengths (3 days to 3 weeks). A planned holiday waits for its start and ends by itself.
- A plain *Bruger* may edit the week plan and holiday. The old single window per day keeps working until the week plan is saved.
- On phones the menu stays on one row whatever the role shows.
- **Alarm history (Historik):** every diagnostics alarm and HCP4 takeover is logged when it starts and when it clears, with how long it lasted, also when mail is off. Active alarms are shown at the top. Administrators also see sign-ins, failed sign-ins and user changes. The log keeps the latest 500 events on the Pi and survives restarts without logging an active alarm twice.
- **Indregulering (new page for technicians and administrators):** four steps.
  1. *Rum:* each room with name, type (living room, bedroom, office, kitchen, bath, separate WC, utility room, hallway, other), m², ceiling height and whether it has supply and/or extract; the type fills in sensible defaults.
  2. *Beregning:* design airflow per room after BR18 §447 (0.3 l/s per m²; kitchen 20, bath 15, WC and utility room 10 l/s extract). Supply is balanced against extract with the controller's air-balance setting and shared by floor area. Shows totals, air change rate and the lowest fan level that covers it, and can transfer area, ceiling height and wet rooms to Hus og luftmængde.
  3. *Måling:* run the unit fixed on the chosen level, enter measured l/s and the valve setting per valve, and see the deviation (±10 % OK, ±20 % adjust), totals and balance. The measured totals can be stored as measured airflow for that level.
  4. *Rapport:* site, address, owner, technician, company, instrument and notes; a report that prints on A4 or saves as PDF, with verdict, room table and signature lines. Reports can be saved on the Pi and printed again later.
- **PM2.5 (optional):** rooms from Home Assistant can send `pm25` (or `pm2_5`) in µg/m³ next to CO₂, humidity and temperature, as IKEA air-quality sensors report them. With *Brug PM2.5* on (Indstillinger → Luftkvalitet), Smart Auto raises the level above a limit (default 25 µg/m³, one level per 15 µg/m³, highest level 5). PM2.5 only raises the level, and each room can be left out.
- **Larger text in the whole WebUI:** labels, help text, inputs, buttons, tables and cards were 7–11 px and are now roughly 11.5–15 px (settings fields 13–14 px). Cards with several buttons (fireplace, Bål i haven) put the buttons on their own row, and the afterheat dial stacks above its readings when the card is narrow. The unit drawing is unchanged.
- **Compact, symmetric overview:** controls on the right and information on the left, in two columns that end at the same height. Quick Boost, bypass, free cooling, fireplace and Bål i haven are one *Funktioner* card with a row each instead of five separate cards. The decision box under the fan level is hidden on wide screens, where the drawing already shows *Styring nu*. The left holds the unit drawing, indoor climate, diagnostics, energy and the values calculated from a measured T2. On medium screens the right column is wider so the afterheat dial sits beside its readings, and the tiles adapt to the column width. The top bar wraps instead of scrolling sideways on narrow screens. At 2000 px the page went from about 1480 to 1150 px high.
- Changes by Claude AI.

## 1.2.1-beta.12

- **Users and roles:** several WebUI logins, each with a role. *Administrator* can do everything, including users and mail. *Tekniker* gets everything technical (advanced settings, sensors, Teknik, System, Home Assistant, Diagnostik, sniffer, updates, restart and mail) but not user management. *Bruger* gets the daily controls on the overview (mode, level, OFF, Quick Boost, bypass, free cooling, fireplace, Bål i haven, afterheat) and history. Users are managed under Indstillinger → Brugere.
- A technician account can get an **expiry date**, so access ends by itself after a service visit. Accounts can be disabled or deleted; role changes apply to open sessions immediately. The last active administrator cannot be removed.
- The server checks the role on every request; the menu and settings only show what the role may use. The existing owner becomes administrator, and the old login file is only rewritten the next time a user is changed or someone signs in.
- Top bar shows who is signed in, with the role and a log-out button. Indstillinger → Sikkerhed lets every user change their own e-mail, username and password.
- **Mail service (Indstillinger → Mail):** SMTP with presets for Gmail, Outlook.com, Microsoft 365, iCloud and one.com, and a test mail. The SMTP password stays on the Pi and is never sent to the browser.
- **Fault mails** to a list of recipients for the diagnostics alarms (no RS485 connection, frost risk, low recovery, bypass not closing, afterheat without effect, missing 1-Wire sensor, filter, overpressure) and when HCP4 takes over. Choose the minimum severity, a repeat interval while the alarm stays active and whether to mail when it clears.
- **Forgot password:** the login page shows *Glemt adgangskode?* and mails a single-use link valid for 30 minutes to users with an e-mail on their account. Administrators can also send a reset link from the user list.
- Changes by Claude AI.

## 1.2.1-beta.11

- **Air balance (Hus og luftmængde → Luftbalance):** with *Auto* every level keeps its extract percentage and the controller works out the supply percentage so extract is a chosen share (default 5 %, 0–20 %) above supply **in m³/h**, not in percent. The HCH5 fans turn at about 550 rpm at 0 %, so the old fixed 12-point gap gave about 30 % more extract at level 1 but only a few percent at level 6. The balanced percentages are written into the level profiles, so the engine, the house-size plan and Home Assistant all use them. While Auto is on, supply is set by the balance (changing it is refused with an explanation); switching to *Manuel* keeps the last balanced values.
- **Duct ratio:** supply and extract ducts rarely move the same air per rpm. The ratio comes from airflow measured at the valves when both sides are entered, else from the **heat balance of the exchanger** (below), else from a fixed value (1.00 = alike ducts).
- **Heat balance learning:** with a 1-Wire T2 sensor before the afterheat, the Pi compares the extract temperature drop (T3 − T4) with the supply temperature rise (T2 − T1). Only calm, cold periods count: the same fan pair for 30 minutes, then 15-minute windows with at least 8 K between inside and outside, no bypass, fireplace, frost or condensation in the core (dew point from the unit's humidity). Half of the fans' heat (from the power meter in Home Assistant, else a fan model) is taken out and counted as uncertainty. The learned ratio is used once at least 8 windows from two nights agree, follows new windows in small steps and survives summers without cold nights. *Nulstil læring* starts it over.
- **Measured airflow keeps its fan percentage:** a value from the commissioning report is tied to the percentage it was measured at ("ved %"), so the balance can change the level without misusing it. One measured value per side now corrects the airflow estimate on every level.
- **Overpressure alarm:** once the ducts are known (measured or learned), running with more supply than extract for an hour raises an info alarm, except in fireplace mode.
- Settings on a phone: wide tables scroll inside their card instead of widening the page.
- Changes by Claude AI.

## 1.2.1-beta.10

- **New name: Dantherm HCH5 Control.** The project is no longer only passive, so the repository is now `MRDonnii/dantherm-hch5-control` (the old URL redirects, so existing installations keep updating) and the Home Assistant integration is `MRDonnii/dantherm-hch5-control-ha`. Install paths on the Pi are unchanged.
- **Pi no longer hands the bus to HCP4 by mistake:** a late HAC1 acknowledgement of the Pi's own write was counted as a foreign write, which paused control about ten times a day. An 8-byte FC16 frame is now always treated as a response.
- **HAC1 connection no longer flickers:** the Pi's own T2 feed (register 146 = 3) was read as "HAC1 disconnected".
- **Temperature block to HAC1 keeps going:** if reading HAC1's T5 word fails once, the last value (up to 10 minutes old) is used instead of skipping the whole T1–T5 block. The error is logged at most every 15 minutes.
- **Airflow follows the real fan speed:** the air-side afterheat power and recovered heat scale the level's airflow by the actual supply rpm.
- **Who changed what:** every setting change is logged with its source (WebUI user or Home Assistant) and old → new value, shown under Historik.
- Changes by Claude AI.

## 1.2.1-beta.9

- The afterheat confirmation is now a popup over the thermostat card: old and new value, its own −/+ and Fortryd/Bekræft.
- Changes by Claude AI.

## 1.2.1-beta.8

- **Confirm afterheat changes:** +/-, the dial and the power button on the afterheat thermostat only change a draft. A box asks "Skift eftervarme fra 20 °C til 25 °C?" and nothing is sent before **Bekræft** is pressed; **Fortryd** keeps the current setting. A change is no longer sent by itself after a pause.
- Changes by Claude AI.

## 1.2.1-beta.7

- **Afterheat off while the unit is off:** standby and "Bål i haven" now also switch the afterheat off, so the water coil does not heat still air. The previous setting returns when the unit starts again.
- **Afterheat refreshed every 4 seconds again:** the beta.6 exception for outdoor temperatures of 15 °C or more is removed. HAC1 was seen heating at 17.7 °C outdoor, so the 15 °C summer stop is not reliable.
- A missing HAC1 acknowledgement is now logged at most once every 15 minutes, with a count, instead of a traceback on every attempt.
- The air-side afterheat power and recovered heat are 0 while the fans are stopped.
- Changes by Claude AI.

## 1.2.1-beta.6

- **No afterheat writes during the summer stop:** when the outdoor temperature is 15 °C or higher, HAC1 cannot switch the water afterheat on, so the Pi no longer rewrites the afterheat setpoint every 4 seconds. It writes only when the setpoint changes, and the 4-second refresh resumes by itself when it is colder than 15 °C. This removes the repeated "missing FC16 acknowledgement for register 185" errors in the log. The outdoor temperature block (register 180) is still sent so HAC1 keeps seeing the outdoor temperature.
- Changes by Claude AI.

## 1.2.1-beta.5

- **OFF in the level row:** "Ventilatorniveau" now has an OFF button. It opens a popup with presets: 1, 4 or 8 hours, until tomorrow at 07:00, or permanently until switched on again. Pressing a level switches the unit on at that level. The separate "Sluk anlæg" card from beta.4 is gone.
- Popups on the overview (OFF and the temperature history) are centred on the screen again.
- Changes by Claude AI.

## 1.2.1-beta.4

- **Sluk anlæg:** a new card (and in Home Assistant) switches the unit off for 1, 4, 8 or 24 hours or until switched on again. It uses the standby pattern of the HRC2/HCP4 controllers (the verified fireplace sequence with both fans at 0 %), rewritten every second, and restores the previous state when switched on. Boost, bonfire and fireplace cannot start while the unit is off.
- **Bål i haven switches the unit off** for the chosen time instead of running the fans at minimum, and starts it again by itself.
- Changes by Claude AI.

## 1.2.1-beta.3

- **Bål i haven:** a new card under the fireplace function (and in Home Assistant) runs both fans at the lowest speed (extract 11 %, supply 10 %) for 30 minutes to 3 hours (10–480 minutes via the API), closes the bypass, pauses free cooling and boost, and stops by itself. The fireplace function keeps priority.
- **Better airflow calculation:** airflow now follows fan speed (fan law) instead of the fan percentage. On the HCH5 the speed is about 557 rpm at 0 % plus 24 rpm per %, so the low levels move far more air than before. The Pi learns the exact curve of the unit from steady readings. For a 179 m² house, level 3 now covers the requirement, so the house-sized base level becomes 3 and the lowest level 1.
- Changes by Claude AI.

## 1.2.1-beta.2

- Bathroom drying is allowed at night: night mode no longer caps it at the night air-quality level. It still steps down as humidity falls. CO₂ and other rooms stay capped at night as before.
- Changes by Claude AI.

## 1.2.1-beta.1

- Bathroom drying: when bathroom humidity passes its limit, or rises 7 %-points within 10 minutes during a shower, Smart Auto starts at the bathroom's drying level (default 6, the highest) and steps down in proportion as humidity falls from its peak. Normal ventilation takes over below the limit minus the hysteresis. Previously a bathroom only added one level per 5 % RH and was capped at level 4.
- The bathroom setting is renamed "Trin ved udtørring" and explains the behaviour.
- Changes by Claude AI.

## 1.2.0

First stable release of the controller line. Compared with 1.0.1 (passive data bridge), HCH5 Control is now a local controller:

- The Raspberry Pi can become Modbus master with automatic HCP4 arbitration; unknown or unhealthy bus state blocks all writes.
- New WebUI: animated airflow drawing with bypass and afterheat water, dark and light theme, mobile layout, live weather, history, technique, diagnostics, system and settings pages.
- Local Auto, Smart Auto (Home Assistant rooms) and Manual with six fan profiles; weekly schedule, night reduction, holiday mode, free cooling, fireplace mode and bathroom humidity policy.
- Afterheat thermostat, summer stop, T2 before the coil and afterheat water flow/return via 1-Wire.
- Energy today: measured electricity from Home Assistant or the Pi's estimate, estimated afterheat and recovered heat, with approximate kr values.
- Home Assistant sends rooms, power, daily energy and prices through the authenticated controller API (HCH PassiveLink 0.8.0).
- New README with screenshots and GIF, and a Danish getting-started guide (`docs/kom-godt-i-gang.da.md`).
- Changes by Claude AI.

## 1.2.0-beta.83

- Home Assistant can now send the unit's measured kWh today and the current electricity and heat prices through the integration's controller options (HCH PassiveLink 0.8.0-beta.3); no YAML automation is needed. The overview then shows **Strøm i dag · målt** and approximate kr values.
- "Diagnose og energi i dag" shows all five tiles in one row on desktop.
- "Beregnet fra målt T2" moved into the afterheat card beside the indoor climate panel, as a compact 2 × 2 grid, so the overview is lower. The thermostat readings no longer run past the card edge in the narrow right column.
- The documentation link on **Opdateringer** points at the maintained branch.
- Changes by Claude AI.

## 1.2.0-beta.82

- Daily electricity (measured when HA supplies it, otherwise estimated), afterheat and recovered heat with approximate kr values from the current electricity and heat prices. Recovered heat × heat price is shown as a theoretical value, not a saving on the bill.
- **Opdateringer** links to the HA integration and the dashboard card in HACS and to the new setup guide `docs/energy-and-ha.da.md`.
- The afterheat water flow goes straight up into the afterheat coil instead of running under the HAC1 unit.
- New README screenshots and an animated GIF of the overview.

## 1.2.0-beta.81

- The content security policy allows the weather APIs used by the top bar.

## 1.2.0-beta.80

- Live weather and outdoor air status in the top bar.
- The afterheat water flow follows the incoming air.

## 1.2.0-beta.79

- The afterheat card is now a thermostat: a round 10–35 °C scale you can drag or tap, − / + and an on/off button that remembers the last setpoint. The arc glows orange while HAC1 heats, turns amber during the summer stop (with the reason), blue when ready and grey when off. Beside it: air before and after the coil, the lift, and what HAC1 has registered. One command is still sent once you let go.
- Changes by Claude AI.

## 1.2.0-beta.78

- The afterheat water flow and return are chosen under Indstillinger → Følere like the other sensors ("Eftervarme · frem" and "Eftervarme · retur", one sensor each). Until a choice is saved the 1-Wire service's own pairing is shown. The choice is published on `/api/onewire/water`, answered only on the Pi itself, and the 1-Wire service follows it (and saves it) when it runs alongside; without the WebUI the service works as before.
- Changes by Claude AI.

## 1.2.0-beta.77

- Indstillinger → Følere lists all 1-Wire sensors, including the afterheat water flow and return. Those two show their temperature and a fixed role; the 1-Wire service keeps owning them and they cannot be given another role. A flow or return sensor that stops answering now also raises the missing-sensor alarm.
- Changes by Claude AI.

## 1.2.0-beta.76

- The T3 and T5 setpoints are removed from the overview. They were only stored locally and never sent to the unit. The controller still accepts the fields so older Home Assistant versions keep working.
- Changes by Claude AI.

## 1.2.0-beta.75

- Diagnostics and protection. The controller now watches the unit and raises alarms once a condition has lasted a while, and clears them on its own: frost risk in the exchanger (exhaust T4 near 0 °C), low heat recovery, supply- and extract-side recovery disagreeing, the bypass not closing, the afterheat calling without warming the air, a 1-Wire sensor with a role not answering, no healthy RS485 bus, and the fans drawing more power than with a clean filter. The overview shows active alarms at the top.
- Fan power and filter: with a power meter on the unit (from Home Assistant) the controller computes the specific fan power, W per m³/s, and learns the clean-filter value per fan level; a filter reset starts it over. The overview shows how much more power the fans use than with a clean filter.
- Energy: recovered heat, afterheat and the unit's own consumption are counted as kWh totals that survive restarts, plus today's values and how many times its own power the unit recovers. Stored in `diagnostics.json` next to the controller state.
- Changes by Claude AI.

## 1.2.0-beta.74

- The unit's electrical draw from a power meter in Home Assistant (e.g. a Shelly on the unit's supply) is shown in the overview as "Forbrug". Home Assistant sends it on `/api/controller/signals` as `unit_power_w`, leased like the fireplace signal, so a stale value disappears on its own. Sending only the power leaves the fireplace signal untouched.
- Changes by Claude AI.

## 1.2.0-beta.73

- With a measured T2 before the afterheat coil the controller now computes: recovery on the supply side, (T2 − T1) / (T3 − T1), which is where the heat ends up; the heat the exchanger hands to the supply air in W; the afterheat lift T2AH − T2; and the heat the afterheat coil adds to the air in W. Watts use the supply airflow of the running fan level (measured if entered under sizing, otherwise from the fan profile), which is reported as well. Without a T2 sensor these stay empty.
- The overview shows the four values under "Beregnet fra målt T2", and the loft temperature as a status pill when a sensor has the "Loftrum" role.
- Changes by Claude AI.

## 1.2.0-beta.72

- Extra 1-Wire sensors: any DS18B20 soldered onto the Pi's 1-Wire bus beyond the afterheat water flow/return pair appears under Indstillinger → Følere, where it gets a role and a name. "T2 · før eftervarme" becomes the measured T2 in the supply duct before the coil; "Loftrum" and own names are reported to Home Assistant through the controller state. The water flow/return sensors stay with the 1-Wire service.
- The drawing labels T2 on the duct between the unit and the afterheat coil: "T2 · målt" from the sensor, otherwise "T2 · beregnet" from T1, T3 and the recovery.
- "Luft før varmeflade" no longer shows the unit's T2 register, which only repeats T2AH; it is empty until a T2 sensor is fitted, and the estimate is reported separately.
- Changes by Claude AI.

## 1.2.0-beta.71

- Fix the light theme. The dashboard layer used fixed dark colours, so in light theme the page background, top bar, cards, status pills, active buttons and several panels stayed dark while the text turned dark. Every page now takes its colours from the light theme tokens, and the unit drawing uses the same light palette as the Home Assistant card. The sidebar stays dark on purpose; the dark theme is unchanged.
- Changes by Claude AI.

## 1.2.0-beta.70

- Fix the unit's T2 staying frozen with the Pi as master. With the external HAC1 afterheater the HCH5 has no live T2 of its own: HCP4 read HAC1's T2AH and wrote it to the unit (register 146=3, then 147=T2AH) every ~3 s, and the unit reported that as T2. The Pi now does the same, only as master and only with a fresh T2AH, so T2 on the unit, in the HAC1 temperature block and in Home Assistant follows the real supply air again. Found in the 2026-09-23 bus captures: 402 of 415 writes were read back as the next T2.
- Air colours follow temperature and are relative to the warmest and coldest air in the drawing, so the warm side of the exchanger is always redder than the cold side; they fade through the core and the afterheat coil. The supply between core and coil follows T2AH while the afterheat is off.
- The exchanger is drawn solid; tapping it shows the air passing through for a minute. Tapping the recovery value opens its 24-hour history.
- Changes by Claude AI.

## 1.2.0-beta.69

- The water coil shows the water flowing while the afterheat is active: light bands and small bubbles move from the flow pipe through the coil to the return, and the water stands still otherwise. When flow and return differ, the hotter end is red and the water fades through orange to blue at the colder end; equal temperatures give one colour from blue (cold) through orange to red (hot).
- Changes by Claude AI.

## 1.2.0-beta.68

- Water coil colours follow the water temperature from flow to return: the coil tube no longer sits on a fixed brown outline that made it look hot regardless of the readings, and the colour scale is finer between 15 and 35 °C where the coil normally runs. Equal flow and return temperatures give the same colour all the way round.
- Changes by Claude AI.

## 1.2.0-beta.67

- House and airflow: the base level is chosen with an Auto/Manuel switch instead of a checkbox. Auto uses the level calculated from the house size (shown next to the switch); Manuel shows the Normal level field right there so you can set it yourself.
- Changes by Claude AI.

## 1.2.0-beta.66

- House and airflow: the calculation (volume, requirement, base level, lowest level and the level table) now follows the fields while you type, so you can see what a different house size does before saving. Control still uses the saved values.
- The measured-airflow fields show the estimate for each level in grey, so the table is no longer a column of empty boxes; type a measured value to replace it.
- Changes by Claude AI.

## 1.2.0-beta.65

- CO₂ calibration: a new setting under Indstillinger → Air quality adds a fixed offset (−1000 to +1000 ppm) to the unit's own CO₂ sensor, so it can be matched to trusted room sensors. Smart Auto and Local Auto control on the corrected value, and the WebUI, MQTT and Home Assistant show it. The raw reading stays available as `co2_raw`, and the setting shows raw and corrected values side by side.
- Changes by Claude AI.

## 1.2.0-beta.64

- Afterheat room control defaults to Automatic: the average of the Home Assistant rooms that have a temperature, leaving out bathrooms and rooms used as stove or outdoor sensors, and T3 extract air only when no such room exists. Every installation adds its own rooms in the HCH PassiveLink integration; the WebUI explains where and shows which source is used right now.
- Changes by Claude AI.

## 1.2.0-beta.63

- Preserve HAC1 register 184 when refreshing T1–T5. A disconnected HRC2 room sensor is no longer replaced with T3 extract temperature in the T5 register. If HAC1's T5 word cannot be read, skip that temperature-block write.

## 1.2.0-beta.62

- The overview diagram shows a "Styring nu" panel below T4: what currently decides the ventilation (Smart Auto, Local Auto, night, vacation, Quick Boost, free cooling, dry-air protection, fireplace or HCP4), the level and the reason in plain Danish, e.g. "CO₂ 722 ppm ved anlæggets egen føler".
- Changes by Claude AI.

## 1.2.0-beta.61

- Afterheat room control now uses T3 extract air (the house average, always measured by the unit) by default. The HRC2 T5 sensor stays selectable but is marked unreliable, because it is not updated once the Pi replaces HCP4.
- Changes by Claude AI.

## 1.2.0-beta.60

- Split Indstillinger into sections (House and airflow, Air quality, Moisture and dry air, Night, Afterheat, Free cooling, Fireplace and stove, Interface, Security). Every field has an explanation, and the page follows a new Dansk/English language choice under Interface.
- House sizing: enter heated floor area, ceiling height, bathrooms and utility rooms. The controller calculates the BR18 requirement (0.3 l/s per m² plus wet-room extract), estimates airflow per level from the HCH5's 375 m³/h, accepts measured airflows from the commissioning report, and can set the base level and a reduced minimum that night, vacation and dry-air protection never go below.
- Humidity by absolute water content: with an outdoor humidity source, the humidity demand is ignored when outdoor air would not dry the house. Dry-air protection caps the level when indoor air is dry and CO₂ is fine.
- Afterheat can follow the room temperature (T3 extract air by default, the average of Home Assistant rooms, one room, or the HRC2 T5 sensor, which is unreliable without HCP4): the supply setpoint moves one degree at a time between a lowest and highest value. Only the existing afterheat setpoint write is used.
- Automatic fireplace mode held by a stove temperature (with start/stop hysteresis) or an external switch via `POST /api/controller/signals`, with afterrun and a maximum duration. Turning fireplace mode off manually waits until the signal clears.
- Home Assistant rooms used as stove or outdoor sensors never drive air-quality decisions.
- Changes by Claude AI.

## 1.2.0-beta.59

- Add a water afterheat coil drawing, chosen under Indstillinger → Eftervarme (Elvarmeflade / Vandbåren varmeflade). The copper coil and its flow and return pipes are tinted by the measured water temperatures, and the water only moves while the afterheat is active. The choice is stored in the controller config as `afterheat_coil` and never triggers RS485 writes.
- Move the HAC1 controller onto the RS485 line between the unit and the Raspberry Pi, clear of the coil, and reroute its frost and valve leads; with the water coil the valve sits on the return pipe.
- Changes by Claude AI.

## 1.2.0-beta.58

- Keep the admin service available when a saved CPU power profile is unsupported on another Raspberry Pi model.

## 1.2.0-beta.57

- Rework the System page with clearer resource and service status, selectable persistent Raspberry Pi power profiles, Wi-Fi scanning and secure Wi-Fi login from the authenticated WebUI.
- Detect network boot and local disk/SD boot separately. Keep Ethernet preferred when both Ethernet and Wi-Fi are connected.
- Persist Wi-Fi profiles for NFS boot where NetworkManager's plugin and profile directories require RAM-backed mounts; normal SD-card installations use NetworkManager's standard persistent storage.

## 1.2.0-beta.56

- Serve the branding images before login from the controller WebUI server used on the Raspberry Pi.

## 1.2.0-beta.55

- Add matching HCH PassiveLink branding to the WebUI navigation, login, favicon and touch icon. Make image assets available before and after login.

## 1.2.0-beta.54

- Remove the leftover dashed T2AH sensor lead to the removed marker beside the afterheat coil.

## 1.2.0-beta.53

- Remove the small duplicate T2AH temperature pin beside the afterheat coil; keep the large T2AH reading on the supply-air pipe.

## 1.2.0-beta.52

- Remove the T2-before-afterheat and HRC2 room T5 readouts from the HCH5 overview card and mobile summary while their readings are unreliable. This is display-only; the gateway values and controller measurements are unchanged.
- Keep T2AH, frost, T1, T3, T4, and afterheat-water readings on the card.

## 1.2.0-beta.51

- Enable read-only active temperature polling by default in the controller-aware gateway, while preserving `serial.active_reads_enabled: false` as an opt-out. Pause Pi polls when HCP4 sends valid FC03/FC04 reads or FC06/FC16 writes, and resume only after the configured quiet timeout.
- Track HCP4 read requests separately from response frames and ignore echoes of the Pi's own active reads, so automatic bus arbitration does not mistake the Pi's polling for HCP4 activity.
- Keep T3/T5 setpoints local-only until verified hardware write mappings are available.

## 1.2.0-beta.50

- Hide T2, T2AH, HAC1 frost, and HRC2 T5 readings when no valid sample arrives for 45 seconds; stale and unverifiable historical readings appear as gaps.
- Prevent temperature diagram fallbacks from displaying T2 as T2AH or extract temperature as room/T5.
- T3/T5 setpoints remain local-only until verified hardware write mappings are available.

## 1.2.0-beta.49

- Click any temperature reading in the HCH5 unit overview to see its last 24 hours in a popup. The chart shows values and time at the hovered point; the popup works with mouse, touch and keyboard.
- The afterheat-water card is larger and shows Frem, Retur and Afkøl (Frem minus Retur). Each reading has its own history graph.
- Store the T2AH and frost readings in the existing bounded history database. Their graphs fill from the first sample after this update; older samples cannot be reconstructed.

## 1.2.0-beta.34

- The exchanger now says when the bypass damper travels: "Åbner bypass" or "Lukker bypass" with how far open it is in % (the damper's own 0-255 readback) and a bar that follows it, while the damper blade, fog cross-fade and actuator animation keep running. A forced-open request shows "Åbner bypass" from the moment it is read back, because the real damper is slow: on the live unit it took 181-189 s from On to fully open in four runs and about 3 minutes to close, and the reported position moves in coarse steps that can hold for over a minute. The Bypass-styring card and the Teknik page show the same %.
- Better 3D in the unit drawing: the far-end outdoor-air and exhaust ducts run off backwards, narrowing and fading out before their open ends come into view, with T1/T4 where the air fades out; the fans are seen slightly from behind at an angle, with drum and motor can; the core and the filters show their depth in the cabinet's projection, and the open front shows the cabinet's floor and right-hand wall.
- All labels and readings in the drawing are considerably larger, the drawing fills the card width without empty bands, and the readback row below it stacks its texts so they no longer wrap.
- Fixes the afterheat coil's pipes, which were never drawn since 1.2.0-beta.22 because their SVG path was malformed; they now glow when HAC1 heats.

## 1.2.0-beta.33

- Keeps the afterheat card compact during the summer stop: the lockout notice replaces the RS485 selection and the detail line instead of being added below them, and it is sized to the card. Temperatures keep their value and "°C" on one line.

## 1.2.0-beta.32

- Fixes the unit's left end panel looking like an open door: the top and the afterheat end are now drawn in one consistent oblique projection (depth going up-left) as closed metal faces, with the duct stubs leaving the end panel.
- The diagram is seen from the afterheat end: a slight perspective turns the exhaust end away from the viewer while the afterheat side stays in front.

## 1.2.0-beta.31

- The afterheat card on Overview now says plainly when HAC1 is locked by the 15 °C outdoor summer stop ("Spærret af HAC1: udetemperaturen er … Eftervarmen tænder først, når det er under 15 °C ude"), the status reads "Spærret af sommerstop" instead of "Inaktiv", and the diagram shows a "Sommerstop · ude ≥ 15 °C" badge on the HAC1 coil and "Spærret" in the readback row.
- Animated bypass damper: the blade on the lower fan motor turns with the damper position (`bypass_raw`/255), the extract fog cross-fades from the core route to the bottom channel as it opens and back as it closes, the channel lights up with the position, and the orange actuator pulses while it moves. The callout and readback show "Åbner…"/"Lukker…" during travel. Direction follows the position change (the unit opens the damper by itself in Auto), and a damper that jumps straight from closed to open is still shown travelling over 2.6 s.

## 1.2.0-beta.30

- Redraws the unit interior from photos and CAD of the real HCH5: the core is now the elongated hexagonal counter-flow exchanger with its P1-P4 ports (P1 outdoor in and P4 exhaust out on the right, P3 extract in and P2 supply out on the left), the filter cassettes stand slanted in the top corners, the supply fan sits between the outdoor filter and P1, and the extract fan sits after P4 at the bottom right. The old chamber grid is gone.
- The bypass damper now sits on the lower (extract) fan motor with its orange actuator at the bottom. In bypass, the extract air leaves the core out and runs along the highlighted channel beneath it, through the open damper and the extract fan to exhaust; supply always crosses the core.
- The bypass status callout sits by the damper, and the RS485 cable leaves the unit's control box at the bottom left.

## 1.2.0-beta.29

- Restores the 1.2.0-beta.23 updater hotfixes that the afterheat beta line (beta.26-28) was branched without: the admin service may write its state directory again, `update.sh` no longer write-probes `/var/lib/dantherm-hch5-ha` inside the admin sandbox (the cause of "install: cannot change owner ... Read-only file system" when updating from beta.27 to beta.28), and a manual update check bypasses the 5-minute cache so new betas appear immediately.
- Brings in beta.23's canonical T1-T4 publishing and HAC1 180-209 snapshot mapping (T2 before the coil, T2AH after it, frost sensor).

## 1.2.0-beta.28

- Mirrors the Overview unit diagram to match the real HCH5: outdoor air (T1) and exhaust (T4) connect on the right, where both fan motors sit (supply fan in the outdoor stream before the exchanger, extract fan in the exhaust stream after it); extract (T3) and supply connect on the left, where the supply duct feeds the external HAC1 afterheat coil.
- Duct stubs now leave the cabinet sideways as short horizontal pipes instead of round openings pointing at the viewer.
- Fixes the fog bands being cut off flat at the top and bottom: the fade mask used the default region of 120% of the fog group's geometric height, far smaller than the wide blurred bands.
- New fan impellers: seven backward-curved blades, metallic hub and a motion-blur disc while running, spinning around the hub without wobble.
- Adds the wiring: the RS485/Modbus RTU cable from the unit's control box to the HAC1 controller and the Raspberry Pi (data pulses while the bus is healthy), plus HAC1's signal wires to T2AH, the frost sensor and the valve.

## 1.2.0-beta.27

- Fixes Pi losing RS485 mastership every ~12 s while writing afterheat: HAC1 does acknowledge each FC16 block (~50 ms), but the ack was read 0.8 s late, fell outside the own-echo window and was mistaken for an HCP4 write, so the setpoint block was blocked. The ack is read immediately again and identified by its six header bytes, because HAC1 often garbles or drops its last CRC byte; a missing ack retries the block once.
- T5 (the HRC2 remote room sensor) never blocks afterheat any more: the value HAC1 holds is kept, falling back to T3 extract air.
- Documents and exposes HAC1's outdoor lockout: afterheat never switches on at 15 °C outdoor or above, whatever the setpoint. The controller state reports `actual_afterheat_outdoor_lockout`, and the Teknik page shows it as "Sommerstop", so a missing heat demand above 15 °C is not debugged as a fault.
- The afterheat +/- stepper now updates immediately and sends one command about 1.2 s after the last press, instead of saving and waiting for every single step.

## 1.2.0-beta.23

- Fixes the afterheat setpoint write failing with "missing FC16 afterheat echo": a missed echo on a live RS485 bus is now retried (fresh re-read + rewrite, up to 3 attempts) instead of failing on the first transient miss. The verified write frame and identity checks are unchanged.
- Fixes a CSS specificity bug where `overview.css` silently reintroduced a dashed pattern on top of the solid fog styling in `pro-dashboard.css`, which is exactly what made the airflow look thinner in some spots than others. Fog styling now lives solely in `pro-dashboard.css`.
- Redesigns the duct/temperature-port integration: normal-mode ducts extend further past the cabinet, and the four temperature readouts (T1/T3/T4/T2AH) are now semi-transparent duct-cap plates centred exactly on the flow centreline, so the fog visibly runs through them and fades out gradually afterwards via the existing mask, instead of the readouts floating separately from a flow that faded out well before reaching them.
- Investigated the "before heater" (T2) sensor: found that beta.22's `controller_runtime.py` already reads a canonical `supply_temperature` key (falling back to legacy `supply_temp`) for sensor identity independent of bus master, but `dantherm_gateway.py` never actually published that key — an incomplete migration, not a removed sensor. Completed it: both the passive (HCP4) and active (Pi-master) temperature-decode paths now publish `supply_temperature` plus a `temperature_source`/`temperature_sample_monotonic` pair, with a regression test covering it.

## 1.2.0-beta.17

- Reroutes the normal-mode supply/extract paths through the exact exchanger rotation center so they cross it as a clean X, matching real cross-flow.
- Removes the dash pattern from the fog layers so the smoke is one continuous, evenly solid band the whole way — no more thin/thick patches — using the previously densest opacity throughout.
- Enlarges the outdoor/exhaust/extract/supply duct ports, and fades the fog out with a mask as it approaches the ends of the flow paths instead of ending abruptly.

## 1.2.0-beta.16

- Builds the Teknik and System pages in the same visual style as Overview/Historik, both read-only: Teknik shows master arbitration, hardware-write safety state, the active decision and its reason, Smart Auto input freshness and hardware readbacks (from the existing `/api/controller/state`); System shows Pi CPU/memory/disk, network, service health (gateway/1-Wire/SSH) and version status (from the existing `/state.json` and update-check).

## 1.2.0-beta.15

- Fixes `update_check_failed: HTTP Error 403` from GitHub's unauthenticated API rate limit: `update_info()` now caches the version/build check for 5 minutes (shared across all WebUI tabs/sessions in the process) and falls back to the last known-good result instead of failing the request when GitHub is rate-limited or unreachable.

## 1.2.0-beta.14

- Replaces the thin dashed air-flow streaks in the Overview unit diagram with wide, heavily blurred, layered fog/mist bands that drift slowly through the whole heat-exchanger face, closer to how air actually spreads across it. A faint dashed guide line is kept for a clear sense of direction.

## 1.2.0-beta.13

- Builds the Historik page in the same visual style as Overview: range selector (1h/6h/24h/7d/30d), temperature, water, fan, CO₂ and heat-recovery charts backed by the existing `/history.json` sample store. Shows "Ingen data" instead of any fake values when a range has too few samples.

## 1.2.0-beta.12

- Fixes `unexpected afterheat source block` on real hardware: word 185 was only ever verified on bit 0, but live HAC1 traffic sets extra unrelated status bits (observed 8193 = 0x2001). The identity check, the passive parser and the setpoint poller now all check bit 0 instead of requiring an exact 1; word 187=15 stays a required constant and every other live word is preserved unchanged.

## 1.2.0-beta.11

- Slows the Overview air-flow and fan animations to a calm, subtle pace with less glow; direction stays clear, RPM still scales it moderately.
- Fixes afterheat setpoint writes (`unexpected afterheat source block`) by retrying the read/identity check instead of failing on the first transient bus mismatch; identity safety check unchanged.
- Splits bypass UI into requested (Auto/On) and actual (Lukket/Åben/Bevæger sig) state using reg68 request vs. the fn4 damper-position readback, and disables the buttons while the actuator is moving.

## 1.1.0-beta.1

- Makes the Pi an always-on controller candidate while HCP4 retains absolute priority.
- Enforces `master == PI_MASTER` at the serial-write boundary and shortens own-echo matching to 0.2 seconds.
- Adds dynamic Smart Auto metadata, priorities, monitor-only rooms, six-level demand and local-sensor combination.
- Adds a non-destructive `--beta` installer path for the controller-aware service and preserves controller/login state.
- Keeps bypass status read-only because no verified write sequence was found.

## 1.0.1 — 2026-09-21

- Added a one-click, single-file `.txt` debug report under Diagnostics.
- Bundled current PassiveLink state, service journals, seven days of system warnings, kernel warnings, Pi health, disk, memory and network status.
- Added bounded output, fixed read-only command allowlisting, concurrent-generation protection and automatic credential redaction.
- Added diagnostics tests and installation/privacy documentation.

## 1.0.0 — 2026-09-21

- Initial stable standalone WebUI release.
- Responsive live airflow, bypass, recovery and after-heater visualisation.
- Light/dark themes, history, diagnostics and state icons.
- First-user setup, login, account changes, logout and guarded login disable flow.
- Allowlisted Raspberry Pi power, service and CPU-profile controls.
- Home Assistant/HACS integration links.
- One-command Raspberry Pi OS, Debian and Ubuntu installer.
- Bundled receive-only 19200 8E1 gateway and RTU decoder with raw TCP mirroring for Home Assistant.
- Danish RS485 wiring, firewall, verification, upgrade and uninstall guide.
