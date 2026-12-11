# Registerliste: HCH5 MK1, HAC1 og HCH5 MKII

Denne side samler de Modbus-registre, som projektet bruger, og hvad vi ved om dem. Det meste er fundet ved at lytte med på bussen (sniffe), mens det originale panel (HCP4) eller fjernbetjeningen (HRC2) styrede anlægget, og derefter afprøvet live med Pi'en som styring. Dantherm udgiver ingen registerliste for HCH5 MK1 eller HAC1, så alt her er målt eller udledt. Er du i tvivl, så stol på status-kolonnen.

## Bussen

- **Bus:** RS485, Modbus RTU, 19200 baud, 8E1, CRC16 (poly `0xA001`). Der er én master ad gangen.
- **Slaver:** `KNOWN_SLAVES = {1, 0x40}`
  - Slave `1` = HCH5-hovedenheden (i koden kaldt "unit").
  - Slave `0x40` (64) = HAC1, styringen til eftervarmefladen.
- **HCP4 og HRC2** er panelet og fjernbetjeningen. De er mastere på bussen og har ingen egne slave-registre. Pi'en efterligner dem, når den styrer. HRC2's temperaturføler ses i HAC1-register 184.
- **Funktionskoder:** `FC03` (læs holding), `FC04` (læs input), `FC06` (skriv ét register, kun til slave 1), `FC16` (skriv flere registre, kun til slave `0x40`).
- **Adresser** er 0-baserede, præcis som de står i rammen på bussen.
- **Temperaturer** er signed 16-bit i hundrededele grader (to-komplement): rå `2190` = 21,90 °C. `0x7FFF` og `0x8000` betyder "ingen føler". Gyldigt område -35..100 °C, medmindre andet står.

## Status-forklaring

| Status | Betydning |
|---|---|
| **Live** | Bekræftet live: Pi'en har skrevet eller læst det, og virkningen er set på anlægget, displayet eller ved en fysisk test. |
| **Sniffet** | Set i trafikken fra HCP4/HRC2 og matchet mod displayet, men ikke afprøvet yderligere. |
| **Kode** | Står kun i koden. Ingen måling på dette anlæg. |
| **Usikker** | Betydningen er gættet eller kun delvist forstået. |

"Live + Sniffet" betyder, at registret både er set i trafikken og brugt/afprøvet live af Pi'en.

Kolonnen **L/S** viser L = læses, S = skrives. Kilderne er filer i repoet, hvor `gateway/` er udeladt for de tre hovedfiler: `dantherm_gateway.py`, `passivelink_parser.py` og `mk2.py`.

## HCH5-hovedenhed (slave 1), input-registre (FC04)

| Adresse (dec / hex) | Type/FC | Skala/enhed | Betydning | L/S | Status | Kilde |
|---|---|---|---|---|---|---|
| 0 / `0x0000` | FC04 | 1/100 °C | T1 udeluft | L | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 1 / `0x0001` | FC04 | 1/100 °C | T2 indblæsning. Med HAC1 har enheden ingen egen T2-føler her: den viser den værdi, der skrives i register 147. | L | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 2 / `0x0002` | FC04 | 1/100 °C | T3 udsugning | L | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 3 / `0x0003` | FC04 | 1/100 °C | T4 afkast | L | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 4 / `0x0004` | FC04 | rå 0..255 | Bruges som fugt: RH % = rå × 100 / 255, målt ved følerens temperatur og omregnet til udsugningstemperaturen. Hedder også `heat_recovery_efficiency` i koden. Se *Ikke afklaret*. | L | Usikker | `dantherm_gateway.py`, `passivelink_parser.py` |
| 5 / `0x0005` | FC04 | o/min | Udsugningsventilatorens omdrejninger | L | Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 6 / `0x0006` | FC04 | o/min | Indblæsningsventilatorens omdrejninger. Det eneste sted, hvor anlæggets egen frostsikring af veksleren ses på denne MK1: ved T4 omkring 1,5-3 °C holdes indblæsningen fx på ca. 885 o/min (ca. 14 %), uanset om Pi'en skriver 17 eller 29 % (set 2026-11-25, 2026-12-05 og 2026-12-10). Pi'en genkender det på statuskoden i register 8 og, som reserve, ud fra omdrejningerne (`unit_frost.py`). | L | Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 7 / `0x0007` | FC04 | kode | Bypass-spjældets faktiske tilstand (ikke en position): `0` lukket, `64` åbner, `32` lukker, `255` åben. Kører ca. 180 s hver vej. | L | Live | `dantherm_gateway.py`, `passivelink_parser.py` |
| 8 / `0x0008` | FC04 | rå | Statuskode. `2` = normal drift. `5` = anlæggets egen frostsikring skruer ned for tilluften, så veksleren ikke fryser til. Bekræftet live 2026-12-11: `5` hele natten, mens tilluften blev holdt nede, og tilbage til `2` i samme minut som tilluftens omdrejninger kom op igen (kl. 04:08); `2` i alle varme målinger fra september og oktober. Bruges siden 1.14.0-beta.24 som det første tegn på anlæggets frostsikring (omdrejningerne er reserven). Andre værdier er ikke set. | L | Live | `dantherm_gateway.py`, `passivelink_parser.py`, `unit_frost.py` |

