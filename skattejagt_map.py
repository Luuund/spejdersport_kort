import argparse
import email.encoders
import email.mime.base
import email.mime.multipart
import email.mime.text
import http.server
import json
import os
import re
import smtplib
import socket
import socketserver
import time

import folium
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from folium.plugins import MarkerCluster

URL = "https://www.spejdersport.dk/danmarks-stoerste-skattejagt/"


# ---------------------------------------------------------------------------
# HTML hentning og normalisering
# ---------------------------------------------------------------------------

def hent_html(url: str):
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }
    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp.text


def normaliser_tekst(html: str):
    #Fjern HTML-tags, normalisér whitespace så regex kan matche rent.
    soup = BeautifulSoup(html, "html.parser")
    tekst = soup.get_text(separator="\n")
    tekst = tekst.replace("\xa0", " ").replace("&nbsp;", " ")
    tekst = tekst.replace("\r\n", "\n").replace("\r", "\n")
    linjer = [" ".join(linje.split()) for linje in tekst.split("\n")]
    return "\n".join(linjer)


# ---------------------------------------------------------------------------
# Koordinat-parser
# ---------------------------------------------------------------------------

def find_lokationer(html: str):
    tekst = normaliser_tekst(html)
    lokationer = []
    linjer = tekst.split("\n")

    # Find alle linjer med "UTM Koordinat"
    utm_linjer = [i
                   for i, l in enumerate(linjer)
                     if re.search(r"UTM\s*Koordinat", l, re.IGNORECASE)
                 ]

    for idx, i in enumerate(utm_linjer):
    # Søg frem til næste UTM-blok (eller max 30 linjer)
        grænse = utm_linjer[idx + 1] if idx + 1 < len(utm_linjer) else min(i + 30, len(linjer))

        # Koordinater - prøv samme linje først 
        match = re.search(r"UTM\s*Koordinat\s*:?\s*(-?\d+[.,]\d+)\s*,\s*(-?\d+[.,]\d+)", linjer[i], re.IGNORECASE)

        # Ellers tjek de næste ikke-tomme linjer
        if not match:
            for j in range(i + 1, min(i + 5, len(linjer))): # kigger de næste 5 linjer for koordinater
                s = linjer[j].strip() 
                if not s:
                    continue
                match = re.search(r"(-?\d+[.,]\d+)\s*,\s*(-?\d+[.,]\d+)", s) # lat, lon regex uden "UTM Koordinat"
                if match:
                    break

        if not match:
            continue
        # Normalisér decimalpunktum og konverter til float
        lat = float(match.group(1).replace(",", "."))
        lon = float(match.group(2).replace(",", "."))

        # Skal være i Danmark
        if not (54.0 <= lat <= 58.0 and 7.0 <= lon <= 16.0):
            continue

        # By-navn - gå baglæns og find første linje der ikke er en label
        #EKSEMPL PÅ HVORDAN DET SER UD PÅ HJEMMESIDEN
        # Gråsten
        # UTM Koordinat: 54.928026, 9.558927
        # Grad koordinat: 54°55'40.9"N 9°33'32.1"E
        # Hint: Dronningens halvø. Kig op.
        # Så ved at gå tilbage finder vi byen :D
        by = f"Lokation ({lat:.4f}, {lon:.4f})"
        for j in range(i - 1, max(i - 10, -1), -1): # kigger op til 10 linjer baglæns for by-navn
            kandidat = linjer[j].strip()
            if kandidat and not re.search(r"(koordinat|hint:|utm\s|grad\s)", kandidat, re.IGNORECASE): # regex for at undgå linjer der indeholder "UTM Koordinat", "Hint:", "Grad koordinat" osv.
                by = kandidat
                break

        # Hint - søg fremad til næste tekst blok
        hint = ""
        for j in range(i + 1, grænse):
            linje = linjer[j].strip()
            if not linje:
                continue

            hint_match = re.search(r"Hint\s*:\s*(.+)", linje, re.IGNORECASE) # regex for at finde "Hint: <tekst>" på samme linje
            if hint_match:
                hint = hint_match.group(1).strip() 
                break

            # "Hint:" alene på en linje - teksten er på næste
            if re.match(r"Hint\s*:?\s*$", linje, re.IGNORECASE):
                for k in range(j + 1, grænse):
                    kandidat = linjer[k].strip()
                    if kandidat:
                        hint = kandidat
                        break
                break

        # Fallback: led i rå HTML omkring koordinaten
        if not hint:
            pos = html.find(match.group(1)) # find positionen af lat i den rå HTML
            if pos != -1: 
                stump = html[pos:pos + 2000] # tag en stump af HTML efter koordinaten
                raa_hint = re.search(r"[Hh]int[^:]*:\s*(?:<[^>]+>\s*)*([^<]+)", stump) # regex for at finde "Hint: <tekst>" i den rå HTML, ignorerer HTML-tags
                if raa_hint:
                    kandidat = raa_hint.group(1).strip()
                    if kandidat and not re.search(r"(koordinat|utm\s|grad\s)", kandidat, re.IGNORECASE): 
                        hint = kandidat

        lokationer.append({"by": by, "lat": lat, "lon": lon, "hint": hint}) # tilføj lokationen til listen

    # Fallback: bred søgning efter decimal-koordinater i teksten
    if not lokationer:
        for m in re.finditer(r"(5[4-8]\.\d{4,})\s*,\s*(\d{1,2}\.\d{4,})", html): # regex for at finde lat, lon i formatet "54.1234, 12.3456" direkte i HTML
            lat, lon = float(m.group(1)), float(m.group(2)) # konverter til float
            if 54.0 <= lat <= 58.0 and 7.0 <= lon <= 16.0: # skal være i Danmark
                lokationer.append({"by": f"Lokation ({lat:.4f}, {lon:.4f})", "lat": lat, "lon": lon, "hint": ""}) # tilføj lokationen til listen

    # Fallback: JSON-stil lat/lon keys
    if not lokationer:
        for m in re.finditer(r'"lat(?:itude)?":\s*"?(5[4-8]\.\d+)"?\s*,\s*"lo?n(?:gitude)?":\s*"?(\d{1,2}\.\d+)"?', html): # regex for at finde lat, lon i formatet '"lat": "54.1234", "lon": "12.3456"' direkte i HTML
            lat, lon = float(m.group(1)), float(m.group(2)) #Samme som før, konverter til float
            if 54.0 <= lat <= 58.0 and 7.0 <= lon <= 16.0:
                lokationer.append({"by": f"Lokation ({lat:.4f}, {lon:.4f})", "lat": lat, "lon": lon, "hint": ""})

    # Fjern duplikater (kan ske hvis både UTM-blok og bred søgning finder samme koordinater)
    sete = set() 
    unikke = []
    for lok in lokationer: 
        nøgle = (round(lok["lat"], 6), round(lok["lon"], 6)) # rund til 6 decimaler for at undgå små forskelle i koordinater der egentlig er samme sted
        if nøgle not in sete:  # hvis denne koordinat ikke allerede er set, tilføj den til sættet og den unikke liste
            sete.add(nøgle)
            unikke.append(lok)

    return unikke


