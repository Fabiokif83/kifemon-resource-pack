#!/usr/bin/env python3
"""Pannello locale Parkour Live Fabio. Solo libreria standard Python 3.
Avvio: python pannello.py  -> http://127.0.0.1:8770
"""
import json, os, subprocess, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import connettori
import aggiornamenti

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.json"
DEFAULT = {
  "minecraft": {"url": "http://127.0.0.1:8765", "token": ""},
  "twitch": {"canale": "", "streamelements_token": "", "attivo": False},
  "tiktok": {"username": "", "attivo": False},
  "azioni": [
    {"id":"punch","nome":"👊 Pugno","attiva":True,"cooldown":5,
     "twitch_euro":1,"twitch_bits":100,"tiktok_coin":50,"tiktok_regalo":"","follow":False},
    {"id":"back","nome":"⏪ Indietro di un livello","attiva":True,"cooldown":30,
     "twitch_euro":5,"twitch_bits":500,"tiktok_coin":500,"tiktok_regalo":"","follow":False},
    {"id":"reset","nome":"🔄 Reset all'inizio","attiva":True,"cooldown":120,
     "twitch_euro":20,"twitch_bits":2000,"tiktok_coin":5000,"tiktok_regalo":"","follow":False}
  ]
}
lock = threading.Lock()
coda = []      # eventi in attesa
log = []       # ultime azioni
ultimo = {}    # cooldown per azione
host_proc = None
host_log = []

def carica():
    if CONFIG.exists():
        try:
            d = json.loads(CONFIG.read_text(encoding="utf-8"))
            for k,v in DEFAULT.items(): d.setdefault(k,v)
            return d
        except Exception: pass
    return json.loads(json.dumps(DEFAULT))

def salva(cfg):
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

def config_pubblica():
    """Config per la pagina: il token Minecraft non viene mai mostrato."""
    cfg = carica()
    presente = bool(str(cfg.get("minecraft", {}).get("token", "")).strip())
    cfg.setdefault("minecraft", {})["token"] = ""
    cfg["minecraft"]["token_presente"] = presente
    se_presente = bool(str(cfg.get("twitch", {}).get("streamelements_token", "")).strip())
    cfg.setdefault("twitch", {})["streamelements_token"] = ""
    cfg["twitch"]["token_presente"] = se_presente
    return cfg

def percorsi_token_minecraft():
    """Percorsi ragionevoli del config della mod (Windows per primo)."""
    candidati = []
    override = os.environ.get("PARKOURLIVE_MC_CONFIG", "").strip()
    if override: candidati.append(Path(override))
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata: candidati.append(Path(appdata) / ".minecraft" / "config" / "parkourlive.json")
    profilo = os.environ.get("USERPROFILE", "").strip()
    if profilo: candidati.append(Path(profilo) / "AppData" / "Roaming" / ".minecraft" / "config" / "parkourlive.json")
    candidati += [
        Path.home() / ".minecraft" / "config" / "parkourlive.json",
        Path.home() / "Library" / "Application Support" / "minecraft" / "config" / "parkourlive.json",
        BASE.parent / "host" / "config" / "parkourlive.json",
    ]
    visti, unici = set(), []
    for p in candidati:
        chiave = str(p).lower()
        if chiave not in visti:
            visti.add(chiave); unici.append(p)
    return unici

