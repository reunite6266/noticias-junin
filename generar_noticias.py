import json
import os
import re
import smtplib
from datetime import date, datetime
from email.message import EmailMessage
from urllib.parse import urljoin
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

FUENTES_NOTICIAS = [
    ("La Verdad", "https://laverdadonline.com/"),
    ("La Verdad Obituario", "https://laverdadonline.com/categoria/obituario/"),
    ("Diario Democracia Locales", "https://www.diariodemocracia.com/locales/junin/"),
    ("Diario Democracia Espectáculos", "https://www.diariodemocracia.com/vida/espectaculos/"),
    ("Junín 24", "https://junin24.com/"),
    ("Junín 24 Necrológicas", "https://junin24.com/locales/necrologicas/"),
    ("Junín Digital", "https://www.junindigital.com/"),
    ("Diario Junín", "https://www.diariojunin.com/public/"),
    ("AMA Junín Obituarios", "https://amajunin.com.ar/pages/obituarios.php"),
    ("Semanario de Junín", "https://semanariodejunin.com.ar/"),
    ("Municipio de Junín", "https://www.junin.gob.ar/"),
    ("Qué Gran Plan Junín", "https://quegranplan.com/junin/"),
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
            return json.load(f)
    return {
        "links_enviados": [],
        "resumen_anterior": "",
        "cartelera_semana": "",
        "cartelera_fecha": "",
        "cartelera_texto": "",
    }


def guardar_estado(estado: dict) -> None:
    with open(ESTADO_FILE, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)


def limpiar_html(html: str, base_url: str, max_chars: int = 12000) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "footer"]):
        tag.decompose()

    lineas = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        texto = " ".join(a.get_text(" ", strip=True).split())
        if len(texto) < 12:
            continue
        href = urljoin(base_url, a["href"])
        if href in vistos or not href.startswith("http"):
            continue
        vistos.add(href)
        lineas.append(f"- {texto} | {href}")

    texto_plano = " ".join(soup.get_text(" ", strip=True).split())[:4000]
    bloque = "ENLACES:\n" + "\n".join(lineas[:80]) + "\n\nTEXTO PORTADA:\n" + texto_plano
    return bloque[:max_chars]


def leer_carteleras(browser, client, ahora: datetime) -> str:
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    partes = []

    # 1. Tu Cine (texto)
    try:
        page.goto("https://tucine.com.ar/es-AR", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)
        texto_cine = page.inner_text("body")[:8000]
    except Exception as e:
        texto_cine = f"ERROR leyendo Tu Cine: {e}"

    # 2. Plateanet (captura de afiches)
    img_plateanet = None
    try:
        page.goto("https://www.plateanet.com/search/-/-/-/-/2351/-/-", wait_until="networkidle", timeout=35000)
        page.wait_for_timeout(3000)
        img_plateanet = page.screenshot(full_page=True)
    except Exception as e:
        partes.append(f"ERROR leyendo Plateanet: {e}")

    page.close()

    fecha_txt = f"{DIAS_SEMANA[ahora.weekday()]} {ahora.day} de {MESES[ahora.month - 1]} de {ahora.year}, {ahora.strftime('%H:%M')}"
    prompt_cartelera = f"""
Extraé la cartelera actual de Junín SIN INVENTAR NADA y SIN HORARIOS.
Fecha de lectura: {fecha_txt}.

Texto de Tu Cine (https://tucine.com.ar/es-AR):
{texto_cine}

Si adjunto una captura de Plateanet (https://www.plateanet.com/search/-/-/-/-/2351/-/-), leé los afiches visibles: título, fecha y sala/teatro. Distinguí teatro/stand up de recitales/shows si se nota.
Si algo no se lee con certeza, no lo pongas.

Devolvé exactamente este formato:
Última lectura exitosa: {fecha_txt}
## Cine (Tu Cine)
- [título]
## Teatro y shows en Plateanet
- [título]: [fecha] ([sala]) — [teatro o show]
"""
    contenidos = [prompt_cartelera]
    if img_plateanet:
        contenidos.append(types.Part.from_bytes(data=img_plateanet, mime_type="image/png"))

    resp = client.models.generate_content(model=MODELO, contents=contenidos)
    return resp.text.strip()


