# -*- coding: utf-8 -*-
"""
ESTADO LETÁRGICO (antes PRESOE) · actualización diaria con IA — v7.

v7 (21-12-2026): doble control. Los cambios delicados (estado procesal, prisión, fallos,
fase, personas o causas nuevas) ya no esperan a una revisión humana: una segunda llamada a
la IA, escéptica y con solo los titulares delante, los comprueba uno a uno, y solo se
publican si los respaldan titulares de al menos DOS MEDIOS DISTINTOS (eso lo comprueba el
propio código, no la IA). Lo que no pasa el control se descarta y se vuelve a intentar
otro día si sigue saliendo en las noticias. El resumen de cada ejecución queda en la
pestaña Actions de GitHub.

v6 (21-12-2026): la IA ya no reescribe datos.js entero (≈30.000 tókenes de salida al día),
sino que devuelve solo los cambios («parches»), que se aplican aquí. Cuesta unas 4 veces
menos. Si la cuenta de la API llega a su límite de gasto o se queda sin saldo, el robot
lo avisa y termina sin error: la web sigue funcionando y se reanuda sola.

v5: modelo actual (claude-sonnet-5-5) con respaldo automático si la API no lo
reconoce. Las causas históricas de todos los partidos (historico.js) las revisa
scripts/actualiza_historico.py con parches pequeños.

v4: publicación automática + revisión de lo sensible.

v4: los cambios NO sensibles (hitos nuevos en las cronologías, resúmenes, relojes,
titulares) se publican solos cada día en datos.js, ordenando las cronologías por
fecha. Los cambios SENSIBLES (estado procesal, prisión, fallos, fase de una causa,
personas o causas nuevas) nunca se publican solos: van a un Pull Request aparte.

Texto original de la v3:

Recoge los titulares del día, se los pasa a la API de Anthropic junto con el
datos.js actual y pide una versión actualizada del JSON. El resultado NO se
publica: se valida aquí y, si hay cambios, el workflow abre un Pull Request
para que lo revises y lo fusiones tú. Los cambios de estado procesal o de
fallos se marcan como SENSIBLES en la descripción del PR.

Novedades v3: la respuesta de la IA llega por goteo (streaming), de modo que no
hay límite práctico de duración; techo de salida ampliado; y se mantienen los
mensajes de error claros, los reintentos y la detección de truncado de la v2.

Requiere el secreto ANTHROPIC_API_KEY en el repositorio.
"""
import copy, json, os, re, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone

sys.stdout.reconfigure(line_buffering=True)

# reutilizamos la descarga de titulares del robot del ticker
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from actualiza_ticker import CONSULTAS, descarga_rss, parsea_rss, lee_datos, escribe_datos

MODELOS = ["claude-sonnet-5-5", "claude-sonnet-4-6"]   # el primero que la API acepte
MODELO = MODELOS[0]
MAX_SALIDA = 16000   # la IA solo devuelve los cambios: suelen ser 1.000-3.000 tókenes
CLAVES = {"actualizado_datos","actualizado_ticker","hub","casos","gente",
          "relaciones","ticker","relojes","fotos_wiki"}
ESTADOS = {"condenado","juicio","investigado","contexto"}

