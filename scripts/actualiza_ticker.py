# -*- coding: utf-8 -*-
"""
ESTADO LETÁRGICO · robot de titulares (cada 2 horas).

Lee Google News RSS (es) para TODAS las causas del panel, de todos los partidos,
y escribe titulares.js:
  · "ticker": la cinta de arriba. Titulares de los últimos días repartidos entre
    partidos (por turnos) para que no los copen las causas con más cobertura, como
    mucho dos por causa.
  · "porCaso": los últimos titulares de cada causa (los usan la vista chat y las
    fichas).
  · "porPartido": titulares de corrupción de cada partido que no son de una causa
    concreta de la base (sirven para detectar casos nuevos).

Cada pasada consulta siempre las causas recientes (2018-hoy), las abiertas y una
búsqueda general por partido, más una tanda rotatoria del resto de causas, de modo
que todas se revisan varias veces al día. Lo que no se consulta en una pasada se
conserva de las anteriores.

Solo escribe titulares.js: nunca toca los datos judiciales. Sin dependencias
externas (solo biblioteca estándar). propuesta_ia.py y actualiza_historico.py
importan de aquí CONSULTAS, descarga_rss, parsea_rss, lee_datos y escribe_datos.
"""
import json, os, re, sys, time, unicodedata, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUTA_DATOS = os.path.join(RAIZ, "datos.js")
RUTA_HIST = os.path.join(RAIZ, "historico.js")
RUTA_TIT = os.path.join(RAIZ, "titulares.js")
PREFIJO_TIT = "window.EL_TIT = "

DIAS_TICKER = 10       # antigüedad máxima de un titular en la cinta
DIAS_CASO = 60         # antigüedad máxima de los titulares guardados por causa
POR_CASO = 4           # titulares guardados por causa
POR_PARTIDO = 10       # titulares generales guardados por partido
MAX_TICKER = 28
MAX_POR_PARTIDO_TICKER = 8
MAX_POR_CASO_TICKER = 2
ROTACION = 35          # causas «del resto» consultadas en cada pasada
PAUSA = 0.25           # segundos entre consultas
ABIERTOS = {"inst", "juicio", "condnf", "parc"}
MESES = ["ENE","FEB","MAR","ABR","MAY","JUN","JUL","AGO","SEP","OCT","NOV","DIC"]

# Consultas de las causas de 2018-hoy (datos.js). propuesta_ia.py usa la lista.
K_CONSULTAS = {
    "k1": "caso Koldo Ábalos",
    "k2": "Santos Cerdán Audiencia Nacional",
    "k3": "Begoña Gómez juicio jurado",
    "k4": "David Sánchez juicio Badajoz",
    "k5": "García Ortiz fiscal general",
    "k6": "Leire Díez Audiencia Nacional",
    "k7": "caso hidrocarburos Aldama",
    "k8": "caso Mediador Tito Berni",
    "k9": "caso Plus Ultra Zapatero",
}
CONSULTAS = list(K_CONSULTAS.values())

# Búsqueda general por partido y cómo reconocer al partido en un titular
PARTIDOS = {
    "psoe": ("PSOE corrupción juez", [r"\bPSOE\b", r"socialista", r"\bPSC\b", r"\bPSPV\b", r"PSdeG", r"\bPSN\b"]),
    "pp": ("PP corrupción juez", [r"\bPP\b", r"Partido Popular", r"\bpopular(es)?\b"]),
    "vox": ("Vox corrupción juez", [r"\bVox\b"]),
    "podemos": ("Podemos corrupción juez", [r"\bPodemos\b"]),
    "sumar": ("Sumar Más Madrid Comuns corrupción juez", [r"\bSumar\b", r"Más Madrid", r"\bComuns\b"]),
    "iu": ("Izquierda Unida corrupción juez", [r"\bIU\b", r"Izquierda Unida"]),
    "cs": ("Ciudadanos Cs corrupción juez", [r"\bCiudadanos\b", r"\bCs\b"]),
    "junts": ("Junts corrupción juez", [r"\bJunts\b", r"Convergència", r"\bCiU\b", r"PDeCAT"]),
    "erc": ("ERC corrupción juez", [r"\bERC\b", r"Esquerra"]),
    "pnv": ("PNV corrupción juez", [r"\bPNV\b", r"\bEAJ\b"]),
    "bildu": ("Bildu corrupción juez", [r"Bildu"]),
    "bng": ("BNG corrupción", [r"\bBNG\b"]),
    "compromis": ("Compromís corrupción juez", [r"Compromís"]),
    "cc": ("Coalición Canaria corrupción", [r"Coalición Canaria"]),
    "upn": ("UPN corrupción", [r"\bUPN\b"]),
}
# Un titular «de corrupción» tiene que nombrar algún paso judicial o policial
CORRUPCION = re.compile(
    r"corrup|juicio|juez|jueza|juzgad|fiscal|anticorrupci|imputad|investigad|procesad|condena|"
    r"absuel|absoluci|sentencia|tribunal|audiencia|supremo|\bUCO\b|\bUDEF\b|malversaci|cohecho|"
    r"blanqueo|prevaricaci|tr[aá]fico de influencias|comisiones|mordida|trama|banquillo|querella|"
    r"registr|detenid|sumario|declar|cita|archiv|sobresee|indulto|prisi[oó]n|c[aá]rcel",
    re.I)
