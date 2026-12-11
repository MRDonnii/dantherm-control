# Kom godt i gang med HCH5 Control

Denne guide tager dig fra en tom Raspberry Pi til et HCH5-anlæg, der styres lokalt af Pi'en og spiller sammen med Home Assistant. Du kan stoppe efter trin 4, hvis du kun vil bruge WebUI'en.

> HCH5 Control er et uofficielt fællesskabsprojekt og er ikke udviklet, godkendt eller supporteret af Dantherm Group. Du ændrer anlæggets styring på eget ansvar. Gem den originale HCP4, så anlægget kan føres tilbage.

*Skærmbillederne viser eksempelværdier, ikke målinger fra et rigtigt anlæg.*

## Sådan hænger det sammen

- **Raspberry Pi'en** læser anlægget via RS485, styrer ventilationen og viser alt i WebUI'en på port `8080`.
- **Home Assistant** er valgfri. Integrationen læser data via port `4196` og kan sende rum-sensorer, strøm og priser til Pi'en via controller-API'en på port `8080`.
- **Pi'en bestemmer altid.** Home Assistant sender kun ønsker og målinger; Pi'en træffer beslutningen og skriver kun verificerede kommandoer til anlægget. Stopper Home Assistant, fortsætter Pi'en selv i Local Auto.

## 1. Det skal du bruge