SISTEMA = """Mantienes datos.js, la base de datos de las causas de 2018 a hoy de ESTADO \
LETÁRGICO (antes PRESOE), un panel público que sigue causas judiciales en España. Reglas innegociables:
1. Tu ÚNICA evidencia son los titulares que te paso. No uses conocimiento propio para \
afirmar hechos nuevos: si un titular no lo dice, no existe.
2. NUNCA cambies el campo "estado" de una persona ni añadas o modifiques un "fallo" \
salvo que un titular informe expresamente de esa resolución judicial (condena, \
absolución, procesamiento, archivo). Si lo haces, incluye el medio entre paréntesis \
en el texto del hito correspondiente.
3. Mantén siempre el lenguaje de presunción: «presunto», «según el instructor», \
«la defensa niega». Las condenas recurribles no son firmes: dilo.
4. Puedes: añadir hitos con fecha a las cronologías, matizar resúmenes, añadir un \
reloj tipo "countdown" con "objetivo" en ISO si un titular da fecha exacta de un \
señalamiento, quitar relojes cuya fecha ya pasó, y añadir personas o causas nuevas SOLO \
con evidencia sólida en varios titulares (elige coordenadas x/y libres, a más de 120 px de \
los nodos existentes, dentro de 60-1650 × 60-1100, y da el hub si es una causa).
5. No repitas lo que ya está: antes de añadir un hito, mira la cronología de esa causa.
6. Devuelve SOLO LOS CAMBIOS, nunca el JSON entero, con este formato (omite las claves \
que no uses; si ningún titular aporta nada fiable, devuelve {}):
{"hitos":[{"caso":"k1","f":"21-12-2026","t":"texto del hito (Medio)"}],
 "casos":{"k1":{"resumen":"texto completo nuevo"}},
 "gente":{"id_persona":{"resumen":"texto completo nuevo"}},
 "relojes":[{reloj completo: tipo, objetivo, caso, titulo, sub}],
 "relojes_fuera":["título exacto de un reloj que hay que quitar"],
 "personas_nuevas":[{persona completa: id, nombre, ini, estado, prision, x, y, rol, resumen, casos}],
 "causas_nuevas":[{"causa":{causa completa sin hitos},"hub":[x,y]}],
 "relaciones_nuevas":[{"a":"id","b":"id","t":"relación"}]}
En "casos" puedes cambiar: nombre, alias, organo, fase, delitos, resumen, fallo. En "gente": \
nombre, rol, resumen, estado, prision, fallo. Cada valor sustituye entero al anterior. \
Un reloj de "relojes" con el mismo "titulo" que uno existente lo sustituye.
Responde ÚNICAMENTE con ese objeto JSON, sin comentarios ni marcado."""

CAMPOS_CASO = {"nombre", "alias", "organo", "fase", "delitos", "resumen", "fallo"}
CAMPOS_PERSONA = {"nombre", "rol", "resumen", "estado", "prision", "fallo"}
CLAVES_PARCHE = {"hitos", "casos", "gente", "relojes", "relojes_fuera",
                 "personas_nuevas", "causas_nuevas", "relaciones_nuevas"}

VERIFICADOR = """Eres el verificador de ESTADO LETÁRGICO, un panel público sobre causas judiciales \
en España. Otra IA propone cambios delicados (condenas, absoluciones, juicios, prisión, procesamientos, \
personas o causas nuevas). Publicar uno falso atribuiría a una persona real algo que no ha pasado, así \
que eres escéptico. Confirma un cambio SOLO si se cumplen las dos condiciones:
1. Los titulares que te paso dicen EXPRESAMENTE lo nuevo que afirma el cambio (la resolución, la fecha \
o el año, la persona y la causa). Una petición de la Fiscalía, una investigación, una opinión, un \
rumor o una noticia sobre otra persona u otra causa NO cuentan.
2. Lo dicen al menos DOS medios distintos (el medio va entre paréntesis al final de cada titular).
Si el cambio afirma varias cosas, todas deben estar respaldadas. Ante la duda, rechaza.
Responde ÚNICAMENTE con un array JSON, un objeto por cambio:
[{"id":"…","ok":true|false,"titulares":["titular exacto copiado entero", "…"]}]"""

def medio(titular):
    m = re.search(r"\(([^()]+)\)\s*$", titular)
    return m.group(1).strip().lower() if m else None

