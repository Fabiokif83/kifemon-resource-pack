"""Collegamenti live. Librerie opzionali, nessuna credenziale nel codice.
- Twitch/StreamElements: Astro WebSocket ufficiale (wss://astro.streamelements.com/)
  con websocket-client (installabile dal pannello). NON usare realtime.streamelements.com:
  è Socket.io v2 e un client Socket.io moderno riceve "unexpected status code 400".
- TikTok: TikTokLive
Senza librerie/token il pannello resta in simulazione e lo dice chiaramente.
I token non vengono mai scritti nel log né restituiti negli stati.
"""
import importlib
import importlib.util
import json
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid

ASTRO_URL = "wss://astro.streamelements.com/"
TOPIC_ATTIVITA = "channel.activities"

_stato_se = {"codice": "simulazione", "autenticato": False,
             "messaggio": "StreamElements: simulazione (JWT non inserito)."}
_lock_se = threading.Lock()
_generazione_se = 0          # incrementata a ogni nuovo collegamento: ferma i vecchi thread
_ws_se = None                # websocket corrente, per chiuderlo al ricollegamento


def _numero(valore):
    try:
        return float(valore or 0)
    except (TypeError, ValueError):
        return 0.0


def mappa_streamelements(messaggio):
    """Messaggio Astro channel.activities (o payload legacy) -> evento pannello, o None.

    Payload ufficiale Astro:
      {"type":"message","topic":"channel.activities",
       "data":{"type":"tip|cheer|follow","provider":"twitch","channel":"...",
               "data":{"username":"...","displayName":"...","amount":...}}}
    Accetta anche il vecchio formato {"type":"tip","data":{...}} e channel.tips
    {"data":{"donation":{"user":{"username":...},"amount":...,"currency":...}}}.
    """
    msg = messaggio or {}
    dati = msg.get("data") or {}
    # channel.tips: donazione in data.donation
    donazione = dati.get("donation") if isinstance(dati, dict) else None
    if isinstance(donazione, dict):
        utente = ((donazione.get("user") or {}).get("username") or "?")
        return {"piattaforma": "twitch", "tipo": "donazione",
                "importo": _numero(donazione.get("amount")), "utente": utente,
                "valuta": donazione.get("currency") or ""}
    tipo = dati.get("type") or msg.get("type") or ""
    interno = dati.get("data") if isinstance(dati.get("data"), dict) else dati
    provider = str(dati.get("provider") or "").lower()
    utente = interno.get("username") or interno.get("displayName") or "?"
    if tipo == "tip":
        if provider and provider not in ("twitch", "streamelements"):
            return None
        return {"piattaforma": "twitch", "tipo": "donazione",
                "importo": _numero(interno.get("amount")), "utente": utente,
                "valuta": interno.get("currency") or ""}
    if tipo == "cheer":
        if provider and provider != "twitch":
            return None
        return {"piattaforma": "twitch", "tipo": "bits",
                "importo": _numero(interno.get("amount", interno.get("bits"))), "utente": utente}
    if tipo in ("follow", "follower"):
        if provider and provider != "twitch":
            return None
        return {"piattaforma": "twitch", "tipo": "follow", "importo": 0, "utente": utente}
    return None


def mappa_tiktok_regalo(nome_regalo, coin, utente):
    return {"piattaforma": "tiktok", "tipo": "regalo", "importo": float(coin or 0),
            "regalo": nome_regalo or "", "utente": utente or "?"}


def dipendenza_websocket():
    return importlib.util.find_spec("websocket") is not None


# Nome storico usato da vecchie versioni del pannello/test.
def dipendenza_socketio():
    return dipendenza_websocket()


def _imposta_stato(codice, messaggio, autenticato=False):
    global _stato_se
    with _lock_se:
        _stato_se = {"codice": codice, "autenticato": autenticato, "messaggio": messaggio}
    return stato_streamelements()


