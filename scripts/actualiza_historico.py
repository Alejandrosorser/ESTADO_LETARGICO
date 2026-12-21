# -*- coding: utf-8 -*-
"""
ESTADO LETÁRGICO · revisión diaria de las causas históricas (historico.js).

Busca titulares de las causas que siguen abiertas (instrucción, juicio, condenas
recurribles o parciales) de TODOS los partidos y pide a la IA, solo con esos
titulares como evidencia, una lista corta de cambios («parches»). No reescribe el
archivo entero: cada parche toca un único campo y debe citar el titular que lo
justifica, que se comprueba aquí.

Doble control (21-12-2026): ningún cambio se publica solo porque lo proponga la IA.
Una segunda llamada, escéptica, comprueba cada causa o persona contra los titulares, y
solo se publica si la respaldan al menos dos medios distintos (lo comprueba el código).
Lo demás se descarta; el resumen queda en la pestaña Actions de GitHub.
Requiere el secreto ANTHROPIC_API_KEY (el mismo que propuesta_ia.py).
"""
import copy, json, os, re, sys
from datetime import datetime, timezone

sys.stdout.reconfigure(line_buffering=True)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from actualiza_ticker import descarga_rss, parsea_rss
from propuesta_ia import llama_api, salida_gh, SinSaldo, aviso_sin_saldo, verifica, resumen_gh

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUTA = os.path.join(RAIZ, "historico.js")
PREFIJO = "window.EL_HIST = "
ABIERTOS = {"inst", "juicio", "condnf", "parc"}
# Casos con el desenlace sin verificar («nd»): cada día se revisan unos pocos, por turnos
ND_POR_DIA = 8
ESTADOS_CAUSA = {"cond", "condnf", "parc", "juicio", "inst", "abs", "arch", "presc", "anul", "sanc"}
ESTADOS_PERSONA = {"condenado", "juicio", "investigado", "absuelto", "archivado"}

SISTEMA = """Mantienes historico.js, la base de datos de causas de corrupción de todos los \
partidos de ESTADO LETÁRGICO, un panel público español. Reglas innegociables:
1. Tu ÚNICA evidencia son los titulares que te paso. Si un titular no lo dice, no existe.
2. Solo propones cambios cuando un titular informa EXPRESAMENTE de una resolución judicial \
o procesal nueva sobre una causa o persona de la lista: sentencia (condenatoria o absolutoria), \
firmeza de una condena, apertura de juicio oral, procesamiento, archivo o sobreseimiento, \
prescripción o anulación.
3. Campos que puedes cambiar:
   - causa: "st" (cond, condnf, parc, juicio, inst, abs, arch, presc, anul, sanc), "ys" (año de la sentencia) \
"res" (el resumen entero reescrito, 2-3 frases) y "nota" (una frase nueva y neutra que se añadirá \
al final del resumen, con el medio entre paréntesis).
   - persona: "st" (condenado, juicio, investigado, absuelto, archivado) y "nota" (igual que arriba).
4. Usa lenguaje de presunción de inocencia. Una condena recurrible NO es firme (condnf).
5. Cada parche lleva en "evidencia" el titular EXACTO tal como te lo paso, copiado entero.
6. Las causas con "st":"nd" tienen el desenlace sin verificar. Si un titular informa \
expresamente de cómo terminaron (sentencia, absolución, archivo, prescripción), propón el estado que \
corresponda y, si lo dice, el año de la sentencia. Nunca propongas "nd".
7. Si cambias el estado de una causa, o si una frase del resumen actual ("res") queda desfasada \
(un juicio «previsto» que ya se celebró, «quedan juicios pendientes» cuando ya no quedan), propón \
"res" entero reescrito en lugar de "nota". Conserva los datos del resumen actual que sigan siendo ciertos.
8. NUNCA propongas una "nota" ni un "res" que repita algo que el resumen actual ya dice: lee "res" \
antes. Muchos titulares son reediciones o noticias antiguas; si el hecho ya consta, ignóralo.
9. Fecha los hechos con su año («En 2024 el Supremo confirmó…»); no escribas «ha confirmado», «hoy» \
ni «esta semana», porque el texto se leerá durante años.
10. Si nada cambia, devuelve [].
Responde ÚNICAMENTE con un array JSON de objetos con las claves \
{"tipo":"caso"|"persona","id":"…","campo":"st"|"ys"|"res"|"nota","valor":…,"evidencia":"…"} \
sin comentarios ni marcado."""

CABECERA = "/* Estado Letárgico · base histórica (casos de todos los partidos desde 1977). Actualizable con scripts/actualiza_historico.py */\n"

