# Installation på Raspberry Pi OS, Debian og Ubuntu

Denne guide installerer hele kæden på én Linux-maskine:

1. controller-aware RS485-gateway ved `19200 8E1` med HCP4-prioritet;
2. rå TCP-stream til Home Assistant på port `4196`;
3. WebUI på port `8080`;
4. lokal historik og systemdiagnostik;
5. login og en separat allowlistet admin-helper;
6. valgfri DS18B20/OneWire-service;
7. controller-API til Home Assistant; rummene sættes op i WebUI'en under Opsætning → Rum.

WebUI-gatewayen åbner serieporten én gang. Home Assistant forbinder via TCP og må ikke åbne samme USB-adapter direkte.

## Krav

- Raspberry Pi OS Bookworm, Debian 12 eller Ubuntu 22.04/24.04;
- systemd og `apt`;
- Python 3.11 eller nyere;
- en Linux-understøttet USB-RS485-adapter;
- Dantherm HCH5 MK1/HAC1. Ved normal aktiv Pi-styring frakobles HCP4 fra RS485-styrevejen. Hvis HCP4 er tilsluttet og skriver på bussen, giver Pi'en straks forrang og blokerer egne skriverier.

## Sikker RS485-tilslutning

Sluk ventilation og adapter, før ledninger ændres. HCH5 Control-adapteren tilsluttes som en kort parallel gren. Den eksisterende forbindelse mellem controller/HAC1 og HCH5 skal blive siddende. Når Pi'en starter, lytter den først på bussen. Den sender ingen styrekommandoer til anlægget, før den sikkert har fundet ud af, at den må tage over styringen.

### Hvor tilsluttes adapteren?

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

#### Sådan monterer du den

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

#### Isoleret eller uisoleret adapter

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

#### Generelle regler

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

## Find den stabile USB-sti

Tilslut adapteren og kør:

```bash
ls -l /dev/serial/by-id/
```

Brug hele stien, eksempelvis:

```text
/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A1B2C3-if00-port0
```

Brug ikke `/dev/ttyUSB0`; nummeret kan ændre sig efter reboot.

## Én-kommando-installation

Erstat adapterstien i kommandoen:

```bash
curl -fsSL https://raw.githubusercontent.com/MRDonnii/dantherm-control/main/install.sh \
  | sudo bash -s -- \
      --device /dev/serial/by-id/usb-DIN_ADAPTER \
      --enable-onewire
```

Udelad `--enable-onewire`, hvis der ikke bruges DS18B20-følere. Portene kan ændres med `--gateway-port` og `--web-port`.

Kommandoen henter seneste stabile release. Tilføj `--beta` for seneste beta-release.

Installationsscriptet:

- installerer systempakker og en isoleret Python-venv;
- opretter den uprivilegerede bruger `passivelink-webui`;
- installerer og aktiverer systemd-services;
- genererer et tilfældigt admin-token i root-beskyttede miljøfiler;
- gemmer eksisterende konfiguration, login og controller-state i `/var/backups/dantherm-webui-*` og migrerer indstillinger uden reset;
- starter gateway, WebUI og admin-helper.

## Første login

Åbn den adresse, installeren viser, normalt:

```text
http://RASPBERRY-PI-IP:8080/
```

Første besøg kræver, at ejeren selv opretter brugernavn og adgangskode. Der findes ingen standardadgangskode. Behold login aktiveret. Hvis login slås fra, kan alle på lokalnettet se anlægget og bruge Pi-administrationen.

## Home Assistant

