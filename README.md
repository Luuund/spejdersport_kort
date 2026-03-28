# Skattejagt Kort-Generator

Scraper koordinater og hints fra [Danmarks Største Skattejagt](https://www.spejdersport.dk/danmarks-stoerste-skattejagt/) (Spejder Sport), plotter dem på et interaktivt kort, og bruger ChatGPT til at analysere hints.

Kortet har live GPS-tracking, Google Maps navigation til hver lokation, og kan deles til din telefon via ngrok-tunnel eller QR-kode.

## Features

- **Koordinat-parser** - scraper lokationer, koordinater og hints fra HTML
- **AI hint-analyse** - sender hints til ChatGPT i batches og får konkrete bud på hvor skatten er gemt
- **Interaktivt kort** - Folium/Leaflet med CartoDB dark matter tema og clustered markører
- **Live GPS** - vis din position på kortet mens du leder
- **Navigation** - "Navigér hertil" knap der åbner Google Maps walking directions
- **Ngrok tunnel** - del kortet til din telefon via offentligt HTTPS-link (virker på mobildata)
- **QR-kode** - scan fra terminalen og åbn kortet direkte på telefonen
- **Offline-kompatibel** - alle JS/CSS dependencies embedded i HTML-filen

## Setup

```bash
git clone https://github.com/Luuund/spejdersport_kort.git
cd skattejagt-kort
pip install -r requirements.txt
cp .env.example .env
```

Udfyld `.env` med dine nøgler (se nedenfor).

## Brug

```bash
# Kun kort - lokal fil
python skattejagt_map.py --file page.html

# Kort + AI hint-analyse
python skattejagt_map.py --file page.html --solve

# Kort + AI + ngrok tunnel til telefonen
python skattejagt_map.py --file page.html --solve --tunnel

# Debug (vis normaliseret tekst omkring koordinater)
python skattejagt_map.py --file page.html --debug
```

## Hvordan får jeg lokal HTML-fil?

1. Åbn https://www.spejdersport.dk/danmarks-stoerste-skattejagt/ i din browser
2. Vent til alle koordinater er loadet
3. Højreklik → "Gem som" → vælg "Webside, komplet"
4. Brug den gemte `.html` fil med `--file`

## .env konfiguration

```env
# ChatGPT (for --solve)
OPENAI_API_KEY=sk-...

# Ngrok tunnel (for --tunnel)
# Gratis konto: https://ngrok.com
# Token: https://dashboard.ngrok.com/get-started/your-authtoken
NGROK_AUTH_TOKEN=...

```

## Alle flags

| Flag | Kort | Beskrivelse |
|------|------|-------------|
| `--file` | `-f` | Lokal HTML-fil (gemt fra browser) |
| `--solve` | `-s` | Brug ChatGPT til at analysere hints |
| `--tunnel` | `-t` | Åbn ngrok-tunnel (virker på mobildata) |
| `--serve` | | Start lokal server + QR-kode |
| `--port` | `-p` | Port til lokal server (default: 8000) |
| `--debug` | `-d` | Vis normaliseret tekst for debugging |