# ---------------------------------------------------------------------------
# AI hint (ChatGPT, batched)
# ---------------------------------------------------------------------------

def loes_hints(lokationer: list[dict], api_key: str) -> list[dict]:
    try:
        from openai import OpenAI
    except ImportError:
        print("  FEJL: 'openai' ikke installeret.")
        for lok in lokationer:
            lok["ai"] = ""
        return lokationer

    #Lort skal batches fordi GPT-4O har en token-grænse på 4096 tokens pr. prompt, og vi har mange lokationer med hints.
    klient = OpenAI(api_key=api_key)
    BATCH = 25
    antal_batches = (len(lokationer) + BATCH - 1) // BATCH

    print(f"\n  Sender {len(lokationer)} lokationer til ChatGPT ({antal_batches} batches)...")

    for lok in lokationer:
        lok["ai"] = "" # forbered felt til AI-svar

    for b in range(antal_batches):
        start = b * BATCH # start-indeks for denne batch
        slut = min(start + BATCH, len(lokationer)) #slut-indeks
        print(f"    Batch {b + 1}/{antal_batches} (lokation {start + 1}-{slut})...", end=" ", flush=True)

        # Byg prompt for denne batch
        indhold = []
        for i, lok in enumerate(lokationer[start:slut]): #gå over lokationer i denne batch fra start til slut
            nr = start + i + 1
            indhold.append(
                f"Lokation {nr}:\n"
                f"  By: {lok['by']}\n"
                f"  Koordinater: {lok['lat']:.7f}, {lok['lon']:.7f}\n"
                f"  Hint: {lok['hint'] if lok['hint'] else '(intet hint)'}"
            )

        #Big ahh prompt - Tak chatten for at selv finde på hvad jeg sige til dig :D
        prompt = (
            "Du får en liste lokationer fra 'Danmarks Største Skattejagt' (Spejder Sport).\n"
            "Hver lokation har GPS-koordinater og et hint. Der er gemt en lille fysisk skat (en beholder/kapsel) som man skal finde.\n\n"

            "DIN OPGAVE - for HVER lokation:\n"
            "1. STEDET: Tænk præcist over hvad der fysisk findes på de givne koordinater. "
            "Brug din viden om dansk geografi - er det en skov, park, sti, bro, strand, legeplads, kirkegård, shelter-plads? "
            "Er der kendte vartegn, skulpturer, statuer, mindesmærker, udsigtstårne, shelters i nærheden?\n"
            "2. HINTET: Analysér hintet som en gåde/ordleg. Mange hints bruger:\n"
            "   - Ordspil og dobbeltbetydninger (f.eks. 'Krøblingen' = et træ/en statue der hedder sådan)\n"
            "   - Kulturelle referencer (f.eks. 'Ko-ni-chi-wa' = japansk = kig efter noget japansk)\n"
            "   - Fysiske beskrivelser (f.eks. 'Jeg deler mig' = et træ der forgrener sig)\n"
            "   - Morsekode, tal-gåder, historiske årstal\n"
            "   - Eventyr-referencer (f.eks. 'Hvem tramper på min bro' = trold = en bro)\n"
            "3. KOMBINER: Hvad betyder hintet specifikt PÅ DET STED? Vær så konkret som muligt.\n"
            "4. PRAKTISK BUD: Giv en præcis beskrivelse af hvor man skal lede. "
            "F.eks. 'I hulningen af det store egetræ ved stiens knæk' - ikke bare 'ved et træ'.\n\n"

            "Svar i JSON:\n"
            '[{"lokation": <nr>, "sted": "Hvad er der fysisk på koordinaterne (1 sætning)", '
            '"hint_tolkning": "Hvad betyder hintet som gåde (1-2 sætninger)", '
            '"bedste_bud": "Præcis beskrivelse af hvor skatten er gemt (1-2 sætninger)"}]\n\n'
            "Svar KUN med JSON.\n\n"
            + "\n\n".join(indhold)
        )

        try:
            svar = klient.chat.completions.create(
                model="gpt-4o",
                temperature=0.4,
                max_tokens=4096,
                messages=[
                    {"role": "system", "content": (
                        "Du er en erfaren geocacher og orienterings-ekspert med dyb viden om dansk natur, "
                        "lokale vartegn, skulpturer, stier, broer og naturområder i hele Danmark. "
                        "Du er god til at løse gåder, ordspil og kryptiske hints. "
                        "Du tænker altid over hvad der FYSISK findes på de præcise GPS-koordinater. "
                        "Svar kun med JSON."
                    )},
                    {"role": "user", "content": prompt},
                ],
            )

            tekst = svar.choices[0].message.content.strip() # hent det tekst-svar som GPT giver
            tekst = re.sub(r"^```json\s*", "", tekst)# fjern evt. kodeblok-markeringer i starten og slutningen af svaret
            tekst = re.sub(r"\s*```$", "", tekst) # fjern kodeblok-markering i slutningen
            resultater = json.loads(tekst)


            #Nu har vi resultaterne i en liste af dicts, hvor hver dict har "lokation" (nr), "sted", "hint_tolkning" og "bedste_bud".
            for res in resultater:
                idx = res.get("lokation", 0) - 1   #1 baseret indeks i prompt
                if 0 <= idx < len(lokationer): # tjek at lokation-nummeret er gyldigt
                    #Byg en tekst til AI-analysen ved at kombinere sted, hint-tolkning og bedste bud, og adskil med linjeskift hvis de findes
                    sted = res.get("sted", "")
                    tolkning = res.get("hint_tolkning", "")
                    bud = res.get("bedste_bud", "")
                    dele = []
                    if sted:
                        dele.append(f"Sted: {sted}")
                    if tolkning:
                        dele.append(f"Hint-tolkning: {tolkning}")
                    if bud:
                        dele.append(f"Bedste bud: {bud}")
                    lokationer[idx]["ai"] = "\n\n".join(dele)

            print("OK")

        except json.JSONDecodeError:
            print("FEJL (ugyldig JSON)")
        except Exception as e:
            print(f"FEJL: {e}")

        if b < antal_batches - 1:
            time.sleep(1)
   
    # Sammenfatning af hvor mange lokationer der har fået AI-analyse
    loest = sum(1 for lok in lokationer if lok.get("ai"))
    print(f"  Færdig: {loest}/{len(lokationer)} lokationer analyseret.")

    return lokationer


