"""TunicChain-Sovereign - Streamlit command center.

Panels: (1) governorate geo-map, (2) live telemetry & anomaly time series, (3) Darja agent console
& loop trace inspector, (4) blockchain receipt / ZK proof verifier, (5) GraphQL single round-trip
explorer, (6) live event feed (SSE). Talks only to the Django APIs (REST + GraphQL + SSE).

Run:  streamlit run dashboard/app.py
"""
from __future__ import annotations

import json
import os
import time

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

API = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")

# palette (validated reference instance): series-1 blue for telemetry, reserved status colours for severity
SERIES_1 = "#257de0"
STATUS = {"CRITICAL": "#dc3c3d", "MEDIUM": "#f18a59", "LOW": "#fbb315", "OK": "#0aac23"}
SEV_SYMBOL = {"CRITICAL": "x", "MEDIUM": "diamond", "LOW": "circle"}
TEXT_SECONDARY = "#666666"
TZ = "Africa/Tunis"
METRIC_LABEL = {"MOISTURE": "Humidité du sol (%)", "FLOW": "Débit (L/min)", "TEMP": "Température (°C)", "STOCK": "Piézomètre (m)"}
THRESHOLDS = {"MOISTURE": [(33, "Seuil critique 33 %"), (45, "Bas de la plage normale 45 %")], "TEMP": [(35, "Sirocco 35 °C")], "FLOW": [(200, "Rupture 200 L/min")]}

st.set_page_config(page_title="TunicChain-Sovereign", page_icon="💧", layout="wide")


