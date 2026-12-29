"""Vigilancia de ETV · Secretaría de Salud del Guaviare (PNEET).

Aplicación Streamlit: mapas y análisis de malaria, dengue, leishmaniasis, chikunguña y zika (SIVIGILA),
ovitrampas y encuesta larvaria (Epicollect5). La persona encargada carga los archivos con una clave.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
from pathlib import Path

import folium
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from folium.plugins import HeatMap
import streamlit.components.v1 as components

from etv import core as C
from etv import mapas as M
from etv.store import RAIZ, Almacen

st.set_page_config(page_title='Vigilancia ETV · Guaviare', page_icon='🦟', layout='wide', initial_sidebar_state='collapsed')
BASE = Path(__file__).parent


# =============================================================== estilo y encabezado
def _b64(p):
    return base64.b64encode((BASE / p).read_bytes()).decode()


st.markdown(f"""
<style>
  .block-container {{padding-top: 3.6rem; max-width: 1400px;}}
  .enc {{display:flex;align-items:center;gap:14px;padding:6px 0 10px;border-bottom:4px solid {M.AZUL};margin-bottom:10px;flex-wrap:wrap}}
  .enc img {{height:52px}} .enc .sep {{width:1px;height:44px;background:#c9d3de}}
  .enc h1 {{font-size:1.45rem;margin:0;color:{M.AZUL};font-weight:700;line-height:1.2}}
  .enc p {{margin:0;color:{M.GRIS};font-size:.9rem}}
  .kpi {{background:#f4f7fb;border-left:5px solid var(--c,{M.AZUL});border-radius:6px;padding:10px 12px;height:100%}}
  .kpi .v {{font-size:1.6rem;font-weight:700;color:var(--c,{M.AZUL});line-height:1.1}}
  .kpi .l {{font-size:.82rem;color:{M.GRIS}}} .kpi .d {{font-size:.8rem;margin-top:2px}}
  .up {{color:#b23a48}} .down {{color:#2f7d4f}}
  .nota {{color:{M.GRIS};font-size:.82rem}}
  div[data-testid="stMetricValue"] {{color:{M.AZUL}}}
  h3 {{color:{M.AZUL}}}
</style>
<div class="enc">
  <img src="data:image/png;base64,{_b64('assets/logo_gobernacion.png')}" alt="Gobernación del Guaviare">
  <span class="sep"></span>
  <img src="data:image/png;base64,{_b64('assets/logo_salud.png')}" alt="Secretaría de Salud del Guaviare">
  <div><h1>Vigilancia de enfermedades transmitidas por vectores</h1>
  <p>Secretaría de Salud del Guaviare · Programa ETV (PNEET) · SIVIGILA, ovitrampas y encuesta larvaria</p></div>
</div>""", unsafe_allow_html=True)


def kpi(col, valor, etiqueta, color=M.AZUL, detalle=''):
    col.markdown(f'<div class="kpi" style="--c:{color}"><div class="v">{valor}</div><div class="l">{etiqueta}</div>'
                 f'{"<div class=d>" + detalle + "</div>" if detalle else ""}</div>', unsafe_allow_html=True)


def ver_mapa(m, alto=560, clave=None):
    folium.LayerControl(collapsed=True).add_to(m)
    m.get_root().height = f'{alto}px'
    html = m.get_root().render()
    if hasattr(st, 'iframe'):  # Streamlit reciente
        st.iframe(html, height=alto + 4)
    else:
        components.html(html, height=alto + 4)


def grafico(fig, nombre):
    st.plotly_chart(fig, width='stretch', config=M.cfg_png(nombre))


def secreto(*claves, defecto=None):
    try:
        v = st.secrets
        for c in claves:
            v = v[c]
        return v
    except Exception:
        return defecto


# =============================================================== acceso de consulta (opcional)
CLAVE_CONSULTA = secreto('CLAVE_CONSULTA')
if CLAVE_CONSULTA and not st.session_state.get('consulta_ok'):
    st.info('Esta aplicación requiere clave de consulta.')
    c = st.text_input('Clave de consulta', type='password')
    if c and hmac.compare_digest(c, str(CLAVE_CONSULTA)):
        st.session_state.consulta_ok = True
        st.rerun()
    elif c:
        st.error('Clave incorrecta.')
    st.stop()


# =============================================================== datos
almacen = Almacen(secreto('github', defecto=None))


@st.cache_data(show_spinner=False)
def geo_ref():
    return (json.loads((RAIZ / 'geo.json').read_text(encoding='utf-8')),
            json.loads((RAIZ / 'ref.json').read_text(encoding='utf-8')))


def _firma_capas():
    """Nombre, tamaño y fecha de los archivos de datos/capas: si cambian (por un cargue nuevo a GitHub), se borra la caché."""
    try:
        return tuple((p.name, p.stat().st_size, int(p.stat().st_mtime)) for p in sorted((RAIZ / 'capas').glob('*')))
    except Exception:
        return ()


@st.cache_resource
def _firma_guardada():
    return {'f': None}


_fg, _fc = _firma_guardada(), _firma_capas()
if _fg['f'] is not None and _fg['f'] != _fc:
    st.cache_data.clear()
_fg['f'] = _fc

GEO, REF = geo_ref()


@st.cache_data(show_spinner=False)
def capas_gdb():
    """Capas de la GDB PNEET (barrios, sectores, manzanas, IPM, resguardos, drenajes) convertidas a GeoJSON."""
    out = {}
    for p in sorted((RAIZ / 'capas').glob('*.geojson')):
        if p.stem != 'predios':
            out[p.stem] = json.loads(p.read_text(encoding='utf-8'))
    cen = RAIZ / 'capas' / 'manzanas_centroides.json'
    return out, (json.loads(cen.read_text()) if cen.exists() else None)


@st.cache_data(show_spinner='Cargando predios…')
def predios_por_vereda():
    p = RAIZ / 'capas' / 'predios.geojson'
    if not p.exists():
        return {}
    out = {}
    for f in json.loads(p.read_text(encoding='utf-8'))['features']:
        out.setdefault(f['properties'].get('ver') or '', []).append(f)
    return out


_capas, _centroides = capas_gdb()
REF = {**REF, **_capas}
def _ampliar_barrios(geo, capas, centroides):
    """Agrega a GEO['barrios'] los barrios de El Retorno y Calamar (id 'B:MUNICIPIO|NOMBRE'), con población 2026 por manzanas DANE."""
    feats = [dict(f, properties={**f['properties'], 'mun': f['properties'].get('mun') or 'San José del Guaviare'}) for f in geo['barrios']['features']]
    nuevos = [f for f in capas.get('barrios', {}).get('features', []) if f['properties']['mun'] != 'San José del Guaviare']
    if not nuevos:
        return geo
    tmp = C.Lugares({**geo, 'barrios': {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'geometry': f['geometry'], 'properties': {'id': i, 'nombre': '', 'mun': 'x'}} for i, f in enumerate(nuevos)]}})
    pob = {}
    for la, lo, pp in (centroides or []):
        i = tmp.barrio_en(la, lo)
        if i is not None:
            pob[i] = pob.get(i, 0) + pp
    for i, f in enumerate(nuevos):
        p = f['properties']
        feats.append({'type': 'Feature', 'geometry': f['geometry'],
                      'properties': {'id': f"B:{C.norm(p['mun'])}|{C.norm(p['barrio'])}", 'nombre': p['barrio'], 'mun': p['mun'],
                                     'pob': round(p['pob']) if p.get('pob') else round(pob.get(i, 0))}})
    return {**geo, 'barrios': {'type': 'FeatureCollection', 'features': feats}}


@st.cache_data(show_spinner=False)
def geo_completo():
    g, _ = geo_ref()
    capas, cen = capas_gdb()
    if cen:
        g = {**g, 'manzanas': cen}
    g = _ampliar_barrios(g, capas, cen)
    # veredas o resguardos con el municipio escrito como código: se asigna el municipio que contiene su centro
    tmp = C.Lugares(g)
    noms = {m_['nombre'] for m_ in C.MUNS}
    feats = []
    for f in g['veredas']['features']:
        p = f['properties']
        if p.get('mun') not in noms:
            la, lo = tmp.centros().get(p['id'], (None, None))
            mu = tmp.punto(la, lo)[0] if la is not None else ''
            f = {**f, 'properties': {**p, 'mun': mu or p.get('mun')}}
        feats.append(f)
    return {**g, 'veredas': {**g['veredas'], 'features': feats}}


GEO = geo_completo()
POB_VER = {}
for _f in REF.get('veredas', {}).get('features', []):
    _p = _f['properties']
    if _p.get('id'):
        POB_VER[_p['id']] = POB_VER.get(_p['id'], 0) + (_p.get('pob') or 0)


@st.cache_resource(show_spinner=False)
def lugares(alias_json: str):
    lug = C.Lugares(GEO, json.loads(alias_json))
    lug.ref = REF
    return lug


@st.cache_data(show_spinner='Cargando datos…')
def datos(version: str, alias_json: str):
    lug = lugares(alias_json)
    casos = Almacen.leer('casos')
    if len(casos):
        casos['u'] = casos['u'].map(lug.resolver)
        cab = (casos.u.str.startswith('C:') | casos.u.str.contains(r'^V:[^|]*\|ZU ', regex=True)) & casos.lat.notna() & casos.lon.notna()
        if cab.any():  # casos de cabecera o zona urbana con coordenadas: se asignan al barrio que las contiene
            nu = [lug.barrio_en(la, lo) for la, lo in zip(casos.loc[cab, 'lat'], casos.loc[cab, 'lon'])]
            casos.loc[cab, 'u'] = [n or u for n, u in zip(nu, casos.loc[cab, 'u'])]
        um = {u: lug.mun_de_unidad(u) for u in casos['u'].unique()}
        casos['mun'] = casos['u'].map(um)
        for c in ('anio', 'sem'):
            casos[c] = casos[c].astype(int)
    ovi = Almacen.leer('ovi')
    if len(ovi):
        ovi['pos'] = ovi['pos'].fillna(0).astype(int)
        ovi['fecha'] = ovi['fecha'].fillna('').astype(str)
    larv = Almacen.leer('larv')
    if len(larv):
        larv = larv.fillna({'mun': '', 'zona': '', 'lugar': '', 'fecha': ''})
        combos = {k: lug.unidad_lugar(*k) for k in set(zip(larv['mun'], larv['lugar'], larv['zona']))}
        larv['u'] = [combos[k] for k in zip(larv['mun'], larv['lugar'], larv['zona'])]
        larv['mun_n'] = [(C.mun_de(mm) or {}).get('nombre') or (lug.unidades.get(u) or {}).get('mun', '') for mm, u in zip(larv['mun'], larv['u'])]
    feb = Almacen.leer('feb')
    if len(feb):
        feb = feb.fillna({'mun': '', 'lugar': '', 'ini': ''})
        feb['u'] = [lug.unidad_lugar(mm, l, '') for mm, l in zip(feb['mun'], feb['lugar'])]
        feb['mun_n'] = [(C.mun_de(mm) or {}).get('nombre') or (lug.unidades.get(u) or {}).get('mun', '') for mm, u in zip(feb['mun'], feb['u'])]
    ago = Almacen.leer('ago')
    if len(ago):
        ago = ago.fillna({'fecha': '', 'mun': '', 'barrio': '', 'codigo': '', 'visita': '', 'uso': ''})
    return casos, ovi, larv, feb, ago


ALIAS = Almacen.leer_json('alias.json', {})
ALIAS_JSON = json.dumps(ALIAS, sort_keys=True)
LUG = lugares(ALIAS_JSON)
CASOS, OVI, LARV, FEB, AGO = datos(Almacen.version(), ALIAS_JSON)


def anios_ev(ev):
    return sorted(CASOS.loc[CASOS.ev == ev, 'anio'].unique().tolist()) if len(CASOS) else []


def filtro_casos(clave, eventos=None, permitir_todos=True, con_mun=True):
    """Fila de filtros común. Devuelve (ev, anio|None, s1, s2, mun|None)."""
    evs = eventos or [e for e in C.EV if (CASOS.ev == e).any()] or list(C.EV)
    c = st.columns([1.2, 1, 1.6, 1.3] if con_mun else [1.2, 1, 1.6])
    ev = c[0].selectbox('Evento', evs, format_func=lambda e: C.EV.get(e, {'nombre': e})['nombre'], key=clave + 'ev')
    an = anios_ev(ev)
    opciones = (['Todos'] if permitir_todos else []) + [str(a) for a in reversed(an)]
    anio = c[1].selectbox('Año', opciones, index=1 if permitir_todos and len(opciones) > 1 else 0, key=clave + 'an')
    s1, s2 = c[2].slider('Semanas epidemiológicas', 1, 53, (1, 53), key=clave + 'se')
    mun = None
    if con_mun:
        mun = c[3].selectbox('Municipio', ['Todos'] + [m['nombre'] for m in C.MUNS], key=clave + 'mu')
        mun = None if mun == 'Todos' else mun
    return ev, (None if anio == 'Todos' else int(anio)), s1, s2, mun


def cortes_cuantil(vals, n=5):
    vals = sorted(v for v in vals if v > 0)
    if not vals:
        return []
    q = lambda p: vals[min(len(vals) - 1, int(p * len(vals)))]
    ct = []
    for p in [(i + 1) / n for i in range(n - 1)] + [1]:
        v = q(p) if p < 1 else vals[-1]
        if not ct or v > ct[-1]:
            ct.append(v)
    return ct


def rampa(color, i, n):
    return C.mezclar('#ffffff', color, [0.22, 0.42, 0.62, 0.82, 1][min(4, round(i * 4 / max(1, n - 1)))])


# =============================================================== 1. TABLERO DE CASOS
def pagina_tablero():
    if not len(CASOS):
        st.warning('Todavía no hay casos cargados.')
        return
    ev, anio, s1, s2, mun = filtro_casos('t')
    info = C.EV[ev]
    todos = CASOS[CASOS.ev == ev]
    sel = todos[(todos['sem'].between(s1, s2)) & ((todos.anio == anio) if anio else True) & ((todos.mun == mun) if mun else True)]
    conteo = sel.groupby('u').size().to_dict()

    # KPIs
    k = st.columns(4)
    comp = ''
    if anio:
        ant = todos[(todos.anio == anio - 1) & todos['sem'].between(s1, s2) & ((todos.mun == mun) if mun else True)]
        if len(ant):
            d = (len(sel) - len(ant)) / len(ant) * 100
            comp = f'<span class="{"up" if d > 0 else "down"}">{"▲" if d > 0 else "▼"} {abs(d):.0f} % frente a {anio - 1} ({C.fmt(len(ant))})</span>'
        else:
            comp = f'<span class="nota">Sin datos de {anio - 1} para comparar</span>'
    kpi(k[0], C.fmt(len(sel)), f'Casos de {info["nombre"].lower()} {("en " + str(anio)) if anio else "(todos los años)"} · SE {s1}–{s2}', info['color'], comp)
    kpi(k[1], C.fmt(sum(1 for u in conteo if u[:1] in 'VB')), 'Veredas y barrios con al menos un caso')
    hv = sel[sel.hosp.isin([0, 1])]
    muertes = int((sel.cond == 'M').sum())
    kpi(k[2], f'{hv.hosp.mean() * 100:.0f} %' if len(hv) else 's/d', 'Hospitalizados', M.AZUL,
        f'<span class="{"up" if muertes else "nota"}">{C.fmt(muertes) + " fallecidos" if muertes else "Sin fallecidos registrados"}</span>')
    sin_u = int(sel.u.str.startswith('X:').sum())
    kpi(k[3], C.fmt(sin_u), 'Casos sin ubicar en el mapa', '#d26a1c' if sin_u else '#2f7d4f',
        'Asígnelos en <b>Cargar datos → Sin ubicar</b>' if sin_u else '')

    # mapa
    st.markdown(f'### {info["nombre"]}: casos por vereda y barrio')
    ct = cortes_cuantil([v for u, v in conteo.items() if u[:1] in 'VB'])

    def clase(n):
        if not n:
            return -1
        for i, c in enumerate(ct):
            if n <= c:
                return i
        return len(ct) - 1

    color = lambda v: '#f4f7fb' if not v else rampa(info['color'], clase(v), len(ct))
    m = M.mapa_base()
    def tt(p, v):
        u = LUG.unidades.get(p['id'], {})
        pob = POB_VER.get(p['id'])
        extra = (f"<br>Población SISBEN 2020: {C.fmt(pob)}" + (f" · <b>{C.fmt((v or 0) / pob * 1000, 1)} por 1.000 hab.</b>" if pob else '')) if pob is not None else ''
        return f"<b>{p['nombre']}</b><br>{u.get('tipo', '')} · {u.get('mun', '')}<br>Casos: <b>{v or 0}</b>{extra}"
    filtro_mun = (lambda p: (LUG.unidades.get(p['id'], {}).get('mun') == mun)) if mun else (lambda p: True)
    M.coropleta(m, GEO['veredas'], lambda p: conteo.get(p['id']) if filtro_mun(p) else None, color, tt, 'Veredas')
    M.coropleta(m, GEO['barrios'], lambda p: conteo.get(p['id']) if filtro_mun(p) else None, color, tt, 'Barrios (cabeceras municipales)')
    M.capas_ref(m, GEO, REF, encendidas=('muni',), excluir=('ver', 'bar', 'cab'))
    gcab = folium.FeatureGroup(name='Cabeceras (casos sin barrio)')
    for uid, u in LUG.unidades.items():
        if 'll' not in u:
            continue
        n = conteo.get(uid, 0)
        folium.CircleMarker(u['ll'], radius=min(6 + math.sqrt(n) * 1.6, 22) if n else 4, color='#102a43', weight=1.2, fill=True,
                            fill_color=info['color'] if n else '#eef2f7', fill_opacity=.9,
                            tooltip=f"<b>{u['nombre']}</b><br>{C.fmt(n)} casos sin vereda o barrio").add_to(gcab)
    gcab.add_to(m)
    prev, pol = 0, []
    for i, c in enumerate(ct):
        pol.append((rampa(info['color'], i, len(ct)), f'{prev + 1}–{c}' if c > prev + 1 else f'{c}'))
        prev = c
    pol.append(('#f4f7fb', 'Sin casos'))
    M.leyenda(m, f'{info["nombre"]} (casos)', puntos=[(info['color'], 'Cabecera (casos sin barrio)')],
              lineas=[(M.AZUL, 'Límite municipal')], poligonos=pol)
    if mun:
        pts = [u['ll'] for u in LUG.unidades.values() if u.get('mun') == mun and 'll' in u]
        mm = next(f for f in GEO['municipios']['features'] if f['properties']['mun'] == mun)
        m.fit_bounds(M.limites({'features': [mm]}))
    else:
        m.fit_bounds(M.limites(GEO['municipios']))
    ver_mapa(m, 600, 'mapa_tablero')
    cab = int(sel.u.str.startswith('C:').sum())
    st.markdown(f'<p class="nota">{C.fmt(sin_u) + " casos sin ubicar no aparecen en el mapa. " if sin_u else ""}'
                f'{C.fmt(cab) + " casos están en la cabecera municipal sin barrio. " if cab else ""}'
                f'{"La base inicial de malaria no trae registros de 2025." if ev == "malaria" else ""}</p>', unsafe_allow_html=True)

    # series
    c1, c2 = st.columns([1.6, 1])
    with c1:
        sems = list(range(s1, s2 + 1))
        base_m = todos[todos.mun == mun] if mun else todos
        fig = go.Figure()
        if not anio:
            ans = anios_ev(ev)
            for i, a in enumerate(ans):
                y = base_m[base_m.anio == a].groupby('sem').size().reindex(sems, fill_value=0)
                fig.add_trace(go.Scatter(x=sems, y=y, name=str(a), mode='lines', line=dict(width=1.6, shape='spline',
                                         color=C.mezclar('#ffffff', info['color'], .25 + .75 * (i + 1) / len(ans)))))
            nota = 'Elija un año para ver el canal endémico.'
            titulo = 'Casos por semana, cada año'
        else:
            act = base_m[base_m.anio == anio].groupby('sem').size().reindex(sems, fill_value=0)
            tot = todos.groupby('anio').size()
            ant = [a for a in anios_ev(ev) if a < anio]
            med = sorted(tot.get(a, 0) for a in ant)[len(ant) // 2] if ant else 0
            prev_ = [a for a in ant if tot.get(a, 0) >= med * .2]
            fig.add_trace(go.Bar(x=sems, y=act, name=str(anio), marker_color=info['color']))
            if len(prev_) >= 3:
                mat = np.array([base_m[base_m.anio == a].groupby('sem').size().reindex(sems, fill_value=0).values for a in prev_])
                for q, n, col in [(.75, 'Q3 (zona de alerta)', '#b23a48'), (.5, 'Mediana (seguridad)', '#d26a1c'), (.25, 'Q1 (éxito)', '#2f7d4f')]:
                    fig.add_trace(go.Scatter(x=sems, y=np.quantile(mat, q, axis=0), name=n, mode='lines', line=dict(color=col, width=1.6, shape='spline')))
                fuera = [a for a in ant if a not in prev_]
                nota = f'Canal endémico por cuartiles de {", ".join(map(str, prev_))}' + (f' (se excluye {", ".join(map(str, fuera))} por registro incompleto).' if fuera else '.')
            else:
                nota = 'No hay suficientes años anteriores (mínimo 3) para el canal endémico.'
            titulo = f'Casos por semana epidemiológica, {anio}'
        grafico(M.estilo_fig(fig, titulo, 360), f'semanas_{ev}_{anio or "todos"}')
        st.markdown(f'<p class="nota">{nota}</p>', unsafe_allow_html=True)
    with c2:
        an = anios_ev(ev)
        ya = todos[todos['sem'].between(s1, s2) & ((todos.mun == mun) if mun else True)].groupby('anio').size().reindex(an, fill_value=0)
        fig = go.Figure(go.Bar(x=[str(a) for a in an], y=ya.values, text=ya.values, textposition='outside',
                               marker_color=[info['color'] if a == anio else C.mezclar('#ffffff', info['color'], .5) for a in an]))
        grafico(M.estilo_fig(fig, f'Casos por año (SE {s1}–{s2})', 360), f'anios_{ev}')

    c1, c2, c3 = st.columns(3)
    with c1:
        mm_ = sel[sel.sexo == 'M'].groupby('edad').size().reindex(C.EDADES, fill_value=0)
        ff_ = sel[sel.sexo == 'F'].groupby('edad').size().reindex(C.EDADES, fill_value=0)
        fig = go.Figure([go.Bar(y=C.EDADES, x=-mm_.values, name='Hombres', orientation='h', marker_color='#5b6b7c',
                                customdata=mm_.values, hovertemplate='%{y}: %{customdata} hombres<extra></extra>'),
                         go.Bar(y=C.EDADES, x=ff_.values, name='Mujeres', orientation='h', marker_color=info['color'],
                                hovertemplate='%{y}: %{x} mujeres<extra></extra>')])
        fig.update_layout(barmode='relative')
        mx = max(1, mm_.max(), ff_.max())
        fig.update_xaxes(tickvals=[-mx, -mx / 2, 0, mx / 2, mx], ticktext=[C.fmt(mx), C.fmt(mx / 2), '0', C.fmt(mx / 2), C.fmt(mx)])
        grafico(M.estilo_fig(fig, 'Pirámide por grupo de edad y sexo', 330), f'piramide_{ev}')
    with c2:
        d = sel.det.fillna('Sin dato').value_counts()
        fig = go.Figure(go.Bar(y=d.index[::-1], x=d.values[::-1], orientation='h', text=d.values[::-1], textposition='outside',
                               marker_color=[C.mezclar('#ffffff', info['color'], max(.35, 1 - i * .15)) for i in range(len(d))][::-1]))
        grafico(M.estilo_fig(fig, info['det'], 330), f'detalle_{ev}')
    with c3:
        dm = sel.groupby('mun').size().reindex([m_['nombre'] for m_ in C.MUNS], fill_value=0)
        fig = go.Figure(go.Bar(x=dm.index, y=dm.values, text=dm.values, textposition='outside', marker_color=M.AZUL2))
        grafico(M.estilo_fig(fig, 'Casos por municipio', 330), f'municipios_{ev}')

    st.markdown('### Veredas y barrios con más casos')
    top = sel.groupby('u').size().sort_values(ascending=False).reset_index(name='Casos')
    top.insert(0, 'Vereda / barrio', top.u.map(LUG.nombre))
    top.insert(1, 'Municipio', top.u.map(LUG.mun_de_unidad))
    top.insert(2, 'Tipo', top.u.map(lambda u: LUG.unidades.get(u, {}).get('tipo', 'Sin ubicar')))
    top['% del total'] = (top.Casos / max(1, len(sel)) * 100).round(1)
    top = top.drop(columns='u')
    st.dataframe(top, width='stretch', hide_index=True, height=360,
                 column_config={'Casos': st.column_config.ProgressColumn('Casos', format='%d', min_value=0, max_value=int(top.Casos.max()) if len(top) else 1)})
    st.download_button('⬇ Descargar tabla (CSV)', top.to_csv(index=False, sep=';').encode('utf-8-sig'),
                       f'casos_{ev}_{anio or "todos"}_SE{s1}-{s2}.csv', 'text/csv')
    fuentes = sel.drop_duplicates('_clave')[['_clave', '_origen']].sort_values('_clave')
    reg = Almacen.leer_json('registro.json', {}).get('casos', {})
    st.markdown('<p class="nota">Fuente: SIVIGILA – Secretaría de Salud del Guaviare. ' + ' · '.join(
        f'{k.split("_")[1]}: {"base PNEET" if o == "base" else "cargue " + reg.get(k, {}).get("fecha", "")}' for k, o in fuentes.values) + '</p>',
                unsafe_allow_html=True)


# =============================================================== 2. ANÁLISIS ESPACIAL
FUENTES_EXTRA = {'vpos': {'nombre': 'Viviendas positivas (encuesta larvaria)', 'color': '#d26a1c'},
                 'feb': {'nombre': 'Pacientes con síntomas (encuesta)', 'color': '#7d3c98'}}


def filas_fuente(ev) -> pd.DataFrame:
    if ev == 'vpos':
        if not len(LARV):
            return pd.DataFrame(columns=['anio', 'sem', 'u', 'lat', 'lon'])
        P = LARV[[f'P{i}' for i in range(6)]].fillna(0).sum(axis=1)
        d = LARV[(P > 0) & (LARV.fecha != '')]
        return pd.DataFrame({'anio': d.fecha.str[:4].astype(int), 'sem': d.fecha.map(C.semana_de), 'u': d.u.fillna('X:|' + d.lugar),
                             'lat': d.lat, 'lon': d.lon})
    if ev == 'feb':
        if not len(FEB):
            return pd.DataFrame(columns=['anio', 'sem', 'u', 'lat', 'lon'])
        d = FEB[FEB.ini != '']
        return pd.DataFrame({'anio': d.ini.str[:4].astype(int), 'sem': d.ini.map(C.semana_de), 'u': d.u.fillna('X:|' + d.lugar),
                             'lat': d.lat, 'lon': d.lon})
    return CASOS[CASOS.ev == ev][['anio', 'sem', 'u', 'lat', 'lon']]


def puntos(ev, anio, s1, s2, aprox):
    d = filas_fuente(ev)
    d = d[d['sem'].between(s1, s2) & ((d.anio == anio) if anio else True)].copy()
    con = d.lat.notna() & d.lon.notna()
    out = d[con].assign(aprox=False)
    sin = d[~con]
    n_aprox = 0
    if aprox and len(sin):
        cen = LUG.centros()
        ll = sin.u.map(cen)
        ok = ll.notna()
        a = sin[ok].copy()
        a['lat'] = [p[0] for p in ll[ok]]
        a['lon'] = [p[1] for p in ll[ok]]
        a['aprox'] = True
        n_aprox = len(a)
        out = pd.concat([out, a], ignore_index=True)
        sin_c = int((~ok).sum())
    else:
        sin_c = len(sin)
    out['t'] = out.anio * 53 + out['sem']
    return out.reset_index(drop=True), sin_c, n_aprox


def nota_ubic(sin_c, n_aprox, aprox):
    p = []
    if sin_c:
        p.append(f'{C.fmt(sin_c)} casos sin coordenadas quedaron por fuera' + ('' if aprox else ' (active "Ubicar sin coordenadas" para ponerlos en el centro de su barrio o vereda)'))
    if n_aprox:
        p.append(f'{C.fmt(n_aprox)} casos ubicados de forma aproximada en el centro de su barrio o vereda')
    p.append('Las coordenadas de la base 2019–2026 ubican cada caso dentro de su barrio o vereda; no se ha confirmado que correspondan a la vivienda')
    st.markdown('<p class="nota">' + '. '.join(p) + '.</p>', unsafe_allow_html=True)


def foco(pts):
    """Encuadre: el municipio (o zona urbana) con más puntos si concentra al menos 40 %."""
    if not len(pts):
        return []
    g = pts.u.map(lambda u: 'urb' if str(u).startswith('B:') else LUG.mun_de_unidad(u))
    top = g.value_counts()
    sub = pts[g == top.index[0]] if top.iloc[0] >= .4 * len(pts) else pts
    return list(zip(sub.lat, sub.lon))


def pagina_analisis():
    tipos = {'buffer': '◎ Radio de acción', 'cluster': '⬡ Conglomerados', 'calor': '🔥 Mapa de calor',
             'tasav': '▦ Incidencia por vereda', 'tasa': '▦ Incidencia por barrio (cascos urbanos)', 'persist': '▤ Persistencia', 'riesgo': '⚑ Estratificación de riesgo'}
    tipo = st.segmented_control('Análisis', list(tipos), format_func=tipos.get, default='buffer', key='a_tipo') or 'buffer'
    evs = [e for e in C.EV if (CASOS.ev == e).any()] + [e for e in FUENTES_EXTRA if (len(LARV) if e == 'vpos' else len(FEB))]
    nombre_ev = lambda e: (C.EV.get(e) or FUENTES_EXTRA[e])['nombre']
    color_ev = lambda e: (C.EV.get(e) or FUENTES_EXTRA[e])['color']

    if tipo in ('buffer', 'cluster', 'calor'):
        c = st.columns([1.3, .9, 1.5, 1.6, 1.1])
        ev = c[0].selectbox('Datos', evs, index=evs.index('dengue') if 'dengue' in evs else 0, format_func=nombre_ev, key='a_ev')
        an = sorted(filas_fuente(ev).anio.unique().tolist())
        anio = c[1].selectbox('Año', ['Todos'] + [str(a) for a in reversed(an)], index=1 if an else 0, key='a_an')
        anio = None if anio == 'Todos' else int(anio)
        s1, s2 = c[2].slider('Semanas', 1, 53, (1, 53), key='a_se')
        aprox = c[4].toggle('Ubicar sin coordenadas', value=False, help='Pone los casos sin coordenadas en el centro de su barrio o vereda', key='a_ap')
        mun_a = st.selectbox('Municipio', ['Todos'] + [m_['nombre'] for m_ in C.MUNS], key='a_mun')
        pts, sin_c, n_aprox = puntos(ev, anio, s1, s2, aprox)
        if mun_a != 'Todos' and len(pts):
            mm = pts.u.map(LUG.mun_de_unidad)
            vac = mm.isin(['', None]) | mm.isna()
            if vac.any():
                mm[vac] = [LUG.punto(la, lo)[0] for la, lo in zip(pts.lat[vac], pts.lon[vac])]
            pts = pts[mm == mun_a].reset_index(drop=True)
        if mun_a != 'Todos' and not len(pts):
            st.info(f'No hay registros con ubicación en {mun_a} para este filtro.')
        col = color_ev(ev)
        sub = f'{anio or "Todos los años"} · SE {s1}–{s2}'
        if tipo == 'buffer':
            R = c[3].slider('Radio de acción (m)', 50, 2000, 200, 50, key='a_r')
            an_buffer(ev, pts, R, col, nombre_ev(ev), sub, anio)
        elif tipo == 'cluster':
            with c[3]:
                D = st.slider('Distancia máxima (m)', 50, 2000, 300, 50, key='a_d')
            c2 = st.columns([1, 1, 3])
            W = c2[0].slider('Ventana (semanas)', 1, 12, 4, key='a_w')
            MIN = c2[1].number_input('Mínimo de casos', 2, 50, 3, key='a_min')
            an_cluster(ev, pts, D, W, MIN, nombre_ev(ev), sub)
        else:
            rad = c[3].slider('Suavizado (píxeles)', 8, 50, 22, key='a_cal')
            an_calor(pts, rad, nombre_ev(ev), sub)
        nota_ubic(sin_c, n_aprox, aprox)
    elif tipo == 'tasav':
        evp = [e for e in C.EV if (CASOS.ev == e).any()]
        c = st.columns([1.2, 1, 1.6, 2])
        ev = c[0].selectbox('Evento', evp, index=evp.index('malaria') if 'malaria' in evp else 0, format_func=nombre_ev, key='a_vev')
        an = anios_ev(ev)
        anio = c[1].selectbox('Año', ['Promedio anual'] + [str(a) for a in reversed(an)], index=1 if an else 0, key='a_van')
        s1, s2 = c[2].slider('Semanas', 1, 53, (1, 53), key='a_vse')
        pmin = c[3].number_input('Población mínima para calcular la tasa', 0, 1000, 50, 10, key='a_vpm',
                                 help='Con muy pocos habitantes registrados, unos pocos casos dan tasas desproporcionadas.')
        an_tasa_vereda(ev, None if anio == 'Promedio anual' else int(anio), s1, s2, pmin)
    elif tipo == 'tasa':
        c = st.columns([1.3, 1.2, 1, 1.6])
        mun = c[0].selectbox('Municipio', [m_['nombre'] for m_ in C.MUNS], key='a_tmu')
        evp = [e for e in C.EV if (CASOS.ev == e).any()]
        ev = c[1].selectbox('Evento', evp, index=evp.index('dengue') if 'dengue' in evp else 0, format_func=nombre_ev, key='a_tev')
        an = anios_ev(ev)
        anio = c[2].selectbox('Año', ['Promedio anual'] + [str(a) for a in reversed(an)], index=1 if an else 0, key='a_tan')
        s1, s2 = c[3].slider('Semanas', 1, 53, (1, 53), key='a_tse')
        an_tasa(None if anio == 'Promedio anual' else int(anio), s1, s2, mun, ev)
    elif tipo == 'persist':
        evp = [e for e in C.EV if (CASOS.ev == e).any()]
        ev = st.selectbox('Evento', evp, index=evp.index('dengue') if 'dengue' in evp else 0, format_func=nombre_ev, key='a_pev')
        an_persist(ev)
    else:
        an_riesgo()


def an_buffer(ev, pts, R, col, nombre, sub, anio):
    st.markdown(f'### Radio de acción de {R} m alrededor de los casos de {nombre.lower()}')
    st.caption(sub)
    m = M.mapa_base(zoom=13)
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab', 'bar'), excluir=())
    cmap, cres = st.columns([2.2, 1])
    if not len(pts):
        with cmap:
            m.fit_bounds(M.limites(GEO['municipios']))
            ver_mapa(m, 600, 'm_buf')
        cres.info('No hay casos con ubicación en este filtro.')
        return
    dibujar = len(pts) <= 4000
    gr = folium.FeatureGroup(name=f'Radio de {R} m')
    gp = folium.FeatureGroup(name='Casos')
    if dibujar:
        for p in pts.itertuples():
            folium.Circle((p.lat, p.lon), radius=R, color=col, weight=.6, opacity=.5, fill=True, fill_color=col, fill_opacity=.12, interactive=False).add_to(gr)
            folium.CircleMarker((p.lat, p.lon), radius=3, color='#102a43', weight=.6, fill=True, fill_color=col, fill_opacity=1,
                                tooltip=f'{LUG.nombre(p.u)} · {p.anio} SE {p.sem}{" (aproximado)" if p.aprox else ""}').add_to(gp)
    # cálculos en metros
    P = C.proyector(float(pts.lat.iloc[0]))
    xy = [P(a, b) for a, b in zip(pts.lat, pts.lon)]
    arr = np.array(xy)
    celda = max(10.0, R / 8)
    rc = math.ceil(R / celda)
    off = np.array([(i, j) for i in range(-rc, rc + 1) for j in range(-rc, rc + 1)])
    cx, cy = np.floor(arr[:, 0] / celda), np.floor(arr[:, 1] / celda)
    cub = set()
    for s in range(0, len(arr), 2000):
        X = (cx[s:s + 2000, None] + off[None, :, 0] + .5) * celda - arr[s:s + 2000, 0:1]
        Y = (cy[s:s + 2000, None] + off[None, :, 1] + .5) * celda - arr[s:s + 2000, 1:2]
        ok = X ** 2 + Y ** 2 <= R * R
        ii, jj = np.nonzero(ok)
        cub.update(zip((cx[s:s + 2000][ii] + off[jj, 0]).astype(int), (cy[s:s + 2000][ii] + off[jj, 1]).astype(int)))
    area = len(cub) * celda * celda / 1e6
    rej = C.Rejilla(xy, R)
    pob, nmz = 0.0, 0
    for la, lo, pp in GEO['manzanas']:
        if rej.dentro(*P(la, lo), R):
            pob += pp; nmz += 1
    juntos = sum(1 for i, (x, y) in enumerate(xy) if any(j != i and (xy[j][0] - x) ** 2 + (xy[j][1] - y) ** 2 <= R * R for j in rej.vecinos(x, y)))
    # ovitrampas dentro
    go_ = folium.FeatureGroup(name='Ovitrampas en el radio')
    ntr = nrev = npos = 0
    if len(OVI):
        o = OVI.dropna(subset=['lat', 'lon'])
        if anio:
            o = o[(o.fecha.str[:4] == str(anio)) | (o.fecha == '')]
        tr = {}
        for r in o.itertuples():
            if rej.dentro(*P(r.lat, r.lon), R):
                x = tr.setdefault(r.id, [0, 0, r.lat, r.lon])
                x[0] += 1; x[1] += r.pos
        ntr = len(tr); nrev = sum(x[0] for x in tr.values()); npos = sum(x[1] for x in tr.values())
        for i_, x in tr.items():
            ipo = x[1] / x[0] * 100
            folium.CircleMarker((x[2], x[3]), radius=5, color='#7d3c98', weight=2, fill=True, fill_color=C.col_ipo(ipo),
                                fill_opacity=1, tooltip=f'Ovitrampa {i_} · IPO {ipo:.0f} %').add_to(go_)
    gr.add_to(m); gp.add_to(m); go_.add_to(m)
    M.leyenda(m, nombre, puntos=[(col, 'Caso'), ('#7d3c98', 'Ovitrampa en el radio (relleno según IPO)')], lineas=[(M.AZUL, 'Límite municipal'), ('#3b76fb', 'Barrio')],
              poligonos=[(C.mezclar('#ffffff', col, .3), f'Radio de {R} m')])
    M.encuadrar(m, foco(pts), 0.004)
    with cmap:
        ver_mapa(m, 620, 'm_buf')
        if not dibujar:
            st.warning(f'Son {C.fmt(len(pts))} casos: el mapa no los dibuja todos. Filtre por año o semanas; los cálculos sí incluyen todos.')
    with cres:
        st.markdown(f'**Dentro del radio de {R} m**')
        a, b = st.columns(2)
        kpi(a, C.fmt(len(pts)), 'casos con ubicación', col)
        kpi(b, C.fmt(area, 2) + ' km²', 'área cubierta por los radios')
        a, b = st.columns(2)
        kpi(a, C.fmt(round(pob)), f'personas estimadas ({C.fmt(nmz)} manzanas DANE)')
        kpi(b, f'{juntos / len(pts) * 100:.0f} %', 'casos con otro caso dentro del radio', '#b23a48')
        kpi(st, C.fmt(ntr), 'ovitrampas dentro' + (f' · IPO {npos / nrev * 100:.0f} %' if nrev else ''), '#7d3c98')
        top = pts.u.value_counts().head(10)
        st.dataframe(pd.DataFrame({'Barrio / vereda': top.index.map(LUG.nombre), 'Casos': top.values}), hide_index=True, width='stretch')
        st.caption('La población se estima con los centroides de manzana DANE (zonas urbanas) que caen dentro de algún radio.')
        exp = pts.assign(lugar=pts.u.map(LUG.nombre), municipio=pts.u.map(LUG.mun_de_unidad))[['lugar', 'municipio', 'anio', 'sem', 'lat', 'lon', 'aprox']]
        st.download_button('⬇ Casos del análisis (CSV)', exp.to_csv(index=False, sep=';').encode('utf-8-sig'), f'radio_{ev}_{R}m.csv')


def an_cluster(ev, pts, D, W, MIN, nombre, sub):
    st.markdown(f'### Conglomerados de {nombre.lower()}: casos a menos de {D} m y {W} semanas entre sí')
    st.caption(sub)
    m = M.mapa_base(zoom=13)
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab'), excluir=())
    cmap, cres = st.columns([2.2, 1])
    if not len(pts):
        with cmap:
            ver_mapa(m, 600, 'm_clu')
        cres.info('No hay casos con ubicación en este filtro.')
        return
    P = C.proyector(float(pts.lat.iloc[0]))
    xy = [P(a, b) for a, b in zip(pts.lat, pts.lon)]
    rej = C.Rejilla(xy, D)
    par = list(range(len(xy)))

    def f(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i

    t = pts.t.values
    for i, (x, y) in enumerate(xy):
        for j in rej.vecinos(x, y):
            if j <= i or abs(t[i] - t[j]) > W or (xy[j][0] - x) ** 2 + (xy[j][1] - y) ** 2 > D * D:
                continue
            par[f(i)] = f(j)
    grupos = {}
    for i in range(len(xy)):
        grupos.setdefault(f(i), []).append(i)
    lista = sorted([g for g in grupos.values() if len(g) >= MIN], key=len, reverse=True)
    en = {i for g in lista for i in g}
    tmax = int(t.max())
    gl = folium.FeatureGroup(name='Casos aislados')
    for i, p in enumerate(pts.itertuples()):
        if i not in en:
            folium.CircleMarker((p.lat, p.lon), radius=2.5, color='#8a9bb0', weight=0, fill=True, fill_opacity=.6, interactive=False).add_to(gl)
    gl.add_to(m)
    gc = folium.FeatureGroup(name='Conglomerados')
    filas = []
    sem_txt = lambda tt: f'{(tt - 1) // 53} SE {(tt - 1) % 53 + 1}'
    for k, g in enumerate(lista):
        col = M.PAL[k % len(M.PAL)]
        ps = pts.iloc[g]
        h = C.hull(list(zip(ps.lat, ps.lon)))
        if len(h) >= 3:
            folium.Polygon(h, color=col, weight=2, fill=True, fill_color=col, fill_opacity=.18, tooltip=f'Conglomerado {k + 1}: {len(g)} casos').add_to(gc)
        for p in ps.itertuples():
            folium.Circle((p.lat, p.lon), radius=D / 2, color=col, weight=.5, fill=True, fill_opacity=.1, interactive=False).add_to(gc)
            folium.CircleMarker((p.lat, p.lon), radius=3.5, color='#fff', weight=.8, fill=True, fill_color=col, fill_opacity=1,
                                tooltip=f'{LUG.nombre(p.u)} · {p.anio} SE {p.sem}').add_to(gc)
        t0, t1 = int(ps.t.min()), int(ps.t.max())
        lug = ps.u.value_counts().head(3).index.map(LUG.nombre)
        filas.append({'#': k + 1, 'Casos': len(g), 'Periodo': sem_txt(t0) + (f' a {sem_txt(t1)}' if t1 != t0 else ''),
                      'Dónde': ', '.join(lug), 'Estado': 'Activo' if tmax - t1 <= W else 'Cerrado'})
    gc.add_to(m)
    M.leyenda(m, 'Conglomerados', puntos=[('#8a9bb0', 'Caso aislado'), (M.PAL[0], 'Caso en conglomerado')], lineas=[(M.AZUL, 'Límite municipal')],
              poligonos=[(C.mezclar('#ffffff', M.PAL[0], .3), 'Área del conglomerado (un color por cada uno)')])
    M.encuadrar(m, foco(pts), 0.004)
    with cmap:
        ver_mapa(m, 620, 'm_clu')
    with cres:
        a, b = st.columns(2)
        kpi(a, C.fmt(len(lista)), f'conglomerados de {MIN} o más casos', '#b23a48')
        kpi(b, f'{len(en) / len(pts) * 100:.0f} %', 'de los casos están en un conglomerado')
        kpi(st, C.fmt(sum(1 for r in filas if r['Estado'] == 'Activo')), f'activos (con casos en las últimas {W} semanas del filtro)', '#d26a1c')
        df = pd.DataFrame(filas)
        if len(df):
            st.dataframe(df, hide_index=True, width='stretch', height=330)
            st.download_button('⬇ Conglomerados (CSV)', df.to_csv(index=False, sep=';').encode('utf-8-sig'), f'conglomerados_{ev}.csv')
        else:
            st.info('Ningún grupo alcanza el mínimo de casos.')
        st.caption(f'Dos casos quedan en el mismo conglomerado si están a menos de {D} m y a menos de {W} semanas; la relación se encadena entre casos.')


def an_calor(pts, rad, nombre, sub):
    st.markdown(f'### Densidad de casos de {nombre.lower()}')
    st.caption(sub)
    m = M.mapa_base(zoom=12)
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab'), excluir=())
    if len(pts):
        HeatMap(list(zip(pts.lat, pts.lon)), radius=rad, blur=int(rad * .8), min_opacity=.25, name='Densidad').add_to(m)
        M.encuadrar(m, foco(pts), 0.01)
    M.leyenda(m, 'Densidad de casos', lineas=[(M.AZUL, 'Límite municipal')],
              poligonos=[('#2b83ba', 'Baja'), ('#ffffbf', 'Media'), ('#d7191c', 'Alta')])
    cmap, cres = st.columns([2.2, 1])
    with cmap:
        ver_mapa(m, 620, 'm_cal')
    with cres:
        st.markdown('**Zonas con más casos**')
        top = pts.u.value_counts().head(12)
        st.dataframe(pd.DataFrame({'Barrio / vereda': top.index.map(LUG.nombre), 'Municipio': top.index.map(LUG.mun_de_unidad), 'Casos': top.values}),
                     hide_index=True, width='stretch')
        st.caption(f'{C.fmt(len(pts))} casos en el mapa. El suavizado está en píxeles: al acercar el mapa la mancha se hace más precisa.')


def encuadrar_casco(m, mun, puntos=None, pad=0.003):
    """Encuadra el mapa: en el municipio elegido (sus puntos, sus barrios o su cabecera); con 'Todos', donde hay más puntos."""
    if mun and mun != 'Todos':
        if puntos is not None and len(puntos):
            M.encuadrar(m, puntos, pad)
            return
        fc = barrios_mun(mun)
        if fc['features']:
            m.fit_bounds(M.limites(fc))
            return
        ll = next((u['ll'] for u in LUG.unidades.values() if u.get('tipo') == 'Cabecera' and u['mun'] == mun), None)
        if ll:
            m.fit_bounds([[ll[0] - .012, ll[1] - .014], [ll[0] + .012, ll[1] + .014]])
            return
    if puntos is not None and len(puntos):
        M.encuadrar(m, puntos, pad)
    else:
        m.fit_bounds(M.limites(barrios_mun('San José del Guaviare')))


def manzanas_mun(m, mun):
    """Manzanas DANE del municipio elegido (visibles): sirven de referencia donde no hay capa de barrios, como en Miraflores."""
    if not mun or mun == 'Todos' or not REF.get('manzanas_dane'):
        return
    fc = {'type': 'FeatureCollection', 'features': [f for f in REF['manzanas_dane']['features'] if f['properties'].get('mun') == mun]}
    if fc['features']:
        folium.GeoJson(fc, name=f'Manzanas DANE {mun}', style_function=lambda f: {'color': '#8a9bb0', 'weight': .6, 'fillColor': '#c9d3de', 'fillOpacity': .25},
                       tooltip=folium.GeoJsonTooltip(['cod', 'zona', 'viv', 'pob'], aliases=['Manzana DANE', 'Zona', 'Viviendas', 'Población 2026'])).add_to(m)


def sin_datos_mun(mun, que):
    if mun and mun != 'Todos':
        st.info(f'No hay {que} de {mun} en el periodo elegido. El mapa muestra el casco urbano de {mun} con sus capas de referencia.')


def barrios_mun(mun):
    return {'type': 'FeatureCollection', 'features': [f for f in GEO['barrios']['features'] if f['properties'].get('mun') == mun]}


def an_tasa(anio, s1, s2, mun='San José del Guaviare', ev='dengue'):
    FC = barrios_mun(mun)
    if not FC['features']:
        st.warning(f'No hay capa de barrios de {mun}. Use la incidencia por vereda.')
        return
    d = CASOS[(CASOS.ev == ev) & CASOS.u.str.startswith('B:') & CASOS['sem'].between(s1, s2) & ((CASOS.anio == anio) if anio else True)]
    c = d.groupby('u').size().to_dict()
    n_an = 1 if anio else max(1, len(anios_ev(ev)))
    tasa = lambda p: None if not p.get('pob') else c.get(p['id'], 0) / p['pob'] * 1000 / n_an
    vals = sorted(v for f in FC['features'] if (v := tasa(f['properties'])) and v > 0)
    q = lambda p: vals[min(len(vals) - 1, int(p * len(vals)))] if vals else 0
    cts = [q(.25), q(.5), q(.75), vals[-1] if vals else 1]
    cols = ['#f4f7fb'] + [C.mezclar('#ffffff', C.EV[ev]['color'], t) for t in (.3, .55, .8, 1)]

    def color(v):
        if v is None:
            return '#e6ebf1'
        if v == 0:
            return cols[0]
        for i, ct in enumerate(cts):
            if v <= ct:
                return cols[i + 1]
        return cols[-1]

    st.markdown(f'### Incidencia de {C.EV[ev]["nombre"].lower()} por barrio, {mun}')
    st.caption(f'{anio or "Promedio anual de todos los años"} · SE {s1}–{s2}')
    m = M.mapa_base(zoom=14)
    M.coropleta(m, FC, lambda p: tasa(p), color,
                lambda p, v: f"<b>{p['nombre']}</b><br>Casos: {c.get(p['id'], 0)}<br>Población 2026: {C.fmt(p.get('pob'))}<br><b>Tasa: {C.fmt(v or 0, 1)} por 1.000 hab.</b>",
                'Incidencia por barrio')
    M.capas_ref(m, GEO, REF, encendidas=('muni',), excluir=('bar',))
    f1 = lambda v: C.fmt(v, 1)
    M.leyenda(m, 'Casos por 1.000 hab.', lineas=[(M.AZUL, 'Límite municipal')],
              poligonos=[(cols[0], '0')] + ([(cols[i + 1], f'{f1(cts[i - 1]) if i else "0"}–{f1(cts[i])}') for i in range(4)] if vals else []))
    if not vals:
        st.info(f'Todavía no hay casos de {C.EV[ev]["nombre"].lower()} ubicados en barrios de {mun} para este filtro. '
                'La base histórica PNEET registró los casos de este municipio por vereda; los próximos cargues de SIVIGILA '
                'con barrio se asignan automáticamente a los barrios de la cabecera.')
    m.fit_bounds(M.limites(FC))
    cmap, cres = st.columns([2, 1.2])
    with cmap:
        ver_mapa(m, 620, 'm_tasa')
    with cres:
        ls = pd.DataFrame([{'Barrio': f['properties']['nombre'], 'Casos': c.get(f['properties']['id'], 0), 'Población': f['properties'].get('pob'),
                            'Tasa x 1.000': round(tasa(f['properties']), 2)} for f in FC['features'] if tasa(f['properties']) is not None])
        if len(ls):
            ls = ls.sort_values('Tasa x 1.000', ascending=False)
        st.dataframe(ls, hide_index=True, width='stretch', height=470)
        st.download_button('⬇ Tasa por barrio (CSV)', ls.to_csv(index=False, sep=';').encode('utf-8-sig'), f'incidencia_{ev}_barrios_{C.norm(mun)}.csv')
        st.caption('Población 2026 estimada con las viviendas de las manzanas DANE que caen en cada barrio. '
                   'Los casos de la base histórica con coordenadas en el casco urbano se asignan al barrio que las contiene.')


def an_tasa_vereda(ev, anio, s1, s2, pmin=50):
    info = C.EV[ev]
    d = CASOS[(CASOS.ev == ev) & CASOS.u.str.startswith('V:') & CASOS['sem'].between(s1, s2) & ((CASOS.anio == anio) if anio else True)]
    c = d.groupby('u').size().to_dict()
    n_an = 1 if anio else max(1, len(anios_ev(ev)))
    tasa = lambda p: None if (POB_VER.get(p['id']) or 0) < max(1, pmin) else c.get(p['id'], 0) / POB_VER[p['id']] * 1000 / n_an
    vals = sorted(v for f in GEO['veredas']['features'] if (v := tasa(f['properties'])) and v > 0)
    q = lambda p: vals[min(len(vals) - 1, int(p * len(vals)))] if vals else 0
    cts = [q(.25), q(.5), q(.75), vals[-1] if vals else 1]
    cols = ['#f4f7fb'] + [C.mezclar('#ffffff', info['color'], t) for t in (.3, .55, .8, 1)]

    def color(v):
        if v is None:
            return '#e6ebf1'
        if v == 0:
            return cols[0]
        for i, ct in enumerate(cts):
            if v <= ct:
                return cols[i + 1]
        return cols[-1]

    st.markdown(f'### Incidencia de {info["nombre"].lower()} por vereda (casos por 1.000 habitantes)')
    st.caption(f'{anio or "Promedio anual de todos los años"} · SE {s1}–{s2} · población SISBEN 2020 por vereda')
    m = M.mapa_base()
    M.coropleta(m, GEO['veredas'], tasa, color,
                lambda p, v: (f"<b>{p['nombre']}</b> ({p['mun']})<br>Casos: {c.get(p['id'], 0)}<br>Población 2020: {C.fmt(POB_VER.get(p['id']))}<br>"
                              f"<b>Tasa: {C.fmt(v, 1) if v is not None else 's/d'} por 1.000 hab.</b>"), 'Incidencia por vereda')
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab'), excluir=('ver',))
    f1 = lambda v: C.fmt(v, 1)
    M.leyenda(m, 'Casos por 1.000 hab.', puntos=[(M.AZUL, 'Cabecera municipal')], lineas=[(M.AZUL, 'Límite municipal')],
              poligonos=[(cols[0], '0')] + [(cols[i + 1], f'{f1(cts[i - 1]) if i else "0"}–{f1(cts[i])}') for i in range(4)] + [('#e6ebf1', f'Menos de {pmin} habitantes registrados')])
    m.fit_bounds(M.limites(GEO['municipios']))
    cmap, cres = st.columns([2, 1.2])
    with cmap:
        ver_mapa(m, 620, 'm_tasav')
    with cres:
        ls = pd.DataFrame([{'Vereda': f['properties']['nombre'], 'Municipio': f['properties']['mun'], 'Casos': c.get(f['properties']['id'], 0),
                            'Población': POB_VER.get(f['properties']['id']), 'Tasa x 1.000': round(tasa(f['properties']), 2)}
                           for f in GEO['veredas']['features'] if tasa(f['properties']) is not None])
        ls = ls.sort_values('Tasa x 1.000', ascending=False)
        st.dataframe(ls, hide_index=True, width='stretch', height=470)
        st.download_button('⬇ Tasa por vereda (CSV)', ls.to_csv(index=False, sep=';').encode('utf-8-sig'), f'incidencia_{ev}_veredas.csv')
        st.caption('Población: SISBEN 2020 por vereda (geodatabase PNEET). Puede subestimar la población real; úsela para comparar veredas entre sí. '
                   f'Las veredas con menos de {pmin} habitantes registrados se dejan en gris y fuera del listado.')


def an_persist(ev):
    info = C.EV[ev]
    an = anios_ev(ev)
    n = len(an)
    d = CASOS[(CASOS.ev == ev) & CASOS.u.str[:2].isin(['V:', 'B:'])]
    yrs = d.groupby('u').anio.apply(lambda s: sorted(set(s))).to_dict()
    cts = sorted(set([max(1, math.ceil(n * .25)), max(1, math.ceil(n * .5)), max(1, math.ceil(n * .75)), n]))
    cols = [C.mezclar('#ffffff', info['color'], t) for t in (.3, .55, .8, 1)][-len(cts):]

    def color(v):
        if not v:
            return '#f4f7fb'
        for i, ct in enumerate(cts):
            if v <= ct:
                return cols[i]
        return cols[-1]

    st.markdown(f'### Persistencia de {info["nombre"].lower()}: años con al menos un caso')
    st.caption(f'{an[0]}–{an[-1]} ({n} años con datos)' if an else '')
    m = M.mapa_base()
    tt = lambda p, v: f"<b>{p['nombre']}</b><br>Años con casos: <b>{v or 0} de {n}</b><br>{', '.join(map(str, yrs.get(p['id'], [])))}"
    M.coropleta(m, GEO['veredas'], lambda p: len(yrs.get(p['id'], [])), color, tt, 'Veredas')
    M.coropleta(m, GEO['barrios'], lambda p: len(yrs.get(p['id'], [])), color, tt, 'Barrios')
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab'), excluir=('ver', 'bar'))
    prev, pol = 0, []
    for c_, ct in zip(cols, cts):
        pol.append((c_, f'{prev + 1}–{ct}' if ct > prev + 1 else str(ct)))
        prev = ct
    M.leyenda(m, 'Años con casos', puntos=[(M.AZUL, 'Cabecera municipal')], lineas=[(M.AZUL, 'Límite municipal')], poligonos=pol + [('#f4f7fb', 'Ninguno')])
    m.fit_bounds(M.limites(GEO['municipios']))
    cmap, cres = st.columns([2, 1.2])
    with cmap:
        ver_mapa(m, 620, 'm_per')
    with cres:
        dist = pd.Series([len(v) for v in yrs.values()]).value_counts().sort_index(ascending=False)
        fig = go.Figure(go.Bar(x=[f'{k} de {n}' for k in dist.index], y=dist.values, text=dist.values, textposition='outside', marker_color=info['color']))
        grafico(M.estilo_fig(fig, 'Veredas y barrios según años con casos', 300), f'persistencia_{ev}')
        ult = an[-3:]
        cron = sorted(LUG.nombre(u) for u, s in yrs.items() if all(y in s for y in ult))
        st.markdown(f'**{len(cron)}** con casos en cada uno de los últimos 3 años con datos ({", ".join(map(str, ult))}):')
        st.markdown('<p class="nota">' + ', '.join(cron) + '</p>', unsafe_allow_html=True)
        if ev == 'malaria':
            st.caption('La base de malaria no trae 2025: ese año no cuenta en la persistencia.')


def an_riesgo():
    CL = {'Bajo': '#2f7d4f', 'Medio': '#e3c84a', 'Alto': '#d26a1c', 'Muy alto': '#b23a48'}
    an = anios_ev('dengue')
    anio = an[-1] if an else None
    st.markdown('### Estratificación de riesgo para Aedes por barrio, San José del Guaviare')
    st.caption(f'Puntaje de 4 componentes (0–3 c/u) · puntos: casos de dengue {anio}')
    m = M.mapa_base(zoom=14)
    tt = lambda p, v: (f"<b>{p['nombre']}</b><br>Estrato: <b>{p.get('estrato') or 's/d'}</b> (puntaje {p.get('score', 's/d')} de 12)<br>"
                       f"Entomológico {p.get('s_ento', '–')} · Persistencia {p.get('s_pers', '–')} · Incidencia {p.get('s_ia', '–')} · Socioeconómico {p.get('s_socio', '–')}<br>"
                       f"IPO {p.get('ipo', '–')} % · Incidencia acumulada 2023–2025: {p.get('ia', '–')}")
    M.coropleta(m, barrios_mun('San José del Guaviare'), lambda p: p.get('estrato'), lambda v: CL.get(v, '#e6ebf1'), tt, 'Estrato de riesgo', opac=.85)
    d = CASOS[(CASOS.ev == 'dengue') & (CASOS.anio == anio) & CASOS.u.str.startswith('B:')] if anio else CASOS.iloc[:0]
    g = folium.FeatureGroup(name=f'Casos de dengue {anio}')
    for r in d.dropna(subset=['lat', 'lon']).itertuples():
        folium.CircleMarker((r.lat, r.lon), radius=2.5, color='#102a43', weight=.5, fill=True, fill_opacity=.7, interactive=False).add_to(g)
    g.add_to(m)
    M.capas_ref(m, GEO, REF, encendidas=('muni',), excluir=('bar',))
    M.leyenda(m, 'Estrato de riesgo', puntos=[('#102a43', f'Caso de dengue {anio}')], lineas=[(M.AZUL, 'Límite municipal')], poligonos=list((c, k) for k, c in CL.items()))
    m.fit_bounds(M.limites(barrios_mun('San José del Guaviare')))
    cmap, cres = st.columns([2, 1.2])
    with cmap:
        ver_mapa(m, 620, 'm_rie')
    with cres:
        cb = d.groupby('u').size().to_dict()
        filas = {}
        for f in barrios_mun('San José del Guaviare')['features']:
            p = f['properties']
            e = p.get('estrato') or 'Sin dato'
            x = filas.setdefault(e, {'Estrato': e, 'Barrios': 0, 'Población': 0, f'Casos {anio}': 0})
            x['Barrios'] += 1
            x['Población'] += p.get('pob') or 0
            x[f'Casos {anio}'] += cb.get(p['id'], 0)
        df = pd.DataFrame([filas[k] for k in ['Muy alto', 'Alto', 'Medio', 'Bajo', 'Sin dato'] if k in filas])
        st.dataframe(df, hide_index=True, width='stretch')
        fig = go.Figure(go.Bar(x=df.Estrato, y=df['Población'], marker_color=[CL.get(e, '#c9d3de') for e in df.Estrato], text=df['Población'], textposition='outside'))
        grafico(M.estilo_fig(fig, 'Población por estrato de riesgo', 300), 'riesgo_poblacion')
        st.caption('La estratificación es la de la base inicial (2023–2025); no cambia con los cargues.')


# =============================================================== 3. AEDES · OVITRAMPAS
def pagina_aedes():
    # Se usa un selector y no pestañas: un mapa dentro de una pestaña oculta se dibuja con el encuadre equivocado.
    sec = st.segmented_control('Vigilancia de Aedes', ['ovi', 'ago'], default='ovi', key='aedes_sec',
                               format_func={'ovi': '🥚 Ovitrampas (huevos)', 'ago': '🪤 Trampas AGO (adultos)'}.get) or 'ovi'
    seccion_ovitrampas() if sec == 'ovi' else seccion_ago()


@st.cache_data(show_spinner=False)
def sector_registros(tipo, version):
    """Sector ETV ('Sector N') de cada registro de ovitrampa o AGO con coordenadas, en los municipios con sectorización."""
    out = []
    for m_ in C.MUNS:
        fc, _ = sectores_mun(m_['nombre'])
        if not fc['features']:
            continue
        nom = {f['properties']['sector']: f['properties'].get('nombre') or f"Sector {f['properties']['sector']}" for f in fc['features']}
        s = asignar_sectores(m_['nombre'], version)[tipo].dropna()
        out.append(s.map(nom))
    return pd.concat(out) if out else pd.Series(dtype=object)


def filtro_sector(col, mun, clave):
    """Selector de sector (solo si el municipio tiene sectorización)."""
    fc, _ = sectores_mun(mun) if mun != 'Todos' else ({'features': []}, None)
    secs = sorted((f['properties']['sector'] for f in fc['features']), key=orden_sector)
    nom = {f['properties']['sector']: f['properties'].get('nombre') or f"Sector {f['properties']['sector']}" for f in fc['features']}
    s = col.selectbox('Sector ETV', ['Todos'] + secs, format_func=lambda x: 'Todos los sectores' if x == 'Todos' else nom[x],
                      key=f'{clave}_{C.norm(mun)}', disabled=not secs,
                      help=None if secs else 'Elija San José, El Retorno o Calamar para filtrar por sector.')
    return fc, (None if s == 'Todos' else s), (nom.get(s) if s != 'Todos' else None)


def capa_sectores(m, fc, sel=None):
    """Sectores ETV con su número; el elegido con borde grueso."""
    if not fc['features']:
        return
    folium.GeoJson(fc, name='Sectores ETV', style_function=lambda f: {
        'color': M.AZUL, 'weight': 3.5 if f['properties']['sector'] == sel else 1.6,
        'fillColor': '#004884', 'fillOpacity': 0 if sel is None or f['properties']['sector'] == sel else .06, 'dashArray': None if f['properties']['sector'] == sel else '5 4'},
        tooltip=folium.GeoJsonTooltip(['nombre'], labels=False)).add_to(m)
    for f in fc['features']:
        an_ = M.anillos(f['geometry'])[0]
        folium.Marker((sum(y for _, y in an_) / len(an_), sum(x for x, _ in an_) / len(an_)),
                      icon=folium.DivIcon(html=f'<div style="font:700 13px Segoe UI,Arial;color:{M.AZUL};text-shadow:0 0 3px #fff,0 0 3px #fff,0 0 3px #fff;'
                                               f'white-space:nowrap;transform:translate(-50%,-50%)">S{f["properties"]["sector"]}</div>')).add_to(m)


def seccion_ovitrampas():
    if not len(OVI):
        st.warning('Todavía no hay revisiones de ovitrampas cargadas.')
        return
    o = OVI.copy()
    o['sector'] = sector_registros('ovi', Almacen.version()).reindex(o.index).fillna('')
    meses = sorted(o.loc[o.fecha != '', 'fecha'].str[:7].unique())
    c = st.columns([2.3, 1.2, 1.1])
    d1, d2 = c[0].select_slider('Periodo (mes)', options=meses, value=(meses[0], meses[-1]), key='o_per') if len(meses) > 1 else (meses[0], meses[0])
    mun = c[1].selectbox('Municipio', ['Todos'] + [m_['nombre'] for m_ in C.MUNS], key='o_mun')
    fcs, sec, sec_nom = filtro_sector(c[2], mun, 'o_sec')
    coords = o.dropna(subset=['lat', 'lon']).groupby('id').last()[['lat', 'lon', 'barrio', 'tipo', 'mun', 'sector']]
    r = o[(o.fecha.str[:7] >= d1) & (o.fecha.str[:7] <= d2) & ((o.mun == mun) if mun != 'Todos' else True) & ((o.sector == sec_nom) if sec else True)]
    n, pos, hv = len(r), int(r.pos.sum()), float(r.huevos.sum())
    ipo = pos / n * 100 if n else 0
    k = st.columns(4)
    kpi(k[0], C.fmt(ipo, 1) + ' %', 'Índice de positividad de ovitrampas (IPO)', C.col_ipo(ipo))  # noqa
    kpi(k[1], C.fmt(n), f'Revisiones ({C.fmt(pos)} positivas)')
    kpi(k[2], C.fmt(r.id.nunique()), 'Trampas revisadas')
    kpi(k[3], C.fmt(hv / pos) if pos else '0', 'Huevos por trampa positiva (IDH)', '#7d3c98')
    pt = r.groupby('id').agg(n=('pos', 'size'), pos=('pos', 'sum'), huevos=('huevos', 'sum')).join(coords, how='inner')
    m = M.mapa_base(zoom=14)
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'bar'), excluir=('ver',))
    g = folium.FeatureGroup(name='Ovitrampas')
    for i_, p in pt.iterrows():
        v = p.pos / p.n * 100
        folium.CircleMarker((p.lat, p.lon), radius=6, color='#102a43', weight=.8, fill=True, fill_color=C.col_ipo(v), fill_opacity=.95,
                            popup=folium.Popup(f'<b>Ovitrampa {i_}</b><br>{p.barrio} · {p.mun}' + (f' · <b>{p.sector}</b>' if p.sector else '') + f'<br>{p.tipo}<br>Revisiones: {p.n} · positivas: {int(p.pos)}<br>'
                                               f'<b>IPO {v:.1f} %</b> · huevos: {C.fmt(p.huevos)}', max_width=260)).add_to(g)
    g.add_to(m)
    capa_sectores(m, fcs, sec)
    M.leyenda(m, 'IPO de la trampa', puntos=[(c_, t) for t, _, c_ in C.CLASES_IPO],
              lineas=[(M.AZUL, 'Límite municipal'), ('#3b76fb', 'Barrio')] + ([(M.AZUL, 'Sector ETV (línea punteada; grueso = elegido)')] if fcs['features'] else []))
    if sec:
        m.fit_bounds(M.limites({'features': [f for f in fcs['features'] if f['properties']['sector'] == sec]}))
    elif len(pt) and mun == 'Todos':
        gm = pt.groupby('mun').size()
        sub = pt[pt.mun == gm.idxmax()] if len(gm) else pt
        encuadrar_casco(m, 'Todos', list(zip(sub.lat, sub.lon)))
    else:
        manzanas_mun(m, mun)
        encuadrar_casco(m, mun, list(zip(pt.lat, pt.lon)) if len(pt) else None)
    if not len(r):
        sin_datos_mun(mun, 'revisiones de ovitrampas')
    c1, c2 = st.columns([1.7, 1])
    with c1:
        ver_mapa(m, 560, 'm_ovi')
    with c2:
        clave_b = r.barrio.where(r.barrio != '', 'Sin barrio') + ' · ' + r.mun.replace('', 's/m')
        b = r.groupby(clave_b).agg(Trampas=('id', 'nunique'), Revisiones=('pos', 'size'), Positivas=('pos', 'sum'), Huevos=('huevos', 'sum'))
        b['IPO %'] = (b.Positivas / b.Revisiones * 100).round(1)
        b = b.sort_values('IPO %', ascending=False).reset_index()
        b.columns = ['Barrio · municipio'] + list(b.columns[1:])
        rs = r[r.sector != '']
        bs = rs.groupby([rs.mun, rs.sector]).agg(Trampas=('id', 'nunique'), Revisiones=('pos', 'size'), Positivas=('pos', 'sum'), Huevos=('huevos', 'sum')).reset_index()
        bs['IPO %'] = (bs.Positivas / bs.Revisiones * 100).round(1)
        bs = bs.sort_values(['mun', 'sector'], key=lambda x: x.map(lambda v: orden_sector(str(v).replace('Sector ', '')))).rename(columns={'mun': 'Municipio', 'sector': 'Sector'})
        cfg = {'IPO %': st.column_config.ProgressColumn('IPO %', format='%.1f', min_value=0, max_value=100)}
        t1, t2, t3 = st.tabs(['Por sector', 'Por barrio', 'Por trampa'])
        with t1:
            if len(bs):
                st.dataframe(bs, hide_index=True, width='stretch', height=470, column_config=cfg)
                st.download_button('⬇ IPO por sector (CSV)', bs.to_csv(index=False, sep=';').encode('utf-8-sig'), 'ipo_sectores.csv', key='dl_o_sec')
            else:
                st.caption('Sin revisiones ubicadas en sectores ETV en este filtro.')
        with t2:
            st.dataframe(b, hide_index=True, width='stretch', height=470, column_config=cfg)
        with t3:
            tt = pt.assign(ipo=(pt.pos / pt.n * 100).round(1)).reset_index().rename(columns={
                'id': 'Trampa', 'barrio': 'Barrio', 'sector': 'Sector', 'tipo': 'Predio', 'n': 'Revisiones', 'pos': 'Positivas', 'huevos': 'Huevos', 'ipo': 'IPO %'})
            tt = tt[['Trampa', 'Sector', 'Barrio', 'Predio', 'Revisiones', 'Positivas', 'IPO %', 'Huevos']].sort_values('IPO %', ascending=False)
            st.dataframe(tt, hide_index=True, width='stretch', height=470, column_config=cfg)
            st.download_button('⬇ Ovitrampas (CSV)', tt.to_csv(index=False, sep=';').encode('utf-8-sig'), 'ovitrampas_trampas.csv', key='dl_o_tr')
    mm = r[r.fecha != ''].groupby(r.fecha.str[:7]).agg(n=('pos', 'size'), pos=('pos', 'sum'), h=('huevos', 'sum'))
    fig = go.Figure([go.Bar(x=mm.index, y=mm.h, name='Huevos', marker_color=C.mezclar('#ffffff', '#d26a1c', .55), yaxis='y2'),
                     go.Scatter(x=mm.index, y=(mm.pos / mm.n * 100).round(1), name='IPO %', mode='lines+markers', line=dict(color='#b23a48', width=2.4))])
    fig.update_layout(yaxis=dict(title='IPO %', range=[0, 100]), yaxis2=dict(title='Huevos', overlaying='y', side='right', showgrid=False))
    c1, c2 = st.columns([1.6, 1])
    with c1:
        grafico(M.estilo_fig(fig, 'IPO y huevos por mes', 340), 'ovitrampas_mensual')
    with c2:
        cl = pt.assign(ipo=pt.pos / pt.n * 100)
        cuenta = [int(((cl.ipo <= mx) & (cl.ipo > (C.CLASES_IPO[i - 1][1] if i else -1))).sum()) for i, (_, mx, _) in enumerate(C.CLASES_IPO)]
        fig = go.Figure(go.Bar(x=[t for t, _, _ in C.CLASES_IPO], y=cuenta, text=cuenta, textposition='outside', marker_color=[c_ for _, _, c_ in C.CLASES_IPO]))
        grafico(M.estilo_fig(fig, 'Trampas por clase de IPO', 340), 'ovitrampas_clases')
    st.download_button('⬇ IPO por barrio (CSV)', b.to_csv(index=False, sep=';').encode('utf-8-sig'), 'ipo_barrios.csv')


def seccion_ago():
    if not len(AGO):
        st.info('Todavía no hay registros de trampas AGO. Se cargan en **Cargar datos → Trampas AGO**.')
        return
    a = AGO[AGO.fecha != ''].copy()
    a['sector'] = sector_registros('ago', Almacen.version()).reindex(a.index).fillna('')
    meses = sorted(a.fecha.str[:7].unique())
    c = st.columns([2.3, 1.2, 1.1])
    d1, d2 = c[0].select_slider('Periodo (mes)', options=meses, value=(meses[0], meses[-1]), key='g_per') if len(meses) > 1 else (meses[0], meses[0])
    mun = c[1].selectbox('Municipio', ['Todos'] + [m_['nombre'] for m_ in C.MUNS], key='g_mun')
    fcs, sec, sec_nom = filtro_sector(c[2], mun, 'g_sec')
    r = a[(a.fecha.str[:7] >= d1) & (a.fecha.str[:7] <= d2) & ((a.mun == mun) if mun != 'Todos' else True) & ((a.sector == sec_nom) if sec else True)].copy()
    r['aedes'] = r.aedes1.fillna(0) + r.aedes2.fillna(0)
    r['trampa'] = r.mun + '|' + r.codigo.astype(str)
    ins = r[r.insp == 1]
    npos = int((ins.pos == 1).sum())
    ip = npos / len(ins) * 100 if len(ins) else 0
    k = st.columns(5)
    kpi(k[0], C.fmt(r.trampa.nunique()), f'Trampas AGO con registro ({C.fmt(int((r.visita.str.startswith("Instal")).sum()))} instalaciones)')
    kpi(k[1], C.fmt(len(ins)), 'Inspecciones realizadas')
    kpi(k[2], C.fmt(ip, 1) + ' %', f'Trampas positivas ({C.fmt(npos)} de {C.fmt(len(ins))} inspecciones)', C.col_ipo(ip))
    kpi(k[3], C.fmt(ins.aedes.sum()), f'Aedes capturados · {C.fmt(ins.aedes.sum() / len(ins), 2) if len(ins) else "0"} por trampa inspeccionada', '#b23a48')
    kpi(k[4], C.fmt(ins.otros.fillna(0).sum()), 'Otros mosquitos capturados', '#7d3c98')

    m = M.mapa_base(zoom=15)
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'bar'), excluir=('ver',))
    g = folium.FeatureGroup(name='Trampas AGO')
    ult = r.sort_values('fecha').dropna(subset=['lat', 'lon']).groupby('trampa').agg(
        lat=('lat', 'last'), lon=('lon', 'last'), barrio=('barrio', 'last'), mun=('mun', 'last'), uso=('uso', 'last'), lugar=('lugar_inst', 'last'),
        sector=('sector', 'last'))
    est = ins.groupby('trampa').agg(n=('pos', 'size'), pos=('pos', 'sum'), aedes=('aedes', 'sum'), otros=('otros', 'sum'))
    ult = ult.join(est, how='left')
    for t_, p in ult.iterrows():
        if pd.isna(p.n):
            col, txt = '#8a9bb0', 'Instalada, sin inspección en el periodo'
        elif p.pos > 0:
            col, txt = '#b23a48', f'Positiva en {int(p.pos)} de {int(p.n)} inspecciones · {int(p.aedes)} Aedes'
        else:
            col, txt = '#2f7d4f', f'Negativa ({int(p.n)} inspecciones)'
        folium.CircleMarker((p.lat, p.lon), radius=6 + min(10, math.sqrt(p.aedes or 0) * 2) if pd.notna(p.aedes) else 5, color='#102a43', weight=.8,
                            fill=True, fill_color=col, fill_opacity=.9,
                            tooltip=f'<b>AGO {t_.split("|")[1]}</b> · {p.barrio} ({p.mun})' + (f' · <b>{p.sector}</b>' if p.sector else '') + f'<br>{p.uso} · {p.lugar}<br>{txt}').add_to(g)
    g.add_to(m)
    capa_sectores(m, fcs, sec)
    M.leyenda(m, 'Trampas AGO', puntos=[('#b23a48', 'Positiva (tamaño según Aedes)'), ('#2f7d4f', 'Negativa'), ('#8a9bb0', 'Sin inspección en el periodo')],
              lineas=[(M.AZUL, 'Límite municipal'), ('#3b76fb', 'Barrio')] + ([(M.AZUL, 'Sector ETV (línea punteada; grueso = elegido)')] if fcs['features'] else []))
    if sec:
        m.fit_bounds(M.limites({'features': [f for f in fcs['features'] if f['properties']['sector'] == sec]}))
    elif len(ult) and mun == 'Todos':
        gm = ult.groupby('mun').size()
        sub = ult[ult.mun == gm.idxmax()]
        encuadrar_casco(m, 'Todos', list(zip(sub.lat, sub.lon)), 0.002)
    else:
        manzanas_mun(m, mun)
        encuadrar_casco(m, mun, list(zip(ult.lat, ult.lon)) if len(ult) else None, 0.002)
    if not len(r):
        sin_datos_mun(mun, 'registros de trampas AGO')
    c1, c2 = st.columns([1.7, 1])
    with c1:
        ver_mapa(m, 560, 'm_ago')
    with c2:
        clave_b = ins.barrio.where(ins.barrio != '', 'Sin barrio') + ' · ' + ins.mun
        b = ins.groupby(clave_b).agg(Trampas=('trampa', 'nunique'), Inspecciones=('pos', 'size'), Positivas=('pos', 'sum'), Aedes=('aedes', 'sum'))
        b['% positivas'] = (b.Positivas / b.Inspecciones * 100).round(1)
        b['Aedes por inspección'] = (b.Aedes / b.Inspecciones).round(2)
        b = b.sort_values('% positivas', ascending=False).reset_index()
        b.columns = ['Barrio · municipio'] + list(b.columns[1:])
        cfg = {'% positivas': st.column_config.ProgressColumn('% positivas', format='%.1f', min_value=0, max_value=100)}
        ins_s = ins[ins.sector != '']
        bs = ins_s.groupby([ins_s.mun, ins_s.sector]).agg(Trampas=('trampa', 'nunique'), Inspecciones=('pos', 'size'), Positivas=('pos', 'sum'),
                                                          Aedes=('aedes', 'sum')).reset_index()
        bs['% positivas'] = (bs.Positivas / bs.Inspecciones * 100).round(1)
        bs['Aedes por inspección'] = (bs.Aedes / bs.Inspecciones).round(2)
        bs = bs.sort_values(['mun', 'sector'], key=lambda x: x.map(lambda v: orden_sector(str(v).replace('Sector ', '')))).rename(columns={'mun': 'Municipio', 'sector': 'Sector'})
        t1, t2 = st.tabs(['Por sector', 'Por barrio'])
        with t1:
            if len(bs):
                st.dataframe(bs, hide_index=True, width='stretch', height=480, column_config=cfg)
                st.download_button('⬇ AGO por sector (CSV)', bs.to_csv(index=False, sep=';').encode('utf-8-sig'), 'ago_sectores.csv', key='dl_g_sec')
            else:
                st.caption('Sin inspecciones ubicadas en sectores ETV en este filtro.')
        with t2:
            st.dataframe(b, hide_index=True, width='stretch', height=480, column_config=cfg)
    c1, c2 = st.columns([1.6, 1])
    with c1:
        mm = ins.groupby(ins.fecha.str[:7]).agg(n=('pos', 'size'), pos=('pos', 'sum'), aedes=('aedes', 'sum'))
        fig = go.Figure([go.Bar(x=mm.index, y=(mm.aedes / mm.n).round(2), name='Aedes por inspección', marker_color=C.mezclar('#ffffff', '#b23a48', .55), yaxis='y2'),
                         go.Scatter(x=mm.index, y=(mm.pos / mm.n * 100).round(1), name='% trampas positivas', mode='lines+markers', line=dict(color=M.AZUL, width=2.4))])
        fig.update_layout(yaxis=dict(title='% positivas', range=[0, 100]), yaxis2=dict(title='Aedes por inspección', overlaying='y', side='right', showgrid=False))
        grafico(M.estilo_fig(fig, 'Positividad y Aedes por inspección, por mes', 340), 'ago_mensual')
    with c2:
        tot = {C.ETQ_AGO['aedes1']: ins.aedes1.fillna(0).sum(), C.ETQ_AGO['aedes2']: ins.aedes2.fillna(0).sum(), 'Otros mosquitos': ins.otros.fillna(0).sum()}
        fig = go.Figure(go.Bar(x=list(tot), y=list(tot.values()), text=[C.fmt(v) for v in tot.values()], textposition='outside',
                               marker_color=['#b23a48', '#d26a1c', '#7d3c98']))
        grafico(M.estilo_fig(fig, 'Mosquitos capturados', 340), 'ago_capturas')
    sinc = int(r.lat.isna().sum())
    st.markdown(f'<p class="nota">La positividad y las capturas se calculan sobre las inspecciones (no sobre las visitas de instalación). '
                f'{C.fmt(sinc) + " registros sin coordenadas no aparecen en el mapa. " if sinc else ""}'
                'Trampa AGO: ovitrampa grávida autocida, captura hembras adultas de Aedes.</p>', unsafe_allow_html=True)
    st.download_button('⬇ Trampas AGO por barrio (CSV)', b.to_csv(index=False, sep=';').encode('utf-8-sig'), 'ago_barrios.csv')


# =============================================================== 4. ENCUESTA LARVARIA
def pagina_encuesta():
    if not len(LARV):
        st.warning('Todavía no hay encuestas larvarias cargadas.')
        return
    L_ = LARV[LARV.fecha != '']
    meses = sorted(L_.fecha.str[:7].unique())
    ini = meses[max(0, len(meses) - 12)]
    c = st.columns([2.5, 1.2])
    d1, d2 = c[0].select_slider('Periodo (mes)', options=meses, value=(ini, meses[-1]), key='e_per') if len(meses) > 1 else (meses[0], meses[0])
    muns = sorted(x for x in L_.mun_n.unique() if x)
    mun = c[1].selectbox('Municipio', ['Todos'] + [m_['nombre'] for m_ in C.MUNS], key='e_mun')
    r = L_[(L_.fecha.str[:7] >= d1) & (L_.fecha.str[:7] <= d2) & ((L_.mun_n == mun) if mun != 'Todos' else True)]
    fb = FEB[(FEB.ini.str[:7] >= d1) & (FEB.ini.str[:7] <= d2) & ((FEB.mun_n == mun) if mun != 'Todos' else True)] if len(FEB) else FEB
    X = C.indices_larv(r)
    cb = C.clase_breteau(X['ib'])
    k = st.columns(6)
    kpi(k[0], C.fmt(X['n']), f'Viviendas visitadas ({C.fmt(X["cerradas"])} cerradas)')
    kpi(k[1], C.fmt(X['ib'], 1), 'Índice de Breteau (recipientes positivos por 100 viviendas)', M.AZUL if cb is None else C.CLASES_BRETEAU[cb][1])
    kpi(k[2], C.fmt(X['iv'], 1) + ' %', f'Índice de vivienda ({C.fmt(X["pos"])} positivas)')
    kpi(k[3], C.fmt(X['ir'], 1) + ('' if X['ir'] is None else ' %'), f'Índice de recipientes ({C.fmt(X["nI"])} con formulario completo)')
    kpi(k[4], C.fmt(X['pup']), 'Pupas encontradas' + (f' · {C.fmt(X["ppp"], 2)} por habitante' if X['ppp'] is not None else ''), '#b23a48')
    kpi(k[5], C.fmt(len(fb)), 'Pacientes con síntomas reportados', '#7d3c98')

    pb = {u: g for u, g in r[r.u.fillna('').str.startswith('B:')].groupby('u')}
    ixb = {u: C.indices_larv(g) for u, g in pb.items()}
    cl_col = lambda v: '#eef2f7' if v is None else C.CLASES_BRETEAU[C.clase_breteau(v)][1]
    m = M.mapa_base(zoom=14)
    M.coropleta(m, GEO['barrios'], lambda p: ixb[p['id']]['ib'] if p['id'] in ixb and ixb[p['id']]['n'] >= 10 else None, cl_col,
                lambda p, v: (f"<b>{p['nombre']}</b><br>Visitas: {ixb[p['id']]['n']} · positivas: {ixb[p['id']]['pos']}<br>Breteau: <b>{C.fmt(ixb[p['id']]['ib'], 1)}</b> · IV {C.fmt(ixb[p['id']]['iv'], 1)} %<br>Pupas: {C.fmt(ixb[p['id']]['pup'])}"
                              if p['id'] in ixb else f"<b>{p['nombre']}</b><br>Sin visitas en el periodo"), 'Índice de Breteau por barrio', opac=.55)
    M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab'), excluir=('bar',))
    gv = folium.FeatureGroup(name='Viviendas visitadas')
    P = r[[f'P{i}' for i in range(6)]].fillna(0).sum(axis=1)
    rr = r.assign(npos=P).dropna(subset=['lat', 'lon'])
    if len(rr) > 6000:
        rr = rr.sample(6000, random_state=1)
    for v in rr.itertuples():
        colr = ('#b23a48' if v.npos > 0 else '#2f7d4f') if v.estado in (1,) or pd.isna(v.estado) else '#8a9bb0'
        folium.CircleMarker((v.lat, v.lon), radius=3.5, color='#102a43', weight=.4, fill=True, fill_color=colr, fill_opacity=.95,
                            tooltip=f'{v.lugar} · {v.fecha}' + (f' · {int(v.npos)} recipientes positivos' if v.npos else '')).add_to(gv)
    gv.add_to(m)
    gf = folium.FeatureGroup(name='Pacientes con síntomas')
    cen = LUG.centros()
    for f_ in fb.itertuples() if len(fb) else []:
        p = (f_.lat, f_.lon) if pd.notna(f_.lat) else cen.get(f_.u)
        if p:
            folium.CircleMarker(p, radius=6, color='#ffffff', weight=2, fill=True, fill_color='#7d3c98',
                                fill_opacity=1, tooltip=f'Paciente con síntomas · inicio {f_.ini}').add_to(gf)
    gf.add_to(m)
    M.leyenda(m, 'Encuesta larvaria',
              puntos=[('#b23a48', 'Vivienda con recipientes positivos'), ('#2f7d4f', 'Inspeccionada sin positivos'), ('#8a9bb0', 'Cerrada o no inspeccionada'),
                      ('#7d3c98', 'Paciente con síntomas')],
              lineas=[(M.AZUL, 'Límite municipal')],
              poligonos=[(c_, 'Breteau ' + t) for t, c_ in C.CLASES_BRETEAU] + [('#eef2f7', 'Menos de 10 visitas')])
    manzanas_mun(m, mun)
    encuadrar_casco(m, mun if mun != 'Todos' else 'San José del Guaviare')
    if not len(r):
        sin_datos_mun(mun, 'visitas de encuesta larvaria')
    c1, c2 = st.columns([1.7, 1])
    with c1:
        ver_mapa(m, 580, 'm_larv')
    with c2:
        pl = {}
        for (u, lug), g in r.assign(_u=r.u.fillna('')).groupby(['_u', 'lugar']):
            nm = LUG.nombre(u) if u else (lug or 'Sin dato')
            pl.setdefault(nm, []).append(g)
        tl = []
        for nm, gs in pl.items():
            x = C.indices_larv(pd.concat(gs))
            if x['n'] >= 5:
                tl.append({'Barrio / vereda': nm, 'Visitas': x['n'], 'Positivas': x['pos'], 'IV %': round(x['iv'] or 0, 1),
                           'Breteau': round(x['ib'] or 0, 1), 'Pupas': int(x['pup'])})
        tdf = pd.DataFrame(tl).sort_values('Breteau', ascending=False) if tl else pd.DataFrame()
        if len(tdf):
            st.dataframe(tdf, hide_index=True, width='stretch', height=540)
        else:
            st.caption('Sin barrios o veredas con 5 o más visitas en este filtro.')
    c1, c2 = st.columns([1.6, 1])
    with c1:
        mm = {k_: C.indices_larv(g) for k_, g in r.groupby(r.fecha.str[:7])}
        ks = sorted(mm)
        fig = go.Figure([go.Bar(x=ks, y=[mm[x]['n'] for x in ks], name='Visitas', marker_color=C.mezclar('#ffffff', M.AZUL2, .35), yaxis='y2'),
                         go.Scatter(x=ks, y=[None if mm[x]['ib'] is None else round(mm[x]['ib'], 1) for x in ks], name='Índice de Breteau', mode='lines+markers', line=dict(color='#b23a48', width=2.4)),
                         go.Scatter(x=ks, y=[None if mm[x]['iv'] is None else round(mm[x]['iv'], 1) for x in ks], name='Índice de vivienda %', mode='lines+markers', line=dict(color='#d26a1c', width=2))])
        fig.update_layout(yaxis2=dict(title='Visitas', overlaying='y', side='right', showgrid=False))
        grafico(M.estilo_fig(fig, 'Índices por mes', 340), 'indices_larvarios_mes')
    with c2:
        pt = [float(r[f'P{i}'].fillna(0).sum()) for i in range(6)]
        pu = [float(r[f'U{i}'].fillna(0).sum()) for i in range(6)]
        nombres = [t['n'] for t in C.TIPOS_R]
        fig = go.Figure([go.Bar(y=nombres, x=pt, name='Recipientes positivos', orientation='h', marker_color='#d26a1c'),
                         go.Bar(y=nombres, x=pu, name='Pupas', orientation='h', marker_color='#b23a48')])
        grafico(M.estilo_fig(fig, 'Tipo de recipiente', 340), 'tipos_recipiente')
    sin_c = int(r.lat.isna().sum())
    st.markdown(f'<p class="nota">{C.fmt(sin_c) + " visitas sin coordenadas no aparecen como punto; cuentan en el índice de su barrio. " if sin_c else ""}'
                'Las visitas que llegaron sin respuestas del formulario se cuentan como inspeccionadas y sus recipientes positivos salen de las ramas, '
                'así que el índice de vivienda y el de Breteau son aproximados. Umbrales de Breteau de referencia OPS/OMS.</p>', unsafe_allow_html=True)
    if len(tdf):
        st.download_button('⬇ Índices por barrio/vereda (CSV)', tdf.to_csv(index=False, sep=';').encode('utf-8-sig'), 'indices_larvarios.csv')


# =============================================================== COLVOL
@st.cache_data(show_spinner=False)
def colvol_puntos():
    p = RAIZ / 'capas' / 'colvol.csv'
    if not p.exists():
        return pd.DataFrame(columns=['MUNICIPIO', 'VEREDA', 'ESTADO', 'LAT', 'LON', 'u', 'mun_u'])
    d = pd.read_csv(p, encoding='utf-8-sig')
    idx = C.Lugares._indice_pol(C.Lugares, GEO['veredas'], 'id')
    d['u'] = [sector_de(idx, r.LAT, r.LON, tol_m=300) for r in d.itertuples()]
    mv = {f['properties']['id']: f['properties']['mun'] for f in GEO['veredas']['features']}
    d['mun_u'] = d.u.map(mv).fillna(d.MUNICIPIO)
    return d


EST_CV = {'Activo': '#2f7d4f', 'Nuevo': '#005eb0', 'Inactivo': '#9aa5b1'}


def pagina_colvol():
    st.markdown('### Colaboradores voluntarios de malaria (COLVOL)')
    st.caption('Dónde están los puestos de diagnóstico comunitario y qué veredas con transmisión de malaria siguen sin un colaborador activo.')
    cv = colvol_puntos()
    if not len(cv):
        st.warning('No está la capa de COLVOL (datos/capas/colvol.csv).')
        return
    st.markdown('<div class="nota" style="background:#fff6e5;border:1px solid #f0c77a;color:#6b4a00;padding:8px 12px;border-radius:8px">'
                '<b>Ubicación aproximada.</b> Los puntos están digitalizados de una presentación y ubicados dentro de su vereda, no tomados en campo. '
                'Sirven para ver distribución y cobertura por vereda, no para medir distancias ni tiempos de desplazamiento.</div>', unsafe_allow_html=True)
    mal = CASOS[(CASOS.ev == 'malaria') & CASOS.u.str.startswith('V:')]
    an = sorted(mal.anio.dropna().unique().astype(int).tolist())
    c = st.columns([1.4, 1.4, 2])
    MUNN = [m_['nombre'] for m_ in C.MUNS]
    mun = c[0].selectbox('Municipio', [''] + MUNN, format_func=lambda x: x or 'Todo el departamento', key='cv_mun')
    PER = ['3'] + [str(a) for a in reversed(an)] + ['todo']
    per = c[1].selectbox('Casos de malaria', PER, key='cv_per',
                         format_func=lambda x: 'Últimos 3 años con datos' if x == '3' else 'Todos los años' if x == 'todo' else x)
    est = c[2].multiselect('Estado del COLVOL', list(EST_CV), default=list(EST_CV), key='cv_est')
    if per == '3':
        sel = an[-3:]
        eti = f'{sel[0]}–{sel[-1]}' if sel else ''
    elif per == 'todo':
        sel = an
        eti = f'{an[0]}–{an[-1]}' if an else ''
    else:
        sel = [int(per)]
        eti = per
    conteo = mal[mal.anio.isin(sel)].groupby('u').size().to_dict()
    ver = [f for f in GEO['veredas']['features'] if not mun or f['properties']['mun'] == mun]
    cvm = cv[(cv.mun_u == mun) if mun else cv.mun_u.notna()]
    activos = set(cv[cv.ESTADO != 'Inactivo'].u.dropna())
    alguno = set(cv.u.dropna())
    con_casos = [f for f in ver if conteo.get(f['properties']['id'])]
    sin_cv = [f for f in con_casos if f['properties']['id'] not in activos]
    tot = sum(conteo.get(f['properties']['id'], 0) for f in ver)
    cub = sum(conteo.get(f['properties']['id'], 0) for f in ver if f['properties']['id'] in activos)
    n = cvm.ESTADO.value_counts()
    k = st.columns(5)
    kpi(k[0], C.fmt(len(cvm)), 'COLVOL registrados' + (f' en {mun}' if mun else ''))
    kpi(k[1], f"{n.get('Activo', 0)} · {n.get('Nuevo', 0)} · {n.get('Inactivo', 0)}", 'activos · nuevos · inactivos')
    kpi(k[2], C.fmt(cvm[cvm.ESTADO != 'Inactivo'].u.dropna().nunique()), 'veredas con COLVOL activo o nuevo')
    kpi(k[3], f'{round(cub / tot * 100)} %' if tot else 's/d', f'de los casos de malaria {eti} ocurrieron en veredas con COLVOL activo')
    kpi(k[4], C.fmt(len(sin_cv)), f'veredas con casos {eti} sin COLVOL activo', '#b23a48')

    RAMPA = ['#fbe3e1', '#f4b3ad', '#e5766f', '#c8403f', '#8e1b2a']
    vals = sorted(v for v in (conteo.get(f['properties']['id'], 0) for f in ver) if v > 0)
    if vals:
        q = lambda p: vals[min(len(vals) - 1, int(p * len(vals)))]
        cortes = [q(.2), q(.4), q(.6), q(.8), vals[-1]]
        cortes = [x for i, x in enumerate(cortes) if i == 0 or x > cortes[i - 1]]
    else:
        cortes = [1]

    def clase(v):
        for i, x in enumerate(cortes):
            if v <= x:
                return i
        return len(cortes) - 1

    m = M.mapa_base()
    fc = {'type': 'FeatureCollection', 'features': ver}

    def tt(p, v):
        ps = cv[cv.u == p['id']]
        return (f"<b>{p['nombre']}</b> ({p['mun']})<br>Casos de malaria {eti}: <b>{v or 0}</b><br>"
                + ('COLVOL: ' + ', '.join(ps.ESTADO) if len(ps) else '<b style="color:#b23a48">Sin COLVOL registrado</b>'))
    M.coropleta(m, fc, lambda p: conteo.get(p['id'], 0), lambda v: RAMPA[clase(v)] if v else '#ffffff', tt, 'Casos de malaria por vereda', opac=.85)
    M.capas_ref(m, GEO, REF, encendidas=('muni',), excluir=('ver', 'bar', 'sec', 'mzs'))
    g = folium.FeatureGroup(name='COLVOL')
    for r in cvm[cvm.ESTADO.isin(est)].itertuples():
        nc = conteo.get(r.u, 0) if r.u else 0
        folium.CircleMarker([r.LAT, r.LON], radius=7, color='#ffffff', weight=2, fill=True, fill_color=EST_CV.get(r.ESTADO, '#555'), fill_opacity=1,
                            tooltip=f'<b>COLVOL {r.ESTADO.lower()}</b><br>Vereda {r.VEREDA}<br>{r.MUNICIPIO}<br>Casos de malaria {eti}: <b>{nc}</b><br>'
                                    '<span style="color:#5b6b7c;font-size:11px">Ubicación aproximada dentro de la vereda</span>').add_to(g)
    g.add_to(m)
    prev = 0
    tramos = []
    for i, x in enumerate(cortes):
        tramos.append((RAMPA[i], f'{x}' if prev + 1 == x else f'{prev + 1}–{x}'))
        prev = x
    M.leyenda(m, f'COLVOL y malaria {eti}', puntos=[(c_, f'COLVOL {s.lower()}') for s, c_ in EST_CV.items()],
              lineas=[(M.AZUL, 'Límite municipal')], poligonos=tramos + [('#ffffff', 'Sin casos')])
    m.fit_bounds(M.limites(fc) if mun else M.limites(GEO['municipios']))
    c1, c2 = st.columns([1.6, 1])
    with c1:
        ver_mapa(m, 600, f'm_colvol_{mun}_{per}')
    with c2:
        st.markdown('**Veredas con malaria sin COLVOL activo**')
        gap = pd.DataFrame([{'Vereda': f['properties']['nombre'], 'Municipio': f['properties']['mun'], f'Casos {eti}': conteo[f['properties']['id']],
                             'COLVOL inactivo': 'Sí' if f['properties']['id'] in alguno else ''} for f in sin_cv])
        if len(gap):
            gap = gap.sort_values(f'Casos {eti}', ascending=False)
            st.dataframe(gap, hide_index=True, width='stretch', height=560,
                         column_config={f'Casos {eti}': st.column_config.ProgressColumn(f'Casos {eti}', format='%d', min_value=0, max_value=int(gap[f'Casos {eti}'].max()))})
        else:
            st.caption('Todas las veredas con casos tienen COLVOL activo.')
    c1, c2 = st.columns(2)
    with c1:
        st.markdown('**Cobertura por municipio**')
        filas = []
        for mn in MUNN:
            P = cv[cv.mun_u == mn]
            V = [f for f in GEO['veredas']['features'] if f['properties']['mun'] == mn and conteo.get(f['properties']['id'])]
            Vc = [f for f in V if f['properties']['id'] in activos]
            tc = sum(conteo[f['properties']['id']] for f in V)
            tcc = sum(conteo[f['properties']['id']] for f in Vc)
            filas.append({'Municipio': mn, 'Activos': int((P.ESTADO == 'Activo').sum()), 'Nuevos': int((P.ESTADO == 'Nuevo').sum()),
                          'Inactivos': int((P.ESTADO == 'Inactivo').sum()), 'Veredas con casos': len(V), 'Con COLVOL': len(Vc),
                          '% casos cubiertos': round(tcc / tc * 100) if tc else None})
        st.dataframe(pd.DataFrame(filas), hide_index=True, width='stretch',
                     column_config={'% casos cubiertos': st.column_config.NumberColumn(format='%d %%')})
    with c2:
        st.markdown('**Listado de COLVOL**')
        lst = cvm[cvm.ESTADO.isin(est)].assign(Casos=lambda d: d.u.map(lambda u: conteo.get(u, 0) if u else 0))
        lst = lst[['MUNICIPIO', 'VEREDA', 'ESTADO', 'Casos']].rename(columns={'MUNICIPIO': 'Municipio', 'VEREDA': 'Vereda', 'ESTADO': 'Estado', 'Casos': f'Casos {eti}'})
        st.dataframe(lst.sort_values(['Municipio', 'Vereda']), hide_index=True, width='stretch', height=380)
        st.download_button('⬇ Listado COLVOL (CSV)', lst.to_csv(index=False, sep=';').encode('utf-8-sig'), 'COLVOL_malaria_Guaviare.csv')
    st.markdown('<p class="nota">Fuente: geodatabase PNEET_Guaviare_SSG, capa MAL_COLVOL_puntos_aprox., Secretaría de Salud del Guaviare (EPSG:9377). '
                'Casos: SIVIGILA 465 cargado en la app, solo los ubicados en vereda o resguardo. La vereda de cada COLVOL se toma por su ubicación '
                'dentro del polígono (tolerancia 300 m).</p>', unsafe_allow_html=True)


# =============================================================== MICRO TERRITORIALIZACIÓN
CRITERIOS_MTZ = {
    'dengue': ('Aedes aegypti (urbano y peridoméstico)',
               'Foco activo: casos en el año de corte; persistente: además casos en 4 o más de los últimos 5 años; residual: casos en los 2 años '
               'anteriores sin casos en el año de corte; histórico: solo casos más antiguos. Rural: prioridad 1 = foco activo persistente o activo en el '
               'cuartil superior de casos de los últimos 3 años (entre los focos activos); prioridad 2 = activo, o residual con casos en 2 o más de los últimos 5 años; '
               'prioridad 3 = otros residuales; prioridad 4 = vigilancia (histórico o sin casos). '
               'Urbano: prioridad 1 = foco activo con tasa anual de los últimos 3 años en el tercio superior de la cabecera o, en San José, estrato '
               'Aedes alto o muy alto (MT06).'),
    'malaria': ('Anopheles darlingi y otros Anopheles (criaderos en caños y lagunas)',
                'Clasificación de focos (Plan Nacional de Eliminación 2025–2031): activo = casos en el año de corte; persistente = además casos en cada uno '
                'de los 3 años anteriores; residual no activo = casos en los 3 años anteriores sin casos en el año de corte; eliminado = 3 o más años sin casos. '
                'Pf = P. falciparum + mixta, meta de eliminación. Barrios: casos con procedencia urbana; Anopheles no se mantiene en el casco urbano '
                'denso, verificar infección en zona rural.'),
    'leish': ('Lutzomyia spp. (selvático, peridoméstico en bordes de bosque)',
              'Transmisión selvática y ocupacional: la unidad de intervención es la vereda. Foco activo: casos en el año de corte; persistente: además en 4 '
              'o más de los últimos 5 años; residual: casos en los 2 años anteriores sin el año de corte. Prioridad 1 = activo persistente o activo con '
              'carga alta. Los casos con barrio urbano de procedencia suelen infectarse en zona rural: se muestran como referencia para búsqueda de casos '
              'y educación, no como foco urbano.'),
    'apt': ('Perro y gato',
            'Agresiones por animales potencialmente transmisores de rabia por barrio o vereda de procedencia. Exposición según ficha SIVIGILA 300 '
            '(no exposición, leve, grave). Meta del plan 2025–2031: eliminar la rabia humana transmitida por perros (vacunación canina y felina, '
            'tenencia responsable, manejo oportuno de exposiciones graves).'),
}
EV_MTZ = {'dengue': 'Dengue (210, 220, 580)', 'malaria': 'Malaria (465)', 'leish': 'Leishmaniasis (420, 430, 440)', 'apt': 'Agresiones por animales (300)'}


def pagina_mtz():
    st.markdown('### Micro territorialización PNEET')
    st.caption('Clasificación de veredas, resguardos y barrios que se recalcula sola con cada cargue de SIVIGILA.')
    evs = [e for e in EV_MTZ if (CASOS.ev == e).any()] if len(CASOS) else []
    if not evs:
        st.warning('No hay casos de SIVIGILA cargados.')
        return
    c = st.columns([1.5, 1.8, 1])
    ev = c[0].selectbox('Evento', evs, format_func=EV_MTZ.get, key='mt_ev')
    AMB = ['Rural departamental (veredas y resguardos)'] + [f'Casco urbano de {m_["nombre"]}' for m_ in C.MUNS]
    amb = c[1].selectbox('Ámbito', AMB, key='mt_amb')
    an = anios_ev(ev)
    Y = int(c[2].selectbox('Año de corte', [str(a) for a in reversed(an)], key='mt_y'))
    rural = amb.startswith('Rural')
    mun = None if rural else amb.replace('Casco urbano de ', '')
    info = C.EV[ev]

    d = CASOS[(CASOS.ev == ev) & (CASOS.anio <= Y)]
    d = d[d.u.str.startswith('V:')] if rural else d[d.u.str.startswith('B:')]
    anios_casos = {u: g.groupby('anio').size().to_dict() for u, g in d.groupby('u')}
    pf = d[(d.anio == Y) & d.det.isin(['Falciparum', 'Mixta'])].groupby('u').size().to_dict() if ev == 'malaria' else {}
    graves = d[(d.anio == Y) & d.det.astype(str).str.startswith('Grave')].groupby('u').size().to_dict() if ev == 'apt' else {}
    if rural:
        fc = GEO['veredas']
        unidades = [{'id': f['properties']['id'], 'nombre': f['properties']['nombre'], 'mun': f['properties']['mun'],
                     'tipo': f['properties'].get('tipo') or 'Vereda'} for f in fc['features']]
        pob = POB_VER
        estr = {}
    else:
        fc = barrios_mun(mun)
        if not fc['features']:
            st.info(f'No hay capa de barrios de {mun}.')
            return
        unidades = [{'id': f['properties']['id'], 'nombre': f['properties']['nombre'], 'mun': mun, 'tipo': 'Barrio'} for f in fc['features']]
        pob = {f['properties']['id']: f['properties'].get('pob') for f in fc['features']}
        estr = {f['properties']['id']: f['properties'].get('estrato') for f in fc['features']}
    df, cat, bandera = C.microterritorializar(unidades, anios_casos, Y, ev, 'rural' if rural else 'urbano', pob, estr, pf, graves, an)
    nom_cat = {k: n for k, n, _ in cat}
    col_cat = {k: c_ for k, _, c_ in cat}
    df['Categoría'] = df.clase.map(nom_cat)

    # indicadores por categoría
    cnt = df.clase.value_counts()
    k = st.columns(len(cat))
    for i, (kk, n, c_) in enumerate(cat):
        kpi(k[i], C.fmt(int(cnt.get(kk, 0))), n.split(': ')[-1], c_ if kk not in ('P4', 'SIN', 'C0') else M.GRIS)

    # mapa
    m = M.mapa_base()
    reg = {r.id: r for r in df.itertuples()}

    def tt(p, v):
        r = reg.get(p['id'])
        if r is None:
            return p.get('nombre', '')
        x = (f"<b>{r.nombre}</b> · {r.tipo} ({r.mun})<br><b>{nom_cat.get(r.clase, '')}</b><br>"
             f"Casos {Y}: {r.casos_Y} · {Y - 2}–{Y}: {r.casos_rec} · años con casos {Y - 4}–{Y}: {r.anios5}/5")
        if not rural and r.tasa is not None and not pd.isna(r.tasa):
            x += f"<br>Tasa anual {Y - 2}–{Y}: {C.fmt(r.tasa, 1)} por 1.000 hab."
        if ev == 'malaria':
            x += f"<br>P. falciparum + mixta {Y}: {r.pf_Y}"
        if ev == 'apt':
            x += f"<br>Exposiciones graves {Y}: {r.graves}"
        return x
    M.coropleta(m, fc, lambda p: reg[p['id']].clase if p['id'] in reg else None, lambda v: col_cat.get(v, '#e6ebf1'), tt, 'Micro territorialización', opac=.8)
    if rural:
        M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab'), excluir=('ver', 'bar'), pesadas=('rios',))
    else:
        M.capas_ref(m, GEO, REF, encendidas=('muni', 'ver'), excluir=('bar', 'cab'), pesadas=('rios',))
    cen = LUG.centros()
    g = folium.FeatureGroup(name=bandera or 'Marca')
    nb = 0
    for r in df[df.bandera].itertuples():
        ll = cen.get(r.id)
        if ll:
            folium.CircleMarker(ll, radius=6 if rural else 7, color='#ffffff', weight=2, fill=True, fill_color='#102a43', fill_opacity=1,
                                tooltip=f'{r.nombre}: {bandera}').add_to(g)
            nb += 1
    g.add_to(m)
    if not rural:  # tasa o casos escritos debajo del barrio
        for r in df[df.casos_rec > 0].itertuples():
            ll = cen.get(r.id)
            if ll is None:
                continue
            txt = f'{C.fmt(r.tasa, 1)}' if (ev == 'dengue' and r.tasa is not None and not pd.isna(r.tasa)) else f'{r.casos_rec}'
            folium.Marker(ll, icon=folium.DivIcon(html=f'<div style="transform:translate(-50%,10px);font:700 10.5px Segoe UI,Arial;color:#102a43;'
                                                     f'text-shadow:0 0 3px #fff,0 0 3px #fff;white-space:nowrap">{txt}</div>')).add_to(m)
    M.leyenda(m, f'{info["nombre"]} · {Y}', puntos=[('#102a43', bandera)] if bandera else [],
              lineas=[(M.AZUL, 'Límite municipal')] + ([('#6b7f95', 'Límite de vereda (contexto rural)')] if not rural else []) + [('#4a90c2', 'Ríos (drenaje doble)')],
              poligonos=[(c_, n) for _, n, c_ in cat],
              nota=None if rural else ('Número bajo el barrio: tasa anual por 1.000 hab.' if ev == 'dengue' else f'Número bajo el barrio: casos {Y - 2}–{Y}'))
    if rural:
        m.fit_bounds(M.limites(GEO['municipios']))
    else:
        m.fit_bounds(M.limites(fc))
    c1, c2 = st.columns([1.7, 1])
    with c1:
        ver_mapa(m, 640, f'm_mtz_{ev}_{rural}')
    with c2:
        if ev == 'malaria' and rural:
            top = df[df.act].sort_values('casos_Y', ascending=False).head(15)
            st.markdown(f'**Focos activos con más casos en {Y}**')
            lst = pd.DataFrame({'Unidad': top.nombre, 'Municipio': top.mun, f'Casos {Y}': top.casos_Y, 'Pf': top.pf_Y, 'Clase': top['Categoría']})
        elif cat is C.PRIORIDADES:
            top = df[df.clase == 'P1'].sort_values('tasa' if not rural else 'casos_rec', ascending=False)
            st.markdown(f'**Prioridad 1 ({len(top)})**')
            lst = pd.DataFrame({'Unidad': top.nombre, 'Municipio': top.mun, f'Casos {Y - 2}–{Y}': top.casos_rec, 'Años con casos': top.anios5.astype(str) + '/5'})
            if not rural:
                lst['Tasa x 1.000/año'] = top.tasa.round(1)
        else:
            top = df[df.total > 0].sort_values(['casos_Y' if ev == 'apt' else 'casos_rec', 'total'], ascending=False).head(15)
            st.markdown('**Unidades con más casos**')
            lst = pd.DataFrame({'Unidad': top.nombre, 'Municipio': top.mun, f'Casos {Y}': top.casos_Y, f'{Y - 2}–{Y}': top.casos_rec, 'Total': top.total})
            if ev == 'apt':
                lst['Graves'] = top.graves
        if len(lst):
            st.dataframe(lst, hide_index=True, width='stretch', height=560)
        else:
            st.caption('Sin unidades en esta categoría.')

    c1, c2 = st.columns([1, 1.2])
    with c1:
        if rural:
            st.markdown('**Unidades rurales por municipio**')
            pv = pd.crosstab(df.mun, df.clase).reindex(columns=[k_ for k_, _, _ in cat], fill_value=0)
            pv.columns = [nom_cat[k_].split(': ')[-1].replace('Prioridad ', 'P') for k_ in pv.columns]
            pv.index.name = 'Municipio'
            pv['Unidades'] = pv.sum(axis=1)
            pv.loc['Total'] = pv.sum()
            st.dataframe(pv, width='stretch')
        else:
            st.markdown('**Barrios por categoría**')
            st.dataframe(pd.DataFrame({'Categoría': [n for _, n, _ in cat], 'Barrios': [int(cnt.get(k_, 0)) for k_, _, _ in cat]}),
                         hide_index=True, width='stretch')
    with c2:
        dd = d.copy()
        dd['mun_u'] = dd.u.map(LUG.mun_de_unidad)
        if rural:
            tab = dd.groupby(['anio', 'mun_u']).size().unstack(fill_value=0).reindex(an[:an.index(Y) + 1] if Y in an else an, fill_value=0)
            fig = go.Figure([go.Bar(x=[str(a) for a in tab.index], y=tab[mn], name=mn, marker_color=M.PAL[i % len(M.PAL)]) for i, mn in enumerate(tab.columns)])
            fig.update_layout(barmode='stack')
            titulo = 'Casos rurales por año (ubicados en vereda)'
        else:
            dd = dd[dd.mun_u == mun]
            ya = dd.groupby('anio').size().reindex(an[:an.index(Y) + 1] if Y in an else an, fill_value=0)
            fig = go.Figure(go.Bar(x=[str(a) for a in ya.index], y=ya.values, text=ya.values, textposition='outside', marker_color=info['color']))
            titulo = 'Casos urbanos por año (ubicados en barrio)'
        grafico(M.estilo_fig(fig, titulo, 330), f'mtz_{ev}_anios')

    exp = df[['nombre', 'tipo', 'mun', 'Categoría', 'casos_Y', 'casos_rec', 'anios5', 'total', 'pob', 'tasa', 'pf_Y', 'graves', 'bandera']].rename(columns={
        'nombre': 'Unidad', 'tipo': 'Tipo', 'mun': 'Municipio', 'casos_Y': f'Casos {Y}', 'casos_rec': f'Casos {Y - 2}-{Y}', 'anios5': f'Años con casos {Y - 4}-{Y}',
        'total': 'Casos totales', 'pob': 'Población', 'tasa': f'Tasa anual {Y - 2}-{Y} x 1.000', 'pf_Y': f'Pf {Y}', 'graves': f'Exposiciones graves {Y}',
        'bandera': bandera or 'Marca'})
    if ev != 'malaria':
        exp = exp.drop(columns=[f'Pf {Y}'])
    if ev != 'apt':
        exp = exp.drop(columns=[f'Exposiciones graves {Y}'])
    with st.expander(f'Tabla completa ({len(exp)} unidades)'):
        st.dataframe(exp, hide_index=True, width='stretch', height=420)
    nombre_arch = f'MTZ_{ev}_{"rural" if rural else C.norm(mun).replace(" ", "_")}_{Y}.csv'
    st.download_button('⬇ Micro territorialización (CSV)', exp.to_csv(index=False, sep=';').encode('utf-8-sig'), nombre_arch)
    vec, crit = CRITERIOS_MTZ[ev]
    fuentes = d.drop_duplicates('_clave')['_origen'].value_counts().to_dict()
    st.markdown(f'<p class="nota"><b>Criterios.</b> {crit}<br><b>Vector:</b> {vec}. <b>Fuente:</b> SIVIGILA ({EV_MTZ[ev]}), años '
                f'{min(an)}–{Y}; población DANE 2026 (barrios) y veredas SISBEN 2020. Se recalcula con cada cargue de SIVIGILA; '
                f'casos sin vereda o barrio (sin ubicar o solo cabecera) no entran en la clasificación.'
                + (f' {C.fmt(nb)} unidades con marca.' if nb else '') + '</p>', unsafe_allow_html=True)
    if ev == 'malaria' and 2025 not in an:
        st.warning('La base de malaria no trae casos de 2025: con eso ningún foco puede salir "persistente". Cargue el SIVIGILA de malaria de 2025 '
                   'para que la clasificación quede completa.')


# =============================================================== SECTORES ETV POR MUNICIPIO
def _area_ha(geom):
    """Área aproximada en hectáreas (proyección local)."""
    tot = 0.0
    for an in M.anillos(geom):
        if len(an) < 3:
            continue
        P = C.proyector(an[0][1])
        xy = [P(y, x) for x, y in an]
        tot += abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(xy, xy[1:] + xy[:1]))) / 2
    return tot / 1e4


@st.cache_data(show_spinner=False)
def sectores_mun(mun):
    fc = {'type': 'FeatureCollection', 'features': [f for f in REF.get('sectores', {}).get('features', []) if f['properties']['mun'] == mun]}
    idx = C.Lugares._indice_pol(C.Lugares, fc, 'sector') if fc['features'] else []
    return fc, idx


def sector_de(idx, lat, lon, tol_m=0):
    """Sector que contiene el punto. Con tol_m > 0, si no cae en ninguno, el sector más cercano a menos de tol_m metros
    (sirve para trampas sobre la vía o en el borde, por fuera del polígono simplificado)."""
    if lat is None or lon is None or pd.isna(lat) or pd.isna(lon):
        return None
    for x0, y0, x1, y1, an, s in idx:
        if x0 <= lon <= x1 and y0 <= lat <= y1 and any(C.Lugares._dentro(lon, lat, r) for r in an):
            return s
    if not tol_m:
        return None
    P = C.proyector(lat)
    px, py = P(lat, lon)
    mejor, dmin = None, tol_m
    g = tol_m / 111000 * 1.5
    for x0, y0, x1, y1, an, s in idx:
        if not (x0 - g <= lon <= x1 + g and y0 - g <= lat <= y1 + g):
            continue
        for r in an:
            pts = [P(y, x) for x, y in r]
            for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
                dx, dy = bx - ax, by - ay
                t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / ((dx * dx + dy * dy) or 1e-9)))
                d = math.hypot(px - ax - t * dx, py - ay - t * dy)
                if d < dmin:
                    mejor, dmin = s, d
    return mejor


@st.cache_data(show_spinner='Asignando registros a los sectores…')
def asignar_sectores(mun, version):
    """Sector de cada registro con coordenadas (casos, ovitrampas, encuesta, AGO) y población por sector."""
    _, idx = sectores_mun(mun)
    out = {}
    for nombre, df in (('casos', CASOS), ('ovi', OVI), ('larv', LARV), ('ago', AGO)):
        if not len(df):
            out[nombre] = pd.Series(dtype=object)
            continue
        sub = df.dropna(subset=['lat', 'lon'])
        la0, lo0 = LUG.unidades.get('C:' + C.norm(mun), {}).get('ll', (0, 0))
        cerca = (sub.lat - la0).abs() < .08
        cerca &= (sub.lon - lo0).abs() < .08
        sub = sub[cerca]
        out[nombre] = pd.Series([sector_de(idx, a_, b_, tol_m=150) for a_, b_ in zip(sub.lat, sub.lon)], index=sub.index)
    pob = {}
    for la, lo, pp in GEO['manzanas']:
        s = sector_de(idx, la, lo)
        if s:
            pob[s] = pob.get(s, 0) + pp
    out['pob'] = pob
    return out


def orden_sector(s):
    return (0, int(s)) if str(s).isdigit() else (1, str(s))


def ovi_periodo(ov, anio):
    """Revisiones de ovitrampa del año elegido; si ese año no tiene revisiones, todas."""
    if anio and len(ov):
        x = ov[ov.fecha.str[:4] == str(anio)]
        if len(x):
            return x, str(anio)
    return ov, 'todo el periodo'


def resumen_trampas(ov):
    if not len(ov):
        return pd.DataFrame(columns=['id', 'lat', 'lon', 'barrio', 'tipo', 'n', 'pos', 'huevos', 'f1', 'f2'])
    return ov.sort_values('fecha').groupby('id').agg(lat=('lat', 'last'), lon=('lon', 'last'), barrio=('barrio', 'last'), tipo=('tipo', 'last'),
                                                     n=('pos', 'size'), pos=('pos', 'sum'), huevos=('huevos', 'sum'),
                                                     f1=('fecha', 'min'), f2=('fecha', 'max')).reset_index()


def capa_ovitrampas(m, ov, anio, nombre='Ovitrampas', show=True):
    ov, _ = ovi_periodo(ov, anio)
    tr = resumen_trampas(ov)
    if not len(tr):
        return tr
    g = folium.FeatureGroup(name=nombre, show=show)
    for p in tr.itertuples():
        v = p.pos / p.n * 100
        folium.CircleMarker((p.lat, p.lon), radius=5.5, color='#7d3c98', weight=2, fill=True, fill_color=C.col_ipo(v), fill_opacity=1,
                            tooltip=f'<b>Ovitrampa {p.id}</b> · {p.barrio or ""}<br>{p.tipo or ""}<br>Revisiones: {p.n} · positivas: {int(p.pos)}<br>'
                                    f'<b>IPO {v:.0f} %</b> · huevos: {C.fmt(p.huevos)}<br>{p.f1} a {p.f2}').add_to(g)
    g.add_to(m)
    return tr


def detalle_sector(mun, s, nombre, fc, T, asig, ev, anio, an):
    """Ficha de un sector: indicadores, mapa con manzanas, casos y ovitrampas, tablas y series."""
    fila = T[T._s == s].iloc[0]
    feat = next(f for f in fc['features'] if f['properties']['sector'] == s)
    info = C.EV[ev]
    fv = lambda v, nd=1: 's/d' if v is None or pd.isna(v) else C.fmt(v, 0 if float(v).is_integer() else nd)
    cs_all = CASOS.loc[asig['casos'][asig['casos'] == s].index]
    cs_all = cs_all[cs_all.ev == ev]
    cs = cs_all[cs_all.anio == anio] if anio else cs_all
    ov_all = OVI.loc[asig['ovi'][asig['ovi'] == s].index] if len(asig['ovi']) else OVI.iloc[:0]
    ov, per_ov = ovi_periodo(ov_all, anio)
    lv = LARV.loc[asig['larv'][asig['larv'] == s].index] if len(asig['larv']) else LARV.iloc[:0]
    ag = AGO.loc[asig['ago'][asig['ago'] == s].index] if len(asig['ago']) else AGO.iloc[:0]
    ipo = ov.pos.mean() * 100 if len(ov) else None

    k = st.columns(6)
    kpi(k[0], fv(fila['Viviendas']), f"Viviendas · {fv(fila['Manzanas'])} manzanas · {fv(fila['Área (ha)'])} ha")
    kpi(k[1], fv(fila['Población 2026']), 'Población 2026 (manzanas DANE)')
    kpi(k[2], fv(fila['Casos']), f"Casos de {info['nombre'].lower()} {anio or '(todos los años)'} · {fv(fila['Casos x 1.000 hab.'], 2)} por 1.000 hab.", info['color'])
    kpi(k[3], (fv(ipo) + ' %') if ipo is not None else 's/d', f"IPO ovitrampas ({per_ov}) · {C.fmt(ov.id.nunique())} trampas, {C.fmt(len(ov))} revisiones",
        C.col_ipo(ipo) if ipo is not None else M.AZUL)
    kpi(k[4], fv(fila['Breteau']), f"Índice de Breteau ({fv(fila['Visitas encuesta'])} visitas)", '#b23a48')
    kpi(k[5], (fv(fila['AGO positivas %']) + ' %') if pd.notna(fila['AGO positivas %']) else 's/d',
        f"Trampas AGO positivas ({fv(fila['Inspecciones AGO'])} inspecciones)", '#7d3c98')
    if fila['Barrios']:
        st.caption('Barrios: ' + fila['Barrios'])

    # manzanas del sector y casos por manzana
    mz = {'type': 'FeatureCollection', 'features': [dict(f, properties={**f['properties'], '_k': i}) for i, f in enumerate(
        f for f in REF.get('manzanas_sector', {}).get('features', []) if f['properties']['mun'] == mun and f['properties']['sector'] == s)]}
    ixm = C.Lugares._indice_pol(C.Lugares, mz, '_k') if mz['features'] else []
    por_mz = {}
    for la, lo in zip(cs.lat, cs.lon):
        k_ = sector_de(ixm, la, lo)
        if k_ is not None:
            por_mz[k_] = por_mz.get(k_, 0) + 1
    mx = max(por_mz.values()) if por_mz else 1

    m = M.mapa_base(zoom=16)
    otros = {'type': 'FeatureCollection', 'features': [f for f in fc['features'] if f['properties']['sector'] != s]}
    if otros['features']:
        folium.GeoJson(otros, name='Otros sectores', style_function=lambda f: {'color': '#8a9bb0', 'weight': 1, 'fillColor': '#eef2f7', 'fillOpacity': .3},
                       tooltip=folium.GeoJsonTooltip(['nombre'], labels=False)).add_to(m)
    if mz['features']:
        M.coropleta(m, mz, lambda p: por_mz.get(p['_k'], 0), lambda v: '#f4f7fb' if not v else C.mezclar('#ffffff', info['color'], .3 + .7 * v / mx),
                    lambda p, v: f"<b>Manzana {p['manzana']}</b> · {p['barrio']}<br>Viviendas: {fv(pd.to_numeric(p.get('viviendas'), errors='coerce'))}<br>Casos: <b>{v}</b>",
                    'Casos por manzana', opac=.75)
    folium.GeoJson(feat, name=nombre, style_function=lambda f: {'color': M.AZUL, 'weight': 3.5, 'fill': False}, interactive=False).add_to(m)
    M.capas_ref(m, GEO, REF, encendidas=('bar',), excluir=('ver', 'sec', 'mzs', 'cab', 'muni'))
    g = folium.FeatureGroup(name=f'Casos de {info["nombre"].lower()}')
    for r in cs.itertuples():
        folium.CircleMarker((r.lat, r.lon), radius=3.5, color='#102a43', weight=.6, fill=True, fill_color=info['color'], fill_opacity=1,
                            tooltip=f'{r.anio} SE {r.sem}').add_to(g)
    g.add_to(m)
    tr = capa_ovitrampas(m, ov_all, anio)
    if len(ag):
        ga = folium.FeatureGroup(name='Trampas AGO')
        for r in ag[ag.insp == 1].itertuples():
            folium.CircleMarker((r.lat, r.lon), radius=5, color='#102a43', weight=1.5, fill=True, fill_color='#b23a48' if r.pos == 1 else '#2f7d4f',
                                fill_opacity=.9, tooltip=f'AGO {r.codigo} · {r.fecha} · {"positiva" if r.pos == 1 else "negativa"}').add_to(ga)
        ga.add_to(m)
    if len(lv):
        gl = folium.FeatureGroup(name='Encuesta larvaria', show=False)
        P_ = lv[[f'P{i}' for i in range(6)]].fillna(0).sum(axis=1)
        for (la, lo), p_ in zip(zip(lv.lat, lv.lon), P_):
            folium.CircleMarker((la, lo), radius=2.5, weight=0, fill=True, fill_color='#d26a1c' if p_ else '#9cc9a5', fill_opacity=.9).add_to(gl)
        gl.add_to(m)
    M.leyenda(m, nombre, puntos=[(info['color'], f'Caso de {info["nombre"].lower()}'), ('#7d3c98', 'Ovitrampa (relleno según IPO)')]
              + ([('#b23a48', 'AGO positiva'), ('#2f7d4f', 'AGO negativa')] if len(ag) else []),
              lineas=[(M.AZUL, 'Límite del sector'), ('#3b76fb', 'Barrio')],
              poligonos=[(C.mezclar('#ffffff', info['color'], .5), 'Manzana con casos (más oscuro = más casos)'), ('#f4f7fb', 'Manzana sin casos'),
                         ('#eef2f7', 'Otros sectores')],
              nota='Relleno de la ovitrampa: verde 0 %, amarillo 1–20 %, naranja 21–60 %, rojo más de 60 %.')
    m.fit_bounds(M.limites({'features': [feat]}))
    c1, c2 = st.columns([1.6, 1])
    with c1:
        ver_mapa(m, 620, f'm_sec_{s}')
    with c2:
        t1, t2 = st.tabs([f'Ovitrampas ({len(tr)})', f'Manzanas ({len(mz["features"])})'])
        with t1:
            if len(tr):
                to = tr.assign(IPO=(tr.pos / tr.n * 100).round(1)).rename(columns={'id': 'Trampa', 'barrio': 'Barrio', 'tipo': 'Predio', 'n': 'Revisiones',
                                                                                 'pos': 'Positivas', 'huevos': 'Huevos', 'f2': 'Última revisión'})
                to = to[['Trampa', 'Barrio', 'Predio', 'Revisiones', 'Positivas', 'IPO', 'Huevos', 'Última revisión']].sort_values('IPO', ascending=False)
                st.dataframe(to, hide_index=True, width='stretch', height=520,
                             column_config={'IPO': st.column_config.ProgressColumn('IPO %', format='%.1f', min_value=0, max_value=100)})
                st.download_button('⬇ Ovitrampas del sector (CSV)', to.to_csv(index=False, sep=';').encode('utf-8-sig'), f'ovitrampas_{C.norm(mun)}_{s}.csv')
                st.caption(f'Periodo: {per_ov}.')
            else:
                st.info('No hay ovitrampas con coordenadas dentro de este sector.')
        with t2:
            tm = pd.DataFrame([{'Barrio': f['properties']['barrio'], 'Manzana': f['properties']['manzana'],
                                'Viviendas': pd.to_numeric(f['properties'].get('viviendas'), errors='coerce'), 'Casos': por_mz.get(f['properties']['_k'], 0)}
                               for f in mz['features']])
            if len(tm):
                tm.loc[tm.Viviendas > 1000, 'Viviendas'] = None
                tm = tm.sort_values(['Casos', 'Barrio'], ascending=[False, True])
                st.dataframe(tm, hide_index=True, width='stretch', height=520,
                             column_config={'Casos': st.column_config.ProgressColumn('Casos', format='%d', min_value=0, max_value=max(1, int(tm.Casos.max())))})
                st.download_button('⬇ Manzanas del sector (CSV)', tm.to_csv(index=False, sep=';').encode('utf-8-sig'), f'manzanas_{C.norm(mun)}_{s}.csv')
            else:
                st.info('Este sector no tiene manzanas en la capa de manzanas por sector.')
    c1, c2, c3 = st.columns(3)
    with c1:
        ya = cs_all.groupby('anio').size().reindex(an, fill_value=0)
        fig = go.Figure(go.Bar(x=[str(x) for x in an], y=ya.values, text=ya.values, textposition='outside',
                               marker_color=[info['color'] if x == anio else C.mezclar('#ffffff', info['color'], .5) for x in an]))
        grafico(M.estilo_fig(fig, f'{info["nombre"]} por año en el sector', 300), f'sector_{s}_anios')
    with c2:
        if anio:
            sw = cs.groupby('sem').size().reindex(range(1, 54), fill_value=0)
            fig = go.Figure(go.Bar(x=list(sw.index), y=sw.values, marker_color=info['color']))
            grafico(M.estilo_fig(fig, f'Casos por semana, {anio}', 300), f'sector_{s}_semanas')
        else:
            st.caption('Elija un año para ver la curva por semana.')
    with c3:
        if len(ov_all):
            mm = ov_all[ov_all.fecha != ''].groupby(ov_all.fecha.str[:7]).agg(n=('pos', 'size'), pos=('pos', 'sum'), h=('huevos', 'sum'))
            fig = go.Figure([go.Bar(x=mm.index, y=mm.h, name='Huevos', marker_color=C.mezclar('#ffffff', '#d26a1c', .55), yaxis='y2'),
                             go.Scatter(x=mm.index, y=(mm.pos / mm.n * 100).round(1), name='IPO %', mode='lines+markers', line=dict(color='#7d3c98', width=2.4))])
            fig.update_layout(yaxis=dict(title='IPO %', range=[0, 100]), yaxis2=dict(title='Huevos', overlaying='y', side='right', showgrid=False))
            grafico(M.estilo_fig(fig, 'Ovitrampas del sector por mes', 300), f'sector_{s}_ipo')
        else:
            st.caption('Sin revisiones de ovitrampas con coordenadas en este sector.')


def pagina_sectores():
    st.markdown('### Sectores ETV por municipio')
    c = st.columns([1.3, 1.1, 1.1, .9, 1.5])
    mun = c[0].selectbox('Municipio', [m_['nombre'] for m_ in C.MUNS], key='s_mun')
    fc, idx = sectores_mun(mun)
    secs = sorted((f['properties']['sector'] for f in fc['features']), key=orden_sector)
    nom_sec = {f['properties']['sector']: f['properties'].get('nombre') or f"Sector {f['properties']['sector']}" for f in fc['features']}
    sector = c[1].selectbox('Sector', ['Todos'] + secs, format_func=lambda s: 'Todos los sectores' if s == 'Todos' else nom_sec[s],
                            key=f's_sec_{C.norm(mun)}', disabled=not secs)
    if not fc['features']:
        st.info(f'{mun} no tiene sectorización ETV en la geodatabase. Si la tienen, envíen la capa de sectores (y de manzanas por sector) para agregarla.')
        m = M.mapa_base()
        M.capas_ref(m, GEO, REF, encendidas=('muni', 'cab', 'bar'), excluir=('ver',))
        manzanas_mun(m, mun)
        encuadrar_casco(m, mun)
        ver_mapa(m, 520, 'm_sec0')
        return
    evp = [e for e in C.EV if (CASOS.ev == e).any()]
    ev = c[2].selectbox('Evento', evp, index=evp.index('dengue') if 'dengue' in evp else 0, format_func=lambda e: C.EV[e]['nombre'], key='s_ev')
    an = anios_ev(ev)
    anio = c[3].selectbox('Año', ['Todos'] + [str(x) for x in reversed(an)], index=1 if an else 0, key='s_an')
    anio = None if anio == 'Todos' else int(anio)
    INDS = {'sector': 'Sector (un color por sector)', 'casos': 'Casos del evento', 'tasa': 'Casos por 1.000 hab.', 'viv': 'Viviendas', 'pob': 'Población 2026',
            'ipo': 'IPO ovitrampas (%)', 'ib': 'Índice de Breteau', 'ago': 'Trampas AGO positivas (%)'}
    ind = c[4].selectbox('Colorear sectores por', list(INDS), format_func=INDS.get, key='s_ind', disabled=sector != 'Todos')
    asig = asignar_sectores(mun, Almacen.version())

    # manzanas por sector: viviendas, manzanas y barrios
    mzs = pd.DataFrame([f['properties'] for f in REF.get('manzanas_sector', {}).get('features', []) if f['properties']['mun'] == mun])
    filas = []
    for f in fc['features']:
        p = f['properties']
        s = p['sector']
        mz = mzs[mzs.sector == s] if len(mzs) else mzs
        viv_mz = pd.to_numeric(mz.viviendas, errors='coerce') if len(mz) else pd.Series(dtype=float)
        viv_sec = pd.to_numeric(p.get('viviendas'), errors='coerce')
        # si el conteo por manzana no es creíble (más de 1.000 viviendas en una manzana), se usa el total del sector
        viv = viv_sec if (len(viv_mz) == 0 or viv_mz.notna().sum() == 0 or viv_mz.max() > 1000) and pd.notna(viv_sec) else viv_mz.sum()
        barrios = ', '.join(sorted({b for b in mz.barrio if b})) if len(mz) else p.get('barrios', '')
        cs = CASOS.loc[asig['casos'][asig['casos'] == s].index]
        cs = cs[(cs.ev == ev) & ((cs.anio == anio) if anio else True)]
        ov = OVI.loc[asig['ovi'][asig['ovi'] == s].index] if len(asig['ovi']) else OVI.iloc[:0]
        lv = LARV.loc[asig['larv'][asig['larv'] == s].index] if len(asig['larv']) else LARV.iloc[:0]
        ag = AGO.loc[asig['ago'][asig['ago'] == s].index] if len(asig['ago']) else AGO.iloc[:0]
        ag = ag[ag.insp == 1] if len(ag) else ag
        pob = asig['pob'].get(s, 0)
        n_an = 1 if anio else max(1, len(an))
        ix = C.indices_larv(lv) if len(lv) else {'n': 0, 'ib': None}
        filas.append({'Sector': p.get('nombre') or f'Sector {s}', '_s': s, 'Viviendas': int(viv) if pd.notna(viv) else None,
                      'Manzanas': int(len(mz)) if len(mz) else pd.to_numeric(p.get('manzanas'), errors='coerce'),
                      'Área (ha)': round(_area_ha(f['geometry']), 1), 'Población 2026': round(pob),
                      'Casos': len(cs), 'Casos x 1.000 hab.': round(len(cs) / pob * 1000 / n_an, 2) if pob else None,
                      'Revisiones ovitrampa': len(ov), 'IPO %': round(ov.pos.mean() * 100, 1) if len(ov) else None,
                      'Visitas encuesta': ix['n'], 'Breteau': round(ix['ib'], 1) if ix['ib'] is not None and ix['n'] >= 10 else None,
                      'Inspecciones AGO': len(ag), 'AGO positivas %': round((ag.pos == 1).mean() * 100, 1) if len(ag) else None,
                      'Nivel (PNEET)': (p.get('riesgo') or '').capitalize(), 'Barrios': barrios})
    T = pd.DataFrame(filas).sort_values('_s', key=lambda s: s.map(orden_sector))
    for c_ in ('Viviendas', 'Manzanas', 'Casos x 1.000 hab.', 'IPO %', 'Breteau', 'AGO positivas %'):
        T[c_] = pd.to_numeric(T[c_], errors='coerce')
    fmt_v = lambda v: 's/d' if v is None or pd.isna(v) else C.fmt(v, 0 if float(v).is_integer() else 1)
    col_ind = {'sector': 'Casos', 'casos': 'Casos', 'tasa': 'Casos x 1.000 hab.', 'viv': 'Viviendas', 'pob': 'Población 2026', 'ipo': 'IPO %', 'ib': 'Breteau', 'ago': 'AGO positivas %'}[ind]
    valores = dict(zip(T._s, T[col_ind]))
    vv = sorted(v for v in valores.values() if v is not None and pd.notna(v) and v > 0)
    base = {'ipo': '#7d3c98', 'ib': '#b23a48', 'ago': '#b23a48', 'viv': M.AZUL2, 'pob': M.AZUL2}.get(ind, C.EV[ev]['color'])
    cortes = [vv[min(len(vv) - 1, int(q * len(vv)))] for q in (.25, .5, .75)] + [vv[-1]] if vv else []

    def color(v):
        if v is None or pd.isna(v):
            return '#e6ebf1'
        if v == 0 or not cortes:
            return '#f4f7fb'
        return C.mezclar('#ffffff', base, [.3, .55, .8, 1][next((i for i, q in enumerate(cortes) if v <= q), 3)])

    if sector != 'Todos':
        detalle_sector(mun, sector, nom_sec[sector], fc, T, asig, ev, anio, an)
        st.markdown('#### Comparación con los demás sectores')
        Tm = T.drop(columns='_s')
        st.dataframe(Tm.style.apply(lambda r: ['background-color:#d8e8f7' if r['Sector'] == nom_sec[sector] else '' for _ in r], axis=1),
                     hide_index=True, width='stretch')
        st.download_button('⬇ Tabla por sector (CSV)', Tm.to_csv(index=False, sep=';').encode('utf-8-sig'), f'sectores_{C.norm(mun)}.csv')
        return
    k = st.columns(4)
    kpi(k[0], C.fmt(len(T)), 'Sectores ETV')
    kpi(k[1], C.fmt(T.Viviendas.sum()), f'Viviendas en {C.fmt(T.Manzanas.sum())} manzanas')
    kpi(k[2], C.fmt(T['Población 2026'].sum()), 'Población 2026 (manzanas DANE)')
    kpi(k[3], C.fmt(T.Casos.sum()), f'Casos de {C.EV[ev]["nombre"].lower()} {anio or "(todos los años)"} ubicados en sectores', C.EV[ev]['color'])

    t = st.columns(4)
    ver_ovi = t[0].toggle('Ovitrampas', value=False, key='s_t_ovi')
    ver_ago = t[1].toggle('Trampas AGO', value=False, key='s_t_ago')
    ver_bar = t[2].toggle('Barrios', value=False, key='s_t_bar')
    ver_mz = t[3].toggle('Manzanas', value=False, key='s_t_mz')
    PALS = ['#4e79a7', '#f28e2b', '#59a14f', '#e15759', '#76b7b2', '#edc948', '#b07aa1', '#ff9da7', '#9c755f', '#86bcb6', '#d37295', '#8cd17d']
    col_sec = {s_: PALS[i % len(PALS)] for i, s_ in enumerate(T._s)}
    por_sector = ind == 'sector'
    m = M.mapa_base(zoom=15)
    fill = (lambda p: col_sec[p['sector']]) if por_sector else (lambda p: color(valores.get(p['sector'])))
    borde = (lambda p: C.mezclar(col_sec[p['sector']], '#000000', .35)) if por_sector else (lambda p: M.AZUL)
    resumen = T.set_index('_s').to_dict('index')
    fc2 = {'type': 'FeatureCollection', 'features': [dict(f, properties={**f['properties'], '_f': fill(f['properties']), '_b': borde(f['properties']),
        '_t': (f"<b>{f['properties'].get('nombre')}</b><br>Viviendas: {fmt_v(resumen[f['properties']['sector']]['Viviendas'])} · "
               f"población: {fmt_v(resumen[f['properties']['sector']]['Población 2026'])}<br>Casos: {resumen[f['properties']['sector']]['Casos']}"
               + ('' if por_sector else f"<br>{INDS[ind]}: <b>{fmt_v(valores.get(f['properties']['sector']))}</b>"))}) for f in fc['features']]}
    folium.GeoJson(fc2, name='Sectores ETV', style_function=lambda f: {'color': f['properties']['_b'], 'weight': 2.6, 'fillColor': f['properties']['_f'],
                                                                      'fillOpacity': .5 if por_sector else .75},
                   highlight_function=lambda f: {'weight': 4, 'fillOpacity': .7}, tooltip=folium.GeoJsonTooltip(['_t'], labels=False)).add_to(m)
    if ver_mz:
        mz_fc = {'type': 'FeatureCollection', 'features': [f for f in REF.get('manzanas_sector', {}).get('features', []) if f['properties']['mun'] == mun]}
        folium.GeoJson(mz_fc, name='Manzanas', style_function=lambda f: {'color': '#ffffff', 'weight': .8, 'fill': False},
                       tooltip=folium.GeoJsonTooltip(['sector', 'barrio', 'manzana'], aliases=['Sector', 'Barrio', 'Manzana'])).add_to(m)
    M.capas_ref(m, GEO, REF, encendidas=('muni',) + (('bar',) if ver_bar else ()), excluir=('ver', 'sec', 'mzs', 'cab') + (() if ver_bar else ('bar',)))
    if ver_ovi:
        ovs = OVI.loc[asig['ovi'].dropna().index] if len(asig['ovi']) else OVI.iloc[:0]
        tr = resumen_trampas(ovi_periodo(ovs, anio)[0])
        g = folium.FeatureGroup(name='Ovitrampas')
        for p in tr.itertuples():
            v = p.pos / p.n * 100
            folium.CircleMarker((p.lat, p.lon), radius=4, color='#ffffff', weight=1, fill=True, fill_color=C.col_ipo(v), fill_opacity=1,
                                tooltip=f'Ovitrampa {p.id} · IPO {v:.0f} % ({p.n} rev.)').add_to(g)
        g.add_to(m)
    if ver_ago and len(asig['ago']):
        ags = AGO.loc[asig['ago'].dropna().index]
        ags = ags[ags.insp == 1]
        g = folium.FeatureGroup(name='Trampas AGO')
        for r_ in ags.itertuples():
            folium.CircleMarker((r_.lat, r_.lon), radius=4, color='#102a43', weight=1, fill=True, fill_color='#b23a48' if r_.pos == 1 else '#2f7d4f',
                                fill_opacity=1, tooltip=f'AGO {r_.codigo} · {"positiva" if r_.pos == 1 else "negativa"}').add_to(g)
        g.add_to(m)
    for f in fc['features']:
        an_ = M.anillos(f['geometry'])[0]
        la = sum(y for _, y in an_) / len(an_)
        lo = sum(x for x, _ in an_) / len(an_)
        bc = col_sec[f['properties']['sector']] if por_sector else M.AZUL
        folium.Marker((la, lo), icon=folium.DivIcon(html=f'<div style="transform:translate(-50%,-50%);display:inline-block;background:#fff;border:2px solid {bc};'
                                                         f'border-radius:12px;padding:1px 7px;font:700 12px Segoe UI,Arial;color:#102a43;white-space:nowrap;'
                                                         f'box-shadow:0 1px 3px rgba(0,0,0,.3)">{f["properties"]["sector"]}</div>')).add_to(m)
    puntos = []
    if ver_ovi:
        puntos += [(c_, f'Ovitrampa IPO {t_}') for t_, _, c_ in C.CLASES_IPO]
    if ver_ago:
        puntos += [('#b23a48', 'AGO positiva'), ('#2f7d4f', 'AGO negativa')]
    lineas = [(M.AZUL, 'Límite municipal')] + ([('#3b76fb', 'Barrio')] if ver_bar else [])
    if por_sector:
        pol = []  # los colores de los sectores van en la franja de arriba del mapa, para no tapar el mapa
        st.markdown('<div style="display:flex;flex-wrap:wrap;gap:6px;margin:4px 0 6px">' + ''.join(
            f'<span style="display:inline-flex;align-items:center;gap:5px;border:1px solid #c9d3de;border-radius:14px;padding:2px 9px;font-size:12.5px">'
            f'<span style="width:12px;height:12px;border-radius:3px;background:{col_sec[s_]};display:inline-block"></span>{nom_sec[s_]}</span>' for s_ in T._s)
            + '</div>', unsafe_allow_html=True)
    else:
        pol, prev = [], 0
        for i, q in enumerate(cortes):
            pol.append((C.mezclar('#ffffff', base, [.3, .55, .8, 1][i]), f'{C.fmt(prev, 1)}–{C.fmt(q, 1)}'))
            prev = q
        pol += [('#f4f7fb', '0'), ('#e6ebf1', 'Sin dato')]
    if puntos or pol:
        M.leyenda(m, 'Convenciones' if por_sector else INDS[ind], puntos=puntos, lineas=lineas, poligonos=pol)
    nucleo = {'features': [f for f in REF.get('manzanas_sector', {}).get('features', []) if f['properties']['mun'] == mun]}
    m.fit_bounds(M.limites(nucleo if nucleo['features'] else fc))  # se encuadra el casco urbano (manzanas), no los sectores rurales grandes
    c1, c2 = st.columns([1.7, 1])
    with c1:
        ver_mapa(m, 620, 'm_sec')
    with c2:
        if por_sector:
            res = T[['Sector', 'Viviendas', 'Población 2026', 'Casos', 'Casos x 1.000 hab.', 'IPO %']].copy()
            for c_ in res.columns[1:]:
                res[c_] = pd.to_numeric(res[c_], errors='coerce').astype(float)
            st.markdown('**Resumen por sector**')
            st.dataframe(res, hide_index=True, width='stretch', height=560, column_config={
                'Viviendas': st.column_config.NumberColumn(format='localized'), 'Población 2026': st.column_config.NumberColumn(format='localized'),
                'Casos': st.column_config.NumberColumn(format='%d'), 'Casos x 1.000 hab.': st.column_config.NumberColumn(format='%.2f'),
                'IPO %': st.column_config.NumberColumn(format='%.1f')})
            st.caption('Elija un sector arriba para ver su ficha con manzanas, ovitrampas y series.')
        else:
            fig = go.Figure(go.Bar(y=T.Sector[::-1], x=T[col_ind][::-1], orientation='h', text=[fmt_v(v) for v in T[col_ind][::-1]],
                                   textposition='outside', marker_color=[color(v) if pd.notna(v) and v else '#c9d3de' for v in T[col_ind][::-1]]))
            grafico(M.estilo_fig(fig, f'{INDS[ind]} por sector', 600, leyenda_abajo=False), f'sectores_{C.norm(mun)}_{ind}')
    with st.expander('Tabla completa por sector (viviendas, población, casos, ovitrampas, encuesta, AGO, barrios)'):
        Tm = T.drop(columns='_s')
        st.dataframe(Tm, hide_index=True, width='stretch', column_config={'Barrios': st.column_config.TextColumn('Barrios', width='large')})
        st.download_button('⬇ Tabla por sector (CSV)', Tm.to_csv(index=False, sep=';').encode('utf-8-sig'), f'sectores_{C.norm(mun)}.csv')
    st.markdown('<p class="nota">Casos, ovitrampas, encuesta larvaria y trampas AGO se asignan al sector por sus coordenadas '
                '(las que quedan a menos de 150 m del borde, por ejemplo sobre la vía, se asignan al sector más cercano); '
                'los registros sin coordenadas no entran en esta tabla. El índice de Breteau se calcula solo con 10 o más visitas en el sector. La población 2026 sale de las manzanas DANE cuyo centro cae en el sector. '
                'Nivel (PNEET): clasificación de riesgo de la sectorización de San José.</p>', unsafe_allow_html=True)


# =============================================================== 5. VISOR DE CAPAS
CAPAS_VISOR = {
    'muni': 'Límites municipales', 'cab': 'Cabeceras municipales', 'ver': 'Veredas (límite)', 'vert': 'Veredas: población y territorio', 'resg': 'Resguardos indígenas', 'rios': 'Ríos (drenaje doble)',
    'bar': 'Barrios (cabeceras municipales)', 'sec': 'Sectores ETV', 'mzs': 'Manzanas por sector ETV',
    'manz': 'Manzanas DANE con población 2026', 'ipm': 'Vulnerabilidad IPM por manzana', 'pred': 'Predios rurales (catastro, San José)',
}


def pagina_capas():
    st.markdown('### Visor de capas de referencia')
    st.caption('Capas de la geodatabase PNEET (MAGNA-SIRGAS origen nacional, convertidas a WGS84 para la web).')
    c = st.columns([3, 1.3])
    sel = c[0].multiselect('Capas', list(CAPAS_VISOR), default=['muni', 'cab', 'vert', 'bar', 'sec', 'mzs'], format_func=CAPAS_VISOR.get, key='v_capas')
    zona = c[1].selectbox('Ir a', ['Todo el departamento', 'San José del Guaviare (casco urbano)', 'El Retorno (casco urbano)', 'Calamar (casco urbano)',
                                   'Miraflores (casco urbano)'], key='v_zona')
    pred = []
    if 'pred' in sel:
        pv = predios_por_vereda()
        vers = sorted((v for v in pv if v), key=LUG.nombre)
        vv = st.multiselect('Veredas para ver predios (son más de 12.000: elija una o varias)', vers, format_func=LUG.nombre, key='v_ver',
                            max_selections=6)
        for v in vv:
            pred += pv.get(v, [])
    tema = None
    TEMAS = {'pob': ('Población SISBEN 2020', 'hab.'), 'p0_5': ('Población de 0 a 5 años', 'hab.'), 'p60': ('Población de 60 años o más', 'hab.'),
             'bosque_pct': ('Bosque 2023 (% del área)', '%'), 'def_ha': ('Deforestación 2013–2024', 'ha'), 'def_2024': ('Deforestación 2024', 'ha')}
    if 'vert' in sel:
        tema = st.radio('Veredas: indicador', list(TEMAS), format_func=lambda k: TEMAS[k][0], horizontal=True, key='v_tema')
    m = M.mapa_base()
    if tema:
        vals = sorted(f['properties'].get(tema) or 0 for f in REF['veredas']['features'])
        vals = [v for v in vals if v > 0]
        qs = [vals[min(len(vals) - 1, int(p * len(vals)))] for p in (.2, .4, .6, .8)] + [vals[-1]] if vals else [1]
        base = '#2f7d4f' if tema == 'bosque_pct' else '#b23a48' if tema.startswith('def') else M.AZUL2
        colv = lambda v: '#f4f7fb' if not v else C.mezclar('#ffffff', base, [.25, .45, .65, .82, 1][next((i for i, q in enumerate(qs) if v <= q), 4)])
        M.coropleta(m, REF['veredas'], lambda p: p.get(tema) or 0, colv,
                    lambda p, v: (f"<b>{p['nombre']}</b> ({p['mun']})<br>Población 2020: {C.fmt(p.get('pob'))} (0–5 años {C.fmt(p.get('p0_5'))}, 60+ {C.fmt(p.get('p60'))})<br>"
                                  f"Área: {C.fmt(p.get('area_ha'))} ha · bosque 2023: {C.fmt(p.get('bosque_pct'), 1)} %<br>"
                                  f"Deforestación 2013–2024: {C.fmt(p.get('def_ha'))} ha (2024: {C.fmt(p.get('def_2024'))} ha)"
                                  + (f"<br>ZRC: {p['zrc']}" if p.get('zrc') else '') + (f"<br>Resguardo: {p['resg']}" if p.get('resg') else '')
                                  + (f"<br>PNN: {p['pnn']}" if p.get('pnn') else '')), TEMAS[tema][0], opac=.8)
    pesadas = tuple(k for k in ('manz', 'ipm', 'resg', 'rios') if k in sel)
    excl = tuple(k for k in ('muni', 'cab', 'ver', 'bar', 'sec', 'mzs') if k not in sel)
    M.capas_ref(m, GEO, REF, encendidas=tuple(sel), excluir=excl, pesadas=pesadas)
    if pred:
        folium.GeoJson({'type': 'FeatureCollection', 'features': pred}, name='Predios rurales',
                       style_function=lambda f: {'color': '#6d4c41' if f['properties']['tipo'] == 'Formal' else '#c2185b', 'weight': .8,
                                                 'fillColor': '#d7ccc8' if f['properties']['tipo'] == 'Formal' else '#f8bbd0', 'fillOpacity': .35},
                       tooltip=folium.GeoJsonTooltip(['codigo', 'tipo', 'ha'], aliases=['Código catastral', 'Catastro', 'Hectáreas'])).add_to(m)
    puntos, lineas, pols = [], [], []
    if 'cab' in sel:
        puntos.append((M.AZUL, 'Cabecera municipal'))
    if 'muni' in sel:
        lineas.append((M.AZUL, 'Límite municipal'))
    if 'bar' in sel:
        lineas.append(('#3b76fb', 'Barrio'))
    if 'ver' in sel:
        lineas.append(('#6b7f95', 'Vereda'))
    if tema:
        prev = 0
        for i, q in enumerate(qs):
            pols.append((C.mezclar('#ffffff', base, [.25, .45, .65, .82, 1][i]), f'{TEMAS[tema][0]}: {C.fmt(prev)}–{C.fmt(q)} {TEMAS[tema][1]}'))
            prev = q
    if 'sec' in sel:
        pols.append((C.mezclar('#ffffff', M.PAL[1], .3), 'Sector ETV'))
    if 'mzs' in sel:
        pols.append(('#e3e8eb', 'Manzana por sector'))
    if 'manz' in sel:
        pols.append(('#9db9fb', 'Manzana DANE (más oscuro = más población)'))
    if 'ipm' in sel:
        pols += [('#b23a48', 'IPM alto'), ('#e3a33a', 'IPM medio'), ('#9cc9a5', 'IPM bajo'), ('#e6ebf1', 'IPM sin dato')]
    if 'resg' in sel:
        pols.append(('#e8d5ba', 'Resguardo indígena'))
    if 'rios' in sel:
        pols.append(('#a9d0ec', 'Río'))
    if pred:
        pols += [('#d7ccc8', 'Predio formal'), ('#f8bbd0', 'Predio informal')]
    M.leyenda(m, 'Convenciones', puntos=puntos, lineas=lineas, poligonos=pols)
    if pred:
        xs = [x for f in pred for x, _ in M.anillos(f['geometry'])[0]]
        ys = [y for f in pred for _, y in M.anillos(f['geometry'])[0]]
        m.fit_bounds([[min(ys), min(xs)], [max(ys), max(xs)]])
    elif zona == 'Todo el departamento':
        m.fit_bounds(M.limites(GEO['municipios']))
    else:
        nom = zona.split(' (')[0]
        ll = next(u['ll'] for u in LUG.unidades.values() if u.get('tipo') == 'Cabecera' and u['mun'] == nom)
        m.fit_bounds([[ll[0] - .012, ll[1] - .014], [ll[0] + .012, ll[1] + .014]])
    ver_mapa(m, 680, 'm_capas')
    if pred:
        dfp = pd.DataFrame([f['properties'] for f in pred])
        st.caption(f'{C.fmt(len(dfp))} predios: {C.fmt(int((dfp.tipo == "Formal").sum()))} formales y {C.fmt(int((dfp.tipo == "Informal").sum()))} informales · '
                   f'{C.fmt(dfp.ha.sum(), 1)} ha.')
    st.markdown('<p class="nota">Fuente: geodatabase PNEET Guaviare (Secretaría de Salud, 2026): DANE (municipios, manzanas y población), IGAC (catastro rural), '
                'sectorización ETV de la Secretaría de Salud, Agencia Nacional de Tierras (resguardos), IGAC (drenajes).</p>', unsafe_allow_html=True)


# =============================================================== 6. CARGAR DATOS
@st.cache_data(show_spinner='Leyendo el archivo…', max_entries=6)
def leer_subido(nombre, datos_):
    return C.leer_tabla(nombre, datos_)


def selector_columnas(df, campos, etiquetas, auto, prefijo, obligatorios):
    cols = ['— no viene —'] + list(df.columns)
    m = {}
    with st.expander('Revisar a qué columna corresponde cada dato', expanded=bool([c for c in obligatorios if c not in auto])):
        cc = st.columns(3)
        for i, c in enumerate(campos):
            v = cc[i % 3].selectbox(etiquetas[c] + (' *' if c in obligatorios else ''), cols,
                                    index=cols.index(auto[c]) if c in auto else 0, key=prefijo + c)
            if v != '— no viene —':
                m[c] = v
    return m


def guardar_lote(tipo, partes: dict, archivo):
    barra = st.progress(0.0, 'Guardando…')
    for i, (k, df) in enumerate(partes.items()):
        barra.progress(i / len(partes), f'Guardando {k}…')
        partes[k] = df.drop(columns=[c for c in df.columns if c.startswith('_')], errors='ignore')
    barra.progress(.5, 'Guardando (un solo envío)…')
    almacen.guardar_lote(tipo, partes, archivo)
    barra.progress(1.0, 'Listo')
    st.cache_data.clear()


def pagina_cargar():
    clave = secreto('CLAVE_CARGUE')
    if not clave:
        st.error('Falta configurar la clave de cargue (CLAVE_CARGUE) en los secretos de la app. Vea el README.')
        return
    if not st.session_state.get('cargue_ok'):
        st.markdown('### Acceso para cargar datos')
        c = st.text_input('Clave de cargue', type='password', key='clave_cargue')
        if c and hmac.compare_digest(c, str(clave)):
            st.session_state.cargue_ok = True
            st.rerun()
        elif c:
            st.error('Clave incorrecta.')
        return
    st.caption(almacen.probar_github())
    t1, t2, t6, t3, t4, t5 = st.tabs(['SIVIGILA (casos)', 'Ovitrampas / OviLab', 'Trampas AGO', 'Encuesta larvaria (Epicollect5)', 'Datos en la base', 'Sin ubicar'])
    with t1:
        cargar_sivigila()
    with t2:
        cargar_ovi()
    with t6:
        cargar_ago()
    with t3:
        cargar_ec5()
    with t4:
        datos_en_base()
    with t5:
        sin_ubicar()
    if st.button('Cerrar sesión de cargue'):
        st.session_state.cargue_ok = False
        st.rerun()


def cargar_sivigila():
    st.markdown('Suba la exportación de SIVIGILA (Excel .xls/.xlsx o CSV). Cada **evento y año** del archivo reemplaza lo que haya en la base para ese evento y año. '
                'Se excluyen los descartados (ajuste 6 o D) y los casos procedentes de otros departamentos.')
    f = st.file_uploader('Archivo de SIVIGILA', type=['xls', 'xlsx', 'csv', 'txt'], key='up_s')
    if not f:
        return
    try:
        df = leer_subido(f.name, f.getvalue())
    except Exception as e:
        st.error(f'No se pudo leer el archivo: {e}')
        return
    st.caption(f'{C.fmt(len(df))} filas, {len(df.columns)} columnas.')
    auto = C.mapear_cols(df, C.CAMPOS_SIVIGILA)
    m = selector_columnas(df, C.CAMPOS_SIVIGILA, C.ETQ_SIVIGILA, auto, 'cs_', ['anio', 'semana', 'municipio'])
    forz = st.selectbox('Si el archivo no trae columna de evento, todo es de:', ['— usar la columna de evento —'] + list(C.EV),
                        format_func=lambda e: C.EV[e]['nombre'] if e in C.EV else e)
    forz = forz if forz in C.EV else None
    faltan = [C.ETQ_SIVIGILA[c] for c in ('anio', 'semana', 'municipio') if c not in m]
    if 'evento' not in m and not forz:
        faltan.append('Evento')
    if 'lugar' not in m and 'barrio' not in m:
        faltan.append('Vereda o barrio')
    if faltan:
        st.error('Falta indicar la columna de: ' + ', '.join(faltan))
        return
    proc, desc = C.procesar_sivigila(df, m, LUG, forz)
    if not len(proc):
        st.error('Ninguna fila es de malaria, dengue, leishmaniasis, chikunguña o zika con año y semana válidos.')
        return
    proc['k'] = proc.ev + '_' + proc.anio.astype(str)
    hoy = CASOS.groupby('_clave').size() if len(CASOS) else pd.Series(dtype=int)
    orig = CASOS.groupby('_clave')['_origen'].first() if len(CASOS) else pd.Series(dtype=str)
    res = proc.groupby('k').agg(Casos=('u', 'size'), Sin_ubicar=('u', lambda s: int(s.str.startswith('X:').sum()))).reset_index()
    res.insert(0, 'Reemplazar', True)
    res['Evento y año'] = res.k.map(lambda k: f'{C.EV[k.split("_")[0]]["nombre"]} {k.split("_")[1]}')
    res['Hoy en la base'] = res.k.map(lambda k: f'{C.fmt(hoy[k])} ({"base PNEET" if orig[k] == "base" else "cargue"})' if k in hoy else '—')
    sd_base = CASOS.groupby('_clave').det.apply(lambda s: (s == 'Sin dato').mean()) if len(CASOS) else pd.Series(dtype=float)
    sd_new = proc.groupby('k').det.apply(lambda s: (s == 'Sin dato').mean())
    res['Aviso'] = res.k.map(lambda k: 'El archivo no trae la especie y la base sí' if k.startswith('malaria') and sd_new.get(k, 0) > .5 and sd_base.get(k, 1) < .5 else '')
    ed = st.data_editor(res[['Reemplazar', 'Evento y año', 'Casos', 'Sin_ubicar', 'Hoy en la base', 'Aviso', 'k']], hide_index=True, width='stretch',
                        disabled=['Evento y año', 'Casos', 'Sin_ubicar', 'Hoy en la base', 'Aviso', 'k'], column_config={'k': None, 'Sin_ubicar': 'Sin ubicar'}, key='ed_s')
    n, nsin = len(proc), int(proc.u.str.startswith('X:').sum())
    st.markdown(f'<p class="nota">{C.fmt(n - nsin)} de {C.fmt(n)} casos quedaron ubicados en vereda, barrio o cabecera ({(n - nsin) / n * 100:.0f} %). '
                f'Descartados por ajuste: {C.fmt(desc["descartados"])}. De otro departamento (excluidos): {C.fmt(desc["otro_dpto"])}. '
                f'Filas de otros eventos: {C.fmt(desc["sin_evento"])}. Sin año o semana: {C.fmt(desc["sin_anio"])}.</p>', unsafe_allow_html=True)
    top = proc[proc.u.str.startswith('X:')].u.value_counts().head(8)
    if len(top):
        st.markdown('<p class="nota">Textos sin ubicar más frecuentes (asígnelos después en <b>Sin ubicar</b>): ' +
                    ', '.join(f'{u.split("|")[1]} – {LUG.mun_de_unidad(u) or "sin municipio"} ({c})' for u, c in top.items()) + '</p>', unsafe_allow_html=True)
    if st.button('Guardar en la base', type='primary', key='sv_s'):
        ks = ed[ed.Reemplazar].k.tolist()
        if not ks:
            st.warning('Marque al menos un evento y año.')
            return
        try:
            guardar_lote('casos', {k: proc[proc.k == k].drop(columns='k') for k in ks}, f.name)
            st.success(f'✓ Guardados {C.fmt(int(proc.k.isin(ks).sum()))} casos.')
        except Exception as e:
            st.error(f'No se pudo guardar: {e}')


def cargar_ovi():
    st.markdown('Suba la base de revisiones de ovitrampas (una fila por revisión). Cada **mes** del archivo reemplaza el mismo mes en la base.')
    f = st.file_uploader('Archivo de ovitrampas', type=['xls', 'xlsx', 'csv', 'txt'], key='up_o')
    if not f:
        return
    try:
        df = leer_subido(f.name, f.getvalue())
    except Exception as e:
        st.error(f'No se pudo leer el archivo: {e}')
        return
    if C.es_ago(df):
        st.warning('Este archivo es de **trampas AGO**: cárguelo en la pestaña *Trampas AGO*.')
        return
    if C.es_ovilab(df):
        st.success('Formato **OviLab** reconocido: código de trampa = trackingCode, fecha = takenAt, huevos = effectiveEggCount. '
                   'No se guardan nombres, direcciones, agentes ni fotos.')
    auto = C.mapear_cols(df, C.CAMPOS_OVI)
    m = selector_columnas(df, C.CAMPOS_OVI, C.ETQ_OVI, auto, 'co_', ['id', 'fecha'])
    if 'id' not in m or 'fecha' not in m:
        st.error('Indique al menos la columna del código de la trampa y la fecha.')
        return
    proc, sin_id = C.procesar_ovi(df, m)
    n_ub = LUG.completar_lugar(proc)
    if n_ub:
        st.caption(f'Municipio y barrio asignados por coordenadas a {C.fmt(n_ub)} revisiones.')
    proc['k'] = proc.fecha.str[:7].str.replace('-', '').replace('', 'sinfecha')
    res = proc.groupby('k').agg(Revisiones=('id', 'size'), Positivas=('pos', 'sum')).reset_index()
    res['Mes'] = res.k.map(lambda k: 'Sin fecha' if k == 'sinfecha' else f'{k[:4]}-{k[4:]}')
    st.dataframe(res[['Mes', 'Revisiones', 'Positivas']], hide_index=True, width='stretch')
    sinc = int((proc.lat.isna() | proc.lon.isna()).sum())
    st.markdown(f'<p class="nota">{C.fmt(sin_id) + " filas sin código de trampa se ignoraron. " if sin_id else ""}'
                f'{C.fmt(sinc) + " revisiones sin coordenadas: se ubican con la última posición conocida de la trampa." if sinc else ""}</p>', unsafe_allow_html=True)
    if st.button('Guardar en la base', type='primary', key='sv_o'):
        try:
            guardar_lote('ovi', {k: g.drop(columns='k') for k, g in proc.groupby('k')}, f.name)
            st.success(f'✓ Guardadas {C.fmt(len(proc))} revisiones.')
        except Exception as e:
            st.error(f'No se pudo guardar: {e}')


def cargar_ago():
    st.markdown('Suba la exportación de Epicollect5 del proyecto de **trampas AGO** (Excel o CSV). Cada **mes** del archivo reemplaza el mismo mes en la base. '
                'No se guardan los nombres de las personas, las fotos ni las observaciones.')
    f = st.file_uploader('Archivo de trampas AGO', type=['xls', 'xlsx', 'csv', 'txt'], key='up_g')
    if not f:
        return
    try:
        df = leer_subido(f.name, f.getvalue())
    except Exception as e:
        st.error(f'No se pudo leer el archivo: {e}')
        return
    if not C.es_ago(df):
        st.error('No se reconocen las columnas de trampas AGO (por ejemplo "AGO_Positiva" o "Trampa_AGO_inspeccionada").')
        return
    m = C.mapear_ago(df)
    faltan = [c for c in ('fecha', 'codigo', 'insp', 'pos') if c not in m]
    if faltan:
        st.error('Faltan columnas: ' + ', '.join(faltan))
        return
    proc = C.procesar_ago(df, m)
    proc['barrio'] = [LUG.nombre_barrio(b, mu) for b, mu in zip(proc.barrio, proc.mun)]
    proc['k'] = proc.fecha.str[:7].str.replace('-', '').replace('', 'sinfecha')
    ins = proc[proc.insp == 1]
    res = proc.groupby('k').agg(Registros=('codigo', 'size'), Inspecciones=('insp', lambda s: int((s == 1).sum())),
                                Positivas=('pos', lambda s: int((s == 1).sum()))).reset_index()
    res['Mes'] = res.k.map(lambda k: 'Sin fecha' if k == 'sinfecha' else f'{k[:4]}-{k[4:]}')
    st.dataframe(res[['Mes', 'Registros', 'Inspecciones', 'Positivas']], hide_index=True, width='stretch')
    st.caption(f'{C.fmt(len(proc))} registros · {C.fmt(len(ins))} inspecciones · {C.fmt(int((ins.pos == 1).sum()))} positivas · '
               f'{C.fmt(int(proc.lat.notna().sum()))} con coordenadas · barrios: {", ".join(proc.barrio.value_counts().head(6).index)}')
    if st.button('Guardar en la base', type='primary', key='sv_g'):
        try:
            guardar_lote('ago', {k: g.drop(columns='k') for k, g in proc.groupby('k')}, f.name)
            st.success(f'✓ Guardados {C.fmt(len(proc))} registros de trampas AGO.')
        except Exception as e:
            st.error(f'No se pudo guardar: {e}')


def cargar_ec5():
    st.markdown('Suba **todos** los CSV que exporta Epicollect5 del proyecto de encuesta larvaria: el formulario principal (form-1) y las ramas '
                '(recipientes positivos y pacientes con síntomas). **No abra los CSV en Excel antes de cargarlos**: Excel daña las coordenadas y '
                'borra respuestas. De los pacientes solo se guardan sexo, edad, fecha de inicio y síntomas.')
    fs = st.file_uploader('Archivos de Epicollect5', type=['csv', 'txt'], accept_multiple_files=True, key='up_e')
    if not fs:
        return
    arch = []
    for f in fs:
        filas = C.filas_texto(f.getvalue())
        arch.append({'nombre': f.name, 'filas': filas, 'c': C.clasificar_ec5(filas[0]) if filas else None})
    for a in arch:
        c = a['c']
        desc = 'no reconocido' if not c else 'encuesta principal' if c['tipo'] == 'form' else 'pacientes con síntomas' if c['tipo'] == 'pac' else 'recipientes positivos · ' + C.TIPOS_R[c['idx']]['n']
        st.markdown(f'- {a["nombre"]}: **{desc}** ({C.fmt(max(0, len(a["filas"]) - 1))} filas)')
    p = C.procesar_ec5(arch)
    if 'error' in p:
        st.error(p['error'])
        return
    s = p['st']
    lv = p['larv']
    meses = sorted(lv.fecha.str[:7].unique())
    st.markdown(f'**{C.fmt(s["visitas"])}** visitas entre {meses[0]} y {meses[-1]}. Con el formulario completo: {C.fmt(s["completas"])}. '
                f'Solo con código, fecha y barrio: {C.fmt(s["sin_datos"])}. Con coordenadas: {C.fmt(s["coords"])}. Pacientes con síntomas: {C.fmt(s["febriles"])}.')
    faltan = [t['n'] for i, t in enumerate(C.TIPOS_R) if not any(a['c'] and a['c']['tipo'] == 'rama' and a['c']['idx'] == i for a in arch)]
    if faltan:
        st.info('No se cargó la rama de: ' + ', '.join(faltan))
    if s['sin_datos'] > s['completas']:
        st.warning('La mayoría de las visitas llegaron sin sus respuestas. Suele pasar cuando el CSV se abre y se guarda en Excel. '
                   'Exporte de nuevo desde Epicollect5 y cárguelo sin abrirlo.')
    st.caption(f'Se reemplazarán {len(meses)} meses de encuesta.')
    if st.button('Guardar en la base', type='primary', key='sv_e'):
        nombre = ', '.join(a['nombre'] for a in arch)
        try:
            lv['k'] = lv.fecha.str[:7].str.replace('-', '').replace('', '000000')
            guardar_lote('larv', {k: g.drop(columns='k') for k, g in lv.groupby('k')}, nombre)
            fb = p['feb']
            if len(fb):
                fb['k'] = fb.ini.str[:7].str.replace('-', '')
                guardar_lote('feb', {k: g.drop(columns='k') for k, g in fb.groupby('k')}, nombre)
            st.success(f'✓ Guardadas {C.fmt(len(lv))} visitas y {C.fmt(len(fb))} pacientes.')
        except Exception as e:
            st.error(f'No se pudo guardar: {e}')


def datos_en_base():
    reg = Almacen.leer_json('registro.json', {})
    nombres = {'casos': 'Casos', 'ovi': 'Ovitrampas', 'ago': 'Trampas AGO', 'larv': 'Encuesta larvaria', 'feb': 'Pacientes con síntomas'}
    filas = []
    for t in nombres:
        for k, info in Almacen.claves(t).items():
            r = reg.get(t, {}).get(k, {})
            if t == 'casos':
                desc = f'{C.EV.get(k.split("_")[0], {"nombre": k})["nombre"]} {k.split("_")[1]}'
            else:
                desc = f'{nombres[t]} {"sin fecha" if not k[:1].isdigit() else k[:4] + "-" + k[4:]}'
            base_existe = (RAIZ / 'base' / t / f'{k}.csv.gz').exists()
            filas.append({'Quitar cargue': False, 'Datos': desc, 'Origen': 'Base 2019–2026' if info['origen'] == 'base' else 'Cargue',
                          'Registros': r.get('n'), 'Archivo': r.get('archivo', '—'), 'Fecha': r.get('fecha', '—'),
                          'Al quitar': ('vuelve a la base' if base_existe else 'se elimina') if info['origen'] == 'cargue' else '', '_t': t, '_k': k})
    df = pd.DataFrame(filas)
    ed = st.data_editor(df, hide_index=True, width='stretch', height=480, column_config={'_t': None, '_k': None},
                        disabled=[c for c in df.columns if c != 'Quitar cargue'], key='ed_hist')
    sel = ed[ed['Quitar cargue'] & (ed.Origen == 'Cargue')]
    if len(sel) and st.button(f'Quitar {len(sel)} cargue(s)', type='primary'):
        almacen.quitar([tuple(x) for x in sel[['_t', '_k']].values])
        st.cache_data.clear()
        st.success('Listo.')
        st.rerun()


def sin_ubicar():
    st.markdown('Textos de SIVIGILA que no coinciden con ninguna vereda o barrio. Asígnelos una vez y quedan guardados para próximos cargues.')
    raw = Almacen.leer('casos')
    if not len(raw):
        return
    x = raw[raw.u.str.startswith('X:')]
    if not len(x):
        st.success('Todos los casos están ubicados.')
        return
    g = x.groupby('u').agg(Casos=('ev', 'size'), Eventos=('ev', lambda s: ', '.join(sorted({C.EV[e]['nombre'] for e in s})))).sort_values('Casos', ascending=False)
    opciones = sorted(((f"{v['nombre']} — {v['mun']} ({v['tipo']})", k) for k, v in LUG.unidades.items()))
    etiquetas = ['— elegir —'] + [o[0] for o in opciones]
    ids = dict(opciones)
    st.caption(f'{C.fmt(len(g))} textos distintos sin ubicar ({C.fmt(int(g.Casos.sum()))} casos). Se muestran los 60 con más casos.')
    for u, r in g.head(60).iterrows():
        mk, txt = u[2:].split('|', 1)
        c = st.columns([2, 1.2, .6, 3, 1])
        c[0].markdown(f'**{txt}**<br><span class="nota">{r.Eventos}</span>', unsafe_allow_html=True)
        c[1].write(C.MUN_POR_K.get(mk, {}).get('nombre', mk))
        c[2].write(int(r.Casos))
        if u in ALIAS:
            c[3].success(LUG.nombre(ALIAS[u]))
            if c[4].button('Quitar', key='q' + u):
                a = dict(ALIAS); a.pop(u, None)
                almacen.guardar_json('alias.json', a)
                st.cache_data.clear(); st.cache_resource.clear(); st.rerun()
        else:
            v = c[3].selectbox('Asignar a', etiquetas, key='s' + u, label_visibility='collapsed')
            if c[4].button('Asignar', key='a' + u, type='primary', disabled=v == '— elegir —'):
                a = dict(ALIAS); a[u] = ids[v]
                almacen.guardar_json('alias.json', a)
                st.cache_data.clear(); st.cache_resource.clear(); st.rerun()


# =============================================================== navegación
import os
_ini = os.environ.get('ETV_PAGINA', 'casos')  # solo para pruebas
_pag = [(pagina_tablero, 'Casos', '📍', 'casos'), (pagina_analisis, 'Análisis espacial', '🗺️', 'analisis'),
        (pagina_aedes, 'Aedes · ovitrampas y AGO', '🦟', 'ovitrampas'), (pagina_encuesta, 'Encuesta larvaria', '🪣', 'encuesta'),
        (pagina_sectores, 'Sectores ETV', '🧩', 'sectores'),
        (pagina_mtz, 'Micro territorialización', '🎯', 'microterritorializacion'),
        (pagina_colvol, 'COLVOL', '🩸', 'colvol'),
        (pagina_capas, 'Capas', '🗂️', 'capas'),
        (pagina_cargar, 'Cargar datos', '⬆️', 'cargar')]
pg = st.navigation([st.Page(f, title=t, icon=i, url_path=u, default=(u == _ini)) for f, t, i, u in _pag], position='top')
pg.run()
st.markdown('<hr style="margin-top:30px"><p class="nota">Gobernación del Guaviare · Secretaría de Salud · Programa de Enfermedades Transmitidas por Vectores. '
            'Los casos se muestran agregados por vereda o barrio; no se publican datos de identificación de pacientes.</p>', unsafe_allow_html=True)
