import json
import os
import re
import smtplib
import urllib.parse
import urllib.request
from datetime import date, datetime
from email.message import EmailMessage
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import markdown
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from playwright.sync_api import sync_playwright

TZ_AR = ZoneInfo("America/Argentina/Buenos_Aires")
ESTADO_FILE = "estado.json"
HTML_FILE = "index.html"
MODELO = "gemini-3.5-flash-lite"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
WIKI_UA = "NoticiasJuninBot/1.0 (https://reunite6266.github.io/noticias-junin/)"

FUENTES_NOTICIAS = [
    ("La Verdad", "https://laverdadonline.com/", 4),
    ("Diario Democracia Locales", "https://www.diariodemocracia.com/locales/junin/", 5),
    ("Diario Democracia Espectáculos", "https://www.diariodemocracia.com/vida/espectaculos/", 2),
    ("Junín 24", "https://junin24.com/", 5),
    ("Junín Digital", "https://www.junindigital.com/", 5),
    ("Diario Junín", "https://www.diariojunin.com/public/", 4),
    ("Municipio de Junín", "https://www.junin.gob.ar/", 3),
    ("Qué Gran Plan Junín", "https://quegranplan.com/junin/", 0),
    ("Qué Gran Plan Junín (pág. 2)", "https://quegranplan.com/junin/?page=2", 0),
]

FUENTES_NECRO = [
    ("AMA Junín Obituarios", "https://amajunin.com.ar/pages/obituarios.php", 4),
    ("Junín 24 Necrológicas", "https://junin24.com/locales/necrologicas/", 6),
    ("La Verdad Obituario", "https://laverdadonline.com/categoria/obituario/", 4),
    ("Semanario de Junín", "https://semanariodejunin.com.ar/", 2),
]

FUENTES_SERVICIOS = [
    ("Junín 24 Farmacias", "https://junin24.com/farmacias-de-turno/"),
    ("Diario Democracia Farmacias", "https://www.diariodemocracia.com/servicios/farmacias-de-turno/"),
]

# Fichas individuales en Wikipedia en español (región pampeana / Junín)
PLANTAS_NATIVAS = [
    ("Ceibo", "Erythrina_crista-galli"),
    ("Espinillo", "Vachellia_caven"),
    ("Tala", "Celtis_ehrenbergiana"),
    ("Ombú", "Phytolacca_dioica"),
    ("Cortadera", "Cortaderia_selloana"),
    ("Chañar", "Geoffroea_decorticans"),
    ("Sauce criollo", "Salix_humboldtiana"),
    ("Mburucuyá", "Passiflora_caerulea"),
    ("Algarrobo blanco", "Neltuma_alba"),
    ("Sombra de toro", "Jodina_rhombifolia"),
    ("Cina-cina", "Parkinsonia_aculeata"),
    ("Carqueja", "Baccharis_trimera"),
    ("Totora", "Typha_domingensis"),
    ("Verbena bonaerense", "Verbena_bonariensis"),
    ("Margarita punzó", "Glandularia_peruviana"),
    ("Duraznillo blanco", "Solanum_glaucophyllum"),
    ("Caldén", "Neltuma_caldenia"),
    ("Barba de chivo", "Erythrostemon_gilliesii"),
    ("Sen del campo", "Senna_corymbosa"),
    ("Camalote", "Pontederia_crassipes"),
]

BICHOS_CAMPO = [
    ("Tero", "Vanellus_chilensis", True),
    ("Hornero", "Furnarius_rufus", True),
    ("Chimango", "Daptrius_chimango", True),
    ("Carancho", "Caracara_plancus", True),
    ("Benteveo", "Pitangus_sulphuratus", True),
    ("Chingolo", "Zonotrichia_capensis", True),
    ("Lechucita vizcachera", "Athene_cunicularia", True),
    ("Ñandú", "Rhea_americana", True),
    ("Liebre europea", "Lepus_europaeus", False),
    ("Mulita pampeana", "Dasypus_hybridus", True),
    ("Peludo", "Chaetophractus_villosus", True),
    ("Zorro gris pampeano", "Lycalopex_gymnocercus", True),
    ("Carpincho", "Hydrochoerus_hydrochaeris", True),
    ("Coipo", "Myocastor_coypus", True),
    ("Comadreja overa", "Didelphis_albiventris", True),
    ("Lagarto overo", "Salvator_merianae", True),
    ("Chajá", "Chauna_torquata", True),
    ("Calandria grande", "Mimus_saturninus", True),
    ("Pirincho", "Guira_guira", True),
    ("Tijereta", "Tyrannus_savana", True),
    ("Zorzal colorado", "Turdus_rufiventris", True),
    ("Picaflor común", "Chlorostilbon_lucidus", True),
]

DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]


def enviar_mail_error(asunto: str, cuerpo: str) -> None:
    user = os.environ.get("GMAIL_USER", "").strip()
    pwd = os.environ.get("GMAIL_APP_PASSWORD", "").strip()
    if not user or not pwd:
        print(f"[AVISO SIN MAIL] {asunto}: {cuerpo}")
        return
    msg = EmailMessage()
    msg["Subject"] = f"[Noticias Junín] {asunto}"
    msg["From"] = user
    msg["To"] = user
    msg.set_content(cuerpo)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(user, pwd)
        smtp.send_message(msg)


def cargar_estado() -> dict:
    if os.path.exists(ESTADO_FILE):
        with open(ESTADO_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}
    data.setdefault("links_enviados", [])
    data.setdefault("resumen_anterior", "")
    data.setdefault("cartelera_semana", "")
    data.setdefault("cartelera_fecha", "")
    data.setdefault("cartelera_texto", "")
    data.setdefault("semanales", {})
    data.setdefault("semanales_usadas", [])
    return data


def guardar_estado(estado: dict) -> None:
    with open(ESTADO_FILE, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)


def http_get_json(url: str) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": WIKI_UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def http_get_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": WIKI_UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def extraer_texto_articulo(html: str, max_chars: int = 1300) -> str:
    soup = BeautifulSoup(html, "html.parser")
    fecha_meta = ""
    for prop in ("article:published_time", "og:updated_time"):
        m = soup.find("meta", attrs={"property": prop})
        if m and m.get("content"):
            fecha_meta = m["content"]
            break
    if not fecha_meta:
        t = soup.find("time")
        if t:
            fecha_meta = t.get("datetime") or t.get_text(" ", strip=True)

    for tag in soup(["script", "style", "noscript", "svg", "iframe", "nav", "footer", "aside", "header"]):
        tag.decompose()

    contenedor = soup.find("article") or soup.find("main") or soup.body or soup
    parrafos = [" ".join(p.get_text(" ", strip=True).split()) for p in contenedor.find_all(["p", "li", "h1", "h2"])]
    parrafos = [p for p in parrafos if len(p) >= 20]
    cuerpo = " ".join(parrafos) if parrafos else " ".join(contenedor.get_text(" ", strip=True).split())
    prefijo = f"[Fecha detectada: {fecha_meta}] " if fecha_meta else ""
    return (prefijo + cuerpo)[:max_chars]


def extraer_enlaces_portada(html: str, base_url: str) -> tuple[list[tuple[str, str]], str]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "footer"]):
        tag.decompose()

    base_host = urlparse(base_url).netloc.replace("www.", "")
    enlaces = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        texto = " ".join(a.get_text(" ", strip=True).split())
        if len(texto) < 12:
            continue
        href = urljoin(base_url, a["href"]).split("#")[0]
        if href in vistos or not href.startswith("http"):
            continue
        if any(ext in href.lower() for ext in (".jpg", ".png", ".pdf", "whatsapp", "facebook.com", "instagram.com", "twitter.com", "x.com")):
            continue
        vistos.add(href)
        host = urlparse(href).netloc.replace("www.", "")
        if base_host in host:
            enlaces.append((texto, href))

    texto_plano = " ".join(soup.get_text(" ", strip=True).split())[:3000]
    return enlaces, texto_plano


def es_link_nota_probable(href: str, texto: str, solo_necro: bool = False) -> bool:
    low = (href + " " + texto).lower()
    if solo_necro:
        return any(k in low for k in ("necrolog", "obituar", "sepelio", "falleci", "avisos", "ver más", "ver mas")) or len(texto) >= 15
    if any(k in low for k in ("/categoria/", "/tag/", "/author/", "/page/", "quienes-somos", "contacto", "publicidad")):
        return False
    return len(href.rstrip("/").split("/")) >= 4 and len(texto) >= 22


