# Før du kobler HCP 4 fra: aflæs indreguleringen

Denne vejledning viser, hvordan Pi'en får husets egne tal for ventilatorerne. Det tager et par minutter og skal kun gøres én gang.

## Hvorfor

Anlæggets to ventilatorer er indstillet til netop dit hus. Installatøren gør det, når anlægget sættes i drift, med to små drejeknapper bag dækslet på HCP 4-panelet: én for indblæsning og én for udsugning.

- Knapperne bestemmer kun **trin 3** (husets normale luftmængde), hver ventilator for sig, gear 46 til 91.
- **Trin 2 og trin 1** ligger en og to "afstande" under trin 3. Afstanden er 25 fra fabrikken. Den kan ikke ændres på HCP 4, kun med en HRC 2-fjernbetjening (10 til 30).
- **Trin 4** er fuld fart (gear 100).
- Indblæsningen må aldrig være højere end udsugningen.

Tallene ligger i HCP 4. Når HCP 4 er taget af, kender Pi'en dem ikke og bruger fabrikkens tal: trin 3 = gear 64 på begge ventilatorer (trinene 14, 39, 64 og 100). De passer sjældent til et hus. Så kan huset få for lidt eller for meget luft, og indblæsning og udsugning kan komme ud af balance.

## Dantherm Control spørger, til det er gjort

Første gang du åbner Dantherm Control efter installationen, kommer guiden **Husets indregulering** frem. Den kommer igen, hver gang siden åbnes, indtil tallene er gemt eller du har valgt at beholde de nuværende.

- **Jeg skriver tallene ind senere** lukker guiden, indtil du åbner Dantherm Control igen i en ny browsersession.
- Under **Indstillinger → Indregulering** står der, om tallene mangler, og knappen **Åbn guiden** åbner den igen. Den kan også bruges senere, hvis tallene skal hentes på ny.
- Kun en administrator eller tekniker kan gemme tallene.

Installationer, der allerede havde egne tal (andre end fabrikkens) eller kører med 6 trin, bliver ikke spurgt.

## Vælg en af to veje

| Vej | Hvornår |
| --- | --- |
| **A. Skriv tallene ind selv** | Når du kender tallene fra drejeknapperne bag HCP 4's dæksel eller fra installatørens mærkat eller indreguleringsrapport. |
| **B. Sæt HCP 4 til midlertidigt, mens Pi'en kører** | Det sikreste. Pi'en læser tallene direkte fra HCP 4. Virker både når HCP 4 stadig sidder på, og når den allerede er taget af. |

Har anlægget aldrig haft en HCP 4, og har du selv indstillet trinene under **Indstillinger**, kan du vælge **Behold de nuværende tal**. Guiden advarer, hvis det er fabrikkens tal, for de passer sjældent.

## Vej A: Skriv tallene ind selv

1. **Find tallene.** De er stillingen på de to drejeknapper bag dækslet på HCP 4: én for indblæsning og én for udsugning. Har installatøren sat en mærkat på anlægget eller lavet en indreguleringsrapport, står tallene ofte der.
2. **Skriv tallene** for trin 3: indblæsning og udsugning (46 til 91). Afstanden mellem trinene er 25, medmindre en HRC 2 har ændret den (10 til 30).
3. **Gem.** Guiden viser de fire trin. Sidder HCP 4 stadig på RS485-ledningen, så tag den af bagefter (se trin 5 under vej B).

**Følger:** En tegning af HCP 4's bagside og en forklaring af, hvordan tallene ved drejeknapperne aflæses og omregnes til gear, kommer i en senere udgave. Indtil da skrives gear-tallet (46 til 91) direkte.

## Vej B: Sæt HCP 4 til midlertidigt

### 1. Sæt HCP 4 til