def stato_streamelements(cfg=None):
    """Stato chiaro per UI: simulazione / manca dipendenza / autenticato / errore."""
    token = ""
    if cfg is not None:
        token = str((cfg.get("twitch") or {}).get("streamelements_token", "")).strip()
    with _lock_se:
        stato = dict(_stato_se)
    stato["dipendenza"] = dipendenza_websocket()
    stato["token_presente"] = bool(token) if cfg is not None else stato.get("token_presente", False)
    if cfg is not None and not token:
        stato.update(codice="simulazione", autenticato=False,
                     messaggio="StreamElements: simulazione (JWT non inserito).")
    elif cfg is not None and token and not stato["dipendenza"] and stato["codice"] in ("simulazione", "da_collegare", "manca_dipendenza"):
        stato.update(codice="manca_dipendenza", autenticato=False,
                     messaggio="StreamElements: manca websocket-client. Premi “Installa/verifica dipendenza Twitch”.")
    elif cfg is not None and token and stato["codice"] == "simulazione":
        stato.update(codice="da_collegare", autenticato=False,
                     messaggio="StreamElements: JWT salvato, premi “Salva e collega Twitch”.")
    return stato


def installa_dipendenza_twitch(registra=None, runner=None, verifica=None):
    """Verifica/installa websocket-client con lo stesso Python del pannello.

    Nessun terminale per Fabio: pip gira dal pulsante del pannello.
    """
    verifica = verifica or dipendenza_websocket
    if verifica():
        msg = "Dipendenza Twitch già presente: websocket-client OK."
        if registra: registra("✅ " + msg)
        return {"ok": True, "codice": "dipendenza_ok", "messaggio": msg}
    runner = runner or subprocess.run
    try:
        esito = runner([sys.executable, "-m", "pip", "install", "websocket-client"],
                       capture_output=True, text=True, timeout=300)
    except Exception as e:
        msg = f"Installazione dipendenza Twitch fallita: {e}"
        if registra: registra("❌ " + msg)
        return {"ok": False, "codice": "installazione_fallita", "messaggio": msg}
    importlib.invalidate_caches()
    if getattr(esito, "returncode", 1) == 0 and verifica():
        msg = "Dipendenza Twitch installata: websocket-client OK. Ora premi “Salva e collega Twitch”."
        if registra: registra("✅ " + msg)
        return {"ok": True, "codice": "dipendenza_ok", "messaggio": msg}
    dettaglio = (getattr(esito, "stderr", "") or getattr(esito, "stdout", "") or "").strip().splitlines()
    msg = "Installazione dipendenza Twitch non riuscita" + (": " + dettaglio[-1][:200] if dettaglio else ".")
    if registra: registra("❌ " + msg)
    return {"ok": False, "codice": "installazione_fallita", "messaggio": msg}


# Nome storico: il pannello aggiornato usa installa_dipendenza_twitch.
def installa_dipendenza_socketio(registra=None, runner=None, verifica=None):
    return installa_dipendenza_twitch(registra, runner, verifica)


def _pulisci_errore(e, token):
    testo = str(e)
    if token:
        testo = testo.replace(token, "***")
    return testo[:200]


def _gestisci_evento(messaggio, on_evento, registra):
    ev = mappa_streamelements(messaggio)
    if not ev:
        tipo = ((messaggio.get("data") or {}).get("type") or messaggio.get("type") or "?")
        registra(f"📥 StreamElements: attività {tipo} ricevuta (nessuna azione collegata).")
        return
    unita = (" " + (ev.get("valuta") or "€")) if ev["tipo"] == "donazione" else (" bits" if ev["tipo"] == "bits" else "")
    registra(f"📥 Twitch/StreamElements: {ev['tipo']} {ev['importo']:g}{unita} da {ev['utente']}.")
    scattate = on_evento(ev) or []
    registra("⚡ Azioni scattate: " + (", ".join(scattate) if scattate else "nessuna (sotto soglia o cooldown)."))