Register 0..3 og 4..8 læses som to blokke. Temperaturerne blev matchet mod HRC2-displayet 2026-07-15. Bypass-koderne blev tjekket mod det fysiske auto-bypass 2026-07-17, og koderne for åbner/lukker blev målt 2026-09-23.

## HCH5-hovedenhed (slave 1), holding-registre (FC03 / FC06)

| Adresse (dec / hex) | Type/FC | Skala/enhed | Betydning | L/S | Status | Kilde |
|---|---|---|---|---|---|---|
| 66 / `0x0042` | FC03 / FC06 | % 0..100 | Udsugningsventilatorens setpunkt. Læses sammen med 67 som 2 ord. | L/S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 67 / `0x0043` | FC03 / FC06 | % 0..100 | Indblæsningsventilatorens setpunkt. Pi'en skriver 67 før 66, ligesom HAC1. Pi'en genkender det, hvis enheden selv sænker værdien under den skrevne (enhedens egen frostsikring). Denne MK1 gør det ikke: 67 læses tilbage som skrevet, og frostsikringen ses kun på omdrejningerne (FC04 register 6). | L/S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 68 / `0x0044` | FC03 / FC06 | `0` / `255` | Bypass-ønske: `0` = fra/auto, `255` = til/åben. Er ikke det samme som spjældets faktiske tilstand (FC04 register 7). Andre værdier logges som ugyldige. | L/S | Live (læses tilbage efter skrivning) | `dantherm_gateway.py`, `passivelink_parser.py` |
| 76 / `0x004C` | FC03 / FC06 | flag | Specialtilstand: `1` sammen med udsugning 0 betyder pejs (indblæsning > 0) eller standby (indblæsning 0). `0` = normal. | L/S | Live + Sniffet (kun `0` og `1` kendt) | `dantherm_gateway.py`, `passivelink_parser.py` |
| 143 / `0x008F` | FC06 | kommandokode | Kommandoregister fra HRC2/HCP4. Se tabellen over koder nedenfor. | S | Live + Sniffet (betydning udledt af rækkefølger) | `dantherm_gateway.py`, `passivelink_parser.py`, `docs/HCP4_REPLACEMENT_TEST.md` |
| 146 / `0x0092` | FC06 | kode | HAC1-tilkobling / valg af T2-kilde. Pi'en skriver `3` lige før hvert register 147. `0` = ikke forbundet, `1` = forbundet (set fra andre skrivere). | S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 147 / `0x0093` | FC06 | 1/100 °C | T2 til enheden = den valgte luft efter varmefladen, skrevet ca. hvert 3. sekund: Pi'ens egen 1-wire-føler efter fladen, når den er valgt og virker, ellers HAC1's T2AH (register 205). Før 1.14.0-beta.18 altid T2AH. Enheden melder værdien tilbage som T2 (FC04 register 1). Blev tidligere fejlagtigt tolket som rumtemperatur. | S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 168 / `0x00A8` | FC06 | måneder 3..12 | Filterperiode (3 = 90 dage, 12 = 360 dage). Gælder kun, når den skrives inden for 2 s efter 143 = `168`. Kun set fra HCP4. Pi'en skriver den ikke, men gatewayen tolker en sådan skrivning som nulstilling af filteret (indstillingen kan være slået fra). | S | Sniffet | `dantherm_gateway.py`, `passivelink_parser.py`, `docs/MODERN_CONTROL_ROADMAP.md` |
| 1024..1029 / `0x0400`..`0x0405` | FC03, 6 ord | se nedenfor | Enhedens filtertæller | L | Live | `dantherm_gateway.py` |
| 1032..1035 / `0x0408`..`0x040B` | FC03, 4 ord | rå | Ukendt blok. Læses kun for at gøre som HCP4 og udgives rå som `mk1_block_1032`. | L | Usikker | `dantherm_gateway.py` |

