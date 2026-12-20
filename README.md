# AgriSathi

AI-assisted smart farming platform: soil-moisture irrigation (ESP32), Crop Doctor (Gemini Vision),
expert appointments with case IDs, nearby map, shops and admin verification.
Built with Flask, SQLite, HTML/CSS/JS, Leaflet and Chart.js.

## Run it (Windows)

1. Install Python 3.10 or newer from python.org. Tick **Add Python to PATH** in the installer.
2. Unzip this folder and open it in VS Code (File > Open Folder).
3. Open the terminal (Ctrl + `) and run these one at a time:

```
pip install -r requirements.txt
python app.py
```

4. Open **http://127.0.0.1:5000** in Chrome.

The database file is created automatically on the first run. There is nothing to install for it.

## First login

| Who | Email | Password |
|---|---|---|
| Admin | the `ADMIN_EMAIL` in `.env` (default `admin@agrisathi.com`) | the `ADMIN_PASSWORD` in `.env` (default `Admin@12345`) |
| Demo expert | demo_expert1@agrisathi.demo | demo12345 |
| Demo shop | demo_shop1@agrisathi.demo | demo12345 |

Change `ADMIN_PASSWORD` in `.env` **before the first run**. To start over, stop the app, delete
`agrisathi.db` and the `uploads` folder contents, and run again. Set `SEED_DEMO=0` in `.env` to skip the demo experts and shops.

## Turn on Crop Doctor

1. Get a key at https://aistudio.google.com (Get API key).
2. Put it in `.env` as `GEMINI_API_KEY=...`, save, and restart the app.
3. If the call fails with a "model not found" message, open AI Studio, copy a current model name that supports images,
   and put it in `GEMINI_MODEL`.

Without a key everything else still works, and Crop Doctor shows a clear message.

## Demo without hardware

Farmer > Irrigation > create device > "Try it without hardware". Send 30, then 60, then 80 and watch the pump and the chart.

## Connect the ESP32

1. Wire it as described at the top of `esp32/agrisathi_esp32.ino`. Use a low-voltage DC pump on its own supply. No mains.
2. In `.env` set `HOST=0.0.0.0`, restart the app, and allow it through Windows Firewall when asked.
3. Find your computer's IP (`ipconfig`, the IPv4 address) and put it in `SERVER_URL` in the sketch. Paste the device key from the Irrigation page.
4. Calibrate: read the raw number in dry air and in water, then enter both on the Irrigation page.
5. Upload the sketch. The page shows "Device online" within about 10 seconds.

## Where things are

| File | Job |
|---|---|
| `app.py` | All routes, database setup, roles, irrigation logic |
| `ai_service.py` | The Gemini call and its safety rules |
| `templates/` | The pages |
| `static/style.css`, `static/app.js` | Look and small helpers |
| `esp32/` | Arduino sketch |
| `agrisathi.db` | Your data (created on first run) |
| `uploads/` | Crop photos (served only to the people allowed to see them) |

## Roles

Farmer, Expert, Supplier and Admin share one login. Experts and shops cannot reach farmers until an admin verifies them.
The admin account is made from `.env`. Nobody can register as admin.

## Honest limitations (say these in your report)

- Gemini is a general model, not a trained plant-disease model. It is wrong sometimes. The app calls it preliminary advice and never gives doses.
- "Verification" here means an admin checks a licence number by hand. It is not connected to any government database.
- Demo experts and shops are fake. Real stock, real shops and real experts need real data.
- Moisture bands per crop are starting values. Tune them with a local expert or KVK, and calibrate your sensor.
- This is a development server for demos. For real deployment you need a production server, HTTPS, backups and a database such as MySQL or PostgreSQL.
- Not built yet: batch and expiry tracking, push notifications, video calls.