def verifica(clave, cambios, titulares):
    """Doble control. cambios: [{"id","cambio"}]. Devuelve {id: titulares que lo respaldan}
    solo para los cambios que la IA verificadora confirma Y que respaldan al menos dos
    medios distintos (esto último lo comprueba el código)."""
    if not cambios:
        return {}
    usuario = ("TITULARES:\n" + "\n".join(titulares) +
               "\n\nCAMBIOS PROPUESTOS:\n" + json.dumps(cambios, ensure_ascii=False, indent=1))
    texto = llama_api(clave, VERIFICADOR, usuario)
    i, f = texto.find("["), texto.rfind("]")
    try:
        veredictos = json.loads(texto[i:f + 1]) if i >= 0 and f > i else []
    except Exception:
        veredictos = []
    ids, confirmados = {c["id"] for c in cambios}, {}
    for v in veredictos if isinstance(veredictos, list) else []:
        if not isinstance(v, dict) or v.get("id") not in ids or v.get("ok") is not True:
            continue
        citas = [x.strip() for x in v.get("titulares") or [] if isinstance(x, str) and len(x.strip()) >= 25]
        respaldo = [t for t in titulares if any(c in t or t in c for c in citas)]
        if len({medio(t) for t in respaldo} - {None}) >= 2:
            confirmados[v["id"]] = respaldo
    return confirmados

def resumen_gh(titulo, publicados, descartados):
    """Deja en la pestaña Actions de GitHub qué se publicó tras el doble control y qué no."""
    ruta = os.environ.get("GITHUB_STEP_SUMMARY")
    lineas = [f"### {titulo}", ""]
    if publicados:
        lineas += ["**Publicado tras el doble control:**", ""]
        lineas += [f"- {c} — {' · '.join(sorted({medio(t) or '?' for t in ts}))}" for c, ts in publicados]
        lineas.append("")
    if descartados:
        lineas += ["**Descartado (no lo confirman al menos dos medios):**", ""]
        lineas += [f"- {c}" for c in descartados]
        lineas.append("")
    if not publicados and not descartados:
        lineas.append("Sin cambios delicados hoy.")
    texto = "\n".join(lineas) + "\n"
    print(texto)
    if ruta:
        with open(ruta, "a", encoding="utf-8") as f:
            f.write(texto)

class SinSaldo(Exception):
    """La cuenta de la API llegó a su límite de gasto o se quedó sin saldo."""

def aplica_parche(datos, parche):
    """Devuelve (datos con el parche aplicado, error o None)."""
    if not isinstance(parche, dict):
        return None, "la respuesta no es un objeto JSON"
    sobran = set(parche) - CLAVES_PARCHE
    if sobran:
        return None, f"claves no permitidas en el parche: {', '.join(sorted(sobran))}"
    d = copy.deepcopy(datos)
    casos = {c["id"]: c for c in d["casos"]}
    gente = {p["id"]: p for p in d["gente"]}
    for nueva in parche.get("causas_nuevas") or []:
        c, hub = (nueva or {}).get("causa"), (nueva or {}).get("hub")
        if not isinstance(c, dict) or not c.get("id") or c["id"] in casos:
            return None, "causa nueva sin id o con un id que ya existe"
        if not (isinstance(hub, list) and len(hub) == 2):
            return None, f"causa nueva {c['id']} sin hub [x, y]"
        c.setdefault("hitos", []); c.setdefault("gente", [])
        d["casos"].append(c); casos[c["id"]] = c; d["hub"][c["id"]] = hub
    for p in parche.get("personas_nuevas") or []:
        if not isinstance(p, dict) or not p.get("id") or p["id"] in gente:
            return None, "persona nueva sin id o con un id que ya existe"
        d["gente"].append(p); gente[p["id"]] = p
        for cid in p.get("casos", []):
            if cid in casos and p["id"] not in casos[cid].setdefault("gente", []):
                casos[cid]["gente"].append(p["id"])
    for cid, cambios in (parche.get("casos") or {}).items():
        if cid not in casos:
            return None, f"causa desconocida: {cid}"
        if not isinstance(cambios, dict) or not set(cambios) <= CAMPOS_CASO:
            return None, f"campos no permitidos en la causa {cid}"
        casos[cid].update(cambios)
    for pid, cambios in (parche.get("gente") or {}).items():
        if pid not in gente:
            return None, f"persona desconocida: {pid}"
        if not isinstance(cambios, dict) or not set(cambios) <= CAMPOS_PERSONA:
            return None, f"campos no permitidos en la persona {pid}"
        gente[pid].update(cambios)
    for h in parche.get("hitos") or []:
        if not isinstance(h, dict) or h.get("caso") not in casos or not h.get("f") or not h.get("t"):
            return None, "hito sin causa conocida, fecha («f») o texto («t»)"
        hitos = casos[h["caso"]].setdefault("hitos", [])
        if not any(x.get("t") == h["t"] for x in hitos):
            hitos.append({"f": h["f"], "t": h["t"]})
    fuera = set(parche.get("relojes_fuera") or [])
    nuevos = [r for r in parche.get("relojes") or [] if isinstance(r, dict)]
    titulos = {r.get("titulo") for r in nuevos}
    d["relojes"] = [r for r in d["relojes"] if r.get("titulo") not in fuera | titulos] + nuevos
    for r in parche.get("relaciones_nuevas") or []:
        if not isinstance(r, dict) or r.get("a") not in gente or r.get("b") not in gente:
            return None, "relación con una persona desconocida"
        if r not in d["relaciones"]:
            d["relaciones"].append(r)
    return d, None