# ---------------------------------------------------------------- API helpers
def api(method: str, path: str, **kw):
    headers = kw.pop("headers", {})
    if st.session_state.get("token"):
        headers["Authorization"] = f"Bearer {st.session_state['token']}"
    try:
        r = requests.request(method, f"{API}{path}", headers=headers, timeout=kw.pop("timeout", 60), **kw)
    except requests.RequestException as exc:
        st.error(f"API injoignable ({API}): {exc}")
        return None
    if r.status_code >= 400:
        st.warning(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return None
    return r.json() if r.content else {}


def results(data):
    if data is None:
        return []
    return data.get("results", data) if isinstance(data, dict) else data


def gql(query: str, variables: dict | None = None):
    return api("POST", "/graphql/", json={"query": query, "variables": variables or {}})


# ---------------------------------------------------------------- login
with st.sidebar:
    st.title("💧 TunicChain")
    st.caption("Réseau souverain eau & GDA — Kasserine · Sidi Bouzid · Gafsa · Kairouan")
    if "token" not in st.session_state:
        with st.form("login"):
            u = st.text_input("Utilisateur", "auditor_kas")
            p = st.text_input("Mot de passe", "Tunic2026!", type="password")
            if st.form_submit_button("Connexion (JWT)"):
                r = requests.post(f"{API}/api/auth/login/", json={"username": u, "password": p}, timeout=10)
                if r.ok:
                    st.session_state.update(token=r.json()["access"], user=r.json()["user"])
                    st.rerun()
                else:
                    st.error("Identifiants invalides")
        st.info("Comptes démo : admin, auditor_kas, farmer_kas1, farmer_kas2, agent_service — mot de passe Tunic2026!")
        st.stop()
    user = st.session_state["user"]
    st.success(f"{user['username']} — {user['role']} ({user['governorate']})")
    auto = st.toggle("Rafraîchissement auto (5 s)", value=False)
    if st.button("Déconnexion"):
        st.session_state.clear()
        st.rerun()

tabs = st.tabs(["🗺️ Carte", "📈 Télémétrie & anomalies", "🤖 Console Darja & agent", "⛓️ Blockchain & ZK", "🔎 GraphQL", "📡 Flux live"])


# ---------------------------------------------------------------- 1. map
@st.fragment(run_every=5 if auto else None)
def map_panel():
    rows = api("GET", "/api/v1/cooperatives/governorate-summary/") or []
    if not rows:
        return
    df = pd.DataFrame(rows)
    k = st.columns(5)
    k[0].metric("Parcelles", int(df.nodes.sum()))
    k[1].metric("Vannes ouvertes", int(df.active_valves.sum()))
    k[2].metric("Anomalies", int(df.anomalies.sum()))
    k[3].metric("Critiques", int(df.critical.sum()))
    k[4].metric("Reçus on-chain", int(df.receipts.sum()))
    df["state"] = df.critical.map(lambda c: "Critique" if c > 0 else "Normal")
    fig = go.Figure()
    for state, color in [("Normal", STATUS["OK"]), ("Critique", STATUS["CRITICAL"])]:
        d = df[df.state == state]
        if d.empty:
            continue
        fig.add_trace(go.Scattermap(
            lat=d.lat, lon=d.lon, mode="markers+text", name=state,
            marker=dict(size=(14 + d.anomalies.clip(upper=60) * 0.8).tolist(), color=color, opacity=0.85),
            text=[g.replace("_", " ") for g in d.governorate],
            textposition="bottom right", textfont=dict(color="#191919", size=13),
            customdata=d[["nodes", "critical", "receipts", "active_valves", "anomalies"]].values,
            hovertemplate="<b>%{text}</b><br>anomalies %{customdata[4]} · critiques %{customdata[1]}<br>parcelles %{customdata[0]} · reçus %{customdata[2]} · vannes ouvertes %{customdata[3]}<extra></extra>",
        ))
    fig.update_layout(map=dict(style="open-street-map", center=dict(lat=35.0, lon=9.3), zoom=6.6), height=520,
                      margin=dict(l=0, r=0, t=0, b=0), legend=dict(orientation="h", y=1.02, x=0))
    st.plotly_chart(fig, use_container_width=True)
    with st.expander("Tableau"):
        st.dataframe(df.drop(columns=["lat", "lon"]), hide_index=True, use_container_width=True)


with tabs[0]:
    st.subheader("Gouvernorats de l'intérieur — stress hydrique et anomalies")
    map_panel()


# ---------------------------------------------------------------- 2. telemetry
@st.fragment(run_every=5 if auto else None)
def telemetry_panel(node: str, metric: str, limit: int):
    data = results(api("GET", f"/api/v1/telemetry/?node_code={node}&metric_type={metric}&limit={limit}&ordering=-timestamp"))
    if not data:
        st.info("Pas encore de télémétrie : lancez `python -m simulator.telemetry_simulator --scenario figure3`.")
        return
    df = pd.DataFrame(data)
    df["timestamp"] = pd.to_datetime(df.timestamp, utc=True).dt.tz_convert(TZ)
    df = df.sort_values("timestamp")
    an = pd.DataFrame(results(api("GET", f"/api/v1/anomalies/?node_code={node}&limit=200")))
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.timestamp, y=df.value, mode="lines", name=f"{METRIC_LABEL[metric]} (gRPC)",
                             line=dict(color=SERIES_1, width=2),
                             hovertemplate="%{x|%d/%m %H:%M}<br>%{y:.2f}<extra></extra>"))
    if not an.empty:
        an["metric"] = an.details.map(lambda d: d.get("metric"))
        an["ts"] = pd.to_datetime(an.details.map(lambda d: d.get("reading_ts")), utc=True).dt.tz_convert(TZ)
        an["v"] = an.details.map(lambda d: d.get("value"))
        an = an[an.metric == metric]
        for sev in ["CRITICAL", "MEDIUM", "LOW"]:
            d = an[an.severity == sev]
            if d.empty:
                continue
            fig.add_trace(go.Scatter(
                x=d.ts, y=d.v, mode="markers", name=f"Anomalie {sev.lower()}",
                marker=dict(size=12, color=STATUS[sev], symbol=SEV_SYMBOL[sev], line=dict(width=2, color="#ffffff")),
                text=d.anomaly_type,
                hovertemplate="<b>%{text}</b> · " + sev + "<br>%{x|%d/%m %H:%M} · %{y:.2f}<extra></extra>"))
    for y, label in THRESHOLDS.get(metric, []):
        fig.add_hline(y=y, line=dict(color=TEXT_SECONDARY, width=1, dash="dot"),
                      annotation_text=label, annotation_font_color=TEXT_SECONDARY, annotation_position="bottom right")
    fig.update_layout(height=430, hovermode="x unified", margin=dict(l=10, r=10, t=30, b=10),
                      legend=dict(orientation="h", y=1.08, x=0), plot_bgcolor="#ffffff",
                      yaxis=dict(title=METRIC_LABEL[metric], gridcolor="#eeeeee"), xaxis=dict(gridcolor="#f5f5f5"))
    st.plotly_chart(fig, use_container_width=True)
    c1, c2 = st.columns([2, 1])
    with c1:
        st.caption("Anomalies détectées (IsolationForest + Z-score + règles Table 2)")
        if not an.empty:
            st.dataframe(an[["ts", "anomaly_type", "severity", "isolation_forest_score", "rolling_z_score", "forecasted_deficit_24h"]],
                         hide_index=True, use_container_width=True)
    with c2:
        st.caption("Protocoles d'ingestion")
        st.dataframe(df.ingestion_protocol.value_counts().rename("lectures"), use_container_width=True)