Den komplette gennemgang – også controller-API, Smart Auto-rum, dashboardkort og kr-værdier – står i [Kom godt i gang](kom-godt-i-gang.da.md#5-home-assistant-se-anlægget).

1. Installer [Dantherm HCH5 Control-integrationen](https://github.com/MRDonnii/dantherm-control-ha) via HACS.
2. Genstart Home Assistant.
3. Åbn **Indstillinger → Enheder og tjenester → Tilføj integration**.
4. Vælg **Dantherm HCH5 Control** og derefter **RS485 over TCP**.
5. Angiv Linux-maskinens IP og port `4196`.

[Åbn repositoryet direkte i HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=MRDonnii&repository=dantherm-control-ha&category=integration)

Den klassiske rå TCP-forbindelse (lyttedata) er read-only. Controllerfunktionerne bruger separat HTTP API med bearer-token; kun Pi-controlleren oversætter intent til de allerede verificerede RS485-writes.

## Kontrol efter installation

### Debugrapport

Under **Diagnostik** kan ejeren hente én tidsstemplet `.txt`-fil, som er klar til at åbne eller sende videre. Rapporten samler den aktuelle gateway-state, status og journaler for gateway, OneWire og admin-helper, Raspberry Pi-helbred, disk/RAM, netværk samt system- og kerneladvarsler.

Indsamlingen bruger kun en fast allowlist af read-only kommandoer. Kendte adgangskoder, tokens, cookies og Authorization-værdier maskeres automatisk, og logmængden er begrænset. Rapporten kan stadig indeholde lokale hostnames, IP-adresser og sensor-id'er, så filen bør gennemgås før deling.

```bash
systemctl status dantherm-webui-gateway.service
systemctl status dantherm-webui-admin.service
ss -ltn | grep -E ':(4196|8080) '
journalctl -u dantherm-webui-gateway.service -n 100 --no-pager
```

I WebUI skal RS485 blive `Ja`, seneste frame være få sekunder gammel, og temperaturer/blæsere begynde at opdatere. Hvis ikke, kontrollér 19200 8E1, A/B, adapterstien og at ingen anden proces ejer serieporten.

## Opdatering

Kør den samme installationskommando igen. Eksisterende gatewaykonfiguration genbruges, og en dateret backup oprettes før udskiftning.

## Firewall

Tillad kun det betroede LAN og Home Assistant. Eksempel med UFW:

```bash
sudo ufw allow from 192.168.1.0/24 to any port 8080 proto tcp
sudo ufw allow from HOME_ASSISTANT_IP to any port 4196 proto tcp
```

Tilpas subnet og adresse. Eksponér ikke portene direkte på internettet; brug HTTPS og en betroet reverse proxy/VPN ved fjernadgang.

## Shelly-ventil: Bluetooth som reserve (valgfrit)

Styrer Pi'en eftervarmeventilen gennem en Shelly 0-10 V-dimmer, sker det over WiFi. Bluetooth kan slås til som reserve: svarer Shellyen ikke over WiFi, prøver Pi'en det samme kald over Bluetooth. WiFi bruges altid først, og reserven er slået fra, indtil du slår den til. Den sættes op én gang. Ret `192.168.1.50` til Shellyens IP-nummer og `AA:BB:CC:DD:EE:FF` til dens Bluetooth-adresse.

1. **Slå Bluetooth til i Shellyen** (over WiFi):

   ```bash
   curl -s -X POST -d '{"id":1,"method":"BLE.SetConfig","params":{"config":{"enable":true,"rpc":{"enable":true}}}}' http://192.168.1.50/rpc
   ```

   Står der `"restart_required":true` i svaret, så genstart Shellyen. Den starter slukket, så HAC1 styrer ventilen imens:

   ```bash
   curl -s -X POST -d '{"id":1,"method":"Shelly.Reboot"}' http://192.168.1.50/rpc
   ```

2. **Slå Bluetooth til på Pi'en.** Står der `dtoverlay=disable-bt` i `/boot/firmware/config.txt` (ældre systemer: `/boot/config.txt`), så fjern linjen og genstart Pi'en. Gør det kun, når RS485 sidder på en USB-adapter. Bruger RS485 Pi'ens egen serieport på GPIO-benene, skal linjen blive, og så bruges en Bluetooth-USB-dongle i stedet.

   ```bash
   sudo apt install bluez
   sudo systemctl enable --now bluetooth
   sudo systemctl enable hciuart   # kun på Raspberry Pi, hvis den har været slået fra
   ```

3. **Installér Bluetooth-pakken og giv programmet lov til at bruge Bluetooth:**

   ```bash
   sudo apt install python3-bleak
   sudo usermod -aG bluetooth passivelink-webui
   sudo systemctl restart dantherm-webui-gateway
   ```

   Programmet finder selv `python3-bleak`, selvom det kører i sit eget Python-miljø. Uden `apt` kan pakken i stedet lægges i programmets miljø: `sudo -u passivelink-webui /opt/dantherm-passivelink-webui/venv/bin/pip install bleak`. Afprøvet med bleak 0.20.

4. **Find Shellyens Bluetooth-adresse.** Den er ikke altid den samme som WiFi-adressen:

   ```bash
   sudo bluetoothctl
   scan le
   ```

   Shellyen dukker op med et navn, der begynder med `Shelly`. Skriv adressen ned, og stop søgningen med `scan off`.

5. **Par Pi'en med Shellyen.** Start parringen i Shellyen. Den venter i 3 minutter:

   ```bash
   curl -s -X POST -d '{"id":1,"method":"BLE.StartPairing"}' http://192.168.1.50/rpc
   ```

   Inden for de 3 minutter, i `sudo bluetoothctl`:

   ```text
   agent NoInputNoOutput
   default-agent
   pair AA:BB:CC:DD:EE:FF
   trust AA:BB:CC:DD:EE:FF
   quit
   ```

   Parringen huskes, også når Pi'en eller Shellyen genstarter.

6. **Slå reserven til i WebUI'en.** Gå til Teknik & Styring → Ventilstyring med Shelly. Slå "Bluetooth som reserve" til, skriv Bluetooth-adressen og gem. Efter få sekunder skal der stå "Forbundet" ud for "Bluetooth-reserve".

Hvis der står noget andet ud for "Bluetooth-reserve":

| Der står | Gør sådan |
|---|---|
| Ikke parret – se vejledningen | Gentag trin 5. Hjælper det ikke, så kør `remove AA:BB:CC:DD:EE:FF` i `sudo bluetoothctl`, og par igen. |
| Shellyen tager ikke imod styring over Bluetooth – se vejledningen | Gentag trin 1. Kør så `remove AA:BB:CC:DD:EE:FF` i `sudo bluetoothctl`, og par igen (trin 5). |
| Bluetooth mangler på Pi'en – se vejledningen | Trin 2. Pi'en har ingen Bluetooth tændt. |
| Bluetooth er slukket på Pi'en – se vejledningen | `sudo rfkill unblock bluetooth` og derefter `power on` i `sudo bluetoothctl`. |
| Bluetooth-tjenesten kører ikke på Pi'en – se vejledningen | `sudo systemctl enable --now bluetooth` |
| Bluetooth-pakken mangler på Pi'en – se vejledningen | Trin 3, og genstart derefter programmet. |
| Pi'ens program må ikke bruge Bluetooth – se vejledningen | `usermod`-linjen i trin 3, og genstart derefter programmet. |
| Shellyen kan ikke findes over Bluetooth | Tjek adressen (trin 4), og at Shellyen har strøm og ikke er for langt væk. |

## Afinstallation

Kør repositoryets `uninstall.sh`. Det stopper services og fjerner units, men bevarer som udgangspunkt konfiguration, login og historik, så data ikke slettes ved et uheld.
