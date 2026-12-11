# Første opsætning af Dantherm Control

Denne guide er til dig, der lige har sat Pi'en op og åbner WebUI'en for første gang. Den tager dig gennem de indstillinger, der er **vigtige**, så anlægget kører mindst lige så godt som før med HCP 4-panelet. Alt andet kan vente.

Det tager 15–30 minutter. Gør trinene i den rækkefølge, de står her.

**Video:** [Se hele gennemgangen (2½ min, uden lyd)](video/foerste-opsaetning.webm)

*Billederne og videoen er fra et eksempel-anlæg på 150 m². Tallene er ikke fra et rigtigt hus.*

> Dantherm Control er et uofficielt fællesskabsprojekt og er ikke udviklet, godkendt eller supporteret af Dantherm Group. Gem den originale HCP 4, så anlægget kan føres tilbage.

## Før du starter

- Pi'en er installeret og koblet til anlægget, som beskrevet i [Kom godt i gang](kom-godt-i-gang.da.md), trin 1–3.
- Sidder HCP 4 stadig på anlægget, så lad den sidde lidt endnu. Så kan Pi'en selv hente husets tal i trin 2.
- Har du papirer fra installatøren (en indreguleringsrapport), så find dem frem.

## Oversigt

| Trin | Hvad | Hvor i WebUI'en |
| --- | --- | --- |
| 1 | Opret ejeren | Kommer frem af sig selv |
| 2 | Husets indregulering | Kommer frem af sig selv |
| 3 | Tjek at Pi'en styrer | System & Adgang → Pi, Services & Genstart |
| 4 | Anlæggets udstyr | Indstillinger → Komfort & Luft (nederst) |
| 5 | Eftervarmens temperatur | Indstillinger → Komfort & Luft |
| 6 | Grundtrin | Indstillinger → Komfort & Luft |
| 7 | Blæsertrin og luftbalance | Teknik & Styring → Controller & Hardware |
| 8 | Frostlås | Teknik & Styring → Controller & Hardware |
| 9 | Følere på Pi'en | Teknik & Styring → Controller & Hardware (nederst) |
| 10 | Auto | Overblik |

Har du rettet noget på en side, kommer der en bjælke nederst på skærmen. Tryk **Gem ændringer**, før du går videre.

## 1. Opret ejeren

**Hvor:** Åbn Pi'ens adresse med `:8080` bagefter i en browser. Første gang kommer siden *Opret første bruger* frem af sig selv.

**Gør sådan:** Vælg et brugernavn og en adgangskode, skriv koden en gang til, og tryk **Opret administrator**. Der findes ingen standardkode, så skriv koden ned et sikkert sted.

<img src="images/foerste-opsaetning/01-opret-ejer.png" alt="Opret første bruger" width="320">

**Hvis du springer over:** Det kan du ikke. Uden en ejer kan ingen logge ind.

**Sådan ser du, at det er rigtigt:** Du lander på *Overblik*, og guiden *Husets indregulering* kommer frem.

## 2. Husets indregulering

Det er det vigtigste trin. Installatøren har stillet anlæggets to ventilatorer ind til netop dit hus med to drejeknapper bag på HCP 4. Pi'en skal kende de tal.

**Hvor:** Guiden kommer selv frem, hver gang du åbner WebUI'en, indtil tallene er gemt. Du kan også åbne den under **Indstillinger → Indregulering → Åbn guiden**.

<img src="images/foerste-opsaetning/02-indregulering-valg.png" alt="Guiden Husets indregulering: vælg vej" width="440">

**Gør sådan:** Vælg en af vejene:

- **A. Skriv tallene ind selv.** Aflæs de to drejeknapper bag på HCP 4. Venstre knap er udsugning, højre knap er indblæsning. Vælg det tal, pilen peger på. *Afstand mellem trinene* står på 25, hvis ingen har ændret den. Har du tallene fra installatørens rapport, kan du skrive dem i stedet.
- **B. Sæt HCP 4 til midlertidigt.** Sidder HCP 4 stadig på, er det nemmest. Guiden viser dig, hvordan du trykker trin 3 frem på panelet, så henter Pi'en selv tallene. Tag HCP 4 af bagefter.
- **Behold de nuværende tal** kun hvis du ved, at de passer.

Tryk **Gem**, så **Næste** og **Færdig**.

<img src="images/foerste-opsaetning/03-indregulering-knapper.png" alt="Vej A: vælg tallene ved de to drejeknapper" width="440">

Hele vejledningen med billeder af drejeknapperne og klemmen står i [Før du kobler HCP 4 fra: aflæs indreguleringen](hcp4-indregulering.da.md).

**Hvis du springer over:** Pi'en bruger fabrikkens tal (64 på begge ventilatorer). De passer sjældent, så huset kan få for meget eller for lidt luft, og forholdet mellem den luft, der blæses ind og suges ud, bliver et andet end før.