VACIAS = {"caso", "operación", "operacion", "de", "del", "la", "las", "los", "el", "y", "en",
          "a", "por", "con", "para", "una", "uno", "sus", "pieza", "trama", "juicio"}

# ---------------------------------------------------------------- lectura y escritura
def lee_datos():
    t = open(RUTA_DATOS, encoding="utf-8").read()
    cuerpo = t.replace("window.PRESOE_DATOS =", "", 1).rstrip().rstrip(";")
    return json.loads(cuerpo)

def escribe_datos(d):
    with open(RUTA_DATOS, "w", encoding="utf-8") as f:
        f.write("window.PRESOE_DATOS =\n")
        f.write(json.dumps(d, ensure_ascii=False, indent=2))
        f.write(";\n")

def lee_hist():
    t = open(RUTA_HIST, encoding="utf-8").read()
    return json.loads(t[t.index("{"):t.rindex("}") + 1])

def lee_tit():
    try:
        t = open(RUTA_TIT, encoding="utf-8").read()
        return json.loads(t[t.index("{"):t.rindex("}") + 1])
    except Exception:
        return {}

def escribe_tit(d):
    with open(RUTA_TIT, "w", encoding="utf-8") as f:
        f.write("/* Estado Letárgico · titulares de todas las causas. Lo escribe scripts/actualiza_ticker.py */\n")
        f.write(PREFIJO_TIT)
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

# ---------------------------------------------------------------- Google News
def descarga_rss(consulta):
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(consulta)
           + "&hl=es&gl=ES&ceid=ES:es")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (EstadoLetargico-bot)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")

def parsea_rss_completo(xml_text):
    """Devuelve [(fecha_datetime, titular, fuente, enlace), ...]"""
    salida = []
    raiz = ET.fromstring(xml_text)
    for item in raiz.iter("item"):
        titulo = (item.findtext("title") or "").strip()
        fecha_txt = (item.findtext("pubDate") or "").strip()
        enlace = (item.findtext("link") or "").strip()
        fuente_el = item.find("source")
        fuente = fuente_el.text.strip() if fuente_el is not None and fuente_el.text else ""
        if not titulo:
            continue
        # Google News suele terminar el título en " - Fuente"
        if not fuente and " - " in titulo:
            titulo, fuente = titulo.rsplit(" - ", 1)
        elif fuente and titulo.endswith(" - " + fuente):
            titulo = titulo[: -(len(fuente) + 3)]
        try:
            fecha = parsedate_to_datetime(fecha_txt)
            if fecha.tzinfo is None:
                fecha = fecha.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        titulo = re.sub(r"\s+", " ", titulo).strip()
        if len(titulo) > 170:
            titulo = titulo[:167].rstrip() + "…"
        salida.append((fecha, titulo, fuente.strip(), enlace))
    return salida

def parsea_rss(xml_text):
    """Compatibilidad: [(fecha_datetime, titular, fuente), ...]"""
    return [(f, t, m) for f, t, m, _ in parsea_rss_completo(xml_text)]

# ---------------------------------------------------------------- utilidades
def sin_acentos(s):
    return "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")

