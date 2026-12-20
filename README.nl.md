# Daikin Onecta plugin voor Domoticz

English: [README.md](README.md)

Python-plugin die je Daikin-units via de officiële Onecta cloud-API in Domoticz zet en vanuit Domoticz bedient.
Geen extra pakketten, geen dzVents-script nodig. Gebaseerd op de MIT-gelicenseerde
[daikin-onecta-domoticz-bridge](https://github.com/VarletNL/daikin-onecta-domoticz-bridge) van VarletNL.

## 1. Eigen app in het Daikin-portal
Maak in developer.cloud.daikineurope.com → My Apps een **eigen** app, bv. `DaikinDomoticz`,
met een eigen `https://` redirect URI (localhost wordt niet geaccepteerd). Gebruik niet dezelfde Client ID als een andere koppeling:
Daikin vervangt de sleutel bij elk gebruik, waardoor de andere koppeling eruit valt.

## 2. Installeren
Via git: `cd ~/domoticz/plugins && git clone https://github.com/Cyberjamming/Domoticz-DaikinOnecta.git DaikinOnecta`.
Of zet handmatig de map `DaikinOnecta` (met `plugin.py`) in de plugins-map van Domoticz en herstart Domoticz:
- Raspberry Pi / Linux: `~/domoticz/plugins/DaikinOnecta/plugin.py` (daarna `sudo systemctl restart domoticz`)
- Windows: `C:\Program Files (x86)\Domoticz\plugins\DaikinOnecta\plugin.py` (Domoticz-service herstarten)

Domoticz moet Python-plugins ondersteunen (Python 3 geïnstalleerd; op Windows de 32/64-bit versie die bij Domoticz past).

## 3. Toevoegen en koppelen
1. Setup → Hardware → Type **Daikin Onecta (cloud)**. Vul Client ID, Client secret en Redirect URI in. Klik **Add**.
2. Kijk in Setup → Log: daar staat een rode regel met de **inlog-URL**. Open die, log in, vink de toestemming aan, klik *I agree*.
3. Je komt uit op je redirect URI met `?code=...` erachter. Kopieer dat hele adres, plak het bij de hardware in het veld **Authorization** en klik **Update** (binnen een paar minuten, de code verloopt snel).
4. In het log staat "linked to your Daikin account" en de apparaten verschijnen. Het veld Authorization mag je daarna leegmaken.

## Apparaten per unit
Temperature, Outdoor, Setpoint, Power, Mode (Auto/Heat/Cool/Dry/Fan), Fan (Auto/Quiet/1-5) en Energy (kWh).
Setpoint, Aan/Uit, Stand en Ventilator kun je bedienen; de opdracht gaat direct naar Daikin.

## Goed om te weten
- Daikin staat 200 opdrachten per dag toe. Verversen elke 10 minuten = 144 per dag, elke bediening kost 1 (ventilator vast: 2).
  Gebruik je nog een andere Onecta-koppeling, verhoog dan het ververs-interval.
- De sleutel staat in `daikin_onecta_state.json` in de plugin-map. Deel dat bestand niet.
- Foutmelding 429 in het log = daglimiet bereikt; de plugin wacht vanzelf.
