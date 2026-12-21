# -*- coding: utf-8 -*-
"""
ESTADO LETÁRGICO · robot de señalamientos (cada 2 horas, tras el de titulares).

Busca en Google News fechas FUTURAS de juicios, declaraciones, vistas y sentencias
de todas las causas abiertas de todos los partidos y escribe senalamientos.js, que la
web y la app muestran como relojes junto a los de datos.js.

1. Fuentes: una consulta «<causa> juicio» por cada causa abierta (historico.js) y por
   cada causa de 2018-hoy (datos.js), más los titulares ya guardados en titulares.js.
2. Candidato: titular con una fecha («12 de enero», «12 de enero de 2027»), un acto
   judicial (juicio, declarar, vista, sentencia…) y un verbo de futuro o de citación.
   La fecha la calcula este script a partir del propio titular: nadie la inventa.
3. Si hay ANTHROPIC_API_KEY, la IA confirma cada candidato nuevo (solo con el titular
   como evidencia) y redacta un título neutro. Sin clave se aceptan los candidatos con
   verbo inequívoco y sin palabras de aplazamiento.
4. Se guardan los señalamientos de hoy en adelante (y los de los dos últimos días),
   como mucho dos por causa: los más próximos.
"""
import hashlib, json, os, re, sys, time
from datetime import datetime, timezone, timedelta, date

sys.stdout.reconfigure(line_buffering=True)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from actualiza_ticker import (RAIZ, ABIERTOS, K_CONSULTAS, descarga_rss, parsea_rss_completo,
                              lee_datos, lee_hist, lee_tit, causas_a_seguir, es_de_la_causa,
                              nombre_limpio, iso, de_iso)

RUTA_SEN = os.path.join(RAIZ, "senalamientos.js")
PREFIJO_SEN = "window.EL_SEN = "
POR_CAUSA = 2
PAUSA = 0.25
MAX_PROCESADOS = 800

MESES_N = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
           "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
RX_FECHA = re.compile(r"\b(\d{1,2})\s+de\s+(enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
                      r"septiembre|setiembre|octubre|noviembre|diciembre)(?:\s+(?:de|del)\s+(\d{4}))?\b", re.I)
RX_ACTO = re.compile(r"juicio|juzga|juzgar|banquillo|declarar|declaraci[oó]n|declara\b|citad|\bcita\b|"
                     r"citaci[oó]n|comparec|\bvista\b|sentencia|veredicto|jurado|fallo|señal", re.I)
RX_FUTURO = re.compile(r"\b(será|serán|comenzará|comenzarán|arrancará|arrancarán|empezará|empezarán|"
                       r"se celebrará|celebrará|declarará|declararán|comparecerá|comparecerán|juzgará|"
                       r"juzgarán|sentará|sentarán|fija|fijado|fijada|señala|señalado|señalada|cita|"
                       r"citado|citada|citados|citadas|citan|convoca|convocado|convocada|para el|"
                       r"a partir del|previsto|prevista|irá a juicio|tendrá lugar|dictará|conocerá)\b", re.I)
RX_DUDA = re.compile(r"aplaz|suspend|retras|pospon|cancel|anula|\?", re.I)

SISTEMA = """Validas señalamientos judiciales para ESTADO LETÁRGICO, un panel público español \
sobre causas de corrupción de todos los partidos. Reglas innegociables:
1. Tu ÚNICA evidencia es el titular de cada candidato. No uses conocimiento propio.
2. Un candidato es válido solo si el titular anuncia EXPRESAMENTE un acto judicial FUTURO de \
esa causa —juicio, sesión de juicio, declaración como investigado o testigo, vista, lectura \
de sentencia o comparecencia ante un juez— en la fecha que se indica. Si el titular habla de \
algo ya ocurrido, de un aplazamiento sin nueva fecha, de un plazo administrativo o de un acto \
político (comisión parlamentaria, rueda de prensa), no es válido.
3. Si es válido, redacta un título neutro de 3 a 9 palabras en español con presunción de \
inocencia, por ejemplo «Juicio a la exalcaldesa de Orihuela» o «Declaración de X como investigado».
Responde ÚNICAMENTE con un array JSON: [{"id":"…","ok":true|false,"titulo":"…"}], sin marcado."""

def lee_sen():
    try:
        t = open(RUTA_SEN, encoding="utf-8").read()
        return json.loads(t[t.index("{"):t.rindex("}") + 1])
    except Exception:
        return {}

def escribe_sen(d):
    with open(RUTA_SEN, "w", encoding="utf-8") as f:
        f.write("/* Estado Letárgico · señalamientos de todas las causas. Lo escribe scripts/actualiza_senalamientos.py */\n")
        f.write(PREFIJO_SEN)
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

def fecha_de(titulo, publicado):
    """Fecha del acto según el titular; sin año, la primera que cae desde la publicación."""
    m = RX_FECHA.search(titulo)
    if not m:
        return None, False
    d, mes, anio = int(m.group(1)), MESES_N[m.group(2).lower()], m.group(3)
    try:
        if anio:
            return date(int(anio), mes, d), True
        f = date(publicado.year, mes, d)
        if f < publicado.date():
            f = date(publicado.year + 1, mes, d)
        return f, False
    except ValueError:
        return None, False

def candidato(titulo, publicado, hoy):
    if not (RX_ACTO.search(titulo) and RX_FUTURO.search(titulo)):
        return None
    f, con_anio = fecha_de(titulo, publicado)
    if not f or f < hoy - timedelta(days=1) or f > hoy + timedelta(days=400):
        return None
    if not con_anio and (f - publicado.date()).days > 270:
        return None          # «el 3 de noviembre» publicado en diciembre suele ser pasado
    return f

