import html
import os
import secrets
import time
from urllib.parse import urlencode

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from analyzer import analyze_workouts, build_diagnostico, build_roast
from storage import (
    add_ignored_exercise,
    delete_session,
    get_ignored_exercises,
    get_session,
    init_db,
    remove_ignored_exercise,
    save_session,
)

load_dotenv()
init_db()

CLIENT_ID = os.environ["HEVY_CLIENT_ID"]
CLIENT_SECRET = os.environ["HEVY_CLIENT_SECRET"]
REDIRECT_URI = os.environ.get("REDIRECT_URI", "http://localhost:8000/auth/callback")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() == "true"

app = FastAPI()

WORKOUTS_CACHE: dict[str, tuple[float, list[dict]]] = {}
CACHE_TTL_SECONDS = 180

TEXTS = {
    "es": {
        "home_desc": "Detecta tus ejercicios estancados o deja que tus propios datos te hagan un roast.",
        "connect": "Conectar con Hevy",
        "privacy": "Solo leemos tu historial en modo lectura. No guardamos tus entrenos, solo tu sesión temporal.",
        "refresh": "↻ Actualizar",
        "logout": "Cerrar sesión",
        "hello": "Hola,",
        "workouts_read": "entrenos leídos",
        "last_leg": "Última pierna:",
        "no_record": "sin registro",
        "days": "días",
        "period": "Periodo:",
        "w4": "4 sem",
        "w8": "8 sem",
        "w12": "12 sem",
        "level": "Dureza:",
        "mild": "Suave",
        "normal": "Normal",
        "brutal": "Sin piedad",
        "diag": "Diagnóstico",
        "roast": "Roast",
        "hide": "Ocultar",
        "copy": "Copiar",
        "copied": "¡Copiado!",
        "err_copy": "Error",
        "weeks_stalled": "semanas estancado",
        "no_stalls": "No se han detectado estancamientos claros en las últimas {weeks} semanas. ¡Buen trabajo!",
        "ignored_title": "Ejercicios ocultos (pulsa para restaurar):",
    },
    "en": {
        "home_desc": "Spot your stalled lifts or let your own workout data roast you.",
        "connect": "Connect with Hevy",
        "privacy": "Read-only access to your history. We don't store your workouts, only your temporary session.",
        "refresh": "↻ Refresh",
        "logout": "Log out",
        "hello": "Hi,",
        "workouts_read": "workouts analyzed",
        "last_leg": "Last leg day:",
        "no_record": "no record",
        "days": "days",
        "period": "Window:",
        "w4": "4 wk",
        "w8": "8 wk",
        "w12": "12 wk",
        "level": "Roast level:",
        "mild": "Mild",
        "normal": "Normal",
        "brutal": "Brutal",
        "diag": "Diagnosis",
        "roast": "Roast",
        "hide": "Hide",
        "copy": "Copy",
        "copied": "Copied!",
        "err_copy": "Error",
        "weeks_stalled": "weeks stalled",
        "no_stalls": "No clear plateaus detected in the last {weeks} weeks. Nice work!",
        "ignored_title": "Hidden exercises (click to restore):",
    },
}


def pick_lang(lang: str | None) -> str:
    return "en" if lang == "en" else "es"


def get_valid_access_token(session_id: str) -> tuple[str, str]:
    session = get_session(session_id)
    if not session:
        raise HTTPException(401, "Sesión no válida")

    if time.time() < session["expires_at"]:
        return session["access_token"], session["username"]

    if not session.get("refresh_token"):
        delete_session(session_id)
        raise HTTPException(401, "Sesión caducada, vuelve a iniciar sesión")

    res = httpx.post(
        "https://hevy.com/api/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": session["refresh_token"],
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
        timeout=15,
    )
    if res.status_code != 200:
        delete_session(session_id)
        raise HTTPException(401, "No se pudo renovar el token, vuelve a entrar")

    token = res.json()
    save_session(
        session_id=session_id,
        username=session["username"],
        access_token=token["access_token"],
        refresh_token=token.get("refresh_token"),
        expires_in=token.get("expires_in", 3600),
    )
    return token["access_token"], session["username"]