def importa_token_minecraft(percorsi=None):
    """Legge il token dal config Minecraft e lo salva nel pannello.

    Il token non viene restituito, mostrato né scritto nel log.
    """
    cercati = list(percorsi) if percorsi is not None else percorsi_token_minecraft()
    for percorso in cercati:
        try:
            if not percorso.exists(): continue
            dati = json.loads(percorso.read_text(encoding="utf-8"))
            token = str(dati.get("token", "")).strip()
        except Exception:
            continue
        if not token: continue
        cfg = carica(); cfg.setdefault("minecraft", {})["token"] = token; salva(cfg)
        stato = stato_minecraft()
        registra("🔑 Token Minecraft importato automaticamente (non mostrato). " + stato.get("diagnosi", ""))
        return {"ok": True, "codice": "importato", "origine": str(percorso),
                "messaggio": "Token importato da Minecraft. " + stato.get("diagnosi", ""),
                "minecraft": stato}
    messaggio = ("Token non trovato nel config Minecraft. Apri Minecraft 26.3 con la mod, "
                 "entra nella mappa almeno una volta, poi ripremi “Importa token da Minecraft”. "
                 "Percorsi cercati: " + "; ".join(str(p) for p in cercati))
    registra("❌ Importazione token fallita: config Minecraft non trovato.")
    return {"ok": False, "codice": "token_non_trovato", "messaggio": messaggio,
            "minecraft": stato_minecraft()}

def registra(testo):
    with lock:
        log.insert(0, {"ora": time.strftime("%H:%M:%S"), "testo": testo})
        del log[100:]

def _diagnosi_errore(e):
    if isinstance(e, urllib.error.HTTPError) and e.code == 401:
        return "token_rifiutato", "Token rifiutato da Minecraft (401): premi “Importa token da Minecraft” per rileggerlo dal config."
    if isinstance(e, urllib.error.HTTPError):
        return "errore_http", f"Minecraft ha risposto con errore HTTP {e.code}."
    return "non_raggiungibile", ("Minecraft non raggiungibile (porta 8765 chiusa): apri Minecraft 26.3 con la mod "
                                  "ed entra nella mappa, poi riprova.")