# ---------------------------------------------------------------------------
# Kort-generering
# ---------------------------------------------------------------------------
#Folium kort :D
def byg_kort(lokationer: list[dict], output: str = "skattejagt_kort.html") -> str:

    #Center for kortet 
    center_lat = sum(lok["lat"] for lok in lokationer) / len(lokationer)
    center_lon = sum(lok["lon"] for lok in lokationer) / len(lokationer)

    kort = folium.Map(location=[center_lat, center_lon], zoom_start=7, tiles="CartoDB dark_matter")
    klynge = MarkerCluster(name="Lokationer").add_to(kort)

    for lok in lokationer:
        lat, lon = lok["lat"], lok["lon"]
        nav_url = f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}&travelmode=walking"

        # Popup indhold
        html = (
            f"<div style='min-width:250px;max-width:350px;font-family:sans-serif;'>"
            f"<h4 style='margin:0 0 6px 0;'>{lok['by']}</h4>"
            f"<small>{lat:.6f}, {lon:.6f}</small>"
        )
        if lok.get("hint"):
            html += f"<br><b>Hint:</b> <i>{lok['hint']}</i>"

        ai = lok.get("ai", "")
        if ai:
            ai_html = ai.replace("\n\n", "<br><br>").replace("\n", "<br>")
            html += (
                f"<hr style='margin:8px 0;border:none;border-top:1px solid #555;'>"
                f"<b>AI-analyse:</b><br>"
                f"<span style='font-size:0.9em;'>{ai_html}</span>"
            )

        html += (
            f"<hr style='margin:8px 0;border:none;border-top:1px solid #555;'>"
            f"<a href='{nav_url}' target='_blank' style='"
            f"display:block;text-align:center;padding:10px;margin:4px 0;"
            f"background:#1a73e8;color:white;border-radius:8px;"
            f"text-decoration:none;font-weight:bold;font-size:1em;"
            f"'>Naviger hertil</a>"
            f"</div>"
        )

        folium.CircleMarker(
            location=[lat, lon],
            radius=8,
            color="#c0392b",
            fill=True,
            fill_color="#e74c3c",
            fill_opacity=0.9,
            weight=2,
            popup=folium.Popup(html, max_width=350),
            tooltip=lok["by"],
        ).add_to(klynge)

    folium.LayerControl().add_to(kort)

    # GPS-knap og live tracking - Tak chat for at lave den
    gps_js = """
    <style>
        #gps-btn {
            position:fixed; bottom:30px; right:16px; z-index:9999;
            width:52px; height:52px; border-radius:50%;
            background:#1a73e8; color:white; border:none;
            font-size:24px; box-shadow:0 4px 12px rgba(0,0,0,0.4);
            cursor:pointer; display:flex; align-items:center; justify-content:center;
        }
        #gps-btn:active { background:#1557b0; }
        #gps-btn.tracking { background:#34a853; }
    </style>
    <button id="gps-btn" onclick="toggleGPS()" title="Vis min position">GPS</button>
    <script>
        var gpsMarker=null, gpsCircle=null, watchId=null, gpsActive=false;

        function getMap(){
            for(var k in window) if(window[k] instanceof L.Map) return window[k];
            return null;
        }

        function toggleGPS(){
            var btn=document.getElementById('gps-btn');
            if(gpsActive){
                if(watchId!==null) navigator.geolocation.clearWatch(watchId);
                var m=getMap();
                if(m&&gpsMarker) m.removeLayer(gpsMarker);
                if(m&&gpsCircle) m.removeLayer(gpsCircle);
                gpsMarker=null; gpsCircle=null; gpsActive=false;
                btn.classList.remove('tracking'); btn.textContent='GPS';
            } else {
                if(!navigator.geolocation){alert('GPS ikke tilgængelig');return;}
                btn.textContent='...';
                watchId=navigator.geolocation.watchPosition(function(pos){
                    var lat=pos.coords.latitude, lon=pos.coords.longitude, acc=pos.coords.accuracy;
                    var m=getMap(); if(!m) return;
                    if(!gpsMarker){
                        gpsMarker=L.circleMarker([lat,lon],{radius:8,color:'#fff',fillColor:'#4285f4',fillOpacity:1,weight:3}).addTo(m);
                        gpsCircle=L.circle([lat,lon],{radius:acc,color:'#4285f4',fillColor:'#4285f4',fillOpacity:0.15,weight:1}).addTo(m);
                        m.setView([lat,lon],15);
                    } else {
                        gpsMarker.setLatLng([lat,lon]);
                        gpsCircle.setLatLng([lat,lon]).setRadius(acc);
                    }
                    gpsActive=true; btn.classList.add('tracking'); btn.textContent='GPS';
                }, function(err){
                    alert('GPS fejl: '+err.message); btn.textContent='GPS';
                }, {enableHighAccuracy:true, maximumAge:5000, timeout:15000});
            }
        }
    </script>
    """
    kort.get_root().html.add_child(folium.Element(gps_js))

    # Mobil-venlig viewport
    kort.get_root().header.add_child(folium.Element(
        '<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">'
    ))

    kort.save(output)

    # Embed alle eksterne JS/CSS direkte i filen så den virker offline på iPhone - chatten rede mig :D
    _inline_resources(output)

    return output


