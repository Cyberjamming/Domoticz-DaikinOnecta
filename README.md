# Daikin Onecta plugin for Domoticz

A Domoticz Python plugin that brings your Daikin air conditioners and heat pumps into Domoticz
through the **official Daikin Onecta cloud API**, and lets you control them from Domoticz.

- No extra Python packages (standard library only)
- No dzVents or external scripts
- One set of devices per Daikin unit, created automatically

Based on the MIT-licensed [daikin-onecta-domoticz-bridge](https://github.com/VarletNL/daikin-onecta-domoticz-bridge) by VarletNL.

Nederlandse handleiding: [README.nl.md](README.nl.md)

## Requirements

- Domoticz with Python plugin support (Python 3.7 or newer)
- A Daikin unit that works in the Daikin Onecta app
- A free developer account at the [Daikin Europe Developer Portal](https://developer.cloud.daikineurope.com/)

## 1. Create an app in the Daikin Developer Portal

1. Sign in at <https://developer.cloud.daikineurope.com/> with your Daikin (Onecta) account.
2. Go to **My Apps** and create a new app, for example `DaikinDomoticz`.
3. Set a **Redirect URI**. The portal does not accept `localhost`; use an `https://` address you own
   (for example `https://example.com/`). Nothing has to run there: you only copy the address you land on.
4. Write down the **Client ID** and **Client secret**. The secret is shown only once.

> Use a separate app (Client ID) for this plugin. Daikin rotates the refresh token on every use,
> so two integrations sharing one Client ID will keep logging each other out.

## 2. Install the plugin

### With git (recommended)

```bash
cd ~/domoticz/plugins
git clone https://github.com/Cyberjamming/Domoticz-DaikinOnecta.git DaikinOnecta
sudo systemctl restart domoticz
```

### With the Python Plugin Manager

If you use the Domoticz Python Plugin Manager (pp-manager), pick **Daikin Onecta** from its list
once it has been added there.

### Manually

Download `plugin.py` and place it in a folder named `DaikinOnecta` inside the Domoticz plugins folder:

| System | Path |
| --- | --- |
| Raspberry Pi / Linux | `~/domoticz/plugins/DaikinOnecta/plugin.py` |
| Docker | `/opt/domoticz/userdata/plugins/DaikinOnecta/plugin.py` |
| Windows | `C:\Program Files (x86)\Domoticz\plugins\DaikinOnecta\plugin.py` |

Restart Domoticz afterwards.

## 3. Add the hardware and link your account

1. Go to **Setup → Hardware** and choose type **Daikin Onecta (cloud)**.
2. Fill in **Client ID**, **Client secret** and the **Redirect URI** (exactly as in the portal). Click **Add**.
3. Open **Setup → Log**. A red line shows the **login URL**. Open it in your browser, sign in,
   accept the permissions and click **I agree**.
4. You are redirected to your redirect URI with `?code=...` in the address bar. The page itself may
   show an error; that is fine. Copy the **full address**.
5. Paste it into the **Authorization** field of the hardware and click **Update**. Do this within a
   few minutes, the code expires quickly.
6. The log shows `linked to your Daikin account` and the devices appear under **Setup → Devices**.
   You can now clear the Authorization field.

## Devices per unit

| Device | Type | Controllable |
| --- | --- | --- |
| Temperature | Room temperature | no |
| Outdoor | Outdoor temperature | no |
| Setpoint | Thermostat setpoint | yes |
| Power | On/Off switch | yes |
| Mode | Selector: Off / Auto / Heat / Cool / Dry / Fan | yes |
| Fan | Selector: Off / Auto / Quiet / 1-5 | yes |
| Energy | kWh counter | no |

Commands are sent straight to the Daikin cloud. The setpoint applies to the current mode.

## Settings

| Field | Meaning |
| --- | --- |
| Client ID / Client secret | From your app in the Daikin Developer Portal |
| Redirect URI | Must match the portal exactly |
| Authorization | Paste the `?code=...` address here once, to link the account |
| Refresh every (minutes) | Polling interval, minimum 5, default 10 |
| Debug | Extra logging |

## Rate limits

Daikin allows **200 API calls per day** and 20 per minute per account.
Refreshing every 10 minutes uses 144 calls a day; every command costs 1 call (setting a fixed fan speed costs 2).
When the limit is reached the log shows `daily limit reached` (HTTP 429) and the plugin waits automatically.
If you also use other Onecta integrations, raise the refresh interval.

## Security

The refresh token is stored in `daikin_onecta_state.json` in the plugin folder. Do not share or commit
that file (it is listed in `.gitignore`).

## Troubleshooting

| Log message | What to do |
| --- | --- |
| `not linked yet` | Follow step 3 above. |
| `linking failed ... open the login URL again` | The code expired or was already used. Open the login URL from the log again and paste the new address quickly. |
| `Token refresh failed` | The token was revoked or used by another integration. Paste a new authorization address. |
| `daily limit reached` | Wait; consider a longer refresh interval. |

## Updating

```bash
cd ~/domoticz/plugins/DaikinOnecta
git pull
sudo systemctl restart domoticz
```

## License

MIT, see [LICENSE](LICENSE). This project is not affiliated with or endorsed by Daikin.