def llama_api(clave, sistema, usuario):
    global MODELO
    cuerpo = json.dumps({
        "model": MODELO,
        "max_tokens": MAX_SALIDA,
        "stream": True,
        "system": sistema,
        "messages": [{"role": "user", "content": usuario}],
    }).encode("utf-8")
    intentos = 0
    while True:
        intentos += 1
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=cuerpo,
            headers={
                "content-type": "application/json",
                "x-api-key": clave,
                "anthropic-version": "2023-06-01",
                "accept": "text/event-stream",
            },
        )
        try:
            trozos, stop, eventos = [], None, 0
            with urllib.request.urlopen(req, timeout=120) as r:
                for linea_b in r:
                    linea = linea_b.decode("utf-8", "replace").strip()
                    if not linea.startswith("data:"):
                        continue
                    dato = linea[5:].strip()
                    if dato == "[DONE]":
                        break
                    try:
                        ev = json.loads(dato)
                    except Exception:
                        continue
                    tipo = ev.get("type")
                    if tipo == "content_block_delta":
                        delta = ev.get("delta", {})
                        if delta.get("type") == "text_delta":
                            trozos.append(delta.get("text", ""))
                            eventos += 1
                            if eventos % 500 == 0:
                                print(f"  …generando ({sum(len(t) for t in trozos)} caracteres)")
                    elif tipo == "message_delta":
                        stop = ev.get("delta", {}).get("stop_reason") or stop
                    elif tipo == "error":
                        raise RuntimeError(ev.get("error", {}).get("message", "error de la API en el stream"))
            texto = "".join(trozos)
            if not texto:
                raise RuntimeError("la API devolvió un stream vacío")
            break
        except urllib.error.HTTPError as e:
            detalle = ""
            try:
                detalle = e.read().decode("utf-8", "replace")[:600]
            except Exception:
                pass
            if e.code == 404 and "model" in detalle.lower() and MODELO != MODELOS[-1]:
                MODELO = MODELOS[MODELOS.index(MODELO) + 1]
                print(f"La API no reconoce el modelo; se prueba con {MODELO}…")
                cuerpo = json.dumps({**json.loads(cuerpo), "model": MODELO}).encode("utf-8")
                intentos = 0
                continue
            texto_err = detalle.lower()
            if ("usage limit" in texto_err or "spend_limit" in texto_err
                    or "credit balance" in texto_err):
                raise SinSaldo(detalle)
            if e.code in (429, 529) and intentos < 3:
                print(f"La API está ocupada (HTTP {e.code}); reintento en 30 s…")
                time.sleep(30)
                continue
            if e.code == 401:
                print("ERROR: la API rechazó la clave (HTTP 401). El secreto "
                      "ANTHROPIC_API_KEY está mal pegado o la clave fue revocada: "
                      "crea una nueva en console.anthropic.com → API Keys y "
                      "actualiza el secreto.", file=sys.stderr)
            else:
                print(f"ERROR de la API (HTTP {e.code}): {detalle}", file=sys.stderr)
            sys.exit(1)
        except SinSaldo:
            raise
        except Exception as e:
            if intentos < 2:
                print(f"Fallo de red durante la llamada a la API ({e}); reintento en 30 s…")
                time.sleep(30)
                continue
            print(f"ERROR: no se pudo completar la llamada a la API: {e}", file=sys.stderr)
            sys.exit(1)
    if stop == "max_tokens":
        print("ERROR: la respuesta de la IA quedó truncada por el límite de salida. "
              "Sube MAX_SALIDA en scripts/propuesta_ia.py y relanza.",
              file=sys.stderr)
        sys.exit(1)
    return texto

