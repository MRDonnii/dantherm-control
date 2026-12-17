# Trykmåler inde/ude

Sådan sættes en lille trykmåler på Pi'en, så HCH5 Control kan måle, om der er overtryk eller undertryk i huset. Målingen bruges også til **styret overtryk**: mens pejsefunktionen kører, kan Pi'en holde et lille overtryk i huset, så røg fra brændeovnen ikke suges ind.

Funktionen er valgfri og slået fra, indtil du selv slår den til. Uden måler sker der ingenting: Pi'en skriver én linje under Diagnostik og fortsætter som før.

Skrevet af Claude AI (HCH5 Control 1.14.0-beta.42).

## Det skal du bruge

- En digital trykmåler fra Sensirion i serien SDP3x eller SDP8xx med I2C, fx art.nr. 1-101597-01 (±125 Pa, 3,3 V).
- Fire korte ledninger med stik, der passer til Pi'ens stifter (hun-stik).
- En tynd slange (silikone- eller PVC-slange), der passer stramt på målerens studse, så lang at den når fra måleren og ud til det fri.

Pi'en har selv de modstande, I2C skal bruge. Der skal ikke loddes noget på.

## Ledninger

Sluk Pi'en, før ledningerne sættes på. Stifterne tælles som på billedet af Pi'ens stiftrække: stift 1 er den, der sidder nærmest kortets hjørne, med de ulige numre i rækken inde mod kortet.

| Måler | Pi-stift | Hvad det er |
| --- | --- | --- |
| VDD (+3,3 V) | **1** | 3,3 V |
| SDA | **3** | I2C data (GPIO2) |
| SCL | **5** | I2C ur (GPIO3) |
| GND | **6** (eller 9, 14, 20, 25) | stel |

- Brug **aldrig** stift 2 eller 4. Det er 5 V, og det kan ødelægge måleren.
- Bruger 1-Wire-følerne allerede stift 1, så tag 3,3 V fra **stift 17** i stedet. Begge er 3,3 V.
- 1-Wire-følerne sidder på GPIO4 (stift 7) og påvirkes ikke.
- Hold ledningerne korte (gerne under en halv meter). Sæt hellere måleren tæt på Pi'en og træk slangerne langt.

## Slanger

Måleren har to studse, mærket **+** og **−**. Den måler trykket på "+" minus trykket på "−".

- **"+" skal måle inde.** Lad studsen stå åben i rummet, eller sæt en kort slange på, der ender i rummet. Ikke lige ved en ventil, en dør eller et vindue, hvor luften blæser.
- **"−" skal måle ude.** Træk en slange fra "−" ud til det fri. Vælg en gavl, hvor vinden påvirker trykket mindst. I huset, funktionen er lavet til, er det **stuens vestgavl**.
- Enden ude skal sidde i læ for vind, sol og regn: vend den nedad, og sæt den gerne i en lille kasse eller under et lille låg, så vinden ikke blæser direkte ind i den.
- Lad slangen falde lidt ned mod enden ude, så vand fra dug kan løbe ud og ikke samler sig i slangen.
- Slangen må ikke være klemt eller knækket.

Sidder slangerne omvendt, viser måleren undertryk, når der i virkeligheden er overtryk. Det rettes med et klik (se nedenfor), du behøver ikke flytte slangerne.

## Slå I2C til på Pi'en

I2C er slået fra på en ny Pi. Det slås til én gang:

```bash
sudo raspi-config nonint do_i2c 0
sudo reboot
```

Eller tilføj linjen `dtparam=i2c_arm=on` i `/boot/firmware/config.txt` (på ældre systemer `/boot/config.txt`) og genstart. Lad linjen med `dtoverlay=w1-gpio,gpiopin=4` blive stående, ellers holder 1-Wire-følerne op med at virke.

Efter genstarten skal filen `/dev/i2c-1` findes. Vil du se, om måleren svarer:

```bash
ls /dev/i2c-1
sudo apt install -y i2c-tools
i2cdetect -y 1
```

Måleren står som `21`, `22`, `23` (SDP3x) eller `25` (SDP8xx) i tabellen.