**Sådan ser du, at det er rigtigt:** Guiden viser *Husets 4 trin er nu:*, og udsugningen er lidt højere end indblæsningen på alle trin. Under **Indstillinger → Indregulering** står der *Husets indregulering* (ikke *mangler*), og guiden kommer ikke frem igen.

<img src="images/foerste-opsaetning/04-indregulering-gemt.png" alt="Husets 4 trin er gemt" width="440">

## 3. Tjek at Pi'en styrer

**Hvor:** **System & Adgang → Pi, Services & Genstart**, kortet *Forbindelser, 1-Wire & Raspberry Pi*.

**Gør sådan:** Se efter to linjer:

- **RS485-forbindelse:** *Sund og aktiv*.
- **Aktiv busmaster:** *Raspberry Pi*.

<img src="images/foerste-opsaetning/05-pi-styrer.png" alt="RS485 sund og aktiv, Raspberry Pi styrer" width="420">

**Hvis der står noget andet:**

- *HCP4-panel*: HCP 4 sidder stadig på og bestemmer. Så skriver Pi'en ingenting til anlægget. Tag HCP 4 af (se [vejledningen](hcp4-indregulering.da.md), trin 5).
- *Afventer / tjek kabel*: Pi'en får ingen data fra anlægget. Tjek ledningerne, se [Tilslutning af RS485](rs485-tilslutning.da.md).

**Hvis du springer over:** Du ved ikke, om det er Pi'en eller HCP 4, der styrer, og dine indstillinger virker måske ikke.

## 4. Anlæggets udstyr

**Hvor:** **Indstillinger → Komfort & Luft**, kortet *Anlæggets udstyr* nederst.

**Gør sådan:** Lad **Find selv (anbefalet)** være valgt. Pi'en leder efter eftervarmens styreboks (HAC 1) de første ca. 10 minutter efter start. Vent, og tjek så, at linjerne passer til dit anlæg:

- Har anlægget en varmeflade (eftervarme), skal der stå *Eftervarme er monteret* og *HAC 1 fundet*.
- Har det ingen eftervarme, står der *Ingen eftervarme – den del er skjult*.

Passer det ikke, så vælg selv **Ja, der er eftervarme (HAC 1)** eller **Nej, ingen eftervarme**.

![Anlæggets udstyr](images/foerste-opsaetning/06-udstyr.png)

**Hvis du springer over:** Tager Pi'en fejl, styres eftervarmen ikke, og luften ind i rummene kan blive kold. Eller du får advarsler om en eftervarme, du ikke har.

**Sådan ser du, at det er rigtigt:** Linjerne passer til dit anlæg. Holder HAC 1 senere op med at svare, står der *HAC 1 svarer ikke* som en fejl.

## 5. Eftervarmens temperatur

Kun hvis anlægget har eftervarme. Uden eftervarme vises kortet ikke.

**Hvor:** **Indstillinger → Komfort & Luft**, kortet *Eftervarme måltemperatur* øverst til venstre.

**Gør sådan:** Lad **Eftervarme aktiv** være slået til. Skriv i **Måltemperatur** den temperatur, luften skal have, når den blæses ind i rummene. Brug det samme tal som før. 20 °C er standard, og 19–22 °C er typisk. Tryk **Gem ændringer**.

**Hvis du springer over:** Pi'en bruger 20 °C. Var anlægget sat højere før, føles luften ind i rummene koldere.

**Sådan ser du, at det er rigtigt:** Eftervarme-termostaten på *Overblik* viser det samme tal. Eftervarmen arbejder ikke, når der er 15 °C eller mere udenfor.

![Eftervarme og grundtrin](images/foerste-opsaetning/07-eftervarme-og-grundtrin.png)

## 6. Grundtrin

**Hvor:** Samme side, kortet *Luftkvalitet & ventilationstrin*.

**Gør sådan:** Tjek, at **Grundtrin** står på **3**, **Mindste trin** på **1** og **Højeste trin** på **4**. Lad grænserne for CO₂ (800) og fugt (50 %) stå. Det er standard, så normalt skal du ikke ændre noget.

Trin 3 er den luftmængde, huset er indreguleret til i trin 2. Når luften er god, kører anlægget på trin 3. Bliver der meget CO₂ eller fugt, skruer Pi'en selv op.

**Hvis du sætter grundtrinnet lavere:** Huset får mindre luft end det er indreguleret til. Det kan give dårlig luft og fugt i huset.

**Sådan ser du, at det er rigtigt:** Øverst på siden står der *Trin 3*, når luften er god.

## 7. Blæsertrin og luftbalance

**Hvor:** **Teknik & Styring → Controller & Hardware**, kortet *Blæsertrin & Luftbalance*.

**Gør sådan:** Lad **4 trin (Dantherm)** være valgt, ligesom på HCP 4. Lad **Automatisk luftbalance** være slået fra i starten. Så bruger Pi'en præcis den balance mellem indblæsning og udsugning, som installatøren har lavet. Begge dele er standard.