def recolectar_fuentes(browser) -> tuple[str, list[str]]:
    page = browser.new_page(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    bloques = []
    fallas = []

    for nombre, url in FUENTES_NOTICIAS:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(2000)
            html = page.content()
            contenido = limpiar_html(html, url)
            bloques.append(f"=== FUENTE: {nombre} ({url}) ===\n{contenido}")
        except Exception as e:
            fallas.append(f"{nombre}: {e}")

    page.close()
    return "\n\n".join(bloques), fallas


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

        datos_fuentes, fallas_fuentes = recolectar_fuentes(browser)
        fallas.extend(fallas_fuentes)
        browser.close()

    # Reglas exactas del miércoles
    es_miercoles = ahora.weekday() == 2
    bloque_miercoles = ""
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
REGLA DE ORO: NUNCA inventes datos, horarios, velatorios, fechas ni links. Usá solo datos confirmados en las fuentes de abajo o en búsqueda web verificada. Si falta un dato (por ejemplo horario de velatorio), no lo inventes.

{bloque_miercoles}

LÍNEA DE EMERGENCIA: incluí UNA sola vez el título exacto `# 🚨 ¿Emergencia? Marcá 911` en esta ubicación exacta:
{pos_911}

ESTRUCTURA OBLIGATORIA EN ESTE ORDEN:
# Noticias: LaVerdad+Democracia+Junin24
(si hoy es miércoles, acá va el cartel y la pregunta)
{fecha_larga}
Fuentes: La Verdad, Democracia, Junín 24, Junín Digital, Diario Junín, Semanario de Junín y AMA Junín
## Necrológicas
(LA MÁS IMPORTANTE. Todos los avisos nuevos de ayer y hoy sin duplicados. Por persona: **Nombre completo**, edad, fecha de fallecimiento; velatorio si figura; sepelio/cremación; casa de duelo; link al aviso más completo. Sin lista de familiares. Si una fuente parece desactualizada, aclaralo al final.)
## Sociales
(Cumpleaños, casamientos, nacimientos, aniversarios, reconocimientos a vecinos publicados ayer u hoy, con link. Si no hay: "Sin novedades hoy.")
## Lo importante del día
(3 a 5 puntos; NO pongas farmacias acá.)
## Ciudad y obras
## Servicios
(Cortes, tránsito, trámites, farmacias de turno con link —las farmacias van SOLO acá—.)
## Policiales y accidentes
(Solo relevante para vecinos; casos crudos en una línea sobria.)
## Deportes locales
(Sarmiento, Ciclista, clubes de Junín.)
## Cultura
(Viñetas cortas, UN link por viñeta, SIN horarios:
- **Cine:** títulos separados con " · ", link https://tucine.com.ar/es-AR
- **Teatro (Teatro San Carlos):** títulos con "(a partir del D/M)", link https://www.plateanet.com/search/-/-/-/-/2351/-/-
- **Recitales y shows (Teatro San Carlos):** artistas con "(D/M)", link Plateanet
- **Recitales y shows, esta semana:** solo nivel zonal o superior en lugares grandes (próximos 7 días)
- Una viñeta por día de los próximos 7 días solo con eventos del municipio, museos (MACA, MUMA) y peñas grandes. Sin boliches, bares chicos ni talleres. Si no hay nada, omitir el día.)
## Agenda
(Actividades o inscripciones no culturales.)
## Política
(Máximo 2 o 3 líneas, solo local.)
## Santoral y efemérides
(1 o 2 líneas: santo del día de hoy y una efeméride confirmada de Junín o Argentina, con link.)
## Para sonreír
(Un chiste corto y sano, apto para una señora mayor, distinto al del resumen anterior.)

REGLAS DE LINKS Y REPETIDOS:
- Cada punto lleva 1 o 2 oraciones propias y al final UN solo link en formato [Nombre del Medio](url). Nunca remitas a otra sección.
- NO repitas notas que ya tengan alguno de estos links enviados recientemente, ni repitas personas ya publicadas ni el chiste anterior:
LINKS YA ENVIADOS: {json.dumps(estado.get("links_enviados", [])[-120:], ensure_ascii=False)}
RESUMEN ANTERIOR (referencia para no repetir necrológicas, sociales ni chiste):
{estado.get("resumen_anterior", "")[:3500]}

DATOS DE CARTELERAS GUARDADOS:
{estado.get("cartelera_texto", "Sin datos de cartelera.")}

CONTENIDO RECOLECTADO HOY DE LAS FUENTES:
{datos_fuentes}
"""

    try:
        resp = client.models.generate_content(
            model=MODELO,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.2,
            ),
        )
        resumen_md = resp.text.strip()
    except Exception as e:
        enviar_mail_error("Error en Gemini API", f"No se pudo generar el resumen de hoy:\n{e}")
        raise

    html = generar_html(resumen_md, fecha_larga)
    with open(HTML_FILE, "w", encoding="utf-8") as f:
        f.write(html)

    # Guardar links nuevos y referencia para mañana
    links_nuevos = re.findall(r"https?://[^\s\)\"'>]+", resumen_md)
    acumulados = list(dict.fromkeys(estado.get("links_enviados", []) + links_nuevos))[-200:]
    estado["links_enviados"] = acumulados
    estado["resumen_anterior"] = resumen_md[:4000]
    guardar_estado(estado)

    # Avisar por mail solo si fallaron varias fuentes críticas
    if len(fallas) >= 3:
        enviar_mail_error(
            "Fallas parciales al leer fuentes",
            "El resumen se publicó, pero fallaron estas fuentes:\n- " + "\n- ".join(fallas),
        )


if __name__ == "__main__":
    main()