def _inline_resources(filsti: str):
    with open(filsti, "r", encoding="utf-8") as f:
        html = f.read()

    def inline_script(m):
        url = m.group(1)
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            return f"<script>{r.text}</script>"
        except Exception:
            return m.group(0)

    html = re.sub(
        r'<script\s+src="(https?://[^"]+)"[^>]*>\s*</script>',
        inline_script,
        html
    )

    def inline_css(m):
        url = m.group(1)
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            return f"<style>{r.text}</style>"
        except Exception:
            return m.group(0)

    html = re.sub(
        r'<link\s+rel="stylesheet"\s+href="(https?://[^"]+)"[^>]*/?>',
        inline_css,
        html
    )

    with open(filsti, "w", encoding="utf-8") as f:
        f.write(html)

    print("  Alle eksterne ressourcer embedded (offline-kompatibel).")


# # ---------------------------------------------------------------------------
# # Email
# # ---------------------------------------------------------------------------

# def send_email(filsti: str, modtager: str):
#     """Send kortet som vedhæftet HTML-fil via SMTP."""
#     smtp_host = os.environ.get("SMTP_HOST", "")
#     smtp_port = int(os.environ.get("SMTP_PORT", "587"))
#     smtp_user = os.environ.get("SMTP_USER", "")
#     smtp_pass = os.environ.get("SMTP_PASS", "")
#     smtp_fra = os.environ.get("SMTP_FROM", smtp_user)