![Blæsertrin og luftbalance](images/foerste-opsaetning/08-blaesertrin.png)

**Hvis nogen har ændret det:** Med 6 trin eller automatisk luftbalance kører ventilatorerne anderledes end før. Det kan være fint, men vent til anlægget har kørt et stykke tid. Se [Kom godt i gang](kom-godt-i-gang.da.md), trin 4.

**Sådan ser du, at det er rigtigt:** *4 trin (Dantherm)* er fremhævet, og feltet ved *Automatisk luftbalance* er tomt.

## 8. Frostlås

Kun hvis eftervarmen er en vandvarmeflade (fjernvarme eller fyr). Har du ingen eftervarme, vises kortet ikke.

**Hvor:** Samme side, kortet *Frostlås (vandflade)*.

**Gør sådan:** Tjek *Eftervarmeflade* øverst i kortet. *Automatisk* skifter selv til vandflade, når Pi'en finder en HAC 1, vandfølere eller en Shelly-ventil; ellers vælger du *Vandflade* selv. Lad så **Frostlås slået til** være slået til, og lad tallene stå: 3 °C ude eller på loftet, 8 °C ved vandfladen og 18 °C som mindste temperatur.

Står fladen som *Elflade*, er frostlåsen ikke i brug, og kortet siger det. En elflade kan ikke fryse i stykker.

Frostlåsen holder eftervarmen tændt, når det fryser udenfor eller på loftet, eller når vandet ved varmefladen bliver koldt. Så kan varmefladen ikke fryse i stykker.

![Frostlås](images/foerste-opsaetning/09-frostlaas.png)

**Hvis du slår den fra:** I frostvejr kan vandet i varmefladen fryse. Det kan give et brud og vandskade.

**Sådan ser du, at det er rigtigt:** Feltet er slået til. I almindeligt vejr står der *Frostlås nu: Inaktiv*.

## 9. Følere på Pi'en

Kun hvis du har sat ekstra temperaturfølere (DS18B20) på Pi'en. Ellers springer du dette trin over.

**Hvor:** **Teknik & Styring → Controller & Hardware**, kortet *1-Wire-følere* nederst.

**Gør sådan:** Hver føler vises med sin temperatur lige nu. Vælg, hvad den måler:

- **T2 (før eftervarme):** luften mellem varmeveksleren og varmefladen.
- **Fremløb (vand)** og **Retur (vand):** vandet ind til og ud fra varmefladen. Fremløbet er det varmeste.
- **Loftrum:** luften på loftet, hvor anlægget står.
- **Efter eftervarmeflade**, **Udsugningskanal** og **Ekstra føler**, hvis du har sat følere der.

Tip: Ved du ikke, hvilken føler der er hvilken, så hold om en af dem et halvt minut, og se hvilken temperatur der stiger.

Tryk **Gem ændringer**. Hver rolle kan kun bruges af én føler (undtagen Loftrum og Ekstra føler).

![1-Wire-følere](images/foerste-opsaetning/10-foelere.png)

**Hvis du springer over:** Pi'en ved ikke, hvad følerne måler, og bruger dem ikke. Så tæller loftets temperatur fx ikke med i frostlåsen.

**Sådan ser du, at det er rigtigt:** Rollerne står der stadig, når du åbner siden igen, og temperaturerne passer med, hvor følerne sidder.

## 10. Auto

**Hvor:** **Overblik**, kortet *Styring & Hurtig-tilstande*.

**Gør sådan:** Tjek, at **Auto** er valgt under *Ventilationstrin*. Det er det fra start. Så styrer Pi'en selv efter luftens CO₂ og fugt, også uden Home Assistant. Trykker du på 1–4, kører anlægget på et fast trin. Trin 4 går selv tilbage til trin 3 efter 4 timer, som på HCP 4.

<img src="images/foerste-opsaetning/11-auto.png" alt="Auto valgt på overblikket" width="320">

**Sådan ser du, at det er rigtigt:** *Auto* er fremhævet. Så er du færdig.

## Godt at vide

- **Filter:** Der er intet at indstille. Skift eller rens filtrene som før, og nulstil filtertælleren med knappen på anlægget.
- **Sommer:** Anlæggets egen bypass virker som før. Pi'en lader den stå på automatik.
- **Valgfrit bagefter:** Home Assistant og API-nøgle, rum, ugeplan, nat, frikøling, pejs, 6 trin, automatisk luftbalance, e-mail-alarmer og flere brugere. Se [Kom godt i gang](kom-godt-i-gang.da.md).
- **Kalibrér balance (valgfrit):** Når det er koldt udenfor, kan du under Teknik → Blæsertrin & Luftbalance lade styringen måle, om der er lige meget luft ind og ud (ca. 1–1½ time); knappen vises kun, når det er koldt nok.
- **Noget virker ikke:** Se *Hvis noget ikke virker* i [Kom godt i gang](kom-godt-i-gang.da.md#hvis-noget-ikke-virker).
