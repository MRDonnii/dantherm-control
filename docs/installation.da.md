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
- Dantherm HCH5 MK1, med eller uden HAC1 (se [Anlæg uden HAC 1](#anlæg-uden-hac-1)). Ved normal aktiv Pi-styring frakobles HCP4 fra RS485-styrevejen. Hvis HCP4 er tilsluttet og skriver på bussen, giver Pi'en straks forrang og blokerer egne skriverier.

## Anlæg uden HAC 1

Et HCH5 uden eftervarmens styreboks HAC 1 (Modbus-slave `0x40`) har ingen eftervarmeflade, ingen T2AH- eller frostføler og ingen ventil. Pi'en finder det selv:

- Har HAC 1 svaret én gang på installationen, huskes det. Holder den op med at svare, vises det som en fejl med advarslen "HAC 1 svarer ikke længere", og intet skjules.
- Har HAC 1 aldrig svaret i ca. 10 minutter, mens bussen er sund, regnes anlægget som uden eftervarme. Det huskes over en genstart. Pi'en spørger så kun HAC 1 én gang hvert 10. minut (tæller ikke med i bussens tal), så en HAC 1, der monteres senere, bliver fundet af sig selv.
- Uden eftervarme spørger og skriver Pi'en ikke til HAC 1, styrer ingen eftervarme, ventil eller frostlås og giver ingen advarsler om eftervarme. Ventilation, bypass, filter, Smart Auto, frikøling og anlæggets egen frostsikring virker som før. WebUI'en skjuler det, der handler om eftervarme.
- Under **Indstillinger → Anlæggets udstyr** kan installatøren vælge *Find selv* (anbefalet), *Ja* eller *Nej*. Ved *Nej* spørges HAC 1 aldrig.

## Tilslutning af RS485

Se den samlede vejledning: [Tilslutning af RS485](rs485-tilslutning.da.md). Den viser klemmen på anlægget, hvilke ben adapteren skal på, montering trin for trin og forskellen på isoleret og uisoleret adapter.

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

## Før du kobler HCP 4 fra: aflæs indreguleringen

Installatøren har indstillet ventilatorerne til huset med to drejeknapper bag dækslet på HCP 4. De bestemmer trin 3 for indblæsning og udsugning hver for sig. Trin 2 og 1 ligger en og to afstande under (25 fra fabrikken, kan kun ændres med en HRC 2), og trin 4 er fuld fart. Tallene ligger i HCP 4: når den er taget af, kører Pi'en med fabrikkens tal (gear 64 på begge), som sjældent passer.

Derfor spørger Dantherm Control første gang, du åbner den efter installationen, og igen hver gang siden åbnes, indtil tallene er gemt. Der er to veje:

- **A. Skriv tallene ind selv**, hvis du kender dem fra drejeknapperne eller installatørens mærkat. Hvordan tallene ved knapperne aflæses, følger.
- **B. Sæt HCP 4 til midlertidigt, mens Pi'en kører**, og lad Pi'en hente tallene over ledningen. Med stik kan HCP 4 sættes i og tages ud, mens anlægget kører. Kun løse ledere i skrueklemmen kræver, at anlægget slukkes.

Hele vejledningen med billeder: [Før du kobler HCP 4 fra: aflæs indreguleringen](hcp4-indregulering.da.md).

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