def ident(caso, titulo):
    return hashlib.sha1(f"{caso}|{titulo}".encode("utf-8")).hexdigest()[:12]

def valida_con_ia(clave, nuevos):
    from propuesta_ia import llama_api
    lista = [{"id": n["id"], "causa": n["nombre_causa"], "fecha": n["fecha"], "titular": n["titular"]} for n in nuevos]
    texto = llama_api(clave, SISTEMA, "CANDIDATOS:\n" + json.dumps(lista, ensure_ascii=False))
    i, f = texto.find("["), texto.rfind("]")
    respuesta = json.loads(texto[i:f + 1]) if i >= 0 and f > i else []
    return {r["id"]: r for r in respuesta if isinstance(r, dict) and "id" in r}

def main():
    ahora = datetime.now(timezone.utc)
    hoy = ahora.date()
    datos, hist, tit, previo = lee_datos(), lee_hist(), lee_tit(), lee_sen()
    causas = {c["id"]: c for c in causas_a_seguir(datos, hist)}
    nombres = {c["id"]: c["nombre"] for c in datos.get("casos", [])}
    nombres.update({c["id"]: nombre_limpio(c["n"]) for c in hist.get("casos", [])})
    abiertas = [c["id"] for c in hist.get("casos", []) if c.get("st") in ABIERTOS] + list(K_CONSULTAS)
    # titulares: los guardados por el robot de titulares + una consulta «… juicio» por causa abierta
    titulares = []
    for cid, items in (tit.get("porCaso") or {}).items():
        titulares += [(cid, de_iso(it["f"]), it["t"], it.get("m", ""), it.get("u")) for it in items]
    consultadas = 0
    for cid in abiertas:
        causa = causas.get(cid)
        if not causa:
            continue
        try:
            for f, t, m, u in parsea_rss_completo(descarga_rss(causa["consulta"] + " juicio")):
                if es_de_la_causa(t, causa):
                    titulares.append((cid, f, t, m, u))
            consultadas += 1
        except Exception as e:
            print(f"  aviso: fallo con «{causa['consulta']}»: {e}", file=sys.stderr)
        time.sleep(PAUSA)
    # candidatos
    procesados = set(previo.get("procesados", []))
    candidatos, vistos = [], set()
    for cid, f, t, m, u in titulares:
        fecha = candidato(t, f, hoy)
        if not fecha:
            continue
        i = ident(cid, t)
        if i in vistos:
            continue
        vistos.add(i)
        candidatos.append(dict(id=i, caso=cid, p=causas[cid]["p"] if cid in causas else "otros",
                               fecha=fecha.isoformat(), titular=t, medio=m, u=u, f=iso(f),
                               nombre_causa=nombres.get(cid, cid), duda=bool(RX_DUDA.search(t))))
    nuevos = [c for c in candidatos if c["id"] not in procesados]
    clave = os.environ.get("ANTHROPIC_API_KEY")
    veredicto = {}
    if nuevos and clave:
        try:
            veredicto = valida_con_ia(clave, nuevos)
        except (Exception, SystemExit) as e:
            print(f"  aviso: la IA no respondió ({type(e).__name__}: {str(e)[:200]}); se usan solo las reglas.", file=sys.stderr)
    aceptados = []
    for c in nuevos:
        v = veredicto.get(c["id"])
        if v is not None:
            if not v.get("ok"):
                continue
            titulo = (v.get("titulo") or "").strip()[:80] or f"Señalamiento · {c['nombre_causa']}"
        else:
            if c["duda"]:
                continue
            titulo = f"Señalamiento · {c['nombre_causa']}"
        d = datetime.strptime(c["f"], "%Y-%m-%dT%H:%MZ")
        aceptados.append(dict(id=c["id"], caso=c["caso"], p=c["p"], fecha=c["fecha"], titulo=titulo,
                              sub=f"{c['titular']} ({c['medio']}, {d:%d-%m-%Y})" if c["medio"] else c["titular"],
                              u=c["u"], f=c["f"]))
    # se conservan los anteriores que siguen vigentes y se añaden los nuevos
    limite = (hoy - timedelta(days=2)).isoformat()
    todos = {it["id"]: it for it in previo.get("items", []) if it.get("fecha", "") >= limite}
    for it in aceptados:
        todos[it["id"]] = it
    por_causa = {}
    for it in sorted(todos.values(), key=lambda x: (x["fecha"], x["f"])):
        lista = por_causa.setdefault(it["caso"], [])
        if any(o["fecha"] == it["fecha"] for o in lista):
            continue        # mismo día y misma causa: una sola entrada
        if len(lista) < POR_CAUSA:
            lista.append(it)
    items = sorted((it for l in por_causa.values() for it in l), key=lambda x: x["fecha"])
    lista_proc = previo.get("procesados", []) + [c["id"] for c in nuevos]
    escribe_sen({"actualizado": iso(ahora), "items": items,
                 "procesados": lista_proc[-MAX_PROCESADOS:]})
    print(f"senalamientos.js: {consultadas} consultas, {len(candidatos)} candidatos ({len(nuevos)} nuevos, "
          f"{len(aceptados)} aceptados), {len(items)} señalamientos vigentes de "
          f"{len({i['p'] for i in items})} partidos.")

if __name__ == "__main__":
    main()