### Kendte ventilatortrin (register 66 / 67)

| Trin | Udsugning (66) | Indblæsning (67) |
|---|---|---|
| Slukket / standby | 0 | 0 |
| Trin 1 (også nat) | 25 | 13 |
| Trin 2 | 55 | 43 |
| Trin 3 | 85 | 73 |
| Boost | 100 | 88 |
| Pejs | 0 | > 0, med register 76 = `1` |

Ved pejs skriver HRC2 i rækkefølgen 68, 76, 67, 66 (fra en ren HRC2-optagelse).

### Koder i register 143

| Værdi | Betydning (udledt af optagelser) |
|---|---|
| `168` | Filterperiode: efterfølges af en skrivning til register 168 |
| `172` | Overgang: ind i eller ud af manuel, auto-afslutning. `172` uden en `189`/`200`/`205` lige før, efterfulgt af 25/13, betyder nat. |
| `176` | Generisk afslutning, sendes før hvert manuelt valg |
| `189` | Manuelt trin 3 / manuel tilstand |
| `200` | Eksplicit AUTO (gentages) |
| `205` | Eksplicit AUTO / auto-bypass (set live 2026-07-15 som `205` efterfulgt af `172`). Kilderne beskriver den lidt forskelligt, se *Ikke afklaret*. |

Rækkefølger, som Pi'en gentager:
- **AUTO:** 143 = `200` × 3, 143 = `172` × 3, derefter ventilatorparret to gange.
- **Manuel:** 143 = `176`, (`172` hvis man går ind i manuel), `189`, derefter ventilatorparret to gange.

Koderne er udledt af to komplette HRC2-optagelser (2026-07-15) og en kontrolleret nattest med HCP4. Der findes ingen officiel beskrivelse.

### Filtertæller (register 1024..1029)

| Ord | Betydning |
|---|---|
| 1024 | Altid `1` (markør) |
| 1025 | Filterperiode i måneder (3..12) |
| 1026 | Filterlevetid 0..255 (255 = 100 %). Falder 1 for hver 1/255 af perioden, dvs. 34,4 timer ved 12 måneder (730 timer pr. måned). |
| 1027 | Timer siden filteret blev nulstillet (0..20000) |
| 1028, 1029 | Altid `0`, ukendt |

Bekræftet 2026-10-02 med nulstillingsknappen på enheden: `[1, 12, 249, 235]` blev til `[1, 12, 255, 0]`, uden at der blev sendt noget på bussen. En strømafbrydelse nulstiller den ikke. Der kendes ingen skrivning, der nulstiller tælleren.

## HAC1 (slave 0x40)