def aviso_sin_saldo(detalle):
    """Mensaje claro (y anotación amarilla en GitHub) cuando la cuenta no tiene margen."""
    m = re.search(r"regain access on ([0-9-]+)", detalle)
    cuando = f" Se reanudará solo el {m.group(1)}." if m else ""
    print("::warning title=Robot de IA en pausa::La cuenta de la API de Anthropic ha llegado "
          "a su límite de gasto mensual o no tiene saldo." + cuando + " La web sigue "
          "funcionando (titulares y señalamientos se actualizan igual). Para reanudarlo antes, "
          "sube el límite en platform.claude.com → Settings → Spend limits.")

def valida(d, referencia):
    if set(d) != CLAVES:
        return "claves de nivel superior alteradas"
    ids_gente = {p.get("id") for p in d["gente"]}
    ids_casos = {c.get("id") for c in d["casos"]}
    for p in d["gente"]:
        for campo in ("id","nombre","ini","estado","x","y","casos","rol","resumen"):
            if campo not in p:
                return f"persona sin campo «{campo}»"
        if p["estado"] not in ESTADOS:
            return f"estado inválido: {p['estado']}"
        if not set(p["casos"]) <= ids_casos:
            return f"persona {p['id']} con causa inexistente"
    for c in d["casos"]:
        if not set(c.get("gente", [])) <= ids_gente:
            return f"causa {c.get('id')} con persona inexistente"
        if c.get("id") not in d["hub"]:
            return f"causa {c.get('id')} sin coordenadas de hub"
    for r in d["relojes"]:
        if r.get("tipo") not in {"countdown","countup","standby"}:
            return "reloj con tipo inválido"
    return None

SENSIBLES_PERSONA = ("estado", "prision", "fallo")
SENSIBLES_CAUSA = ("fase", "fallo")

def cambios_sensibles(antes, despues):
    g_antes = {p["id"]: p for p in antes["gente"]}
    c_antes = {c["id"]: c for c in antes["casos"]}
    avisos = []
    for p in despues["gente"]:
        o = g_antes.get(p["id"])
        if o is None:
            avisos.append(f"- ⚠ Persona NUEVA: **{p.get('nombre')}** (estado: {p.get('estado')})")
            continue
        if p.get("estado") != o.get("estado"):
            avisos.append(f"- ⚠ Cambio de estado de **{p.get('nombre')}**: "
                          f"`{o.get('estado')}` → `{p.get('estado')}`")
        if p.get("prision") != o.get("prision"):
            avisos.append(f"- ⚠ Cambio de situación de prisión de **{p.get('nombre')}**")
        if p.get("fallo") != o.get("fallo"):
            avisos.append(f"- ⚠ Fallo modificado o añadido para **{p.get('nombre')}**")
    for c in despues["casos"]:
        o = c_antes.get(c["id"])
        if o is None:
            avisos.append(f"- ⚠ Causa NUEVA: `{c['id']}` ({c.get('nombre')})")
            continue
        if c.get("fase") != o.get("fase"):
            avisos.append(f"- ⚠ Cambio de fase de la causa **{c.get('nombre')}**: "
                          f"`{o.get('fase')}` → `{c.get('fase')}`")
        if c.get("fallo") != o.get("fallo"):
            avisos.append(f"- ⚠ Fallo de la causa **{c.get('nombre')}** modificado o añadido")
    return avisos

def _restaura(destino, origen, campos):
    for campo in campos:
        if campo in origen:
            destino[campo] = copy.deepcopy(origen[campo])
        else:
            destino.pop(campo, None)