- Dantherm HCH5 MK1, med eller uden HAC1 (se [Anlæg uden HAC 1](#anlæg-uden-hac-1));
- Raspberry Pi 2B eller nyere med Raspberry Pi OS Bookworm (Debian 12 og Ubuntu 22.04/24.04 virker også);
- en USB-RS485-adapter, helst galvanisk isoleret;
- valgfrit: DS18B20-følere på Pi'ens GPIO4 til T2 før eftervarmefladen, eftervarmevandets frem/retur og loftrum;
- valgfrit: en effektmåler på anlæggets forsyning (fx en Shelly) i Home Assistant.

### Anlæg uden HAC 1

Ikke alle HCH5 har eftervarmens styreboks HAC 1. Uden den er der ingen eftervarmeflade, ingen føler efter fladen og ingen ventil. Pi'en finder selv ud af det: Svarer HAC 1 ikke de første ca. 10 minutter, regnes anlægget som et anlæg uden eftervarme. Så spørger Pi'en ikke længere efter HAC 1 (kun en gang hvert 10. minut, hvis der monteres en senere), styrer ikke eftervarme og giver ingen advarsler om eftervarme eller frost i vandfladen. WebUI'en skjuler termostaten for eftervarme, ventilen, eftervarmedelen af anlægstegningen, eftervarmens kurver og fanen *Eftervarmens styring*. Ventilation, bypass, filter, Smart Auto og frikøling virker som før.

Har HAC 1 svaret én gang, huskes det. Holder den op med at svare, vises det som en fejl ("HAC 1 svarer ikke længere"), og intet bliver skjult.

Under **Indstillinger → Komfort & Luft**, kortet *Anlæggets udstyr*, kan du se, hvad Pi'en har fundet, og selv vælge *Find selv* (anbefalet), *Ja* eller *Nej*.

## 2. Tilslut RS485

Sluk anlæg og adapter først. Forbind A til A og B til B (stol ikke på farver). Tilføj ikke en ekstra 120 Ω-terminering, og brug aldrig en M-Bus-adapter. Kommer der ingen data, så sluk og byt kun A og B. Detaljer og tabel over mærkninger står i [Tilslutning af RS485](rs485-tilslutning.da.md).

Skal Pi'en styre anlægget, kobles HCP4 fra RS485-styrevejen. Er HCP4 tilsluttet og skriver på bussen, trækker Pi'en sig straks og blokerer sine egne skrivninger.

### Før du kobler HCP 4 fra: aflæs indreguleringen

HCP 4 husker husets indregulering: to drejeknapper bag dækslet sætter trin 3 for indblæsning og udsugning. Trin 2 og 1 ligger en og to afstande under (25 fra fabrikken, kun en HRC 2 kan ændre den), og trin 4 er fuld fart. Uden HCP 4 bruger Pi'en fabrikkens tal (gear 64 på begge), og de passer sjældent.

Dantherm Control spørger derfor ved første åbning og igen ved hver åbning, indtil tallene er gemt. Du kan **A. skrive tallene ind selv** eller **B. sætte HCP 4 til midlertidigt, mens Pi'en kører**, så Pi'en henter dem. Med stik kan HCP 4 sættes i og tages ud, mens anlægget kører. Hvordan tallene ved drejeknapperne aflæses, følger.

Vejledning trin for trin med billeder: [Før du kobler HCP 4 fra: aflæs indreguleringen](hcp4-indregulering.da.md).

## 3. Installér på Pi'en

Find adapterens faste sti:

```bash
ls -l /dev/serial/by-id/
```

Installér (udskift stien; udelad `--enable-onewire` uden DS18B20-følere):

```bash
curl -fsSL https://raw.githubusercontent.com/MRDonnii/dantherm-control/main/install.sh \
  | sudo bash -s -- \
      --device /dev/serial/by-id/usb-DIN_ADAPTER \
      --enable-onewire
```

Kommandoen installerer seneste stabile version. Tilføj `--beta` for seneste beta. Kører du den igen på en eksisterende installation, bliver den opdateret, og login, tokens og indstillinger bevares.

## 4. Første login og første indstillinger

Åbn `http://PI-IP:8080/`. Første gang opretter du selv ejerkontoen – der findes ingen standardadgangskode.

Ny bruger? Følg [Første opsætning](foerste-opsaetning.da.md) trin for trin (med video): kun de indstillinger, der er vigtige første gang.

<img src="images/1.3.2/first-user-setup.png" alt="Opret første bruger" width="300">

Kontrollér derefter:

- på **Overblik**, at temperaturerne opdateres;
- under **System & Adgang → Pi, Services & Genstart**, at bussen er sund, og at Pi'en er master, når HCP4 er koblet fra.
- guiden **Husets indregulering**, som kommer frem af sig selv, indtil husets egne tal for ventilatorerne er gemt (se [vejledningen](hcp4-indregulering.da.md)).

![Overblik](images/1.3.2/overview-desktop.png)

Gå så igennem disse i rækkefølge. Følger du [Første opsætning](foerste-opsaetning.da.md), har du allerede de vigtigste på plads:

1. **Teknik & Styring → Controller & Hardware**, kortet *Blæsertrin & Luftbalance* – lad *4 trin (Dantherm)* stå (standard), eller vælg *6 trin*. Med 4 trin indregulerer du som på Dantherms panel: indblæsning og udsugning på trin 3 (gear 46–92; drejeknapperne bag på HCP 4 står på 46–91, og HCP 4 sender tallet plus 1), gearafstanden ned til trin 2 og 1 (fabrik 25) og maksimum på trin 4. Guiden ligger under **Indstillinger → Indregulering**.
   Lad **Automatisk luftbalance** være slået fra, så Pi'en bruger præcis den balance, installatøren har lavet. Slå den kun til, hvis du bevidst vil have, at udsugningen altid er lidt større end indblæsningen, og vent med det, til anlægget har kørt et stykke tid.
2. **Indstillinger → Komfort & Luft** – *Luftkvalitet & ventilationstrin* (grundtrin og grænser for fugt og CO₂) og *Eftervarme måltemperatur*.
3. **Ugeplan** – nat og ugeplan. Frikøling og pejs finder du under **Teknik & Styring → Controller & Hardware**, kortet *Frikøling, Pejs & T2-kalibrering*.
4. **Teknik & Styring → Controller & Hardware**, kortet *Frostlås (vandflade)* – vælg *Eftervarmeflade*. *Automatisk* skifter selv til vandflade, når Pi'en finder en HAC 1, vandfølere eller en Shelly-ventil. Frostlåsen virker kun på en vandflade; ved elflade står der, at den ikke er i brug.
5. **Teknik & Styring → Controller & Hardware**, kortet *1-Wire-følere* – giv DS18B20-følerne en rolle: *T2 · før eftervarme*, *Eftervarme · frem/retur*, *Loftrum* eller et eget navn.

Tryk **Gem ændringer** på hvert kort. Vælg til sidst driftstilstand på **Overblik** i kortet *Styring & Hurtig-tilstande*:

| Tilstand | Hvad sker der |
| --- | --- |
| **Local Auto** | Pi'en styrer efter anlæggets egen CO₂ og fugt. Virker helt uden Home Assistant. |
| **Smart Auto** | Som Local Auto, men også med rum-sensorer fra Home Assistant. Det værste relevante rum bestemmer. |
| **Manuel** | Fast trin 1–4 (eller 1–6 med 6-trins styring). Trin 4 kører 4 timer og går så tilbage til trin 3, som på Dantherms panel. |

Eftervarmen styres med termostaten i højre side: træk i skiven eller brug − / +, og tænd/sluk med knappen.

## 5. Home Assistant: se anlægget

1. Installér **Dantherm HCH5 Control** i HACS: [åbn i HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=MRDonnii&repository=dantherm-control-ha&category=integration). Genstart Home Assistant.
2. **Indstillinger → Enheder og tjenester → Tilføj integration → Dantherm HCH5 Control.**
3. Vælg **RS485 over TCP**, skriv Pi'ens IP og port **4196**.

Nu har Home Assistant temperaturer, blæsere, CO₂, fugt, bypass, filter og alarmer.

## 6. Home Assistant: med i styringen

1. Lav en API-nøgle: i WebUI under **System & Adgang → Home Assistant & API** (administrator) trykker du **Opret API-nøgle** i kortet *API-nøgler*, kalder den *Home Assistant* og vælger **Læse og styre**. Nøglen vises kun én gang, så kopiér den direkte ind i Home Assistant. Adressen står i kortet *Home Assistant-integration* på samme side. Har du mistet nøglen, laver du en ny og sletter den gamle. En nøgle fra før version 1.9.0 er flyttet over som *Home Assistant* og virker uændret.

   Hold nøglen hemmelig. Den gemmes kun i integrationen – aldrig i dashboard-YAML eller Git.
2. Åbn integrationen → **Konfigurér**. Lad **Forbind til Raspberry Pi-controllerens API** være slået til og gå videre.
3. I trinnet **Raspberry Pi-controller og Smart Auto** skriver du Pi'ens IP, port **8080** og tokenet. Slå **Brug Home Assistant-sensorer i Smart Auto** til. Vælg evt. også:
   - **Effektmåler på anlægget** (W) – giver forbrug, SFP og filtertjek;
   - **Dantherms elforbrug i dag**, **Elpris** og **Varmepris** – se trin 8.
4. Tryk **Gem integrationsindstillinger** i menuen **Controlleropsætning**. Home Assistant sender nu alle sine områder med temperatur-, fugt-, CO₂- og PM2.5-følere til Pi'en.
   Rum og alle ventilationsindstillinger sættes op ét sted, i WebUI'en:
   - **Indstillinger → Rum & Følere**: tryk **Tilføj alle rum fra HA**, tjek rumtyperne (garagen bliver *Ikke ventileret*, badeværelser får udtørring), vælg hvor anlæggets egen føler sidder, og tryk **Gem rum**. Rum, der var sat op i integrationen før, flyttes hertil én gang.
   - **Indstillinger**, **Ugeplan** og **Teknik & Styring**: trin, grænser, fugt og CO₂, eftervarme, nat og frikøling.
5. Sæt driftstilstanden til **Smart Auto**.

Siden **System & Adgang → Home Assistant & API** i WebUI'en viser nu hvert rum, dets værdier og om data er friske:

![Home Assistant i WebUI](images/1.3.2/home-assistant.png)

Rum med *Brug til styring* slået fra vises kun. Holder Home Assistant op med at sende, udløber rumdata efter den valgte gyldighed (standard 180 sekunder), og Pi'en fortsætter i Local Auto.

## 7. Dashboardkortet

Installér **Smart Home Cards** i HACS: [åbn i HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=MRDonnii&repository=ha-smart-home-cards&category=plugin). Tilføj kortet `custom:ha-hch5-live-card` på et dashboard og peg dets `entities` på integrationens sensorer. Kortet viser samme tegning, betjening, eftervarmetermostat og energifelter som WebUI'en. Alle felter står i [kortets README](https://github.com/MRDonnii/ha-smart-home-cards/tree/main/src/cards/ha-hch5-live-card). Lav en hård browseropdatering efter en kortopdatering.

## 8. Strøm og varme i kr (valgfrit)

1. Har anlægget en kWh-måler i Home Assistant, så opret hjælperen **Forbrugsmåler (Utility Meter)** med måleren som kilde og cyklus **Daglig**.
2. Vælg den nye sensor som **Dantherms elforbrug i dag** i integrationen (trin 6.3), og vælg din elpris og varmepris i **kr/kWh** (øre/kWh omregnes automatisk).
3. Overblikket viser så **Strøm i dag · målt** og ca. kr for strøm, eftervarme og den teoretiske værdi af genvundet varme.

Eftervarme og genvundet varme er beregnet ud fra luftens temperaturer og anslået luftmængde – ikke målt på vandsiden. Genvundet varme i kr er en teoretisk værdi, ikke en besparelse på regningen. Mere i [energiguiden](energy-and-ha.da.md).

## 9. Opdatering

Åbn **System & Adgang → Opdateringer** i WebUI'en. **Stabil** er standard; vælg **Beta**, hvis du vil have nye funktioner før alle andre. **Installér opdatering** tager backup, opdaterer, genstarter og kontrollerer, at alt kører. Integration og kort opdateres i HACS – siden har genveje til begge.

![Opdateringer](images/1.3.2/updates-home-assistant.png)

## Hvis noget ikke virker

- **Ingen data / bus ikke sund:** kontrollér `19200 8E1`, adapterstien og A/B.
- **Pi'en bliver ikke master:** HCP4 skriver stadig på bussen – se **System & Adgang → Pi, Services & Genstart**.
- **Smart inputs "stale":** forkert eller slettet API-nøgle/adresse i integrationen (se kortet *API-nøgler* under **System & Adgang → Home Assistant & API**), eller rum-sensorerne er utilgængelige.
- **Energifelter viser —:** ingen effekt-/energisensor valgt, eller priserne er ikke i kr/kWh.
- **Teknik & Styring → Diagnostik & Alarmer → Download fuld diagnoserapport** laver én tekstfil med status og logs. Hemmeligheder maskeres, men gennemse filen før du deler den.

Eksponér aldrig port 8080 eller 4196 direkte på internettet. Brug VPN eller en betroet reverse proxy med HTTPS til fjernadgang.