def leer_carteleras(browser, client, ahora: datetime) -> str:
    page = browser.new_page(viewport={"width": 1280, "height": 900}, user_agent=UA)

    # 1. Tu Cine
    try:
        page.goto("https://tucine.com.ar/es-AR", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)
        texto_cine = page.inner_text("body")[:8000]
    except Exception as e:
        texto_cine = f"ERROR leyendo Tu Cine: {e}"

    # 2. Plateanet con scroll gradual para cargar todos los afiches
    img_plateanet = None
    texto_plateanet = ""
    try:
        page.goto("https://www.plateanet.com/search/-/-/-/-/2351/-/-", wait_until="domcontentloaded", timeout=35000)
        page.wait_for_timeout(3000)
        for _ in range(8):
            page.evaluate("window.scrollBy(0, 700)")
            page.wait_for_timeout(600)
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(1500)
        texto_plateanet = page.inner_text("body")[:6000]
        img_plateanet = page.screenshot(full_page=True)
    except Exception as e:
        texto_plateanet = f"ERROR leyendo Plateanet: {e}"

    page.close()

    fecha_txt = f"{DIAS_SEMANA[ahora.weekday()]} {ahora.day} de {MESES[ahora.month - 1]} de {ahora.year}, {ahora.strftime('%H:%M')}"
    prompt_cartelera = f"""
Extraé la cartelera actual de Junín SIN INVENTAR NADA y SIN HORARIOS.
Fecha de lectura: {fecha_txt}.

Texto de Tu Cine (https://tucine.com.ar/es-AR):
{texto_cine}

Texto visible de Plateanet (https://www.plateanet.com/search/-/-/-/-/2351/-/-):
{texto_plateanet}

Además adjunto la captura completa de Plateanet tras hacer scroll.
- Verificá cuántos espectáculos dice el contador ("N obras") y asegurate de listar TODOS los afiches visibles sin saltear ninguno.
- Distinguí claramente entre **Teatro / Stand up** (obras, humoristas como Fabián Sigot, Las Chicas de la Culpa, Drácula, etc.) y **Recitales y shows musicales**.
- Ordená por fecha (de la más cercana a la más lejana). Si una fecha no se lee con certeza, no la inventes.

Devolvé exactamente este formato:
Última lectura exitosa: {fecha_txt}
## Cine (Tu Cine)
- [título]
## Teatro y stand up (Plateanet)
- [título]: [D/M] ([sala])
## Recitales y shows (Plateanet)
- [artista/show]: [D/M] ([sala])
"""
    contenidos = [prompt_cartelera]
    if img_plateanet:
        contenidos.append(types.Part.from_bytes(data=img_plateanet, mime_type="image/png"))

    resp = client.models.generate_content(model=MODELO, contents=contenidos)
    return resp.text.strip()


def obtener_santoral_y_efemerides(ahora: datetime) -> str:
    slug = f"{ahora.day}_de_{MESES[ahora.month - 1]}"
    url = f"https://es.wikipedia.org/wiki/{urllib.parse.quote(slug)}"
    html = http_get_text(url)
    if not html:
        return "No se pudo leer Wikipedia para santoral y efemérides."

    soup = BeautifulSoup(html, "html.parser")
    santoral = []
    efemerides_arg = []
    efemerides_otras = []

    for h in soup.find_all(["h2", "h3"]):
        titulo = h.get_text(" ", strip=True).lower()
        ul = h.find_next("ul")
        if not ul:
            continue
        items = [" ".join(li.get_text(" ", strip=True).split()) for li in ul.find_all("li", recursive=False)]
        if "santoral" in titulo:
            santoral = items[:12]
        elif "acontecimientos" in titulo:
            for it in items:
                low = it.lower()
                if any(k in low for k in ("junín", "argentin", "buenos aires")):
                    efemerides_arg.append(it)
                elif len(efemerides_otras) < 8:
                    efemerides_otras.append(it)

    bloque = [f"FUENTE VERIFICADA SANTORAL Y EFEMÉRIDES ({url}):"]
    if santoral:
        bloque.append("Santoral católico de hoy:\n- " + "\n- ".join(santoral))
    if efemerides_arg:
        bloque.append("Efemérides de Argentina/Junín:\n- " + "\n- ".join(efemerides_arg[:8]))
    elif efemerides_otras:
        bloque.append("Otras efemérides:\n- " + "\n- ".join(efemerides_otras[:6]))
    return "\n".join(bloque)