def version_segura(antes, propuesta):
    """La propuesta de la IA sin ningún cambio sensible: conserva hitos, resúmenes,
    relojes y ticker nuevos, pero deja estado/prisión/fallos/fase como estaban y
    descarta personas y causas nuevas (esas esperan a la revisión humana)."""
    s = copy.deepcopy(propuesta)
    g_antes = {p["id"]: p for p in antes["gente"]}
    c_antes = {c["id"]: c for c in antes["casos"]}
    s["gente"] = [p for p in s["gente"] if p["id"] in g_antes]
    s["casos"] = [c for c in s["casos"] if c["id"] in c_antes]
    for p in s["gente"]:
        _restaura(p, g_antes[p["id"]], SENSIBLES_PERSONA)
        p["casos"] = [cid for cid in p.get("casos", []) if cid in c_antes]
    for c in s["casos"]:
        _restaura(c, c_antes[c["id"]], SENSIBLES_CAUSA)
        c["gente"] = [pid for pid in c.get("gente", []) if pid in g_antes]
    ids = {p["id"] for p in s["gente"]}
    s["hub"] = {k: v for k, v in s["hub"].items() if k in antes["hub"] or k in c_antes}
    s["fotos_wiki"] = {k: v for k, v in s["fotos_wiki"].items()
                       if k in antes["fotos_wiki"] or k in ids}
    rel_antes = [json.dumps(r, sort_keys=True) for r in antes["relaciones"]]
    s["relaciones"] = [r for r in s["relaciones"]
                       if json.dumps(r, sort_keys=True) in rel_antes
                       or (r.get("a") in ids and r.get("b") in ids)]
    return s

def lista_sensibles(antes, despues):
    """Los cambios delicados de la propuesta, uno por uno, descritos para el verificador."""
    g_antes = {p["id"]: p for p in antes["gente"]}
    c_antes = {c["id"]: c for c in antes["casos"]}
    nombres_c = {c["id"]: c.get("nombre", c["id"]) for c in despues["casos"]}
    dump = lambda v: json.dumps(v, ensure_ascii=False)
    items = []
    for c in despues["casos"]:
        o = c_antes.get(c["id"])
        if o is None:
            items.append({"id": f"cn:{c['id']}", "cambio": f"Causa NUEVA en el panel: «{c.get('nombre')}» "
                          f"(fase: {c.get('fase')}; resumen: {c.get('resumen')})"})
            continue
        for campo in SENSIBLES_CAUSA:
            if c.get(campo) != o.get(campo):
                items.append({"id": f"c:{c['id']}:{campo}", "cambio": f"Causa «{c.get('nombre')}»: «{campo}» "
                              f"pasa de {dump(o.get(campo))} a {dump(c.get(campo))}"})
    for p in despues["gente"]:
        o = g_antes.get(p["id"])
        causas = ", ".join(nombres_c.get(x, x) for x in p.get("casos", []))
        if o is None:
            items.append({"id": f"pn:{p['id']}", "cambio": f"Persona NUEVA en el panel: {p.get('nombre')} "
                          f"({p.get('rol', '')}), estado «{p.get('estado')}», en: {causas}. Resumen: {p.get('resumen')}"})
            continue
        for campo in SENSIBLES_PERSONA:
            if p.get(campo) != o.get(campo):
                items.append({"id": f"p:{p['id']}:{campo}", "cambio": f"{p.get('nombre')} ({causas}): «{campo}» "
                              f"pasa de {dump(o.get(campo))} a {dump(p.get(campo))}"})
    return items