def normaliza(t):
    return re.sub(r"[^a-z0-9ñ]+", " ", sin_acentos(t.lower())).strip()

def nombre_limpio(n):
    return re.sub(r"\s*\(.*?\)", "", n).strip()

def palabra_clave(n):
    """La palabra más distintiva del nombre de una causa («Brugal», «Mercasevilla»)."""
    tokens = [w for w in re.findall(r"[\wÀ-ÿ'’%-]+", nombre_limpio(n)) if normaliza(w) not in VACIAS]
    tokens = [w for w in tokens if len(normaliza(w)) >= 4] or tokens
    return normaliza(max(tokens, key=lambda w: len(w))) if tokens else ""

def iso(f):
    return f.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")

def de_iso(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)

# ---------------------------------------------------------------- qué se consulta
def causas_a_seguir(datos, hist):
    """Lista de causas con su consulta, partido, palabra clave y apellidos de implicados."""
    kx = hist.get("k_extra", {})
    personas = {p["id"]: p["nombre"] for p in hist.get("personas", [])}
    personas.update({g["id"]: g["nombre"] for g in datos.get("gente", []) if "nombre" in g})
    salida = []
    for c in datos.get("casos", []):
        cid = c["id"]
        apellidos = [personas[g].split()[-1] for g in c.get("gente", []) if g in personas]
        salida.append(dict(id=cid, p=(kx.get(cid, {}).get("p") or ["psoe"])[0], fija=True,
                           consulta=K_CONSULTAS.get(cid, nombre_limpio(c.get("alias") or c["nombre"])),
                           clave=palabra_clave(c.get("alias") or c["nombre"]), apellidos=apellidos))
    for c in hist.get("casos", []):
        n = nombre_limpio(c["n"])
        consulta = n if n.lower().startswith(("caso", "operación")) else f"{n} corrupción"
        apellidos = [personas[p].split()[-1] for p in c.get("pers", []) if p in personas]
        salida.append(dict(id=c["id"], p=c["p"][0], fija=c.get("st") in ABIERTOS or (c.get("y") or 0) >= 2018,
                           consulta=consulta, clave=palabra_clave(c["n"]), apellidos=apellidos))
    return salida

def tanda(causas, ahora):
    fijas = [c for c in causas if c["fija"]]
    resto = [c for c in causas if not c["fija"]]
    if resto:
        turno = ahora.timetuple().tm_yday * 12 + ahora.hour // 2
        k = (turno * ROTACION) % len(resto)
        resto = (resto + resto)[k:k + min(ROTACION, len(resto))]
    return fijas + resto

def es_de_la_causa(titulo, causa):
    t = normaliza(titulo)
    if causa["clave"] and re.search(r"\b" + re.escape(causa["clave"]) + r"\b", t):
        return True
    if any(len(a) >= 4 and re.search(r"\b" + re.escape(normaliza(a)) + r"\b", t) for a in causa["apellidos"]):
        return bool(CORRUPCION.search(titulo))
    return False

def es_del_partido(titulo, pid):
    return any(re.search(rx, titulo) for rx in PARTIDOS[pid][1]) and bool(CORRUPCION.search(titulo))

# ---------------------------------------------------------------- mezcla y cinta
def mezcla(viejos, nuevos, limite, maximo):
    vistos, salida = set(), []
    for it in sorted(nuevos + viejos, key=lambda x: x["f"], reverse=True):
        clave = normaliza(it["t"])[:80]
        if clave in vistos or de_iso(it["f"]) < limite:
            continue
        vistos.add(clave)
        salida.append(it)
    return salida[:maximo]