with tabs[1]:
    nodes = results(api("GET", "/api/v1/nodes/?limit=200"))
    codes = [n["node_code"] for n in nodes] or ["KAS-001"]
    c = st.columns(3)
    node = c[0].selectbox("Parcelle", codes)
    metric = c[1].selectbox("Mesure", list(METRIC_LABEL), format_func=lambda m: METRIC_LABEL[m])
    limit = c[2].select_slider("Fenêtre (points)", [72, 144, 288, 576], value=288)
    telemetry_panel(node, metric, limit)
    with st.expander("Évaluation du modèle (Precision / Recall / F1)"):
        path = os.path.join(os.path.dirname(__file__), "..", "reports", "ml_evaluation.md")
        st.markdown(open(path).read() if os.path.exists(path) else "Lancez `python manage.py train_detector`.")


# ---------------------------------------------------------------- 3. agent console
def render_trace(ex: dict):
    status_icon = {"SETTLED": "✅", "ANSWERED": "💬", "REJECTED": "⛔", "AWAITING_APPROVAL": "⏸️", "FAILED": "❌"}.get(ex["status"], "•")
    st.markdown(f"**{status_icon} {ex['status']}** · thread `{ex['thread_id']}` · {ex['trigger_source']} · confiance {ex['confidence_score']}")
    st.info(ex["final_recommendation"])
    for i, t in enumerate(ex["reasoning_trace"], 1):
        st.markdown(f"`{i:02d}` **{t['node']}** — {t['thought']}")
    c1, c2 = st.columns(2)
    c1.caption("Appels MCP (JSON-RPC)")
    c1.dataframe(pd.DataFrame(ex["mcp_tools_invoked"]), hide_index=True, use_container_width=True)
    c2.caption("Skills exécutés")
    c2.dataframe(pd.DataFrame(ex["skills_executed"]), hide_index=True, use_container_width=True)
    if ex.get("zk_receipt"):
        st.success(f"⛓️ tx {ex['zk_receipt']['tx_hash']} · bloc {ex['zk_receipt']['block_number']} · commitment {ex['zk_receipt']['zk_commitment_hash'][:20]}…")


with tabs[2]:
    left, right = st.columns([1, 1])
    with left:
        st.subheader("Message Darja (SMS / vocal)")
        examples = {
            "Demande d'irrigation": "Ahla, n7eb nesgi el parcelle KAS-002 taw 30 m3, el chhili 9wi barcha",
            "Fuite (arabe)": "الجعبة مكسورة و الماء يسيب في KAS-001 عاجل",
            "Quota restant": "قداش باقي في حصتي اليوم؟ KAS-003",
            "Stress chaleur": "el zitoun yebes w el chhili, GAF-001 ya3tik saha",
        }
        ex_key = st.selectbox("Exemples", list(examples))
        text = st.text_area("Texte", examples[ex_key], height=90)
        audio = st.file_uploader("…ou une note vocale (Groq Whisper)", type=["ogg", "mp3", "wav", "m4a"])
        if st.button("▶️ Lancer la boucle LangGraph", type="primary"):
            with st.spinner("Intake → Plan → MCP → ML → Gate → ZK → Contrat…"):
                if audio:
                    res = api("POST", "/api/v1/darja-intent/", files={"audio": (audio.name, audio.getvalue())}, data={"channel": "Voice"}, timeout=180)
                else:
                    res = api("POST", "/api/v1/darja-intent/", json={"text": text, "channel": "Dashboard"}, timeout=180)
            if res:
                st.session_state["last_run"] = res
        if st.session_state.get("last_run"):
            render_trace(st.session_state["last_run"])
    with right:
        st.subheader("Graphe d'états (LangGraph)")
        g = api("GET", "/api/v1/agent/graph/")
        if g:
            st.graphviz_chart(g["dot"], use_container_width=True)
            st.caption("Trait plein : transition fixe · pointillés : routage conditionnel (policy_gate ↔ replan forme le cycle d'auto-correction).")
            with st.expander("Source Mermaid (pour les slides)"):
                st.code(g["mermaid"], language="text")

    st.divider()
    st.subheader("Historique des exécutions de l'agent")
    runs = results(api("GET", "/api/v1/agent-executions/?limit=30"))
    if runs:
        df = pd.DataFrame(runs)[["thread_id", "trigger_source", "node_code", "status", "confidence_score", "created_at"]]
        st.dataframe(df, hide_index=True, use_container_width=True)
        pick = st.selectbox("Inspecter un thread", [r["thread_id"] for r in runs])
        sel = next(r for r in runs if r["thread_id"] == pick)
        if sel["status"] == "AWAITING_APPROVAL" and user["role"] in {"REGIONAL_AUDITOR", "NATIONAL_ADMIN"}:
            a, b = st.columns(2)
            if a.button("✅ Approuver (auditeur)"):
                st.session_state["last_run"] = api("POST", f"/api/v1/agent-executions/{pick}/approve/", json={"approved": True})
                st.rerun()
            if b.button("⛔ Rejeter"):
                api("POST", f"/api/v1/agent-executions/{pick}/approve/", json={"approved": False})
                st.rerun()
        with st.expander("Trace détaillée", expanded=False):
            render_trace(sel)