| Adresse (dec / hex) | Type/FC | Skala/enhed | Betydning | L/S | Status | Kilde |
|---|---|---|---|---|---|---|
| 100 / `0x0064` | FC03 | rå | Ukendt, læses sammen med 101 | L | Usikker | `dantherm_gateway.py` |
| 101 / `0x0065` | FC03 | trin | HAC1's udgangstrin til eftervarmeventilen. Skifter højst ±1 pr. regulerings-tick på ca. 60 s: op når T2AH er under setpunktet, ned når T2AH er ca. 1 K over. Se *Ikke afklaret* om området og spændingen pr. trin. | L | Live (læses af Pi'en; betydningen er udledt af forsøg, se *Ikke afklaret*) | `dantherm_gateway.py`, `controller_runtime.py`, `tests/data/hac1_exp_*.csv` |
| 180 / `0x00B4` | FC03 / FC16 | 1/100 °C | T1 udeluft. HAC1 bruger den til at spærre eftervarmen ved 15 °C udetemperatur. Pi'en begrænser ordet, mens frostlåsen er aktiv. | L/S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 181 / `0x00B5` | FC03 / FC16 | 1/100 °C | T2 indblæsning (før eftervarmefladen). HAC1 regulerer ikke på dette ord, men på register 205. | L/S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 182 / `0x00B6` | FC03 / FC16 | se note | T3 udsugning i følge skrivekoden. Parseren læser det som valgfrit rum-termostat-setpunkt. Se *Ikke afklaret*. | L/S | Usikker | `dantherm_gateway.py`, `passivelink_parser.py` |
| 183 / `0x00B7` | FC03 / FC16 | se note | T4 afkast i følge skrivekoden. Parseren læser det som valgfrit udsugnings-termostat-setpunkt. Se *Ikke afklaret*. | L/S | Usikker | `dantherm_gateway.py`, `passivelink_parser.py` |
| 184 / `0x00B8` | FC03 / FC16 | 1/100 °C | T5 rumtemperatur fra HRC2-fjernbetjeningens egen føler (rå `2190` = 21,90 °C, vist som "21" på displayet, 2026-08-28). Sendes aldrig af sig selv. Pi'en læser det hvert 15. sekund. Når Pi'en styrer, sender den HAC1's sidste T5 tilbage (højst 10 min gammel). Gyldigt område 5..40 °C. | L/S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 185 / `0x00B9` | FC03 / FC16 | flag | Termostatblok, ord 1: bit 0 skal være `1`. De andre bit er ustabile statusflag (fx `0x2001`). | L/S | Live + Sniffet (kun bit 0 forstået) | `dantherm_gateway.py`, `passivelink_parser.py` |
| 186 / `0x00BA` | FC03 / FC16 | 1/256 °C (8.8) | Eftervarmens setpunkt: 20 °C = `5120`, 21 °C = `5376`, `0` = slukket. Pi'en skriver 10..35 °C (læsesiden godtager op til 40). Når Pi'en selv regulerer eftervarmen, bruges ordet som trinkommando og ikke som et almindeligt setpunkt. | L/S | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py`, `controller_core.py`, `docs/CONTROLLER_API.md` |
| 187 / `0x00BB` | FC03 / FC16 | konstant | Altid `15` | L/S | Sniffet (betydning ukendt) | `dantherm_gateway.py` |
| 188 / `0x00BC` | FC03 / FC16 | konstant | Altid `0x17FE` | L/S | Sniffet (betydning ukendt) | `dantherm_gateway.py` |
| 189 / `0x00BD` | FC03 / FC16 | konstant | Altid `0xFF03` | L/S | Sniffet (betydning ukendt) | `dantherm_gateway.py` |
| 200..202 / `0x00C8`..`0x00CA` | FC03 | konstant | Markør `0x3000`, `0x1100`, `0`. Svarer HAC1 med markøren, regnes HAC1 som tilsluttet. | L | Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 203 / `0x00CB` | FC03 | ppm | CO2 (godtages 300..10000). Matchet mod HRC2-displayet 2026-07-15, mens CO2 faldt fra ca. 2000 til 970 og 710 ppm. | L | Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 204 / `0x00CC` | FC03 | rå | Ukendt | L | Usikker | `dantherm_gateway.py` |
| 205 / `0x00CD` | FC03 | 1/100 °C | T2AH: lufttemperaturen efter HAC1's varmeflade (HAC1's egen føler). Det er den, HAC1 regulerer på. Gyldigt område -35..40 °C. | L | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |
| 206 / `0x00CE` | FC03 | 1/100 °C | Varmefladens frostføler på vandsiden (returvand), ikke en luftføler. Bekræftet fysisk 2026-08-29 ved at afmontere følerne én ad gangen. Gyldigt område -35..60 °C. | L | Live | `dantherm_gateway.py` |
| 207 / `0x00CF` | FC03 | konstant | Altid `0x8000` (markør) | L | Sniffet | `dantherm_gateway.py` |
| 208 / `0x00D0` | FC03 | konstant | Altid `0x8000` (markør) | L | Sniffet | `dantherm_gateway.py` |
| 209 / `0x00D1` | FC03 | `0` / `16` | Eftervarmen tændt (`16`) eller slukket (`0`). Kun de to værdier er set, også ved delvis åben ventil, så det er ikke en åbningsprocent. Fulgte tænd/sluk 1:1 i manuelle tests 2026-08-31. | L | Live + Sniffet | `dantherm_gateway.py`, `passivelink_parser.py` |

### Sådan bruges HAC1-blokkene

- **FC03 180, 30 ord** (`00 B4 00 1E`): HCP4 og Pi'en læser 180..209 i én omgang. Ord 0..4 = 180..184, ord 25 = 205, ord 26 = 206, ord 29 = 209.
- **FC16 180, 5 ord:** HCP4 sender blokken ca. hvert 4. sekund. Pi'en gør det samme, når den styrer.
- **FC16 185, 5 ord:** termostatblokken. Pi'en skriver `[1, setpunkt × 256, 15, 0x17FE, 0xFF03]`. Rammen er bekræftet CRC for CRC mod gentagne optagelser af "slukket", og 457 setpunkt-skrivninger blev gennemgået 2026-10-02. HAC1 svarer med et normalt 8-byte FC16-svar efter ca. 50 ms. Ca. 5 % af svarene har ødelagte bytes. Pi'en prøver op til 3 gange. En enkelt FC06-skrivning til 186 er ikke afprøvet.
- **Korte målefejl:** 205 og 206 viser af og til flere grader for varmt i 3..9 s, ofte begge på én gang, selv med gyldig CRC. Derfor udgives den laveste værdi over de seneste 15 s.
- Pi'en spejler blokkene, som om HCP4 havde læst dem, så andre lyttere på den rå TCP-forbindelse også ser dem.

## HCH5 MKII over Modbus TCP (andet registerkort)

Dette kort gælder kun HCH5 MKII ("Dantherm Residential") og ikke MK1-bussen ovenfor. Adresser og typer er taget fra open source-projektet Tvalley71/dantherm (Apache 2.0, se `NOTICE`). Det er kun afprøvet mod simulatoren `tests/mk2_sim.py` og aldrig på et rigtigt MKII-anlæg. **Alle rækker har status Kode.**

32-bit værdier fylder to holding-registre med det lave ord først. Temperaturer og ventilatorhastigheder er float32, resten uint32. Kun FC03/FC16. Broen (`mk2_bridge.py`) afviser alle skrivninger.

| Adresse (dec) | Betydning |
|---|---|
| 2 | System-id |
| 4 | Serienummer |
| 24 | Firmwareversion |
| 100 | Ventilator 1, o/min (float) |
| 102 | Ventilator 2, o/min (float) |
| 132 | T1 udeluft (float °C) |
| 134 | T2 indblæsning |
| 136 | T3 udsugning |
| 138 | T4 afkast |
| 140 | T5 rum (rumføler/HRC) |
| 160 | Forvarmerens duty cycle |
| 168 | Kommando for aktiv tilstand (skriv): `0x0002` auto, `0x0004` manuel, `0x0008` ugeprogram, `0x0010` / `0x8010` start/stop ude, `0x0020` / `0x8020` nat til/fra, `0x0040` / `0x8040` start/stop pejs, `0x0080` / `0x8080` bypass åben/luk, `0x0800` / `0x8800` start/stop sommer |
| 196 | Fugt % RH |
| 198 | Bypass-spjæld: `0` lukket, `1` i gang, `32` lukker, `64` åbner, `255` åben |
| 264 | Varighed for manuel bypass |
| 324 | Ventilatortrin 0..4 |
| 332 / 334 | Nat start time / minut |
| 336 / 338 | Nat slut time / minut |
| 340 | Fugtsetpunkt |
| 430 | Luftkvalitet |
| 466 | Ugeprogram |
| 472 | Aktuel tilstand: `0` standby, `1` manuel, `2` auto, `3` ugeprogram, `5` ude, `6` sommer, `9` pejs, `16` nat |
| 514 | Nulstil alarm |
| 516 | Alarm: `0` ingen, `1` udsugningsventilator, `2` indblæsningsventilator, `3` bypass-spjæld, `4`..`8` føler for udeluft/indblæsning/udsugning/afkast/rum, `9` fugtføler, `10` udetemperatur, `11` indblæsningstemperatur, `12` overtemperatur, `13` kommunikationsfejl, `14` brand, `15` højt vandniveau, `16` brandbeskyttelse |
| 554 | Filter, dage tilbage |
| 556 | Filterets levetid i dage |
| 558 | Nulstil filter |
| 562 / 564 / 566 | Luftkvalitet: lav / mellem / høj grænse |
| 610 | Systemdele (bitmaske): `0x0004` bypass, `0x0010` forvarmer, `0x0040` fugtføler, `0x0080` VOC, `0x0200` HAC1 |
| 612 | Filterets snavsgrad |
| 624 | Driftstimer |

Enhedstype-id `23` = HCH5 MK2. Længder og skalaer er ikke alle bekræftet i repoet.

Bemærk: register 168 er en tilstandskommando på MKII, men filterperiode på MK1. Det er to forskellige enheder.

## Ikke Modbus

Shelly-ventilstyringen (`shelly_valve.py`, `afterheat_valve.py`, `shelly_ble.py`) og 1-Wire-følerne (`onewire_*.py`) bruger ikke Modbus-registre og er ikke med her. Eftervarmeventilen styres med et analogt 0-10 V-signal fra HAC1 eller fra Shelly'en.

## Ikke afklaret

**Modstridende oplysninger i kilderne**

- **Slave 1, FC04 register 4:** hedder `heat_recovery_efficiency` nogle steder, men bruges som fugt-råværdi (0..255). En kommentar i `dantherm_gateway.py` siger, at betydning og skala ikke er bekræftet, og at der er set værdier over 100. Vis den ikke som procent.
- **HAC1 register 182/183:** når Pi'en skriver FC16-blokken 180..184, er ordene T3 og T4. `passivelink_parser.py` læser de samme ord i HCP4's skrivninger som to valgfrie termostat-setpunkter (`0x8000` = slukket, ellers 5..40 °C). Begge læsninger findes i koden. Betydningen er ikke bekræftet.
- **HAC1 FC03 185, 5 ord:** en kommentar beskriver, at de to første ord i et passivt set svar på blok 180 kan være "efter flade" og frostføler. Det stemmer ikke med tabellen ovenfor og er ikke bekræftet.
- **Slave 1 register 146:** én kilde siger `0` = ikke forbundet og `1` eller `3` = forbundet. En anden siger, at `3` er Pi'ens valg af T2-kilde, og at `1` kun er set fra andre skrivere. Det sikre er, at Pi'en skriver `3` før 147, og at det virker.
- **Slave 1 register 143, værdi `205`:** beskrives både som "eksplicit AUTO" og som "auto-bypass".
- **HAC1 register 101:** én kilde siger 0..10 trin, hvor 1 trin = 1 V = 10 % ventilåbning. En senere læse-skanning (2026-11-20) så kun værdierne 0..4 og aldrig over 4. Spændingen pr. trin er ikke målt.

**Ukendt eller kun delvist kendt**

- Slave 1, FC04 register 8 (statuskode): kun `2` og `5` kendes (se ovenfor).
- Slave 1, register 76: kun værdierne `0` og `1` kendes.
- Slave 1, register 143: koderne er udledt af rækkefølger, ikke af en beskrivelse.
- Slave 1, register 1028..1029 og hele blokken 1032..1035.
- HAC1 register 100 og 204.
- HAC1 register 185: kun bit 0 er forstået.
- HAC1 register 187 (`15`), 188 (`0x17FE`) og 189 (`0xFF03`) er konstanter kopieret fra optagelser. Det er gættet, at `15` har med eftervarmespærren ved 15 °C at gøre, men det er ikke bekræftet. Om 186 tager imod brøkdele af grader, er heller ikke bekræftet.
- HAC1 register 126..129 svarede i en læse-skanning 2026-11-20 med faste værdier `68`, `21576` (`0x5448`, "TH"), `33`, `4357` (`0x1105`). Måske id eller version. Ikke afkodet. Kun register 101 ændrede sig i området 100..129.
- Et register med ventilens faktiske position i HAC1 er søgt efter, men ikke fundet.
- Et register til at indstille T3/T5-termostaten er ikke fundet. Pi'en skriver ikke sådan et.
- Der kendes ingen skrivning, der nulstiller filteret. Det sker kun med knappen på enheden.
- Fugt i rummet (HRC2) er ikke fundet som et særskilt register.
- I offentlig dokumentation fra Pluggit findes et bitfelt "HAC1 active components" (16 = eftervarmer), som kan svare til register 209. Det er ikke bekræftet på HCH5 MK1.

**Selv finde flere registre**

Gatewayen har en indbygget skanning, der kun læser (FC03/FC04, slave 1..247, blokke på op til 30 registre). Den startes med en JSON-fil via `DANTHERM_REGISTER_SCAN_FILE`. Resultaterne gemmes ikke i repoet.