def lee():
    t = open(RUTA, encoding="utf-8").read()
    i = t.find(PREFIJO)
    if i < 0:
        raise SystemExit("ERROR: historico.js no tiene el formato esperado.")
    return json.loads(t[i + len(PREFIJO):].strip().rstrip(";"))

def escribe(ruta, d):
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(CABECERA + PREFIJO)
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

def consulta_de(c):
    n = re.sub(r"\s*\(.*?\)", "", c["n"]).strip()
    return n if n.lower().startswith(("caso", "operación")) else f"{n} juicio"

def valida(parche, d, titulares):
    casos = {c["id"]: c for c in d["casos"]}
    personas = {p["id"]: p for p in d["personas"]}
    tipo, ident, campo, valor = parche.get("tipo"), parche.get("id"), parche.get("campo"), parche.get("valor")
    ev = (parche.get("evidencia") or "").strip()
    if not ev or not any(ev in t or t in ev for t in titulares):
        return "la evidencia no coincide con ningún titular"
    if tipo == "caso":
        if ident not in casos: return "causa desconocida"
        if campo == "st" and valor not in ESTADOS_CAUSA: return "estado de causa no válido"
        if campo == "ys" and not (isinstance(valor, int) and 1977 <= valor <= datetime.now().year): return "año no válido"
    elif tipo == "persona":
        if ident not in personas: return "persona desconocida"
        if campo == "st" and valor not in ESTADOS_PERSONA: return "estado de persona no válido"
        if campo in ("ys", "res"): return "campo no válido para una persona"
    else:
        return "tipo no válido"
    if campo not in ("st", "ys", "res", "nota"): return "campo no permitido"
    if campo == "nota" and (not isinstance(valor, str) or not 10 <= len(valor) <= 400): return "nota no válida"
    if campo == "res" and (not isinstance(valor, str) or not 80 <= len(valor) <= 800): return "resumen no válido"
    actual = (casos[ident].get("res") if tipo == "caso" else personas[ident].get("nota")) or ""
    if campo == "nota" and repetido(valor, actual): return "ya está en el resumen"
    if campo == "res" and valor.strip() == actual.strip(): return "el resumen no cambia"
    return None

def palabras(texto):
    # raíz de 5 letras: «confirmó» y «confirmado», «pieza» y «piezas» cuentan como la misma palabra
    return {w[:5] for w in re.findall(r"\w+", texto.lower()) if len(w) >= 5}

def repetido(nota, resumen):
    """Una nota cuyas palabras significativas ya están casi todas en el resumen no aporta nada."""
    pn = palabras(re.sub(r"\([^)]*\)\s*\.?\s*$", "", nota))
    return bool(pn) and len(pn & palabras(resumen)) / len(pn) >= 0.7

NOMBRES_ESTADO = {"cond": "condena firme", "condnf": "condena no firme (recurrible)", "parc": "condenas en parte",
                  "juicio": "en juicio o con juicio oral abierto", "inst": "en instrucción", "abs": "absolución",
                  "arch": "archivada", "presc": "prescrita", "anul": "anulada", "sanc": "sanción",
                  "nd": "desenlace sin verificar"}

def describe(d, tipo, ident, parches):
    """Texto legible de los cambios propuestos para una causa o persona, para el verificador."""
    obj = next(x for x in d["casos" if tipo == "caso" else "personas"] if x["id"] == ident)
    nombre = obj.get("n") if tipo == "caso" else f"{obj.get('nombre')} ({obj.get('cargo', '')})"
    partes = []
    for p in parches:
        campo, valor = p["campo"], p["valor"]
        if campo == "st":
            antes = obj.get("st")
            partes.append(f"estado: de «{NOMBRES_ESTADO.get(antes, antes)}» a «{NOMBRES_ESTADO.get(valor, valor)}»")
        elif campo == "ys":
            partes.append(f"año de la sentencia: {valor}")
        elif campo == "res":
            partes.append(f"resumen nuevo: «{valor}» (resumen anterior: «{obj.get('res', '')}»)")
        else:
            partes.append(f"frase nueva: «{valor}»")
    return f"{'Causa' if tipo == 'caso' else 'Persona'} «{nombre}»: " + "; ".join(partes)

def aplica(d, parches):
    casos = {c["id"]: c for c in d["casos"]}
    personas = {p["id"]: p for p in d["personas"]}
    for p in parches:
        obj = casos[p["id"]] if p["tipo"] == "caso" else personas[p["id"]]
        if p["campo"] == "nota":
            campo = "res" if p["tipo"] == "caso" else "nota"
            obj[campo] = (obj.get(campo, "").rstrip() + " " + p["valor"].strip()).strip()
        else:
            obj[p["campo"]] = p["valor"]