def _loop_astro(token, on_evento, registra, generazione, client_factory=None,
                max_tentativi=None, sleep_fn=None):
    """Loop Astro: welcome -> subscribe channel.activities (JWT) -> response/message.

    Heartbeat: websocket-client risponde PONG ai PING del server (ogni 30s) mentre
    recv() è attiva; in più mandiamo un ping ogni 25s. Reconnect con backoff
    2/5/10/30s; reconnect_token Astro per shutdown graceful (sottoscrizioni ripristinate).
    JWT rifiutato (err_unauthorized): stop, niente loop infinito.
    """
    global _ws_se
    sleep_fn = sleep_fn or time.sleep
    reconnect_token = ""
    attese = [2, 5, 10, 30]
    tentativo = 0
    while generazione == _generazione_se:
        tentativo += 1
        url = ASTRO_URL
        if reconnect_token:
            url += "?reconnect_token=" + urllib.parse.quote(reconnect_token, safe="")
        ripristinate = bool(reconnect_token)
        reconnect_token = ""
        ws = None
        try:
            if client_factory is not None:
                ws = client_factory(url)
            else:
                import websocket  # type: ignore
                ws = websocket.create_connection(url, timeout=15)
            _ws_se = ws
            if hasattr(ws, "settimeout"):
                ws.settimeout(1)
            _imposta_stato("collegamento", "StreamElements Astro: collegato, in attesa di welcome…")
            ultimo_ping = time.monotonic()
            while generazione == _generazione_se:
                try:
                    grezzo = ws.recv()
                except Exception as e:
                    if e.__class__.__name__ in ("WebSocketTimeoutException", "TimeoutError", "timeout"):
                        if time.monotonic() - ultimo_ping >= 25 and hasattr(ws, "ping"):
                            try: ws.ping()
                            except Exception: pass
                            ultimo_ping = time.monotonic()
                        continue
                    raise
                if grezzo in ("", None):
                    raise ConnectionError("connessione chiusa dal server")
                if isinstance(grezzo, bytes):
                    grezzo = grezzo.decode("utf-8", "ignore")
                try:
                    messaggio = json.loads(grezzo)
                except Exception:
                    continue
                tipo = messaggio.get("type")
                if tipo == "welcome":
                    if ripristinate:
                        stato = _imposta_stato("autenticato",
                            "StreamElements: autenticato ✅ (ricollegato, sottoscrizioni ripristinate) In ascolto di donazioni/bits/follow Twitch.", True)
                        registra("🔌 " + stato["messaggio"])
                    else:
                        ws.send(json.dumps({
                            "type": "subscribe",
                            "nonce": uuid.uuid4().hex,
                            "data": {"topic": TOPIC_ATTIVITA, "token": token, "token_type": "jwt"},
                        }))
                        _imposta_stato("collegamento",
                            "StreamElements Astro: welcome ricevuto, sottoscrizione channel.activities in corso…")
                elif tipo == "response":
                    if messaggio.get("error"):
                        errore = str(messaggio.get("error"))
                        dettaglio = str((messaggio.get("data") or {}).get("message") or "")
                        if errore == "err_unauthorized":
                            stato = _imposta_stato("errore_autenticazione",
                                "StreamElements: JWT rifiutato. Ricopialo da Channels → Show Secrets (canale Twitch giusto) e riprova.")
                            registra("❌ " + stato["messaggio"])
                            return
                        stato = _imposta_stato("errore_collegamento",
                            f"StreamElements Astro: errore {errore}" + (f" ({dettaglio[:120]})" if dettaglio else "") + ".")
                        registra("❌ " + stato["messaggio"])
                        raise ConnectionError(errore)
                    stato = _imposta_stato("autenticato",
                        "StreamElements: autenticato ✅ In ascolto di donazioni/bits/follow Twitch.", True)
                    registra("🔌 " + stato["messaggio"])
                elif tipo == "message":
                    if messaggio.get("topic") == TOPIC_ATTIVITA:
                        _gestisci_evento(messaggio, on_evento, registra)
                elif tipo == "reconnect":
                    reconnect_token = str((messaggio.get("data") or {}).get("reconnect_token") or "")
                    registra("🔌 StreamElements Astro: shutdown del server, ricollegamento con reconnect token…")
                    break
        except Exception as e:
            if generazione != _generazione_se:
                return
            stato = _imposta_stato("disconnesso",
                f"StreamElements Astro: collegamento interrotto ({_pulisci_errore(e, token)}), riconnessione automatica…")
            registra("🔌 " + stato["messaggio"])
        finally:
            if ws is not None:
                try: ws.close()
                except Exception: pass
            if _ws_se is ws:
                _ws_se = None
        if generazione != _generazione_se:
            return
        if max_tentativi is not None and tentativo >= max_tentativi:
            return
        # Reconnect token: subito; altrimenti backoff crescente.
        if not reconnect_token:
            sleep_fn(attese[min(tentativo - 1, len(attese) - 1)])


