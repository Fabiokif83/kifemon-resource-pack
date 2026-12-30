"""Auto-aggiornamento sicuro del pannello Parkour Live.

Perché non un sito tipo Linktree: la UI può stare sul web, ma per parlare con
Minecraft su 127.0.0.1 e custodire JWT/token serve un agente locale sul PC di
Fabio. Questo modulo fa sì che l'agente locale si aggiorni da solo: installa
una volta, i fix futuri arrivano dal manifest ospitato, senza riscaricare zip
né sostituire file a mano. config.json (token/importi) non viene mai toccato.

Sicurezza:
- solo HTTPS e solo raw.githubusercontent.com/Fabiokif83/... (repo di Fabio);
- solo file in allowlist (pannello.py, connettori.py, aggiornamenti.py);
- SHA256 di ogni file verificato contro il manifest prima di scrivere;
- backup .bak dei file sostituiti, scrittura atomica (tmp + replace);
- aggiornamento solo se la versione remota è maggiore di quella locale.
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
VERSIONE = "0.3.0"
# Manifest nel repo GitHub esistente di Fabio (kifemon-resource-pack, verificato).
# ATTENZIONE: finché i file in update-repo/parkourlive/ non vengono pubblicati
# in quel repo, il controllo risponde "manifest non ancora pubblicato".
MANIFEST_URL = ("https://raw.githubusercontent.com/Fabiokif83/kifemon-resource-pack"
                "/main/parkourlive/manifest.json")
FILE_CONSENTITI = ("pannello.py", "connettori.py", "aggiornamenti.py")
HOST_CONSENTITO = "raw.githubusercontent.com"
OWNER_CONSENTITO = "/Fabiokif83/"

_stato = {"codice": "mai_controllato", "versione_locale": VERSIONE,
          "versione_remota": None, "messaggio": "Aggiornamenti: non ancora controllati."}
_lock = threading.Lock()
_manifest_cache = None


def _imposta(codice, messaggio, remota=None):
    global _stato
    with _lock:
        _stato = {"codice": codice, "versione_locale": VERSIONE,
                  "versione_remota": remota, "messaggio": messaggio}
        return dict(_stato)


def stato():
    with _lock:
        return dict(_stato)


def _tupla_versione(v):
    parti = []
    for pezzo in str(v).split("."):
        numero = "".join(c for c in pezzo if c.isdigit())
        parti.append(int(numero) if numero else 0)
    return tuple(parti)


def _url_sicuro(url):
    return (isinstance(url, str) and url.startswith("https://" + HOST_CONSENTITO + OWNER_CONSENTITO))


def _scarica(url, fetcher=None):
    if fetcher is not None:
        return fetcher(url)
    req = urllib.request.Request(url, headers={"User-Agent": "ParkourLiveFabio/" + VERSIONE})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def controlla(registra=None, fetcher=None, manifest_url=None):
    """Controlla il manifest remoto. Non installa niente."""
    global _manifest_cache
    url = manifest_url or MANIFEST_URL
    if not _url_sicuro(url):
        return _imposta("url_non_sicuro", "Aggiornamenti: URL manifest non consentito (solo GitHub Fabiokif83 via HTTPS).")
    try:
        grezzo = _scarica(url, fetcher)
    except Exception as e:
        codice_http = getattr(e, "code", None)
        if codice_http == 404:
            stato = _imposta("non_pubblicato",
                "Aggiornamenti: manifest non ancora pubblicato sul repo GitHub (404). "
                "Il pannello funziona comunque; l'auto-update partirà appena i file vengono pubblicati.")
        else:
            stato = _imposta("non_raggiungibile",
                f"Aggiornamenti: controllo non riuscito ({e}). Il pannello funziona comunque.")
        if registra: registra("🔄 " + stato["messaggio"])
        return stato
    try:
        manifest = json.loads(grezzo.decode("utf-8") if isinstance(grezzo, bytes) else grezzo)
        remota = str(manifest["versione"])
        files = manifest["files"]
        assert isinstance(files, dict) and files
        for nome, info in files.items():
            assert nome in FILE_CONSENTITI, nome
            assert _url_sicuro(info["url"]), info["url"]
            assert len(str(info["sha256"])) == 64
    except Exception as e:
        stato = _imposta("manifest_non_valido", f"Aggiornamenti: manifest remoto non valido ({e}). Nessun file toccato.")
        if registra: registra("❌ " + stato["messaggio"])
        return stato
    _manifest_cache = manifest
    if _tupla_versione(remota) > _tupla_versione(VERSIONE):
        stato = _imposta("disponibile",
            f"Aggiornamento disponibile: versione {remota} (hai la {VERSIONE}). "
            + (str(manifest.get("note") or "") + " " if manifest.get("note") else "")
            + "Premi “Installa aggiornamento”: config.json con token e importi resta intatto.",
            remota)
    else:
        stato = _imposta("aggiornato", f"Pannello aggiornato: versione {VERSIONE} (ultima disponibile).", remota)
    if registra: registra("🔄 " + stato["messaggio"])
    return stato


def installa(registra=None, fetcher=None, cartella=None):
    """Scarica, verifica SHA256 e sostituisce i file del pannello. config.json intatto."""
    base = Path(cartella) if cartella else BASE
    if _manifest_cache is None:
        controlla(registra, fetcher)
    manifest = _manifest_cache
    if not manifest or _tupla_versione(manifest.get("versione", "0")) <= _tupla_versione(VERSIONE):
        return _imposta(stato()["codice"], "Nessun aggiornamento da installare. " + stato()["messaggio"],
                        stato().get("versione_remota"))
    # Prima scarica e verifica TUTTO: se un hash non torna, non si scrive niente.
    contenuti = {}
    try:
        for nome, info in manifest["files"].items():
            dati = _scarica(info["url"], fetcher)
            if isinstance(dati, str):
                dati = dati.encode("utf-8")
            if hashlib.sha256(dati).hexdigest() != str(info["sha256"]).lower():
                stato = _imposta("hash_non_valido",
                    f"Aggiornamento annullato: SHA256 di {nome} non corrisponde. Nessun file toccato.",
                    manifest["versione"])
                if registra: registra("❌ " + stato["messaggio"])
                return stato
            contenuti[nome] = dati
    except Exception as e:
        stato = _imposta("download_fallito", f"Aggiornamento annullato: download fallito ({e}). Nessun file toccato.",
                         manifest["versione"])
        if registra: registra("❌ " + stato["messaggio"])
        return stato
    for nome, dati in contenuti.items():
        destinazione = base / nome
        if destinazione.exists():
            (base / (nome + ".bak")).write_bytes(destinazione.read_bytes())
        temporaneo = base / (nome + ".tmp")
        temporaneo.write_bytes(dati)
        os.replace(temporaneo, destinazione)
    stato = _imposta("installato",
        f"Aggiornamento {manifest['versione']} installato (backup .bak salvati, config.json intatto). "
        "Premi “Riavvia pannello” per applicarlo.", manifest["versione"])
    if registra: registra("✅ " + stato["messaggio"])
    return stato


def riavvia(popen=None, esci=None):
    """Riavvio guidato: avvia il nuovo pannello e chiude questo processo."""
    popen = popen or subprocess.Popen
    esci = esci or (lambda: os._exit(0))
    popen([sys.executable, str(BASE / "pannello.py")], cwd=str(BASE))
    threading.Timer(0.5, esci).start()
    return {"ok": True, "messaggio": "Pannello in riavvio: ricarica la pagina tra qualche secondo."}


def controlla_all_avvio(registra=None):
    threading.Thread(target=controlla, args=(registra,), daemon=True).start()