def recolectar_fuentes(browser, links_enviados: set[str]) -> tuple[str, list[str]]:
    page = browser.new_page(user_agent=UA)
    bloques = []
    fallas = []
    farmacias_extra = []

    # 1. Necrológicas (con lectura interna de avisos)
    for nombre, url, max_notas in FUENTES_NECRO:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=22000)
            page.wait_for_timeout(1800)
            html = page.content()
            enlaces, texto_portada = extraer_enlaces_portada(html, url)

            detalles = []
            candidatos = [
                (t, h) for t, h in enlaces
                if h != url and es_link_nota_probable(h, t, solo_necro=True)
            ]
            # Priorizar links con "sepelio" en Semanario de Junín
            if "semanario" in nombre.lower():
                candidatos = [(t, h) for t, h in enlaces if "sepelio" in (t + h).lower() or "necrolog" in (t + h).lower()]

            abiertos = 0
            for t, h in candidatos:
                if abiertos >= max_notas:
                    break
                try:
                    page.goto(h, wait_until="domcontentloaded", timeout=16000)
                    page.wait_for_timeout(800)
                    cuerpo = extraer_texto_articulo(page.content(), max_chars=900)
                    detalles.append(f"* {t} | {h}\n  DETALLE: {cuerpo}")
                    abiertos += 1
                except Exception:
                    continue

            bloques.append(
                f"=== NECROLÓGICAS: {nombre} ({url}) ===\n"
                f"PORTADA:\n{texto_portada[:2200]}\n"
                f"AVISOS ABIERTOS:\n" + ("\n".join(detalles) if detalles else "Sin subpáginas abiertas.")
            )
        except Exception as e:
            fallas.append(f"{nombre}: {e}")

    # 2. Farmacias de turno (URLs directas)
    for nombre, url in FUENTES_SERVICIOS:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(1500)
            cuerpo = extraer_texto_articulo(page.content(), max_chars=2500)
            bloques.append(f"=== SERVICIOS: {nombre} ({url}) ===\n{cuerpo}")
        except Exception as e:
            fallas.append(f"{nombre}: {e}")

    # 3. Noticias generales y cultura (portada + lectura interna de notas nuevas)
    for nombre, url, max_notas in FUENTES_NOTICIAS:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=22000)
            page.wait_for_timeout(1800)
            html = page.content()
            enlaces, texto_portada = extraer_enlaces_portada(html, url)

            # Detectar si en la portada hay un link fresco de farmacias de turno
            for t, h in enlaces:
                if "farmacia" in (t + h).lower() and "turno" in (t + h).lower() and h not in farmacias_extra:
                    farmacias_extra.append(h)

            detalles = []
            abiertos = 0
            for t, h in enlaces:
                if abiertos >= max_notas:
                    break
                if h in links_enviados or not es_link_nota_probable(h, t, solo_necro=False):
                    continue
                try:
                    page.goto(h, wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(700)
                    cuerpo = extraer_texto_articulo(page.content(), max_chars=1100)
                    detalles.append(f"* {t} | {h}\n  TEXTO: {cuerpo}")
                    abiertos += 1
                except Exception:
                    continue

            lista_links = "\n".join(f"- {t} | {h}" for t, h in enlaces[:35])
            bloques.append(
                f"=== FUENTE: {nombre} ({url}) ===\n"
                f"ENLACES PORTADA:\n{lista_links}\n"
                f"NOTAS ABIERTAS:\n" + ("\n".join(detalles) if detalles else texto_portada[:2200])
            )
        except Exception as e:
            fallas.append(f"{nombre}: {e}")

    # Abrir eventuales links de farmacias detectados en portadas
    for h in farmacias_extra[:2]:
        try:
            page.goto(h, wait_until="domcontentloaded", timeout=15000)
            page.wait_for_timeout(800)
            cuerpo = extraer_texto_articulo(page.content(), max_chars=1800)
            bloques.append(f"=== FARMACIAS DETECTADAS EN PORTADA ({h}) ===\n{cuerpo}")
        except Exception:
            continue

    page.close()
    return "\n\n".join(bloques), fallas


def generar_planta_o_bicho(client, tipo: str, usadas: list[str]) -> dict | None:
    candidatos = PLANTAS_NATIVAS if tipo == "planta" else BICHOS_CAMPO
    usadas_set = set(usadas)

    for item in candidatos:
        nombre = item[0]
        slug = item[1]
        es_nativo = item[2] if tipo == "bicho" else True
        clave = f"{tipo}:{slug}"
        if clave in usadas_set:
            continue

        data = http_get_json(f"https://es.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(slug)}")
        if not data or not data.get("extract"):
            continue

        url = data.get("content_urls", {}).get("desktop", {}).get("page", f"https://es.wikipedia.org/wiki/{slug}")
        img = (data.get("thumbnail") or {}).get("source") or (data.get("originalimage") or {}).get("source") or ""

        if tipo == "planta":
            encabezado_esp = f"**{nombre}.**"
            regla = "Escribí 1 o 2 oraciones simples (cómo es y dónde se ve), sin jerga ni nombres científicos."
        else:
            encabezado_esp = f"**{nombre}, nativo.**" if es_nativo else f"**{nombre}.**"
            regla = "Escribí 2 o 3 oraciones simples con algún dato curioso, sin jerga ni nombres científicos."

        prompt = f"""
Redactá en español rioplatense claro para una señora mayor, usando SOLO datos confirmados en este texto de Wikipedia:
{data['extract']}

Formato exacto (una sola línea/párrafo):
{encabezado_esp} [tu texto] [Ver la foto]({url})

Regla: {regla} No agregues títulos ni notas extras.
"""
        resp = client.models.generate_content(model=MODELO, contents=prompt)
        return {
            "clave": clave,
            "texto": resp.text.strip(),
            "imagen": img,
            "alt": nombre,
            "url": url,
        }
    return None


def generar_recuerdo_junin(browser, client, usadas: list[str]) -> dict | None:
    usadas_set = set(usadas)
    busquedas = [
        "https://www.diariodemocracia.com/buscar/?q=historia+junin",
        "https://laverdadonline.com/?s=historia+junin",
        "https://junin24.com/?s=historia+junin",
    ]
    candidatos = []
    page = browser.new_page(user_agent=UA)

    for b_url in busquedas:
        try:
            page.goto(b_url, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(1500)
            enlaces, _ = extraer_enlaces_portada(page.content(), b_url)
            for t, h in enlaces:
                if h in usadas_set or not es_link_nota_probable(h, t):
                    continue
                if len(candidatos) >= 8:
                    break
                try:
                    page.goto(h, wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(700)
                    html = page.content()
                    soup = BeautifulSoup(html, "html.parser")
                    og_img = soup.find("meta", attrs={"property": "og:image"})
                    tiene_foto = bool((og_img and og_img.get("content")) or soup.find("article") and soup.find("article").find("img"))
                    texto = extraer_texto_articulo(html, max_chars=900)
                    # Verificar presencia de un año >= 1960 en el texto
                    anios = [int(a) for a in re.findall(r"\b(19[6-9]\d|20[0-2]\d)\b", texto)]
                    if tiene_foto and anios:
                        candidatos.append((t, h, texto))
                except Exception:
                    continue
        except Exception:
            continue
        if len(candidatos) >= 5:
            break

    page.close()
    if not candidatos:
        return None

    listado = "\n\n".join(f"OPCION {i+1}: {t}\nURL: {h}\nTEXTO: {txt}" for i, (t, h, txt) in enumerate(candidatos))
    prompt = f"""
Elegí UNA sola nota de las siguientes que muestre un recuerdo/foto de Junín (un lugar, club, calle o evento) cuya fecha confirmada en el texto sea de 1960 en adelante (NUNCA anterior a 1960).
Si ninguna cumple con certeza, respondé exactamente: NINGUNA

Devolvé únicamente la URL exacta elegida (sin texto extra).

{listado}
"""
    resp = client.models.generate_content(model=MODELO, contents=prompt)
    url_elegida = resp.text.strip().splitlines()[0].strip()
    if url_elegida == "NINGUNA" or not url_elegida.startswith("http"):
        return None
    if not any(h == url_elegida for _, h, _ in candidatos):
        return None

    return {
        "clave": url_elegida,
        "texto": f"[Ver la foto]({url_elegida})\n\n¿Te acordás?",
        "imagen": "",
        "alt": "Recuerdo de Junín",
        "url": url_elegida,
    }


def actualizar_secciones_semanales(browser, client, estado: dict, ahora: datetime, fallas: list[str]) -> str:
    hoy_iso = ahora.date().isoformat()
    wd = ahora.weekday()  # 0=lun, 1=mar, 2=mie
    semanales = estado["semanales"]
    usadas = estado["semanales_usadas"]

    # Lunes: Recuerdo de Junín
    if "recuerdo" not in semanales or (wd == 0 and semanales["recuerdo"].get("renovado_fecha") != hoy_iso):
        nuevo = generar_recuerdo_junin(browser, client, usadas)
        if nuevo:
            nuevo["renovado_fecha"] = hoy_iso
            semanales["recuerdo"] = nuevo
            usadas.append(nuevo["clave"])
        elif "recuerdo" not in semanales:
            fallas.append("Recuerdo de Junín: no se encontró nota verificada >= 1960.")

    # Martes: Planta nativa
    if "planta" not in semanales or (wd == 1 and semanales["planta"].get("renovado_fecha") != hoy_iso):
        nuevo = generar_planta_o_bicho(client, "planta", usadas)
        if nuevo:
            nuevo["renovado_fecha"] = hoy_iso
            semanales["planta"] = nuevo
            usadas.append(nuevo["clave"])
        elif "planta" not in semanales:
            fallas.append("Planta nativa: no se pudo obtener ficha verificada.")

    # Miércoles: Bicho del campo
    if "bicho" not in semanales or (wd == 2 and semanales["bicho"].get("renovado_fecha") != hoy_iso):
        nuevo = generar_planta_o_bicho(client, "bicho", usadas)
        if nuevo:
            nuevo["renovado_fecha"] = hoy_iso
            semanales["bicho"] = nuevo
            usadas.append(nuevo["clave"])
        elif "bicho" not in semanales:
            fallas.append("Bicho del campo: no se pudo obtener ficha verificada.")

    def render_bloque(key: str, titulo: str, mostrar_img: bool = False) -> str:
        item = semanales.get(key)
        if not item:
            return f"## {titulo}\nSin novedades hoy.\n"
        es_nuevo = item.get("renovado_fecha") == hoy_iso
        encabezado = f"## 🆕 NUEVO: {titulo}" if es_nuevo else f"## {titulo}"
        partes = [encabezado, item["texto"]]
        if mostrar_img and item.get("imagen"):
            partes.append(f"![{item.get('alt', titulo)}]({item['imagen']})")
        return "\n\n".join(partes) + "\n"

    return "\n".join([
        render_bloque("recuerdo", "Recuerdo de Junín de la semana", mostrar_img=False),
        render_bloque("planta", "Planta nativa de la semana", mostrar_img=True),
        render_bloque("bicho", "Bicho del campo de la semana", mostrar_img=True),
    ]).strip()


def generar_html(md_texto: str, fecha_larga: str) -> str:
    cuerpo = markdown.markdown(md_texto, extensions=["extra"])
    return f"""<!DOCTYPE html>
<html lang="es-AR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Noticias de Junín — {fecha_larga}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      font-size: 19px;
      line-height: 1.6;
      color: #1a1a1a;
      background: #fafafa;
      max-width: 700px;
      margin: 0 auto;
      padding: 18px 16px 48px;
    }}
    h1 {{ font-size: 1.55em; line-height: 1.25; margin-top: 0.4em; }}
    h2 {{
      font-size: 1.25em;
      margin-top: 1.5em;
      padding-bottom: 4px;
      border-bottom: 2px solid #d0d7de;
      color: #0b3d6b;
    }}
    blockquote {{
      background: #fff8db;
      border-left: 5px solid #e0a800;
      margin: 14px 0;
      padding: 10px 14px;
      border-radius: 4px;
    }}
    ul {{ padding-left: 20px; }}
    li {{ margin-bottom: 12px; }}
    a {{ color: #0a58ca; word-break: break-word; }}
    img {{
      max-width: 100%;
      height: auto;
      border-radius: 8px;
      margin: 10px 0 4px;
      display: block;
    }}
  </style>
</head>
<body>
{cuerpo}
</body>
</html>
"""


def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        enviar_mail_error("Falta GEMINI_API_KEY", "No se encontró el secret GEMINI_API_KEY en GitHub.")
        raise SystemExit(1)

    client = genai.Client(api_key=api_key)
    ahora = datetime.now(TZ_AR)
    hoy = ahora.date()
    fecha_larga = f"{DIAS_SEMANA[ahora.weekday()]} {ahora.day} de {MESES[ahora.month - 1]} de {ahora.year}"
    semana_actual = f"{hoy.isocalendar().year}-W{hoy.isocalendar().week:02d}"

    estado = cargar_estado()
    fallas = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # Actualizar carteleras miércoles (2) o jueves (3), o si todavía no hay datos
        if ahora.weekday() in (2, 3) or not estado.get("cartelera_texto"):
            try:
                estado["cartelera_texto"] = leer_carteleras(browser, client, ahora)
                estado["cartelera_semana"] = semana_actual
                estado["cartelera_fecha"] = fecha_larga
            except Exception as e:
                fallas.append(f"Carteleras (Tu Cine/Plateanet): {e}")

        datos_fuentes, fallas_fuentes = recolectar_fuentes(browser, set(estado.get("links_enviados", [])))
        fallas.extend(fallas_fuentes)

        bloque_semanales = actualizar_secciones_semanales(browser, client, estado, ahora, fallas)
        browser.close()

    datos_santoral = obtener_santoral_y_efemerides(ahora)

    # Reglas exactas del miércoles
    es_miercoles = ahora.weekday() == 2
    if es_miercoles:
        semanas_desde_base = (hoy - date(2026, 12, 9)).days // 7
        if semanas_desde_base % 2 == 0:
            pregunta = "> **Pregunta de la semana: ¿Te sirve este resumen? ¿Qué podemos mejorar? Contale a tu hijo por WhatsApp.**"
        else:
            pregunta = "> **Pregunta de la semana: ¿De qué tema querés más noticias? Contale a tu hijo por WhatsApp.**"
        bloque_miercoles = (
            "HOY ES MIÉRCOLES. Justo debajo del título principal, ARRIBA DE TODO lo demás, incluí exactamente estas dos líneas:\n"
            "> **Importante: confirmale por WhatsApp a tu hijo si te resulta útil.**\n"
            f"{pregunta}\n"
        )
    else:
        bloque_miercoles = "HOY NO ES MIÉRCOLES. NO pongas ningún cartel de WhatsApp ni pregunta de la semana."

    # Posición de la línea de emergencia según día del mes
    mod = ahora.day % 3
    if mod == 1:
        pos_911 = "ARRIBA: justo debajo de la línea de fecha y fuentes, y antes de '## Necrológicas'."
    elif mod == 2:
        pos_911 = "EN EL MEDIO: justo antes del título '## Servicios'."
    else:
        pos_911 = "ABAJO DE TODO: como última línea del documento, después de '## Para sonreír' (nada va después)."

    prompt = f"""
Sos un editor de noticias locales de Junín (Buenos Aires, Argentina). Armá el resumen diario para hoy ({fecha_larga}).
Lo va a leer una señora mayor desde el celular. Escribí todo en español rioplatense, claro, sin jerga y sin opiniones.
REGLA DE ORO: NUNCA inventes datos, horarios, velatorios, direcciones, fechas ni links. Usá SOLO información que aparezca explícitamente en las fuentes provistas abajo. Si falta un dato, no lo inventes.

{bloque_miercoles}

LÍNEA DE EMERGENCIA: incluí UNA sola vez el título exacto `# 🚨 ¿Emergencia? Marcá 911` en esta ubicación exacta:
{pos_911}

ESTRUCTURA OBLIGATORIA EN ESTE ORDEN:
# Noticias: LaVerdad+Democracia+Junin24
(si hoy es miércoles, acá va el cartel y la pregunta)
{fecha_larga}
Fuentes: La Verdad, Democracia, Junín 24, Junín Digital, Diario Junín, Semanario de Junín y AMA Junín
## Necrológicas
(LA MÁS IMPORTANTE. Cruzá TODAS las fuentes de necrológicas sin duplicados. Incluí avisos nuevos de ayer y hoy. Por cada persona: **Nombre completo** (revisá ortografía, ej. "viuda de"), edad, fecha de fallecimiento; velatorio (sala y horario) si figura; sepelio o cremación (lugar y hora); casa de duelo; link al aviso más completo. Sin lista de familiares. Al final agregá una línea breve: "Última actualización vista: ..." indicando la fecha más reciente vista en las fuentes.)
## Sociales
(Cumpleaños, casamientos, nacimientos, aniversarios, reconocimientos a vecinos publicados ayer u hoy, con link. Si no hay: "Sin novedades hoy.")
## Lo importante del día
(3 a 5 puntos con datos concretos de las notas abiertas; NO pongas farmacias acá.)
## Ciudad y obras
## Servicios
(Cortes de luz/agua/gas, tránsito, trámites, y FARMACIAS DE TURNO con nombres, direcciones y teléfonos si figuran en las fuentes, con link. Las farmacias van SOLO acá.)
## Policiales y accidentes
(Solo relevante para vecinos; casos crudos en una línea sobria.)
## Deportes locales
(Sarmiento, Argentino, Ciclista, clubes de Junín.)
## Cultura
(Viñetas cortas, UN link por viñeta, SIN horarios:
- **Cine:** títulos separados con " · ", link [Tu Cine](https://tucine.com.ar/es-AR)
- **Teatro (Teatro San Carlos):** títulos de teatro y stand up con "(a partir del D/M)" en orden de fecha, link [Plateanet](https://www.plateanet.com/search/-/-/-/-/2351/-/-)
- **Recitales y shows (Teatro San Carlos):** artistas con "(D/M)" en orden de fecha, link [Plateanet](https://www.plateanet.com/search/-/-/-/-/2351/-/-)
- **Recitales y shows, esta semana:** solo nivel zonal o superior en lugares grandes (próximos 7 días)
- Una viñeta por día de los próximos 7 días solo con eventos del municipio, muestras en museos (MACA, MUMA, Museo Histórico) y peñas grandes. Sin boliches, bares chicos ni talleres. Si un día no tiene nada, omitilo. No pongas líneas en cursiva sobre fuentes acá.)
## Agenda
(Actividades o inscripciones no culturales. Si no hay: "Sin novedades hoy.")
## Política
(Máximo 2 o 3 líneas, solo local.)
<!-- SECCIONES_SEMANALES -->
## Santoral y efemérides
(1 o 2 líneas: el santo del día de hoy y una efeméride de Junín o Argentina sacados EXCLUSIVAMENTE de la fuente verificada de Wikipedia provista abajo, con su link exacto.)
## Para sonreír
(Un chiste corto y sano, apto para una señora mayor, distinto al del resumen anterior.)

REGLAS DE LINKS Y REPETIDOS:
- Conservá exactamente la marca `<!-- SECCIONES_SEMANALES -->` en su lugar, entre Política y Santoral y efemérides.
- Cada punto lleva 1 o 2 oraciones propias y al final UN solo link exacto sacado de las fuentes en formato [Nombre del Medio](url). Nunca inventes URLs ni remitas a otra sección.
- NO repitas notas que ya tengan alguno de estos links enviados recientemente, ni repitas personas ya publicadas ni el chiste anterior:
LINKS YA ENVIADOS: {json.dumps(estado.get("links_enviados", [])[-120:], ensure_ascii=False)}
RESUMEN ANTERIOR (referencia para no repetir necrológicas, sociales ni chiste):
{estado.get("resumen_anterior", "")[:3000]}

DATOS DE CARTELERAS GUARDADOS:
{estado.get("cartelera_texto", "Sin datos de cartelera.")}

{datos_santoral}

CONTENIDO RECOLECTADO HOY DE LAS FUENTES:
{datos_fuentes[:110000]}
"""

    try:
        resp = client.models.generate_content(
            model=MODELO,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2),
        )
        resumen_md = resp.text.strip()
    except Exception as e:
        enviar_mail_error("Error en Gemini API", f"No se pudo generar el resumen de hoy:\n{e}")
        raise

    # Insertar las 3 secciones semanales exactas sin alteración
    if "<!-- SECCIONES_SEMANALES -->" in resumen_md:
        resumen_md = resumen_md.replace("<!-- SECCIONES_SEMANALES -->", bloque_semanales)
    elif "## Santoral y efemérides" in resumen_md:
        resumen_md = resumen_md.replace("## Santoral y efemérides", f"{bloque_semanales}\n\n## Santoral y efemérides", 1)
    else:
        resumen_md = f"{resumen_md}\n\n{bloque_semanales}"

    html = generar_html(resumen_md, fecha_larga)
    with open(HTML_FILE, "w", encoding="utf-8") as f:
        f.write(html)

    links_nuevos = re.findall(r"https?://[^\s\)\"'>]+", resumen_md)
    estado["links_enviados"] = list(dict.fromkeys(estado.get("links_enviados", []) + links_nuevos))[-200:]
    estado["resumen_anterior"] = resumen_md[:4000]
    guardar_estado(estado)

    if len(fallas) >= 3:
        enviar_mail_error(
            "Fallas parciales al leer fuentes",
            "El resumen se publicó, pero fallaron estas fuentes:\n- " + "\n- ".join(fallas),
        )


if __name__ == "__main__":
    main()