# ---------------------------------------------------------------- 4. blockchain
with tabs[3]:
    st.subheader("Reçus ZK ancrés sur WaterCoopQuotaRegistry.sol")
    rec = results(api("GET", "/api/v1/zk-receipts/?limit=100"))
    if not rec:
        st.info("Aucun reçu pour l'instant.")
    else:
        df = pd.DataFrame(rec)
        df["governorate"] = df.public_inputs_json.map(lambda p: p.get("governorate"))
        df["quota_units"] = df.public_inputs_json.map(lambda p: p.get("quota_units"))
        st.dataframe(df[["thread_id", "governorate", "zk_commitment_hash", "tx_hash", "block_number", "quota_units", "network_name"]],
                     hide_index=True, use_container_width=True)
        c = st.selectbox("Commitment à vérifier", df.zk_commitment_hash)
        a, b = st.columns(2)
        with a:
            st.markdown("**1. Vérification publique (n'importe quel citoyen)**")
            st.caption("Relit le contrat : le commitment est ancré et la preuve de plage H^(N−Q)(P) = RC a été vérifiée on-chain.")
            if st.button("Vérifier on-chain"):
                v = api("GET", f"/api/v1/zk-receipts/{c}/verify/")
                if v:
                    (st.success if v["verified"] else st.error)("Ancré et vérifié par le contrat" if v["verified"] else "Introuvable")
                    st.json(v["on_chain"])
        with b:
            st.markdown("**2. Ouverture auditeur GDA (rôle REGIONAL_AUDITOR)**")
            st.caption("Révèle le témoin hors chaîne (parcelle, volume exact, sel) et demande au contrat de vérifier qu'il ouvre bien le commitment.")
            if st.button("Ouvrir le commitment"):
                o = api("GET", f"/api/v1/zk-receipts/{c}/audit-opening/")
                if o:
                    ok = all(o["on_chain_check"].values())
                    (st.success if ok else st.error)(f"Contrat : {o['on_chain_check']}")
                    st.json(o["opening"])
        st.caption("Sur la chaîne : commitment, preuve de plage, quota public, gouvernorat, thread de l'agent. Hors chaîne : identité de la parcelle, GPS, rendement, volume exact.")


# ---------------------------------------------------------------- 5. GraphQL
with tabs[4]:
    st.subheader("Un seul aller-retour GraphQL (DataLoader, sans N+1)")
    q = st.text_area("Requête", """query($gov: String) {
  cooperatives(governorate: $gov) {
    name dailyQuotaLimit
    nodes { nodeCode cropOrSectorType dailyQuotaM3 isValveOrDispatchActive
      latestAnomalies { anomalyType severity isolationForestScore }
      agentExecutions { threadId status confidenceScore zkReceipt { txHash blockNumber zkCommitmentHash } } }
  }
}""", height=230)
    gov = st.selectbox("Gouvernorat", ["Kasserine", "Sidi_Bouzid", "Gafsa", "Kairouan", None])
    if st.button("Exécuter"):
        t0 = time.perf_counter()
        r = gql(q, {"gov": gov})
        st.caption(f"{(time.perf_counter() - t0) * 1000:.0f} ms")
        st.json(r)


# ---------------------------------------------------------------- 6. live feed (SSE)
with tabs[5]:
    st.subheader("Flux temps réel (Server-Sent Events / Channels)")
    secs = st.slider("Écouter pendant (s)", 5, 60, 15)
    if st.button("Écouter le flux"):
        box = st.empty()
        lines = []
        try:
            with requests.get(f"{API}/api/v1/stream/events/", params={"token": st.session_state["token"]}, stream=True, timeout=secs + 5) as r:
                t_end = time.time() + secs
                event = None
                for raw in r.iter_lines(decode_unicode=True):
                    if time.time() > t_end:
                        break
                    if raw.startswith("event:"):
                        event = raw[6:].strip()
                    elif raw.startswith("data:"):
                        data = json.loads(raw[5:])
                        lines.insert(0, f"**{event}** — `{json.dumps(data, ensure_ascii=False)[:220]}`")
                        box.markdown("\n\n".join(lines[:30]))
        except requests.RequestException as exc:
            st.warning(f"Flux interrompu : {exc}")
        st.caption(f"{len(lines)} événements reçus. WebSocket équivalent : ws://<hôte>/ws/live/?token=<JWT>")