def fetch_workouts(username: str, access_token: str, max_pages: int = 8) -> list[dict]:
    cached = WORKOUTS_CACHE.get(username)
    if cached and (time.time() - cached[0]) < CACHE_TTL_SECONDS:
        return cached[1]

    headers = {"Authorization": f"Bearer {access_token}"}
    workouts = []
    for page in range(1, max_pages + 1):
        r = httpx.get(
            "https://api.hevyapp.com/v1/workouts",
            params={"page": page, "pageSize": 10},
            headers=headers,
            timeout=15,
        )
        r.raise_for_status()
        batch = r.json().get("workouts", [])
        if not batch:
            break
        workouts.extend(batch)

    WORKOUTS_CACHE[username] = (time.time(), workouts)
    return workouts


@app.get("/", response_class=HTMLResponse)
def home(request: Request, lang: str = "es"):
    lang = pick_lang(lang)
    t = TEXTS[lang]
    session_id = request.cookies.get("session_id")
    if session_id and get_session(session_id):
        return RedirectResponse(f"/dashboard?lang={lang}")
    return f"""
    <html>
    <head>
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Gains on Pause</title>
      <style>
        body {{ font-family: system-ui, sans-serif; max-width: 680px; margin: 4rem auto; padding: 0 1rem; background: #0f1115; color: #f1f5f9; text-align: center; }}
        .lang-bar {{ display: flex; justify-content: flex-end; gap: 0.35rem; margin-bottom: 2rem; }}
        .lang-bar a {{ color: #94a3b8; text-decoration: none; font-size: 0.85rem; padding: 0.25rem 0.55rem; border-radius: 6px; border: 1px solid #262c38; }}
        .lang-bar a.active {{ color: #f1f5f9; background: #1e293b; border-color: #475569; }}
        a.btn {{ display: inline-block; margin-top: 1.5rem; padding: 0.85rem 1.6rem; background: #3b82f6; color: white; text-decoration: none; border-radius: 10px; font-weight: 600; }}
        .privacy {{ margin-top: 2rem; font-size: 0.82rem; color: #64748b; }}
      </style>
    </head>
    <body>
      <div class="lang-bar">
        <a href="/?lang=es" class="{"active" if lang == "es" else ""}">ES</a>
        <a href="/?lang=en" class="{"active" if lang == "en" else ""}">EN</a>
      </div>
      <h1>Gains on Pause</h1>
      <p>{t['home_desc']}</p>
      <a class="btn" href="/login">{t['connect']}</a>
      <p class="privacy">{t['privacy']}</p>
    </body>
    </html>
    """


@app.get("/login")
def login():
    state = secrets.token_urlsafe(16)
    params = urlencode({
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "state": state,
    })
    response = RedirectResponse(f"https://hevy.com/oauth/authorize?{params}")
    response.set_cookie("state", state, httponly=True, samesite="lax", secure=COOKIE_SECURE, max_age=600)
    return response


@app.get("/auth/callback")
def callback(request: Request, state: str = "", code: str = ""):
    if not code or not state or state != request.cookies.get("state"):
        raise HTTPException(400, "Login cancelado o state no válido")

    token_res = httpx.post(
        "https://hevy.com/api/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "redirect_uri": REDIRECT_URI,
        },
        timeout=15,
    )
    token_res.raise_for_status()
    token = token_res.json()

    session_id = secrets.token_urlsafe(24)
    save_session(
        session_id=session_id,
        username=token.get("username", "atleta"),
        access_token=token["access_token"],
        refresh_token=token.get("refresh_token"),
        expires_in=token.get("expires_in", 3600),
    )

    response = RedirectResponse("/dashboard")
    response.set_cookie(
        "session_id",
        session_id,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE,
        max_age=60 * 60 * 24 * 7,
    )
    response.delete_cookie("state")
    return response


@app.post("/refresh")
def refresh_data(
    request: Request,
    weeks: int = Form(8),
    level: str = Form("normal"),
    tab: str = Form("diag"),
    lang: str = Form("es"),
):
    session_id = request.cookies.get("session_id")
    session = get_session(session_id) if session_id else None
    if not session:
        return RedirectResponse("/", status_code=303)
    WORKOUTS_CACHE.pop(session["username"], None)
    return RedirectResponse(f"/dashboard?weeks={weeks}&level={level}&tab={tab}&lang={pick_lang(lang)}", status_code=303)