#     if not all([smtp_host, smtp_user, smtp_pass]):
#         print(
#             "\n  Email ikke konfigureret. Tilføj til .env:\n"
#             "    SMTP_HOST=smtp.gmail.com\n"
#             "    SMTP_PORT=587\n"
#             "    SMTP_USER=din@email.com\n"
#             "    SMTP_PASS=dit-app-password\n"
#         )
#         return

#     print(f"\n  Sender kort til {modtager}...")

#     besked = email.mime.multipart.MIMEMultipart()
#     besked["From"] = smtp_fra
#     besked["To"] = modtager
#     besked["Subject"] = "Skattejagt-kort"

#     brødtekst = (
#         "Her er dit skattejagt-kort.\n\n"
#         "Åbn den vedhæftede HTML-fil i en browser på din telefon.\n"
#         "Brug GPS-knappen for at se din position.\n"
#         "Tryk på en markør for hint og AI-analyse.\n"
#         "Tryk 'Navigér hertil' for walking directions.\n"
#     )
#     besked.attach(email.mime.text.MIMEText(brødtekst, "plain", "utf-8"))

#     filnavn = os.path.basename(filsti)
#     with open(filsti, "r", encoding="utf-8") as f:
#         vedhæft = email.mime.base.MIMEBase("text", "html")
#         vedhæft.set_payload(f.read().encode("utf-8"))
#         email.encoders.encode_base64(vedhæft)
#         vedhæft.add_header("Content-Disposition", f"attachment; filename={filnavn}")
#         besked.attach(vedhæft)