def aplica_confirmados(segura, propuesta, ids):
    """Añade a la versión segura solo los cambios delicados confirmados por el doble control."""
    s = copy.deepcopy(segura)
    gp = {p["id"]: p for p in propuesta["gente"]}
    cp = {c["id"]: c for c in propuesta["casos"]}
    nuevas_c = [i.split(":", 1)[1] for i in ids if i.startswith("cn:")]
    nuevas_p = [i.split(":", 1)[1] for i in ids if i.startswith("pn:")]
    for cid in nuevas_c:
        s["casos"].append(copy.deepcopy(cp[cid]))
        s["hub"][cid] = copy.deepcopy(propuesta["hub"][cid])
    ids_c = {c["id"] for c in s["casos"]}
    for pid in nuevas_p:
        p = copy.deepcopy(gp[pid])
        p["casos"] = [c for c in p.get("casos", []) if c in ids_c]
        s["gente"].append(p)
        if pid in propuesta["fotos_wiki"]:
            s["fotos_wiki"][pid] = propuesta["fotos_wiki"][pid]
    ids_g = {p["id"] for p in s["gente"]}
    # vínculos entre personas y causas que dependen de lo nuevo
    for p in s["gente"]:
        for cid in gp.get(p["id"], {}).get("casos", []):
            if cid in ids_c and cid not in p["casos"]:
                p["casos"].append(cid)
    for c in s["casos"]:
        c["gente"] = [x for x in cp.get(c["id"], c).get("gente", []) if x in ids_g]
    for r in propuesta["relaciones"]:
        if r not in s["relaciones"] and r.get("a") in ids_g and r.get("b") in ids_g:
            s["relaciones"].append(copy.deepcopy(r))
    gs = {p["id"]: p for p in s["gente"]}
    cs = {c["id"]: c for c in s["casos"]}
    for i in ids:
        tipo, _, resto = i.partition(":")
        if tipo in ("p", "c"):
            ident, campo = resto.rsplit(":", 1)
            destino, origen = (gs, gp) if tipo == "p" else (cs, cp)
            _restaura(destino[ident], origen[ident], [campo])
    return s

_MESES = {"ene":1,"feb":2,"mar":3,"abr":4,"may":5,"jun":6,"jul":7,"ago":8,
          "sep":9,"set":9,"oct":10,"nov":11,"dic":12}

def _clave_fecha(f):
    f = (f or "").strip().lower()
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})", f)
    if m:
        return (int(m[3]), int(m[2]), int(m[1]))
    m = re.match(r"^([a-zé]{3})[a-zé]*\.?\s+(?:de\s+)?(\d{4})", f)
    if m and m[1][:3] in _MESES:
        return (int(m[2]), _MESES[m[1][:3]], 0)
    m = re.match(r"^(\d{4})$", f)
    if m:
        return (int(m[1]), 0, 0)
    return None

def ordena_hitos(d):
    """Ordena cada cronología por fecha (la IA añade los hitos al final)."""
    for c in d["casos"]:
        hitos, ultima, claves = c.get("hitos", []), (0, 0, 0), []
        for h in hitos:
            k = _clave_fecha(h.get("f"))
            ultima = k if k else ultima      # sin fecha legible: se queda tras el anterior
            claves.append(ultima)
        orden = sorted(range(len(hitos)), key=lambda i: claves[i])
        c["hitos"] = [hitos[i] for i in orden]

def escribe_en(ruta, d):
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("window.PRESOE_DATOS =\n")
        f.write(json.dumps(d, ensure_ascii=False, indent=2))
        f.write(";\n")

def salida_gh(**kv):
    ruta = os.environ.get("GITHUB_OUTPUT")
    if ruta:
        with open(ruta, "a", encoding="utf-8") as f:
            for k, v in kv.items():
                f.write(f"{k}={'true' if v else 'false'}\n")