def main():
    clave = os.environ.get("ANTHROPIC_API_KEY")
    if not clave:
        print("ERROR: falta el secreto ANTHROPIC_API_KEY.", file=sys.stderr)
        sys.exit(1)
    d = lee()
    abiertos = [c for c in d["casos"] if c.get("st") in ABIERTOS]
    nd = [c for c in d["casos"] if c.get("st") == "nd"]
    if nd:
        k = (datetime.now(timezone.utc).timetuple().tm_yday * ND_POR_DIA) % len(nd)
        abiertos += (nd + nd)[k:k + min(ND_POR_DIA, len(nd))]
    titulares = []
    for c in abiertos:
        try:
            for fecha, titulo, fuente in parsea_rss(descarga_rss(consulta_de(c)))[:3]:
                titulares.append(f"[{fecha:%d-%m-%Y}] {titulo} ({fuente})")
        except Exception:
            pass
    titulares = list(dict.fromkeys(titulares))[:140]
    print(f"Causas abiertas: {len(abiertos)} · titulares recogidos: {len(titulares)}")
    if not titulares:
        print("Sin titulares; no se llama a la API.")
        salida_gh(publicar_hist=False)
        return
    ids_p = {pid for c in abiertos for pid in c.get("pers", [])}
    resumen = {
        "causas": [{k: c.get(k) for k in ("id", "n", "p", "st", "ys", "d0", "d1", "t", "res")} for c in abiertos],
        "personas": [{k: p.get(k) for k in ("id", "nombre", "p", "st", "casos", "nota")} for p in d["personas"] if p["id"] in ids_p],
    }
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usuario = (f"Fecha de hoy: {hoy}.\n\nTITULARES:\n" + "\n".join(titulares) +
               "\n\nCAUSAS ABIERTAS Y SUS IMPLICADOS:\n" + json.dumps(resumen, ensure_ascii=False))
    try:
        texto = llama_api(clave, SISTEMA, usuario)
    except SinSaldo as e:
        aviso_sin_saldo(str(e))
        salida_gh(publicar_hist=False)
        return
    i, f = texto.find("["), texto.rfind("]")
    try:
        parches = json.loads(texto[i:f + 1]) if i >= 0 and f > i else []
    except Exception as e:
        print(f"ERROR: la respuesta no es un array JSON válido ({e}).", file=sys.stderr)
        sys.exit(1)
    buenos, malos = [], []
    for p in parches if isinstance(parches, list) else []:
        err = valida(p, d, titulares) if isinstance(p, dict) else "formato no válido"
        (malos if err else buenos).append((p, err))
    for p, err in malos:
        print(f"Descartado ({err}): {json.dumps(p, ensure_ascii=False)[:200]}")
    if not buenos:
        print("Sin cambios en las causas históricas.")
        salida_gh(publicar_hist=False)
        return
    # Doble control: los parches de una misma causa o persona se comprueban juntos y se
    # publican solo si la IA verificadora los confirma con titulares de dos medios distintos.
    grupos = {}
    for p, _ in buenos:
        grupos.setdefault((p["tipo"], p["id"]), []).append(p)
    items = [{"id": f"{t}:{i}", "cambio": describe(d, t, i, ps)} for (t, i), ps in grupos.items()]
    try:
        confirmados = verifica(clave, items, titulares)
    except SinSaldo as e:
        aviso_sin_saldo(str(e))
        confirmados = {}
    except (Exception, SystemExit) as e:
        print(f"Aviso: el verificador no respondió ({e}); los cambios se descartan hoy.")
        confirmados = {}
    publicados = [(it["cambio"], confirmados[it["id"]]) for it in items if it["id"] in confirmados]
    descartados = [it["cambio"] for it in items if it["id"] not in confirmados]
    resumen_gh("Causas históricas (historico.js)", publicados, descartados)
    if not confirmados:
        salida_gh(publicar_hist=False)
        return
    nuevo = copy.deepcopy(d)
    aplica(nuevo, [p for (t, i), ps in grupos.items() if f"{t}:{i}" in confirmados for p in ps])
    nuevo["generado"] = hoy
    escribe(RUTA, nuevo)
    print(f"{len(confirmados)} causas o personas actualizadas en historico.js.")
    salida_gh(publicar_hist=True)

if __name__ == "__main__":
    main()