def collega_streamelements(cfg, on_evento, registra, client_factory=None,
                           max_tentativi=None, sleep_fn=None, sincrono=False):
    """Collega StreamElements Astro con JWT salvato. Ritorna stato (senza token)."""
    global _generazione_se, _ws_se
    token = str((cfg.get("twitch") or {}).get("streamelements_token", "")).strip()
    _generazione_se += 1
    generazione = _generazione_se
    if _ws_se is not None:
        try: _ws_se.close()
        except Exception: pass
        _ws_se = None
    if not token:
        stato = _imposta_stato("simulazione", "StreamElements: simulazione (JWT non inserito).")
        registra("🔌 " + stato["messaggio"]); return stato
    if client_factory is None and not dipendenza_websocket():
        stato = _imposta_stato("manca_dipendenza",
            "StreamElements: manca websocket-client. Premi “Installa/verifica dipendenza Twitch”.")
        registra("🔌 " + stato["messaggio"]); return stato
    _imposta_stato("collegamento", "StreamElements Astro: collegamento in corso…")
    argomenti = (token, on_evento, registra, generazione)
    opzioni = {"client_factory": client_factory, "max_tentativi": max_tentativi, "sleep_fn": sleep_fn}
    if sincrono:
        _loop_astro(*argomenti, **opzioni)
    else:
        threading.Thread(target=_loop_astro, args=argomenti, kwargs=opzioni, daemon=True).start()
    return stato_streamelements(cfg)


def avvia(cfg, on_evento, registra):
    """Avvia i thread live se token/librerie presenti. Ritorna lista stati."""
    stati = [collega_streamelements(cfg, on_evento, registra)["messaggio"]]

    user = (cfg.get("tiktok") or {}).get("username", "")
    if user:
        try:
            from TikTokLive import TikTokLiveClient  # type: ignore
            from TikTokLive.events import GiftEvent, FollowEvent  # type: ignore
            client = TikTokLiveClient(unique_id=user)
            @client.on(GiftEvent)
            async def _g(event):
                g = event.gift
                on_evento(mappa_tiktok_regalo(getattr(g, "name", ""), getattr(g, "diamond_count", 0),
                                               getattr(event.user, "nickname", "?")))
            @client.on(FollowEvent)
            async def _f(event):
                on_evento({"piattaforma": "tiktok", "tipo": "follow", "importo": 0,
                           "utente": getattr(event.user, "nickname", "?")})
            threading.Thread(target=client.run, daemon=True).start()
            stati.append("TikTok: collegamento avviato (da verificare in live)")
        except ImportError:
            stati.append("TikTok: manca libreria, esegui: pip install TikTokLive")
        except Exception as e:
            stati.append(f"TikTok: errore {e}")
    else:
        stati.append("TikTok: username non inserito, solo simulazione")
    registra("🔌 " + stati[-1])
    return stati
