# Før du kobler HCP 4 fra: aflæs indreguleringen

Denne vejledning viser, hvordan Pi'en får husets egne tal for ventilatorerne. Det tager et par minutter og skal kun gøres én gang.

## Hvorfor

Anlæggets to ventilatorer er indstillet til netop dit hus. Installatøren gør det, når anlægget sættes i drift, med to drejeknapper bag på HCP 4-panelet: én for udsugning og én for indblæsning.

- Knapperne bestemmer kun **trin 3** (husets normale luftmængde), hver ventilator for sig.
- **Trin 2 og trin 1** ligger en og to "afstande" under trin 3. Afstanden er 25 fra fabrikken. Den står ikke på HCP 4 og kan kun ændres med en HRC 2-fjernbetjening (10 til 30).
- **Trin 4:** den ventilator, der kører hurtigst, går op på fuld fart (gear 100), og den anden holder samme forskel som på trin 3. Så har alle fire trin samme forskel mellem indblæsning og udsugning.
- Indblæsningen må aldrig være højere end udsugningen.

### Drejeknapperne bag på HCP 4

![Bagsiden af HCP 4 med de to drejeknapper](images/hcp4-guide/hcp4-rear.svg)

- Over knapperne sidder en mærkat med pile. **Venstre knap** er "Exhaust / Udblæsning", altså **udsugningen**. **Højre knap** er "Supply / Indblæsning", altså **indblæsningen**.
- Hver knap har 16 stillinger. Rundt om står tallene 46, 49, 52, 55, 58, 61, 64, 67, 70, 73, 76, 79, 82, 85, 88 og 91 med uret: 46 nederst, 58 til venstre, 70 øverst og 82 til højre.
- **Aflæs det tal, som pilen på knappen peger på.**
- Til venstre for knapperne sidder en grøn skrueklemme, til højre et mini-USB-stik.

**HCP 4 sender tallet plus 1.** Målt på ét panel: med knapperne på udsugning 85 og indblæsning 73 skrev HCP 4 gear 86 og 74 til anlægget på trin 3. Guiden lægger derfor 1 til tallet ved knappen. Står knappen på 91, bliver det gear 92.

### Målt eksempel

Et HCH 5 MK1 med HCP 4, knapperne på udsugning 85 og indblæsning 73, afstand 30 (sat med en HRC 2):

| Trin | Indblæsning | Udsugning |
| --- | --- | --- |
| 0 (slukket) | 0 | 0 |
| 1 | 14 | 26 |
| 2 | 44 | 56 |
| 3 | 74 | 86 |
| 4 | 88 | 100 |

Forskellen er 12 på alle trin. På trin 4 går udsugningen op på 100, og indblæsningen holder forskellen (88), i stedet for at begge går på 100.

### Knappen på forsiden og de bløde skift

Dette HCP 4 har **én knap**, der skifter et trin ad gangen: 0, 1, 2, 3, 4 og rundt igen. En lampe viser trinnet. HCP 4 skifter blødt: fra trin 3 til trin 2 skrev den 64/76, 54/66 og så 44/56, cirka hvert 30. sekund (10 ad gangen). Derfor tager Pi'en først tallene, når de har ligget stille i mindst 15 sekunder. Var det sidste skift et blødt skridt på 10, venter Pi'en 45 sekunder, for så kan der komme et skridt mere. Er det for tidligt, siger guiden, hvor længe du skal vente.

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
| **A. Skriv tallene ind selv** | Når du kan se de to drejeknapper bag på HCP 4, eller har tallene fra installatørens mærkat eller indreguleringsrapport. |
| **B. Sæt HCP 4 til midlertidigt, mens Pi'en kører** | Det sikreste. Pi'en læser tallene direkte fra HCP 4. Virker både når HCP 4 stadig sidder på, og når den allerede er taget af. |

Har anlægget aldrig haft en HCP 4, og har du selv indstillet trinene under **Indstillinger**, kan du vælge **Behold de nuværende tal**. Guiden advarer, hvis det er fabrikkens tal, for de passer sjældent.

## Vej A: Skriv tallene ind selv

1. **Aflæs knapperne.** Se tallet, som pilen på hver knap peger på. Venstre knap er udsugning, højre knap er indblæsning (se tegningen ovenfor).
2. **Vælg tallene** i de to lister i guiden. Tegningen i guiden drejer pilene med, så du kan sammenligne med dit panel.
3. **Afstanden mellem trinene** er 25 fra fabrikken. Den står ikke på HCP 4. Er den ændret med en HRC 2, så hent den fra HCP 4 i stedet (vej B, hent trin 2 og 3).
4. **Gem.** Guiden viser de fire trin, før du gemmer. Med knapperne 85 og 73 og afstand 30 bliver det tabellen ovenfor. Sidder HCP 4 stadig på RS485-ledningen, så tag den af bagefter (se trin 5 under vej B).

Har du gear-tallene fra en rapport (i stedet for tallene ved knapperne), kan du skrive dem direkte: 46 til 92 for hver ventilator.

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

### 3. Vælg trin 3, og hent tallene

![Tryk på knappen, til lampen for trin 3 lyser](images/hcp4-guide/press-step3.svg)

Tryk på knappen, til lampen for trin 3 lyser, vent 15 sekunder, og tryk **Hent**.

Pi'en tager de tal, HCP 4 sendte til anlægget for indblæsning og udsugning, når de har ligget stille (se "Knappen på forsiden og de bløde skift"). Er tallene uden for 46 til 92 (fx fordi lampen for trin 4 lyste), beder guiden dig vælge trin 3 igen. Har HCP 4 ikke sendt noget de sidste 3 minutter, beder guiden dig også prøve igen.

Hent gerne også trin 2, 1 og 4 på samme måde (**Hent trin 2**, **Hent trin 1**, **Hent trin 4**). Det er især vigtigt, hvis en HRC 2 har ændret afstanden. Guiden regner afstanden ud af trin 3 minus trin 2 og tjekker den med trin 2 minus trin 1. Er trin 4 hentet, bruges det, som det er. Ellers regnes trin 4 som på HCP 4: den hurtigste ventilator på 100, den anden med samme forskel.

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

- Afstanden mellem trinene og trin 4 kan kun ændres med en HRC 2. Fra fabrikken er afstanden 25, og på trin 4 kører den hurtigste ventilator fuld fart.
- "Plus 1" og trin 4-reglen er målt på ét HCH 5 MK1 med HCP 4. Henter du tallene fra HCP 4 (vej B), bruges det, HCP 4 faktisk sender.
- Guiden kan køres igen når som helst under **Indstillinger → Indregulering → Åbn guiden**.
- For teknikere: felterne og handlingerne står i [CONTROLLER_API.md](CONTROLLER_API.md) under `fan_commissioning`.
