# Tilslutning af RS485

Sådan sættes USB-RS485-adapteren til Pi'en på ventilationsanlægget: hvor klemmen sidder, hvilke ben der bruges, og forskellen på en isoleret og en uisoleret adapter.

Sluk ventilation og adapter, før ledninger ændres. HCH5 Control-adapteren tilsluttes som en kort parallel gren. Den eksisterende forbindelse mellem controller/HAC1 og HCH5 skal blive siddende. Når Pi'en starter, lytter den først på bussen. Den sender ingen styrekommandoer til anlægget, før den sikkert har fundet ud af, at den må tage over styringen.

## Hvor tilsluttes adapteren?

Anlægget og HAC1-boksen taler sammen over en databus (RS485, med sproget Modbus). Adapteren lytter og taler på den samme bus.

På HCH5 MK1 sidder bussen på en **grøn 6-polet klemme uden på anlæggets kabinet**. Du skal ikke åbne anlægget.

Klemmen sidder øverst på en sort plastplade, der holdes af 6 skruer. I samme plade, længere nede, sidder stikket til 230 V-netledningen. Under den grønne klemme er der trykt en række mærker: `12V  0V  ⏚  D+  D-  T`.

![Tilslutningspladen på HCH5 MK1: HAC1-kablet sidder i 12V, 0V, ⏚, D+ og D-. Adapterens A sættes i D+ og B i D-.](rs485-terminal.svg)

*Forenklet tegning. Farverne på HAC1-lederne kan være anderledes hos dig.*

| Ben | Hvad det er | Adapteren |
| --- | --- | --- |
| `12V` | Strøm fra anlægget til HAC1-boksen | Nej |
| `0V` | Anlæggets fælles minus (0 V) | Kun **isoleret** adapter: GND/SGND |
| `⏚` | Beskyttelsesjord/skærm | Aldrig |
| `D+` | Databus, ledning A | **A** (A+ / 485A / D+) |
| `D-` | Databus, ledning B | **B** (B- / 485B / D-) |
| `T` | Afslutning af bussen (en modstand, der dæmper ekko på ledningen) | Nej, lad den være tom |

HAC1-kablet sidder allerede i de fem første ben. `T` er normalt tom. Adapterens ledere sættes ind **sammen med** HAC1-lederne. Intet skal tages ud.

### Sådan monterer du den

1. Sluk anlægget på kontakten eller træk 230 V-stikket ud. Tag USB-adapteren ud af Pi'en.
2. Tag et billede af klemmen, så du kan se, hvor alt sad. Træk den grønne klemme lige ud af soklen, hvis det er nemmere at arbejde med. Sæt den i samme vej igen bagefter.
3. Brug et tyndt snoet lederpar (fx et par fra et netværkskabel). Hold det kort.
4. Der kommer to ledere i samme skruehul. Er de lige tykke, så sno dem sammen, før de sættes i. Er de forskellige, så brug en dobbelt-tylle (en lille metalhylster til to ledere, som klemmes fast med en tang). Ellers holder skruen måske kun den tykke leder.
5. Løsn skruen over `D+`. Sæt adapterens **A** ind sammen med den leder, der sidder der. Spænd skruen igen.
6. Gør det samme med adapterens **B** i `D-`.
7. Kun ved en **isoleret** adapter: sæt også adapterens GND/SGND i `0V` på samme måde (se nedenfor). Ved en uisoleret adapter: lad GND være fri.
8. Træk let i alle lederne i `D+`, `D-` og `0V`. Ingen må glide ud, heller ikke HAC1's.
9. Sæt den grønne klemme tilbage i soklen, samme vej som før.
10. Sæt USB-adapteren i Pi'en og tænd anlægget igen.
11. Åbn WebUI. Efter få sekunder skal **RS485** stå til `Ja`, og temperaturer og blæsere skal opdatere. Gør de ikke, så sluk igen og byt kun A og B.

Andre udgaver:

- Samme bus findes på klemme J5 "ModBus" inde i HAC1-boksen (12V, 0V, D+, D-, T). Den kan bruges i stedet, med de samme regler.
- Nogle HAC-udgaver har et RJ12-stik (6 ben) i en sokkel på anlægget i stedet for klemmen. Rækkefølgen af benene er ikke offentliggjort, så brug hellere en mærket klemme.

### Isoleret eller uisoleret adapter

En USB-RS485-adapter har to sider: USB-siden, der får strøm fra Pi'en, og bus-siden, der taler med anlægget.

- **Isoleret** betyder, at der ikke er nogen elektrisk forbindelse mellem de to sider. Pi'en og anlægget er helt adskilt. Adapteren har så sit eget GND-ben på bus-siden (ofte kaldet GND, SGND eller ISO-GND).
- **Uisoleret** betyder, at adapterens GND er det samme som Pi'ens minus. Mange billige adaptere er sådan (fx de fleste med en FTDI FT232R-chip).