#     try:
#         with smtplib.SMTP(smtp_host, smtp_port) as server:
#             server.starttls()
#             server.login(smtp_user, smtp_pass)
#             server.send_message(besked)
#         print(f"  Sendt til {modtager}.")
#     except Exception as e:
#         print(f"  Email-fejl: {e}")


# ---------------------------------------------------------------------------
# Lokal server, tunnel og QR-kode
# ---------------------------------------------------------------------------

def lokal_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) #UDP socket til at finde lokal IP-adresse ved at "forbinde" til en ekstern adresse (Google DNS)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def start_tunnel(port: int) -> object | None:
    try:
        from pyngrok import ngrok, conf
    except ImportError:
        print("  FEJL: 'pyngrok' ikke installeret.")
        return None

    token = os.environ.get("NGROK_AUTH_TOKEN", "")
    if not token:
        print(
            "  FEJL: Ingen ngrok token fundet.\n"
        )
        return None

    try:
        ngrok.set_auth_token(token)
        tunnel = ngrok.connect(port)
        return tunnel
    except Exception as e:
        print(f"  Ngrok-fejl: {e}")
        return None


def vis_qr(url: str):
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make()
        qr.print_ascii(invert=True)
    except ImportError:
        print("  FEJL: 'qrcode' ikke installeret.  pip install qrcode")