@app.post("/ignore")
def ignore_exercise(
    request: Request,
    exercise_title: str = Form(...),
    weeks: int = Form(8),
    level: str = Form("normal"),
    tab: str = Form("diag"),
    lang: str = Form("es"),
):
    session_id = request.cookies.get("session_id")
    session = get_session(session_id) if session_id else None
    if not session:
        return RedirectResponse("/", status_code=303)
    add_ignored_exercise(session["username"], exercise_title)
    return RedirectResponse(f"/dashboard?weeks={weeks}&level={level}&tab={tab}&lang={pick_lang(lang)}", status_code=303)


@app.post("/unignore")
def unignore_exercise(
    request: Request,
    exercise_title: str = Form(...),
    weeks: int = Form(8),
    level: str = Form("normal"),
    tab: str = Form("diag"),
    lang: str = Form("es"),
):
    session_id = request.cookies.get("session_id")
    session = get_session(session_id) if session_id else None
    if not session:
        return RedirectResponse("/", status_code=303)
    remove_ignored_exercise(session["username"], exercise_title)
    return RedirectResponse(f"/dashboard?weeks={weeks}&level={level}&tab={tab}&lang={pick_lang(lang)}", status_code=303)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, weeks: int = 8, level: str = "normal", tab: str = "diag", lang: str = "es"):
    session_id = request.cookies.get("session_id")
    if not session_id:
        return RedirectResponse("/")

    lang = pick_lang(lang)
    t = TEXTS[lang]
    if weeks not in (4, 8, 12):
        weeks = 8
    if level not in ("suave", "normal", "brutal"):
        level = "normal"
    if tab not in ("diag", "roast"):
        tab = "diag"

    try:
        access_token, username = get_valid_access_token(session_id)
    except HTTPException:
        response = RedirectResponse("/")
        response.delete_cookie("session_id")
        return response

    ignored_list = get_ignored_exercises(username)
    workouts = fetch_workouts(username, access_token)
    analysis = analyze_workouts(workouts, weeks_window=weeks, ignored=set(ignored_list))
    diagnostico = build_diagnostico(analysis, lang=lang)
    roasts = build_roast(analysis, level=level, lang=lang)

    diag_html = "".join(
        f"""<div class="card">
              <div class="card-head">
                <h3>{html.escape(d['ejercicio'])}</h3>
                <form method="post" action="/ignore" style="margin:0;">
                  <input type="hidden" name="exercise_title" value="{html.escape(d['ejercicio'])}">
                  <input type="hidden" name="weeks" value="{weeks}">
                  <input type="hidden" name="level" value="{level}">
                  <input type="hidden" name="tab" value="diag">
                  <input type="hidden" name="lang" value="{lang}">
                  <button type="submit" class="ghost-btn">{t['hide']}</button>
                </form>
              </div>
              <p class="meta">{d['semanas_estancado']} {t['weeks_stalled']} · {d['peso_actual_kg']} kg · e1RM {d['e1rm_estimado']} kg</p>
              <p>{html.escape(d['que_probar'])}</p>
            </div>"""
        for d in diagnostico
    ) or f"<div class='card'><p>{t['no_stalls'].format(weeks=weeks)}</p></div>"

    roast_cards = []
    for r in roasts:
        txt_esc = html.escape(r["texto"])
        share_item_esc = html.escape(f"{r['texto']} — Gains on Pause")
        ignore_btn = ""
        if r["ejercicio"]:
            ex_esc = html.escape(r["ejercicio"])
            ignore_btn = f"""
              <form method="post" action="/ignore" style="margin:0;">
                <input type="hidden" name="exercise_title" value="{ex_esc}">
                <input type="hidden" name="weeks" value="{weeks}">
                <input type="hidden" name="level" value="{level}">
                <input type="hidden" name="tab" value="roast">
                <input type="hidden" name="lang" value="{lang}">
                <button type="submit" class="ghost-btn">{t['hide']}</button>
              </form>
            """
        roast_cards.append(
            f"""<div class="card roast">
                  <div class="card-head">
                    <p style="margin:0;">{txt_esc}</p>
                    <div class="card-actions">
                      <button type="button" class="ghost-btn copy-btn" data-text="{share_item_esc}" onclick="copyOne(this)">{t['copy']}</button>
                      {ignore_btn}
                    </div>
                  </div>
                </div>"""
        )
    roast_html = "".join(roast_cards)

    ignored_html = ""
    if ignored_list:
        chips = "".join(
            f"""<form method="post" action="/unignore" class="chip-form">
                  <input type="hidden" name="exercise_title" value="{html.escape(name)}">
                  <input type="hidden" name="weeks" value="{weeks}">
                  <input type="hidden" name="level" value="{level}">
                  <input type="hidden" name="tab" value="{tab}">
                  <input type="hidden" name="lang" value="{lang}">
                  <button type="submit" class="chip">{html.escape(name)} ×</button>
                </form>"""
            for name in ignored_list
        )
        ignored_html = f"""
        <div class="ignored-box">
          <p class="meta">{t['ignored_title']}</p>
          <div class="chips">{chips}</div>
        </div>
        """

    legs = analysis["dias_sin_pierna"]
    legs_text = f"{legs} {t['days']}" if legs is not None else t["no_record"]
    diag_active = "active" if tab == "diag" else ""
    roast_active = "active" if tab == "roast" else ""
    diag_hidden = "" if tab == "diag" else "hidden"
    roast_hidden = "" if tab == "roast" else "hidden"

    return f"""
    <html>
    <head>
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Gains on Pause — {html.escape(username)}</title>
      <style>
        body {{ font-family: system-ui, sans-serif; max-width: 740px; margin: 2.5rem auto; padding: 0 1rem 3rem; background: #0f1115; color: #f1f5f9; }}
        .top {{ display: flex; justify-content: space-between; align-items: center; gap: 1rem; }}
        .top-actions {{ display: flex; align-items: center; gap: 0.6rem; }}
        .meta {{ color: #94a3b8; font-size: 0.9rem; }}
        .controls {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 0.75rem; margin: 1.2rem 0; background: #181c24; border: 1px solid #262c38; border-radius: 10px; padding: 0.65rem 0.9rem; }}
        .control-group {{ display: flex; align-items: center; gap: 0.45rem; }}
        .control-label {{ font-size: 0.8rem; color: #94a3b8; margin-right: 0.15rem; }}
        .seg {{ display: inline-flex; background: #0f1115; border: 1px solid #334155; border-radius: 8px; padding: 2px; gap: 2px; }}
        .seg button {{ border: none; background: transparent; color: #cbd5e1; padding: 0.35rem 0.65rem; border-radius: 6px; font-size: 0.85rem; font-weight: 600; cursor: pointer; }}
        .seg button:hover {{ color: #f1f5f9; }}
        .seg button.active {{ background: #3b82f6; color: #ffffff; }}
        .seg.level button.active {{ background: #f97316; }}
        .tabs {{ display: flex; gap: 0.75rem; margin: 1.2rem 0; align-items: center; }}
        .tabs button {{ padding: 0.65rem 1.2rem; border: none; border-radius: 8px; cursor: pointer; font-weight: 600; background: #1e293b; color: #cbd5e1; }}
        .tabs button.active {{ background: #3b82f6; color: white; }}
        .card {{ background: #181c24; border: 1px solid #262c38; border-radius: 12px; padding: 1rem 1.2rem; margin-bottom: 0.9rem; }}
        .card-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; }}
        .card-actions {{ display: flex; gap: 0.4rem; flex-shrink: 0; }}
        .card h3 {{ margin: 0 0 0.35rem; }}
        .card p {{ margin: 0.35rem 0; line-height: 1.5; }}
        .roast {{ border-left: 4px solid #f97316; }}
        .ghost-btn {{ background: transparent; color: #94a3b8; border: 1px solid #334155; border-radius: 6px; padding: 0.25rem 0.55rem; font-size: 0.8rem; cursor: pointer; white-space: nowrap; }}
        .ghost-btn:hover {{ color: #f1f5f9; border-color: #64748b; }}
        .copy-btn {{ color: #fdba74; border-color: #7c2d12; }}
        .copy-btn:hover {{ color: #ffffff; border-color: #f97316; }}
        .ignored-box {{ margin-top: 2rem; padding-top: 1rem; border-top: 1px solid #262c38; }}
        .chips {{ display: flex; flex-wrap: wrap; gap: 0.5rem; margin-top: 0.5rem; }}
        .chip-form {{ margin: 0; }}
        .chip {{ background: #1e293b; color: #cbd5e1; border: 1px solid #334155; border-radius: 999px; padding: 0.3rem 0.75rem; font-size: 0.82rem; cursor: pointer; }}
        .hidden {{ display: none; }}
        a {{ color: #60a5fa; text-decoration: none; font-size: 0.85rem; }}
        * {{ box-sizing: border-box; }}
        @media (max-width: 600px) {{
            body {{ margin: 1.25rem auto; padding: 0 0.85rem 2.5rem; }}
            .top {{ flex-direction: column; align-items: flex-start; gap: 0.6rem; }}
            .top h1 {{ margin: 0; font-size: 1.6rem; }}
            .top-actions {{ flex-wrap: wrap; width: 100%; justify-content: flex-start; }}
            .controls {{ flex-direction: column; align-items: flex-start; }}
            .card {{ padding: 0.9rem 1rem; }}
            .card-head {{ flex-direction: column; gap: 0.5rem; }}
            .card-actions {{ width: 100%; justify-content: flex-end; }}
        }}

      </style>
    </head>
    <body>
      <div class="top">
        <h1>Gains on Pause</h1>
        <div class="top-actions">
          <div class="seg">
            <button type="button" class="{"active" if lang == "es" else ""}" onclick="setFilter({weeks}, '{level}', 'es')">ES</button>
            <button type="button" class="{"active" if lang == "en" else ""}" onclick="setFilter({weeks}, '{level}', 'en')">EN</button>
          </div>
          <form method="post" action="/refresh" style="margin:0;">
            <input type="hidden" name="weeks" value="{weeks}">
            <input type="hidden" name="level" value="{level}">
            <input type="hidden" name="tab" id="refresh-tab-input" value="{tab}">
            <input type="hidden" name="lang" value="{lang}">
            <button type="submit" class="ghost-btn">{t['refresh']}</button>
          </form>
          <a href="/logout">{t['logout']}</a>
        </div>
      </div>
      <p class="meta">{t['hello']} <strong>{html.escape(username)}</strong> · {len(workouts)} {t['workouts_read']} · {t['last_leg']} {legs_text}</p>

      <div class="controls">
        <div class="control-group">
          <span class="control-label">{t['period']}</span>
          <div class="seg">
            <button type="button" class="{"active" if weeks == 4 else ""}" onclick="setFilter(4, '{level}', '{lang}')">{t['w4']}</button>
            <button type="button" class="{"active" if weeks == 8 else ""}" onclick="setFilter(8, '{level}', '{lang}')">{t['w8']}</button>
            <button type="button" class="{"active" if weeks == 12 else ""}" onclick="setFilter(12, '{level}', '{lang}')">{t['w12']}</button>
          </div>
        </div>

        <div class="control-group {roast_hidden}" id="level-group">
          <span class="control-label">{t['level']}</span>
          <div class="seg level">
            <button type="button" class="{"active" if level == "suave" else ""}" onclick="setFilter({weeks}, 'suave', '{lang}')">{t['mild']}</button>
            <button type="button" class="{"active" if level == "normal" else ""}" onclick="setFilter({weeks}, 'normal', '{lang}')">{t['normal']}</button>
            <button type="button" class="{"active" if level == "brutal" else ""}" onclick="setFilter({weeks}, 'brutal', '{lang}')">{t['brutal']}</button>
          </div>
        </div>
      </div>

      <div class="tabs">
        <button id="btn-diag" class="{diag_active}" onclick="showTab('diag')">{t['diag']}</button>
        <button id="btn-roast" class="{roast_active}" onclick="showTab('roast')">{t['roast']}</button>
      </div>

      <div id="tab-diag" class="{diag_hidden}">{diag_html}</div>
      <div id="tab-roast" class="{roast_hidden}">{roast_html}</div>

      {ignored_html}

      <script>
        let currentTab = '{tab}';
        const COPY_LABEL = '{t['copy']}';
        const COPIED_LABEL = '{t['copied']}';
        const ERR_LABEL = '{t['err_copy']}';

        function showTab(tab) {{
          currentTab = tab;
          document.getElementById('tab-diag').classList.toggle('hidden', tab !== 'diag');
          document.getElementById('tab-roast').classList.toggle('hidden', tab !== 'roast');
          document.getElementById('btn-diag').classList.toggle('active', tab === 'diag');
          document.getElementById('btn-roast').classList.toggle('active', tab === 'roast');
          document.getElementById('level-group').classList.toggle('hidden', tab !== 'roast');
          document.getElementById('refresh-tab-input').value = tab;
        }}

        function setFilter(weeks, level, lang) {{
          window.location.href = `/dashboard?weeks=${{weeks}}&level=${{level}}&tab=${{currentTab}}&lang=${{lang}}`;
        }}

        async function copyOne(btn) {{
          const text = btn.dataset.text;
          try {{
            if (navigator.share) {{
              await navigator.share({{ title: 'Gains on Pause', text }});
            }} else {{
              await navigator.clipboard.writeText(text);
              btn.textContent = COPIED_LABEL;
              setTimeout(() => btn.textContent = COPY_LABEL, 1500);
            }}
          }} catch (e) {{
            btn.textContent = ERR_LABEL;
            setTimeout(() => btn.textContent = COPY_LABEL, 1500);
          }}
        }}
      </script>
    </body>
    </html>
    """