def main():
    clave = os.environ.get("ANTHROPIC_API_KEY")
    if not clave:
        print("ERROR: falta el secreto ANTHROPIC_API_KEY en el repositorio "
              "(Settings → Secrets and variables → Actions → Repository secrets).",
              file=sys.stderr)
        sys.exit(1)

    datos = lee_datos()
    titulares = []
    for consulta in CONSULTAS:
        try:
            for fecha, titulo, fuente in parsea_rss(descarga_rss(consulta))[:8]:
                titulares.append(f"[{fecha:%d-%m-%Y}] {titulo} ({fuente})")
        except Exception:
            pass
    titulares = list(dict.fromkeys(titulares))[:60]
    print(f"Titulares recogidos: {len(titulares)}")
    if not titulares:
        open("cambios_pr.md","w",encoding="utf-8").write("Sin titulares hoy: sin propuesta.")
        print("Sin titulares; no se llama a la API.")
        return

    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    contexto = {k: v for k, v in datos.items() if k not in ("ticker", "fotos_wiki")}
    usuario = (f"Fecha de hoy: {hoy}.\n\nTITULARES RECOGIDOS HOY:\n" +
               "\n".join(titulares) +
               "\n\nJSON ACTUAL DE datos.js:\n" +
               json.dumps(contexto, ensure_ascii=False, separators=(",", ":")))

    # Hasta dos intentos: si la primera respuesta no es JSON válido o no pasa la
    # validación, se le explica el fallo a la IA y se le pide de nuevo.
    propuesta, error, mensaje = None, None, usuario
    for intento in (1, 2):
        print(f"Llamando a la API, intento {intento}…")
        try:
            texto = llama_api(clave, SISTEMA, mensaje)
        except SinSaldo as e:
            aviso_sin_saldo(str(e))
            open("cambios_pr.md", "w", encoding="utf-8").write("Robot de IA en pausa: sin margen en la cuenta de la API.")
            salida_gh(publicar=False, revisar=False)
            return
        print(f"Respuesta recibida: {len(texto)} caracteres.")
        inicio, fin = texto.find("{"), texto.rfind("}")
        if inicio < 0 or fin < 0:
            error = "la respuesta no contiene JSON"
        else:
            try:
                propuesta, error = aplica_parche(datos, json.loads(texto[inicio:fin+1]))
                if not error:
                    error = valida(propuesta, datos)
            except Exception as e:
                propuesta, error = None, f"el JSON no es válido ({e})"
        if not error:
            break
        print(f"Aviso: respuesta rechazada ({error}).")
        mensaje = (usuario + "\n\nATENCIÓN: tu respuesta anterior fue rechazada por este motivo: "
                   f"{error}. Devuelve otra vez solo los cambios, corrigiendo ese problema y "
                   "respetando todas las reglas.")
    if error:
        print(f"ERROR: propuesta rechazada tras dos intentos: {error}.", file=sys.stderr)
        sys.exit(1)

    ordena_hitos(propuesta)
    base = copy.deepcopy(datos)
    ordena_hitos(base)
    if propuesta != base:
        propuesta["actualizado_datos"] = hoy
    if propuesta == base:
        open("cambios_pr.md","w",encoding="utf-8").write("La IA no propone cambios hoy.")
        print("Sin cambios propuestos.")
        return

    # 1) Parte segura: se publica sola en datos.js
    avisos = cambios_sensibles(datos, propuesta)
    segura = version_segura(datos, propuesta) if avisos else propuesta
    final = segura

    # 2) Parte delicada: doble control (otra IA + al menos dos medios distintos)
    publicados, descartados = [], []
    if avisos:
        items = lista_sensibles(datos, propuesta)
        try:
            confirmados = verifica(clave, items, titulares)
        except SinSaldo as e:
            aviso_sin_saldo(str(e))
            confirmados = {}
        except (Exception, SystemExit) as e:
            print(f"Aviso: el verificador no respondió ({e}); los cambios delicados se descartan hoy.")
            confirmados = {}
        if confirmados:
            candidato = aplica_confirmados(segura, propuesta, set(confirmados))
            error = valida(candidato, datos)
            if error:
                print(f"Aviso: con los cambios confirmados no pasa la validación ({error}); se descartan.")
                confirmados = {}
            else:
                final = candidato
        publicados = [(i["cambio"], confirmados[i["id"]]) for i in items if i["id"] in confirmados]
        descartados = [i["cambio"] for i in items if i["id"] not in confirmados]
        resumen_gh("Causas de 2018 a hoy (datos.js)", publicados, descartados)

    publicar = final != datos
    if publicar:
        error = valida(final, datos)
        if error:
            print(f"Aviso: la versión final no pasa la validación ({error}); no se publica nada.")
            publicar = False
    if publicar:
        escribe_datos(final)
        print("Cambios escritos en datos.js para publicarse ya.")
    salida_gh(publicar=publicar, revisar=False)

if __name__ == "__main__":
    main()