def server_kort(filsti: str, port: int = 8000, tunnel: bool = False):
    ip = lokal_ip()
    filnavn = os.path.basename(filsti)
    mappe = os.path.dirname(os.path.abspath(filsti))
    lokal_url = f"http://{ip}:{port}/{filnavn}"

    tunnel_obj = None
    tunnel_url = None
    if tunnel:
        print(f"\n  Starter ngrok-tunnel...")
        tunnel_obj = start_tunnel(port)
        if tunnel_obj:
            tunnel_url = tunnel_obj.public_url
            fuld_url = f"{tunnel_url}/{filnavn}"
            print(f"  Offentligt link: {fuld_url}")
            vis_qr(fuld_url)
        else:
            print("  Tunnel mislykkedes - falder tilbage til lokalt netværk.")

    if not tunnel_url:
        vis_qr(lokal_url)

    print(f"\n  Lokalt link:     {lokal_url}")
    if tunnel_url:
        print(f"  Offentligt link: {tunnel_url}/{filnavn}")
    print(f"  Ctrl+C for at stoppe.\n")

    os.chdir(mappe)
    handler = http.server.SimpleHTTPRequestHandler
    handler.log_message = lambda *a: None

    with socketserver.TCPServer(("", port), handler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            # Luk ngrok-tunnelen pænt
            if tunnel_obj:
                try:
                    from pyngrok import ngrok
                    ngrok.disconnect(tunnel_obj.public_url)
                except Exception:
                    pass
            print("\n  Server stoppet.")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    load_dotenv()

    parser = argparse.ArgumentParser(description="Skattejagt kort-generator")
    parser.add_argument("--file", "-f", type=str, default=None, help="Lokal HTML-fil (gemt fra browser)")
    parser.add_argument("--debug", "-d", action="store_true", help="Vis normaliseret tekst omkring koordinater")
    parser.add_argument("--solve", "-s", action="store_true", help="Brug ChatGPT til at analysere hints")
    parser.add_argument("--serve", action="store_true", help="Start lokal server + vis QR-kode")
    parser.add_argument("--tunnel", "-t", action="store_true", help="Åbn en tunnel så kortet virker på mobildata")
    parser.add_argument("--port", "-p", type=int, default=8000, help="Port til lokal server (default: 8000)")
    args = parser.parse_args()

    # Tunnel kræver serve
    if args.tunnel and not args.serve:
        args.serve = True

    # Hent HTML
    if args.file:
        print(f"Læser fil: {args.file}")
        with open(args.file, "r", encoding="utf-8") as f:
            html = f.read()
    else:
        print("Henter fra Spejdersport...")
        html = hent_html(URL)

    print(f"  {len(html):,} tegn HTML.")

    # Debug: vis linjer omkring koordinat-matches
    if args.debug:
        tekst = normaliser_tekst(html)
        debug_linjer = tekst.split("\n")
        print("\n-- DEBUG: Linjer omkring 'UTM Koordinat' --")
        for i, linje in enumerate(debug_linjer):
            if re.search(r"UTM\s*Koordinat", linje, re.IGNORECASE):
                start = max(0, i - 3)
                slut = min(len(debug_linjer), i + 8)
                print(f"\n  Match på linje {i}:")
                for j in range(start, slut):
                    markering = " >>>" if j == i else "    "
                    print(f"  {markering} [{j:4d}] {debug_linjer[j]!r}")
        print("-- SLUT DEBUG --\n")

    # Parser
    print("Parser koordinater...")
    lokationer = find_lokationer(html)

    if not lokationer:
        print(
            "\n  Ingen koordinater fundet.\n"
        )
        return

    print(f"  Fandt {len(lokationer)} lokationer:")
    for i, lok in enumerate(lokationer, 1):
        hint = f'  Hint: "{lok["hint"]}"' if lok["hint"] else ""
        print(f"    {i:3d}. {lok['by']:25s}  ({lok['lat']:.6f}, {lok['lon']:.6f}){hint}")

    # AI hint-analyse
    if args.solve:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            print("\n  Ingen API-nøgle. Brug --key eller sæt OPENAI_API_KEY i .env")
        else:
            lokationer = loes_hints(lokationer, api_key)

            print("\n-- AI Hint-Analyse --")
            for i, lok in enumerate(lokationer, 1):
                print(f"\n  {i}. {lok['by']}")
                if lok.get("hint"):
                    print(f"     Hint: {lok['hint']}")
                ai = lok.get("ai", "")
                if ai:
                    for linje in ai.split("\n"):
                        print(f"     {linje}")
                else:
                    print("     (ingen analyse)")
            print("-- Slut --")

    # Byg kort
    print("\nBygger kort...")
    fil = byg_kort(lokationer)
    print(f"  Gemt som: {fil}")

    # Server
    if args.serve:
        server_kort(fil, args.port, tunnel=args.tunnel)
    else:
        print("  Tip: --serve for lokalt netværk, --tunnel for mobildata")


if __name__ == "__main__":
    main()