def elige_cinta(por_caso, por_partido, partido_de, ahora):
    limite = ahora - timedelta(days=DIAS_TICKER)
    bolsa, vistos = [], set()
    for cid, items in por_caso.items():
        for it in items:
            bolsa.append(dict(it, c=cid, p=partido_de.get(cid, "otros")))
    for pid, items in por_partido.items():
        for it in items:
            bolsa.append(dict(it, c=None, p=pid))
    bolsa.sort(key=lambda x: x["f"], reverse=True)
    unicos = []
    for it in bolsa:
        clave = normaliza(it["t"])[:80]
        if clave in vistos or de_iso(it["f"]) < limite:
            continue
        vistos.add(clave)
        unicos.append(it)
    grupos = {}
    for it in unicos:
        grupos.setdefault(it["p"], []).append(it)
    orden = sorted(grupos, key=lambda p: grupos[p][0]["f"], reverse=True)
    elegidos, por_c, por_p, usados = [], {}, {}, set()
    progreso = True
    while len(elegidos) < MAX_TICKER and progreso:            # por turnos entre partidos
        progreso = False
        for p in orden:
            if len(elegidos) >= MAX_TICKER or por_p.get(p, 0) >= MAX_POR_PARTIDO_TICKER:
                continue
            for it in grupos[p]:
                if id(it) in usados or (it["c"] and por_c.get(it["c"], 0) >= MAX_POR_CASO_TICKER):
                    continue
                elegidos.append(it); usados.add(id(it)); progreso = True
                por_p[p] = por_p.get(p, 0) + 1
                if it["c"]: por_c[it["c"]] = por_c.get(it["c"], 0) + 1
                break
    for it in unicos:                                          # si sobra sitio, lo más reciente
        if len(elegidos) >= MAX_TICKER: break
        if id(it) in usados or (it["c"] and por_c.get(it["c"], 0) >= MAX_POR_CASO_TICKER + 1):
            continue
        elegidos.append(it); usados.add(id(it))
        if it["c"]: por_c[it["c"]] = por_c.get(it["c"], 0) + 1
    elegidos.sort(key=lambda x: x["f"], reverse=True)
    return [{k: it[k] for k in ("f", "t", "m", "p", "c", "u") if it.get(k) is not None} for it in elegidos]

# ---------------------------------------------------------------- principal
def main():
    ahora = datetime.now(timezone.utc)
    datos, hist, previo = lee_datos(), lee_hist(), lee_tit()
    causas = causas_a_seguir(datos, hist)
    partido_de = {c["id"]: c["p"] for c in causas}
    por_caso = previo.get("porCaso", {})
    por_partido = previo.get("porPartido", {})
    consultadas, fallos, nuevos_total = 0, 0, 0
    for causa in tanda(causas, ahora):
        try:
            items = parsea_rss_completo(descarga_rss(causa["consulta"]))
        except Exception as e:
            fallos += 1
            print(f"  aviso: fallo con «{causa['consulta']}»: {e}", file=sys.stderr)
            continue
        consultadas += 1
        nuevos = [dict(f=iso(f), t=t, m=m, u=u) for f, t, m, u in items if es_de_la_causa(t, causa)]
        nuevos_total += len(nuevos)
        juntos = mezcla(por_caso.get(causa["id"], []), nuevos, ahora - timedelta(days=DIAS_CASO), POR_CASO)
        if juntos: por_caso[causa["id"]] = juntos
        else: por_caso.pop(causa["id"], None)
        time.sleep(PAUSA)
    for pid, (consulta, _) in PARTIDOS.items():
        try:
            items = parsea_rss_completo(descarga_rss(consulta))
        except Exception as e:
            fallos += 1
            print(f"  aviso: fallo con «{consulta}»: {e}", file=sys.stderr)
            continue
        consultadas += 1
        nuevos = [dict(f=iso(f), t=t, m=m, u=u) for f, t, m, u in items if es_del_partido(t, pid)]
        juntos = mezcla(por_partido.get(pid, []), nuevos, ahora - timedelta(days=30), POR_PARTIDO)
        if juntos: por_partido[pid] = juntos
        time.sleep(PAUSA)
    # quita titulares de causas que ya no existen
    por_caso = {k: v for k, v in por_caso.items() if k in partido_de}
    if consultadas == 0:
        print("Ninguna consulta funcionó; titulares.js queda intacto.")
        return
    cinta = elige_cinta(por_caso, por_partido, partido_de, ahora)
    escribe_tit({"actualizado": iso(ahora), "ticker": cinta, "porCaso": por_caso, "porPartido": por_partido})
    partidos = sorted({it["p"] for it in cinta})
    print(f"titulares.js: {consultadas} consultas ({fallos} fallidas), {nuevos_total} titulares de causas, "
          f"{len(por_caso)} causas con titulares, cinta de {len(cinta)} con {len(partidos)} partidos: {', '.join(partidos)}")

if __name__ == "__main__":
    main()
