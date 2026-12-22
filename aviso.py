"""Avisos por Telegram. Nunca imprime el token, el chat ni el mensaje."""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

LIMA = timezone(timedelta(hours=-5))
HORA_CORTE = 20  # el resumen cubre de 20:00 a 20:00, hora de Lima


def enviar(texto):
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Aviso: falta configurar Telegram.", flush=True)
        return False
    pedido = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps({"chat_id": chat, "text": texto}).encode(),
        headers={"Content-Type": "application/json"})
    for _ in range(3):
        try:
            with urllib.request.urlopen(pedido, timeout=20) as r:
                if json.load(r).get("ok"):
                    print("Aviso enviado.", flush=True)
                    return True
        except urllib.error.HTTPError as e:
            print(f"Aviso no enviado (HTTP {e.code}).", flush=True)
        except Exception as e:
            print(f"Aviso no enviado ({type(e).__name__}).", flush=True)
    return False


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError("gh fallo")
    return r.stdout


def fecha(texto):
    return datetime.fromisoformat(texto[:19]).replace(tzinfo=timezone.utc)


def ultimo_corte(ahora):
    corte = ahora.astimezone(LIMA).replace(hour=HORA_CORTE, minute=0, second=0, microsecond=0)
    return corte if corte <= ahora else corte - timedelta(days=1)


def contar(inicio, fin):
    corridas = json.loads(gh("run", "list", "-L", "200", "--json", "databaseId,createdAt,status,conclusion"))
    total = {"intentos": 0, "capacidad": 0, "limite": 0, "otros": 0, "corridas": 0, "sin_leer": 0}
    for c in corridas:
        creada = fecha(c["createdAt"])
        if c["status"] != "completed" or creada >= fin or creada < inicio - timedelta(hours=2):
            continue
        try:
            registro = gh("run", "view", str(c["databaseId"]), "--log")
        except RuntimeError:
            if c["conclusion"] != "cancelled":
                total["sin_leer"] += 1
            continue
        hubo = False
        for linea in registro.splitlines():
            m = re.search(r"(\d{4}-\d\d-\d\dT[\d:]{8})\S*Z \[[\d:]+\] Intento \d+: (.*)", linea)
            if not m or not inicio <= fecha(m[1]) < fin:
                continue
            hubo = True
            total["intentos"] += 1
            tipo = ("capacidad" if "sin capacidad" in m[2] else
                    "limite" if "429" in m[2] else "otros")
            total[tipo] += 1
        total["corridas"] += hubo
    return total


def resumen():
    corte = ultimo_corte(datetime.now(timezone.utc))
    previos = json.loads(gh("api", f"repos/{os.environ['GH_REPO']}/actions/artifacts?name=resumen&per_page=100"))
    if any(fecha(a["created_at"]) >= corte for a in previos["artifacts"]):
        print("Resumen de hoy ya enviado.")
        return
    inicio = corte - timedelta(days=1)
    t = contar(inicio, corte)
    texto = (f"📊 Resumen 24 h de la VM\n{inicio:%d/%m %H:%M} a {corte:%d/%m %H:%M} (Lima)\n\n"
             f"Intentos: {t['intentos']}\n"
             f"• Sin capacidad: {t['capacidad']}\n"
             f"• Límite de pedidos: {t['limite']}\n"
             f"• Otros fallos: {t['otros']}\n"
             f"Corridas: {t['corridas']}\n")
    if t["sin_leer"]:
        texto += f"Corridas sin registro legible: {t['sin_leer']}\n"
    texto += "\nTodavía no se consigue. Sigo intentando."
    if not enviar(texto):
        sys.exit(1)
    with open("resumen.txt", "w") as f:
        f.write(f"{corte:%Y-%m-%d}\n")
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
        f.write("enviado=si\n")


if __name__ == "__main__":
    resumen()