@app.get("/privacy", response_class=HTMLResponse)
def privacy():
    return """
    <html>
    <head>
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Privacy Policy — Gains on Pause</title>
      <style>
        body { font-family: system-ui, sans-serif; max-width: 680px; margin: 2.5rem auto; padding: 0 1rem 3rem; background: #0f1115; color: #f1f5f9; line-height: 1.6; }
        h1, h2 { margin-top: 1.5rem; }
        p, li { color: #cbd5e1; }
        a { color: #60a5fa; text-decoration: none; }
      </style>
    </head>
    <body>
      <h1>Privacy Policy — Gains on Pause</h1>
      <p><em>Last updated: December 2026</em></p>

      <h2>What data we access</h2>
      <p>Gains on Pause connects to your Hevy account using read-only OAuth 2.0. It reads your <strong>username</strong> and your recent <strong>workouts</strong> (dates, exercise titles, and set weights/reps) strictly to detect stalled lifts, abandoned exercises, and generate optional roasts. We never create, edit, or delete data in your Hevy account.</p>

      <h2>What we store</h2>
      <ul>
        <li><strong>Workout history:</strong> Processed in memory only (cached for up to 3 minutes so filter changes feel instant). Workouts are never written to disk or a database.</li>
        <li><strong>Session tokens:</strong> Your username and temporary OAuth tokens (access and refresh tokens) are stored in SQLite solely to keep you logged in.</li>
        <li><strong>Hidden exercises:</strong> If you click "Hide" on an exercise, its title is stored alongside your username so it stays hidden on future visits.</li>
      </ul>

      <h2>Cookies</h2>
      <p>We use only essential HTTP-only cookies to verify the OAuth login flow (<code>state</code>) and maintain your session (<code>session_id</code>). We do not use tracking, analytics, or advertising cookies.</p>

      <h2>Third-party sharing</h2>
      <p>We do not sell, rent, or share your data with any third parties.</p>

      <h2>Deleting your data</h2>
      <p>Clicking <strong>Log out</strong> deletes your active session tokens immediately. You can also revoke access at any time from your Hevy account settings.</p>

      <p style="margin-top: 2rem;"><a href="/">← Back to Gains on Pause</a></p>
    </body>
    </html>
    """

@app.get("/logout")
def logout(request: Request):
    session_id = request.cookies.get("session_id")
    if session_id:
        delete_session(session_id)
    response = RedirectResponse("/")
    response.delete_cookie("session_id")
    return response