def invia_minecraft(azione):
    cfg = carica(); mc = cfg["minecraft"]
    if not str(mc.get("token", "")).strip():
        return False, "Token Minecraft mancante: premi “Importa token da Minecraft”."
    req = urllib.request.Request(mc["url"].rstrip("/")+"/action",
        data=json.dumps({"action":azione}).encode(),
        headers={"Content-Type":"application/json","X-Parkour-Token":mc["token"]}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status == 200, r.read().decode()[:200]
    except Exception as e:
        return False, _diagnosi_errore(e)[1]

def stato_minecraft():
    cfg = carica(); mc = cfg["minecraft"]
    if not str(mc.get("token", "")).strip():
        return {"ok": False, "codice": "token_mancante",
                "diagnosi": "Token Minecraft mancante: premi “Importa token da Minecraft”."}
    req = urllib.request.Request(mc["url"].rstrip("/")+"/health",
        headers={"X-Parkour-Token":mc["token"]})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            dati = json.loads(r.read().decode())
            dati["ok"] = bool(dati.get("ok", True))
            dati["codice"] = "collegato" if dati["ok"] else "errore_bridge"
            dati["diagnosi"] = ("Minecraft collegato — livello " + str(dati.get("level", "?"))) if dati["ok"] \
                else "Bridge Minecraft raggiunto, ma risposta non valida."
            return dati
    except Exception as e:
        codice, diagnosi = _diagnosi_errore(e)
        return {"ok": False, "codice": codice, "diagnosi": diagnosi}

def valuta_evento(ev):
    """ev: {piattaforma, tipo, importo, regalo, utente}. Ritorna azioni scattate."""
    cfg = carica(); scattate = []
    # Solo l'azione con soglia piu alta raggiunta: 20 euro = reset, non anche pugno+indietro.
    def soglia(a):
        p,t=ev.get("piattaforma"),ev.get("tipo")
        if p=="twitch" and t=="donazione": return a["twitch_euro"]
        if p=="twitch" and t=="bits": return a["twitch_bits"]
        if p=="tiktok" and t=="regalo": return a["tiktok_coin"]
        return 0
    for a in sorted(cfg["azioni"], key=soglia, reverse=True):
        if not a.get("attiva"): continue
        ok = False
        p, t, imp = ev.get("piattaforma"), ev.get("tipo"), float(ev.get("importo") or 0)
        if p=="twitch" and t=="donazione" and a["twitch_euro"]>0 and imp>=a["twitch_euro"]: ok=True
        if p=="twitch" and t=="bits" and a["twitch_bits"]>0 and imp>=a["twitch_bits"]: ok=True
        if p=="tiktok" and t=="regalo":
            if a.get("tiktok_regalo") and ev.get("regalo","").lower()==a["tiktok_regalo"].lower(): ok=True
            elif a["tiktok_coin"]>0 and imp>=a["tiktok_coin"]: ok=True
        if t=="follow" and a.get("follow"): ok=True
        if not ok: continue
        ora = time.time()
        if ora - ultimo.get(a["id"],0) < float(a.get("cooldown") or 0):
            registra(f"⏳ {a['nome']} in cooldown, evento di {ev.get('utente','?')} ignorato"); continue
        ultimo[a["id"]] = ora; scattate.append(a["id"])
        with lock: coda.append({"azione":a["id"],"nome":a["nome"],"utente":ev.get("utente","?"),
                                 "piattaforma":p,"tipo":t,"importo":imp,"ora":time.strftime("%H:%M:%S")})
        break
    return scattate

def worker():
    while True:
        item = None
        with lock:
            if coda: item = coda.pop(0)
        if item:
            ok, dettaglio = invia_minecraft(item["azione"])
            registra(("✅ " if ok else "❌ ")+f"{item['nome']} da {item['utente']} ({item['piattaforma']} {item['tipo']} {item['importo']})"+("" if ok else " — Minecraft non raggiungibile: "+dettaglio))
        time.sleep(0.4)

def host_stato():
    global host_proc
    vivo = host_proc is not None and host_proc.poll() is None
    cartella = BASE.parent / "host"
    return {"attivo": vivo, "cartella": str(cartella),
            "server_jar": (cartella/"fabric-server-launch.jar").exists(),
            "mondo": (cartella/"world"/"level.dat").exists(),
            "log": host_log[-30:]}

def host_avvia():
    global host_proc
    if host_proc is not None and host_proc.poll() is None: return False, "Host gia attivo"
    cartella = BASE.parent / "host"; cartella.mkdir(exist_ok=True)
    if not (cartella/"fabric-server-launch.jar").exists():
        return False, "Manca host/fabric-server-launch.jar: esegui prima PREPARA-HOST.bat"
    if not (cartella/"world"/"level.dat").exists():
        return False, "Manca la mappa: copia la cartella del mondo Parkour Paradise 3 in host/world (link ufficiale nel README)"
    if not (cartella/"eula.txt").exists() or "eula=true" not in (cartella/"eula.txt").read_text(errors="ignore"):
        return False, "Accetta EULA Minecraft: metti eula=true in host/eula.txt"
    host_proc = subprocess.Popen(["java","-Xmx4G","-jar","fabric-server-launch.jar","nogui"],
        cwd=str(cartella), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    def leggi():
        for riga in host_proc.stdout:
            host_log.append(riga.rstrip()); del host_log[:-100]
    threading.Thread(target=leggi, daemon=True).start()
    registra("🖥 Host locale avviato (solo tuo PC, nessuna porta aperta)")
    return True, "Host avviato: in Minecraft Multiplayer -> localhost"

def host_stop():
    global host_proc
    if host_proc is None or host_proc.poll() is not None: return False, "Host non attivo"
    try:
        host_proc.stdin.write("stop\n"); host_proc.stdin.flush()
    except Exception: host_proc.terminate()
    registra("🖥 Host locale fermato")
    return True, "Stop inviato al server"

HTML = r"""<!doctype html><html lang="it"><head><meta charset="utf-8"><title>Parkour Live Fabio</title>
<style>
body{font-family:Segoe UI,Arial;background:#14101f;color:#eee;margin:0}
header{background:#241a3d;padding:14px 20px;display:flex;justify-content:space-between;align-items:center}
h1{font-size:20px;margin:0}.dot{width:12px;height:12px;border-radius:50%;display:inline-block;background:#e33}
.dot.on{background:#2e2}main{display:grid;grid-template-columns:1fr 1fr;gap:14px;padding:14px}
section{background:#1f1833;border-radius:12px;padding:14px}h2{margin:0 0 10px;font-size:16px;color:#c9a7ff}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:5px;border-bottom:1px solid #352a55;text-align:left}
input,select{background:#120d22;color:#eee;border:1px solid #4a3a75;border-radius:6px;padding:5px;width:82px}
input[type=text]{width:150px}button{background:#7b2ff7;color:#fff;border:0;border-radius:8px;padding:8px 12px;cursor:pointer;margin:3px}
button.alt{background:#352a55}small{color:#aaa}.log{font-size:13px;max-height:260px;overflow:auto}
@media(max-width:900px){main{grid-template-columns:1fr}}
</style></head><body>
<header><h1>🎮 Parkour Live Fabio — Minecraft 26.3</h1><div><span id="dot" class="dot"></span> <span id="stato">Minecraft: controllo…</span></div></header>
<main>
<section><h2>⚡ Azioni (importi modificabili quando vuoi)</h2>
<p><small>Metti 0 per disattivare una soglia. I valori si salvano sul tuo PC.</small></p>
<table><thead><tr><th>Attiva</th><th>Azione</th><th>Twitch €</th><th>Twitch bits</th><th>TikTok coin</th><th>Regalo TikTok</th><th>Follow</th><th>Cooldown s</th><th>Test</th></tr></thead>
<tbody id="azioni"></tbody></table>
<button onclick="salva()">💾 Salva importi</button> <span id="salvato"></span></section>

<section><h2>🔌 Collegamenti</h2>
<p><button onclick="importaToken()">🔑 Importa token da Minecraft</button></p>
<div id="diagnosi" role="status"><small>Diagnosi Minecraft: controllo…</small></div>
<p><small>Fallback manuale (di solito non serve):</small><br>
Minecraft token <input type="password" id="mctoken" placeholder="lascia vuoto per tenere quello importato" autocomplete="off">
<button class="alt" onclick="salva()">Salva</button></p>
<hr><h2>🟣 Twitch con StreamElements</h2>
<p><small><b>1.</b> Apri la pagina Channels, attiva <b>Show Secrets</b> e copia il <b>JWT Token</b> del canale Twitch.
Non mostrarlo in live e non mandarlo in chat.</small><br>
<a href="https://streamelements.com/dashboard/account/channels" target="_blank" rel="noopener"><button type="button">↗ Apri StreamElements: prendi JWT</button></a></p>
<p><small><b>2.</b> Installa o verifica la libreria Astro WebSocket (websocket-client), senza terminale:</small><br>
<button type="button" id="btndep" onclick="installaDipendenza()">⬇ Installa/verifica dipendenza Twitch</button></p>
<p><small><b>3.</b> Incolla JWT, poi collega:</small><br>
Twitch canale <input type="text" id="twcanale" placeholder="fabiokif83">
StreamElements JWT <input type="password" id="setoken" placeholder="lascia vuoto per tenere quello salvato" autocomplete="off">
<button type="button" onclick="collegaTwitch()">🟣 Salva e collega Twitch</button></p>
<div id="twitchstato" role="status"><small>StreamElements: controllo…</small></div>
<p>TikTok username <input type="text" id="ttuser" placeholder="fabiokif83_"></p>
<p><small>Senza JWT Twitch resta in simulazione. Il JWT resta salvato solo sul tuo PC e non viene mostrato nel log.</small></p></section>

<section><h2>🔄 Aggiornamenti pannello</h2>
<p><small>Installi una volta sola: i fix futuri arrivano da soli dal repo GitHub, senza riscaricare zip
né sostituire file. <b>config.json</b> con token e importi resta intatto. Serve comunque questo agente
locale sul tuo PC: un sito web da solo non può parlare con Minecraft su 127.0.0.1 né custodire il JWT.</small></p>
<div id="aggstato" role="status"><small>Aggiornamenti: controllo…</small></div>
<button type="button" onclick="aggiornamenti('controlla')">🔍 Controlla aggiornamenti</button>
<button type="button" id="btnagg" onclick="aggiornamenti('installa')" disabled>⬇ Installa aggiornamento</button>
<button type="button" class="alt" id="btnriavvia" onclick="aggiornamenti('riavvia')" disabled>♻ Riavvia pannello</button></section>

<section><h2>🧪 Simulazione eventi</h2>
<select id="simp"><option value="twitch">Twitch</option><option value="tiktok">TikTok</option></select>
<select id="simt"><option value="donazione">Donazione €</option><option value="bits">Bits</option>
<option value="regalo">Regalo/coin</option><option value="follow">Follow</option></select>
<input id="simi" type="number" value="1" step="any"> <input id="simg" type="text" placeholder="nome regalo">
<button onclick="simula()">▶ Simula evento</button>
<p><small>Prova: Twitch donazione 1 = pugno, 5 = indietro, 20 = reset (se non cambi gli importi).</small></p></section>

<section><h2>🖥 Host sul tuo PC</h2>
<p><small>Consigliato per iniziare: singleplayer integrato (apri la mappa con la mod, niente server).
Host locale serve se vuoi entrare come in un server: gira solo sul tuo PC, nessuna porta da aprire.
Amici da fuori casa: servono VPN (es. Tailscale) o port forwarding, non incluso.</small></p>
<button onclick="host('start')">▶ Avvia host locale</button>
<button class="alt" onclick="host('stop')">⏹ Ferma host</button>
<div id="hoststato"></div><div class="log" id="hostlog"></div></section>

<section><h2>📋 Coda e log azioni</h2><div id="coda"></div><div class="log" id="log"></div></section>
</main>
<script>
let cfg;
async function carica(){cfg=await(await fetch('/api/config')).json();
 document.getElementById('mctoken').value='';
 document.getElementById('twcanale').value=cfg.twitch.canale||'';
 document.getElementById('setoken').value='';
 document.getElementById('ttuser').value=cfg.tiktok.username||'';
 document.getElementById('azioni').innerHTML=cfg.azioni.map((a,i)=>`<tr>
 <td><input type="checkbox" id="att${i}" ${a.attiva?'checked':''}></td><td>${a.nome}</td>
 <td><input type="number" step="any" id="eur${i}" value="${a.twitch_euro}"></td>
 <td><input type="number" id="bits${i}" value="${a.twitch_bits}"></td>
 <td><input type="number" id="coin${i}" value="${a.tiktok_coin}"></td>
 <td><input type="text" id="reg${i}" value="${a.tiktok_regalo||''}" placeholder="es. Rosa"></td>
 <td><input type="checkbox" id="fol${i}" ${a.follow?'checked':''}></td>
 <td><input type="number" id="cd${i}" value="${a.cooldown}"></td>
 <td><button class="alt" onclick="test('${a.id}')">▶</button></td></tr>`).join('');}
async function salva(){cfg.minecraft.token=document.getElementById('mctoken').value.trim();
 cfg.twitch.canale=document.getElementById('twcanale').value.trim();
 cfg.twitch.streamelements_token=document.getElementById('setoken').value.trim();
 cfg.tiktok.username=document.getElementById('ttuser').value.trim();
 cfg.azioni.forEach((a,i)=>{a.attiva=document.getElementById('att'+i).checked;
  a.twitch_euro=+document.getElementById('eur'+i).value;a.twitch_bits=+document.getElementById('bits'+i).value;
  a.tiktok_coin=+document.getElementById('coin'+i).value;a.tiktok_regalo=document.getElementById('reg'+i).value.trim();
  a.follow=document.getElementById('fol'+i).checked;a.cooldown=+document.getElementById('cd'+i).value;});
 await fetch('/api/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(cfg)});
 document.getElementById('mctoken').value='';document.getElementById('setoken').value='';
 document.getElementById('salvato').textContent='✅ Salvato';aggiorna();}
async function importaToken(){let r=await(await fetch('/api/importa-token',{method:'POST'})).json();
 document.getElementById('mctoken').value='';
 document.getElementById('diagnosi').textContent=r.messaggio;aggiorna();}
async function installaDipendenza(){let b=document.getElementById('btndep');b.disabled=true;b.textContent='⏳ Installazione in corso…';
 let r=await(await fetch('/api/twitch/installa-dipendenza',{method:'POST'})).json();
 document.getElementById('twitchstato').textContent=r.messaggio;b.disabled=false;b.textContent='⬇ Installa/verifica dipendenza Twitch';aggiorna();}
async function collegaTwitch(){await salva();let r=await(await fetch('/api/twitch/collega',{method:'POST'})).json();
 document.getElementById('twitchstato').textContent=r.messaggio;aggiorna();}
async function aggiornamenti(azione){let r=await(await fetch('/api/aggiornamenti/'+azione,{method:'POST'})).json();
 document.getElementById('aggstato').textContent=r.messaggio;
 document.getElementById('btnagg').disabled=r.codice!=='disponibile';
 document.getElementById('btnriavvia').disabled=r.codice!=='installato';
 if(azione==='riavvia')setTimeout(()=>location.reload(),3000);aggiorna();}
async function test(a){await fetch('/api/test',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({azione:a})});aggiorna();}
async function simula(){await salva();let r=await(await fetch('/api/evento',{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({piattaforma:document.getElementById('simp').value,tipo:document.getElementById('simt').value,
 importo:+document.getElementById('simi').value,regalo:document.getElementById('simg').value,utente:'Simulazione'})})).json();
 alert(r.scattate.length?'Azioni scattate: '+r.scattate.join(', '):'Nessuna azione: importo sotto soglia o cooldown');aggiorna();}
async function host(a){let r=await(await fetch('/api/host/'+a,{method:'POST'})).json();alert(r.messaggio);aggiorna();}
async function aggiorna(){let s=await(await fetch('/api/stato')).json();
 document.getElementById('dot').className='dot'+(s.minecraft.ok?' on':'');
 document.getElementById('stato').textContent=s.minecraft.diagnosi||(s.minecraft.ok?'Minecraft collegato':'Minecraft non collegato');
 document.getElementById('diagnosi').textContent='Diagnosi: '+(s.minecraft.diagnosi||'controllo…');
 document.getElementById('twitchstato').textContent=(s.twitch&&s.twitch.messaggio)||'StreamElements: controllo…';
 if(s.aggiornamenti){document.getElementById('aggstato').textContent=s.aggiornamenti.messaggio;
 document.getElementById('btnagg').disabled=s.aggiornamenti.codice!=='disponibile';
 document.getElementById('btnriavvia').disabled=s.aggiornamenti.codice!=='installato';}
 document.getElementById('coda').innerHTML='<b>In coda:</b> '+(s.coda.length?s.coda.map(c=>c.nome).join(', '):'nessuna');
 document.getElementById('hoststato').textContent=s.host.attivo?'Host attivo: Multiplayer -> localhost':('Host fermo'+(s.host.server_jar?'':' — esegui PREPARA-HOST.bat')+(s.host.mondo?'':' — mappa da importare in host/world'));
 document.getElementById('hostlog').innerHTML=(s.host.log||[]).map(r=>`<div>${r}</div>`).join('');
 document.getElementById('log').innerHTML=s.log.map(l=>`<div>${l.ora} ${l.testo}</div>`).join('');}
carica();aggiorna();setInterval(aggiorna,2000);
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def rispondi(self,code,body,tipo="application/json"):
        b=body.encode() if isinstance(body,str) else body
        self.send_response(code);self.send_header("Content-Type",tipo);self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
    def do_GET(self):
        if self.path=="/": self.rispondi(200,HTML,"text/html; charset=utf-8")
        elif self.path=="/api/config": self.rispondi(200,json.dumps(config_pubblica(),ensure_ascii=False))
        elif self.path=="/api/stato":
            with lock: c=list(coda); l=list(log)
            self.rispondi(200,json.dumps({"minecraft":stato_minecraft(),"twitch":connettori.stato_streamelements(carica()),"aggiornamenti":aggiornamenti.stato(),"coda":c,"log":l,"host":host_stato()},ensure_ascii=False))
        else: self.rispondi(404,"{}")
    def do_POST(self):
        dati=json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
        if self.path=="/api/config":
            # Campo token vuoto = tieni quello importato/salvato (non viene mai mostrato).
            if not str(dati.get("minecraft",{}).get("token","")).strip():
                dati.setdefault("minecraft",{})["token"]=carica().get("minecraft",{}).get("token","")
            if not str(dati.get("twitch",{}).get("streamelements_token","")).strip():
                dati.setdefault("twitch",{})["streamelements_token"]=carica().get("twitch",{}).get("streamelements_token","")
            dati.get("minecraft",{}).pop("token_presente",None); dati.get("twitch",{}).pop("token_presente",None)
            salva(dati); self.rispondi(200,'{"ok":true}')
        elif self.path=="/api/importa-token":
            self.rispondi(200,json.dumps(importa_token_minecraft(),ensure_ascii=False))
        elif self.path=="/api/twitch/installa-dipendenza":
            self.rispondi(200,json.dumps(connettori.installa_dipendenza_twitch(registra),ensure_ascii=False))
        elif self.path=="/api/twitch/collega":
            self.rispondi(200,json.dumps(connettori.collega_streamelements(carica(),valuta_evento,registra),ensure_ascii=False))
        elif self.path=="/api/aggiornamenti/controlla":
            self.rispondi(200,json.dumps(aggiornamenti.controlla(registra),ensure_ascii=False))
        elif self.path=="/api/aggiornamenti/installa":
            self.rispondi(200,json.dumps(aggiornamenti.installa(registra),ensure_ascii=False))
        elif self.path=="/api/aggiornamenti/riavvia":
            self.rispondi(200,json.dumps(aggiornamenti.riavvia(),ensure_ascii=False))
        elif self.path=="/api/test":
            with lock: coda.append({"azione":dati["azione"],"nome":dati["azione"],"utente":"Test","piattaforma":"pannello","tipo":"test","importo":0,"ora":time.strftime("%H:%M:%S")})
            self.rispondi(200,'{"ok":true}')
        elif self.path=="/api/host/start":
            ok,m=host_avvia(); self.rispondi(200,json.dumps({"ok":ok,"messaggio":m},ensure_ascii=False))
        elif self.path=="/api/host/stop":
            ok,m=host_stop(); self.rispondi(200,json.dumps({"ok":ok,"messaggio":m},ensure_ascii=False))
        elif self.path=="/api/evento":
            self.rispondi(200,json.dumps({"scattate":valuta_evento(dati)}))
        else: self.rispondi(404,"{}")

if __name__=="__main__":
    threading.Thread(target=worker,daemon=True).start()
    aggiornamenti.controlla_all_avvio(registra)
    try:
        connettori.avvia(carica(), valuta_evento, registra)
    except Exception as e:
        registra(f"🔌 Connettori live non avviati: {e}")
    print("Parkour Live Fabio: http://127.0.0.1:8770  (Ctrl+C per chiudere)")
    ThreadingHTTPServer(("127.0.0.1",8770),H).serve_forever()