Programmet kører som brugeren `passivelink-webui` og skal være med i gruppen `i2c`, og Python-modulet `smbus2` skal være installeret. Begge dele klarer en opdatering til 1.14.0-beta.42 eller nyere selv. Er det ikke sket (fx uden internet under opdateringen), så gør det i hånden:

```bash
sudo usermod -aG i2c passivelink-webui
sudo /opt/dantherm-passivelink-webui/venv/bin/pip install smbus2
sudo systemctl restart dantherm-webui-gateway.service
```

## Se, at den virker

Åbn **Teknik → Controller & Hardware**. Når Pi'en har fundet måleren, kommer kortet **Trykmåler & styret overtryk** frem med trykket inde minus ude over 1 minut og 10 sekunder og målerens egen temperatur.

- Plus betyder overtryk i huset, minus betyder undertryk.
- I almindelig drift er der som regel et lille undertryk (lidt mere luft ud end ind).
- Start pejsefunktionen. Udsugningen stopper, og trykket skal blive positivt efter et halvt minuts tid.
- Bliver det i stedet negativt, sidder slangerne omvendt. Slå **Slangerne sidder omvendt** til og gem.

Finder Pi'en ikke måleren, står der én linje om det under **Teknik → Diagnostik**, fx at I2C ikke er slået til.

## Styret overtryk

Slå **Styret overtryk under pejsefunktion** til på kortet (eller kontakten *Styret overtryk* i Home Assistant).

Mens pejsefunktionen kører, er udsugningen stoppet, og kun luften ind kører. Pi'en skruer så langsomt op og ned for luften ind, så trykket i huset holder målet (1–5 Pa, normalt 3 Pa) med en halv pascal til hver side:

- Den venter et halvt minut mellem hver ændring og flytter højst 2 procent ad gangen, så den ikke svinger.
- Over 5 Pa skrues der altid ned, også hurtigere.
- Den går ikke under luften ind på laveste trin og ikke over luften ind på højeste trin (over 5 Pa dog ned til 20 %). Den slukker aldrig for luften.
- Den skruer aldrig op, mens frostsikringen kører, eller mens luften ind er under 10 °C.
- Den kører højst det antal minutter, du har valgt (normalt 30) pr. gang pejsefunktionen kører.

Den stopper, og pejsefunktionen kører som den plejer, når:

- pejsefunktionen slutter;
- tiden er gået;
- der ikke er kommet en frisk måling i et halvt minut;
- anlægget slukkes (standby eller bål i haven);
- panelet (HCP 4) bliver brugt.

Kortet viser hele tiden med almindelige ord, hvad den gør og hvorfor.

Styret overtryk virker på HCH5 MK1, hvor Pi'en selv skriver pejsefunktionen til anlægget. På en HCH5 MKII styrer anlægget selv pejsefunktionen, og der kan kun måles.

## Home Assistant

Med integrationen 0.9.0-beta.35 eller nyere kommer tre nye enheder, når Pi'en har den første måling:

- **Trykforskel inde/ude** (Pa, 1 minut). Under egenskaberne står 10-sekunders-middel, målerens temperatur og status.
- **Styret overtryk** (til/fra). Under egenskaberne står, hvad den gør lige nu.
- **Overtryk mål** (1–5 Pa).

Uden måler kommer de ikke.

## Hvis det ikke virker

| Står der | Gør sådan |
| --- | --- |
| I2C er ikke slået til på Pi'en | Slå I2C til og genstart (se ovenfor). |
| Python-modulet smbus2 mangler | Installér smbus2 (se ovenfor) og genstart tjenesten. |
| Programmet må ikke bruge I2C | Sæt brugeren i gruppen `i2c` (se ovenfor) og genstart tjenesten. |
| Ingen trykmåler fundet | Tjek ledningerne, især 3,3 V og stel. `i2cdetect -y 1` skal vise 21, 22, 23 eller 25. |
| Trykmåleren svarer ikke | Løs ledning eller for lange ledninger. Pi'en søger selv igen hvert 10. sekund. |
| Trykket hopper meget | Enden ude sidder i vind: sæt den i læ. Eller "+" sidder lige ved en ventil. |