![Den grønne RS485-klemme med HCP 4-kablet og Pi'ens adapter](images/hcp4-guide/terminal-hcp4.svg)

- Sidder HCP 4 stadig på anlægget, så spring dette trin over.
- **Har HCP 4-kablet et stik**, så sæt det bare i, mens anlægget og Pi'en kører. HCP 4 tager selv over, og Pi'en giver plads.
- **Skal løse ledere skrues i den grønne klemme**, så sluk først for strømmen til anlægget. Sæt HCP 4's ledere i hullerne med samme navn: 12V, 0V, D+ og D-. Pi'ens adapter bliver siddende i D+ (A) og D- (B). To ledere i ét hul: sno dem sammen. Tænd så igen.

Klemmens rækkefølge på HCH 5 MK1 er 12V, 0V, ⏚, D+, D-, T. Se også [Tilslutning af RS485](rs485-tilslutning.da.md).

### 2. Vent på, at HCP 4 styrer

![HCP 4 styrer, Pi'en lytter](images/hcp4-guide/hcp4-active.svg)

Guiden viser live, hvem der styrer. Vent, til der står **HCP 4 styrer anlægget**. Det tager som regel under et minut. Pi'en skriver intet til anlægget, så længe HCP 4 styrer.

### 3. Tryk på trin 3, og hent tallene

![Tryk på trin 3 på HCP 4](images/hcp4-guide/press-step3.svg)

1. Tryk på trin 3 på HCP 4.
2. Tryk på **Hent værdierne** i guiden inden for et minut.

Pi'en tager de tal, HCP 4 sendte til anlægget for indblæsning og udsugning. Er tallene uden for 46 til 91 (fx fordi der blev trykket på trin 4), beder guiden dig trykke på trin 3 igen.

Har en HRC 2-fjernbetjening ændret afstanden mellem trinene? Så hent også trin 2 (tryk på trin 2 på HCP 4 og derefter **Hent trin 2**) og eventuelt trin 1. Guiden regner afstanden ud. Ellers bruges 25, som HCP 4 altid bruger.

### 4. Gem

Guiden viser de fire trin, som de bliver for hver ventilator. Tryk **Gem**. Pi'en bruger nu husets egne tal.

### 5. Tag HCP 4 af igen

![Den grønne RS485-klemme med kun Pi'ens adapter](images/hcp4-guide/terminal-pi-only.svg)

- **Med stik:** træk det bare ud, mens anlægget kører.
- **Med løse ledere i klemmen:** sluk først for strømmen, skru HCP 4's ledere ud, og tænd igen. Pi'ens adapter bliver siddende.

Bliver HCP 4 siddende, skiftes den og Pi'en til at styre. Derfor skal den af igen.

### 6. Tjek, at Pi'en styrer igen

![Pi'en styrer igen](images/hcp4-guide/pi-master.svg)

Guiden viser live, når der står **Pi'en styrer anlægget**. Det tager normalt under et halvt minut, efter at HCP 4 er taget af.

## Skift fra 4 til 6 trin

Vælger du 6 trin under **Teknik & Styring → Blæsertrin & Luftbalance**, bygges de 6 trin ud fra husets indregulering, for hver ventilator for sig:

| 6 trin | Bygges af |
| --- | --- |
| Trin 1 | Trin 1 fra de 4 trin |
| Trin 2 | Trin 2 fra de 4 trin |
| Trin 3 | Midt mellem trin 2 og 3 (rundet op) |
| Trin 4 | Trin 3 (husets normale luftmængde) |
| Trin 5 | Midt mellem trin 3 og 4 (rundet op) |
| Trin 6 | Trin 4 (fuld fart) |

De 4 punkter fra indreguleringen beholdes præcist, og de to nye trin lægges dér, hvor springene er størst i daglig brug. Indblæsningen bliver aldrig højere end udsugningen. Tabellen vises, før du gemmer. Dine valg af trin (normal, nat, ferie, boost osv.) flyttes til det trin, der kører nærmest det samme, så det normale trin 3 bliver trin 4. Luftbalancen virker ovenpå som før.

- Har du en gemt 6-trins-tabel fra før, kan du sætte flueben i **Brug i stedet den gemte 6-trins-tabel**.
- Skifter du tilbage til 4 trin, bruges husets indregulering igen, ikke 6-trins-tabellen.
- Henter eller skriver du nye tal i guiden, mens anlægget kører med 6 trin, spørger guiden, om de 6 trin også skal bygges om ud fra de nye tal. Svaret er nej, medmindre du sætter flueben, og tabellen vises, før du gemmer.
- En opdatering ændrer aldrig en 6-trins-tabel, der allerede er i brug.

## Godt at vide

- Afstanden mellem trinene og trin 4 kan kun ændres med en HRC 2. HCP 4 bruger altid afstand 25 og fuld fart på trin 4.
- Guiden kan køres igen når som helst under **Indstillinger → Indregulering → Åbn guiden**.
- For teknikere: felterne og handlingerne står i [CONTROLLER_API.md](CONTROLLER_API.md) under `fan_commissioning`.