**Isoleret adapter (anbefalet, især ved fast installation):**

| Adapter | Klemme på anlægget |
| --- | --- |
| A | `D+` |
| B | `D-` |
| GND / SGND (bus-siden) | `0V` |

GND-lederen giver adapteren samme nulpunkt som anlægget. Det gør forbindelsen stabil. Pi'en er stadig adskilt fra anlægget.

**Uisoleret adapter:**

| Adapter | Klemme på anlægget |
| --- | --- |
| A | `D+` |
| B | `D-` |
| GND | **Ikke forbundet** |

Hvad betyder det, når adapteren er uisoleret?

- Adapteren måler A og B i forhold til Pi'ens minus. Pi'ens minus og anlæggets `0V` er ikke forbundet, så de "svæver" i forhold til hinanden.
- Det går som regel fint, fordi Pi'ens strømforsyning ikke er forbundet til jord. Det forudsætter en almindelig USB-lader uden jordben. Er Pi'en jordet på anden vis, fx via et HDMI-kabel til en jordet skærm, holder det ikke. RS485 tåler en forskel på nogle volt (typisk ca. -7 til +12 V).
- Bliver forskellen større, ser man først fejl i data (beskeder der går tabt eller kommer forkert frem, og RS485 der skifter mellem `Ja` og `Nej`). I værste fald kan adapteren tage skade.
- Et stød eller en fejl på anlæggets side kan nå frem til Pi'en, fordi intet skiller dem.
- Forbinder du GND til `0V` på en uisoleret adapter, bliver Pi'en en del af anlæggets 0 V. Så må intet på Pi'ens side have forbindelse til 230 V. Det kan også give elektrisk støj på bussen, hvis der er flere veje til jord.

Det er derfor, vi anbefaler en isoleret adapter. En uisoleret kan bruges, hvis du lader GND være fri og ser, at data kommer stabilt.

**Tjek med et multimeter** (alt slukket og strømmen taget fra Pi'en, adapteren sat i Pi'en og koblet til klemmen):

1. Sæt multimeteret på gennemgang (bip). Brug ikke modstand: der viser målingen nogle kΩ gennem adapterens elektronik, også når alt er i orden. Har dit multimeter ikke bip, så gælder: under ca. 100 Ω = forbundet (fejl), kΩ eller mere = i orden.
2. Mål mellem Pi'ens minus (en GND-pin på Pi'en eller metallet på et USB-stik i Pi'en) og `0V` på klemmen.
3. Den må **ikke** bippe, hverken med isoleret eller uisoleret adapter. Bipper den, er Pi'en forbundet til anlæggets 0 V et sted. Find og fjern forbindelsen, før du tænder.
4. Ved en isoleret adapter kan du også måle mellem adapterens bus-GND og `0V`. Her **skal** den bippe.

> **Advarsel om Shelly 0-10V til eftervarmeventilen:** Shelly oplyser ikke, om dimmerens 0-10V-udgang er adskilt fra 230 V (dens add-on-port er det ikke). Regn derfor med, at den ikke er.
>
> - Den må aldrig forbindes til Pi'en og må aldrig dele GND med Pi'en eller USB-RS485-adapteren.
> - Ventilstyringen sender Shellyens 0-10V gennem et skifterelæ ind i ventilen. Ventilens minus er normalt anlæggets `0V`, det samme minus som HAC1's egen 0-10V-udgang (J12) og bussen bruger. Så kan Shelly-kredsen komme til at dele minus med bussen.
> - Bruger du Shelly-ventilstyringen, skal USB-RS485-adapteren derfor være **isoleret**.
> - Shellyens 0-10V-minus må ikke kobles til anlæggets `0V`, medmindre en elinstallatør har godkendt det. Tjek også, om dit relæ skifter både plus og minus (2-polet) eller kun plus (1-polet).
> - Er du i tvivl, så få en autoriseret elinstallatør til at se på det, før du tænder.

### Generelle regler

Adaptere er mærket forskelligt. Sådan passer navnene sammen:

| Anlæggets klemme | Typisk mærkning på adapteren |
| --- | --- |
| `D+` | A / A+ / 485A / D+ |
| `D-` | B / B- / 485B / D- |
| `0V` (kun isoleret adapter) | GND / SGND / ISO-GND |

- Stol ikke på lederfarver alene. Følg mærkningen.
- Kommer der ingen data igennem, sluk strømmen og byt kun A og B.
- Brug aldrig `⏚` (beskyttelsesjord) eller `12V` som GND for adapteren.
- Sæt intet i `T`, og tilføj ingen 120 Ω modstand. Bussen har allerede den afslutning, den skal have.
- Hold grenen kort og brug et snoet lederpar.
- En M-Bus-adapter må ikke bruges. M-Bus passer ikke elektrisk med RS485.

Er du i tvivl om tilslutningen, så få en autoriseret installatør til at se på den.
