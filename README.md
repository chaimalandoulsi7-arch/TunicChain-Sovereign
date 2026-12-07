# TunicChain-Sovereign — Réseau souverain ZK de l'eau et des coopératives agricoles (GDA)

**DS2 2026–2027 · ISG Tunis · Track 1 (flagship)** — Kasserine, Sidi Bouzid, Gafsa, Kairouan.

Plateforme Django 6 multi-protocole (REST + GraphQL + gRPC + WebSocket/SSE) qui orchestre une boucle agentique
LangGraph à état persistant, un serveur MCP maison (FastMCP), 3 skills modulaires, une détection d'anomalies
scikit-learn et un smart contract Solidity sur Foundry Anvil qui **vérifie on-chain** une preuve de conformité
au quota (w ≤ Qmax) sans révéler la parcelle, sa position GPS ni le volume exact.

![Architecture](docs/img/architecture.png)

---

## 1. Démarrage en une commande

```bash
cp .env.example .env            # facultatif : ajoutez GROQ_API_KEY pour le LLM Groq (sinon mode offline déterministe)
docker compose up --build       # postgres, redis, anvil, web (Django), grpc, mcp, dashboard, n8n
docker compose --profile demo run --rm simulator --scenario figure3     # rejoue la Figure 3 du sujet
```

| Service | URL | Notes |
|---|---|---|
| Dashboard Streamlit | http://localhost:8501 | login `auditor_kas` / `Tunic2026!` |
| API REST | http://localhost:8000/api/v1/ | JWT `Authorization: Bearer …` |
| GraphQL (GraphiQL) | http://localhost:8000/graphql/ | en-tête JWT requis |
| gRPC | localhost:50051 | `protos/tunisovereign.proto` |
| MCP (streamable HTTP) | http://localhost:8765/mcp | testable avec `npx @modelcontextprotocol/inspector` |
| Anvil (EVM local) | http://localhost:8545 | chain id 31337 |
| n8n | http://localhost:5678 | importer `n8n/*.json` |
| WebSocket / SSE | ws://localhost:8000/ws/live/?token=JWT · /api/v1/stream/events/?token=JWT | |

Comptes de démo (mot de passe `Tunic2026!`) : `admin` (NATIONAL_ADMIN), `auditor_kas`, `auditor_gaf` (REGIONAL_AUDITOR),
`agent_service` (AGENT_SERVICE), `farmer_kas1`, `farmer_kas2`, `farmer_sbz1`, `farmer_gaf1`, `farmer_krn1` (COOP_MEMBER).

### Sans Docker (développement)

```bash
python -m venv venv && . venv/bin/activate && pip install -r requirements.txt
cp .env.example .env                       # DATABASE_URL vide => SQLite + MemorySaver
anvil &                                    # Foundry (https://getfoundry.sh)
python manage.py migrate && python manage.py seed_demo && python manage.py deploy_contract
daphne -b 0.0.0.0 -p 8000 config.asgi:application &
python manage.py run_grpc &
streamlit run dashboard/app.py &
python -m simulator.telemetry_simulator --scenario figure3
python -m pytest                           # 34 tests
```

---

## 2. Correspondance avec la grille de notation (Section 7)

| # | Critère | Où le trouver |
|---|---|---|
| 1.1 | REST DRF (ViewSets, serializers, filtres, validation, codes HTTP) | `core/views.py`, `core/serializers.py`, `core/filters.py`, `agent/views.py`, `integrations/views.py` |
| 1.2 | GraphQL Strawberry + DataLoader (N+1) | `graphql_api/schema.py`, `graphql_api/loaders.py`, test `test_graphql_nested_query_has_constant_query_count` |
| 1.3 | gRPC proto3 (client-streaming + unaires) | `protos/tunisovereign.proto`, `grpc_service/server.py`, `simulator/telemetry_simulator.py` |
| 2.1 | Modèles + TextChoices + Meta indexes/contraintes + UML | `core/models.py`, `docs/uml.md`, `docs/img/` |
| 2.2 | AbstractUser 4 rôles, JWT signup/signin/refresh, RBAC, `.env` | `core/models.py`, `core/auth_views.py`, `core/permissions.py`, `.env.example` |
| 3.1 | Simulateur réaliste (diurne/saison) + injection reproductible | `simulator/generator.py` (graines fixes, 4 types d'anomalies) |
| 3.2 | IsolationForest + Z-score + prévision + P/R/F1 | `ml/detector.py`, `ml/evaluation.py`, `reports/ml_evaluation.md` |
| 4.1 | LangGraph cyclique, routage conditionnel, checkpoint Postgres, Groq/Ollama | `agent/graph.py`, `agent/runner.py`, `agent/llm.py` |
| 4.2 | Serveur MCP FastMCP (resources, tools, prompts) appelé par l'agent | `mcp_server/tuniwater_mcp.py`, `mcp_server/client.py` |
| 4.3 | 3 skills réutilisables testés | `skills/`, `tests/test_skills.py` |
| 5.1 | Solidity + Web3.py sur Anvil, tx_hash en base | `contracts/WaterCoopQuotaRegistry.sol`, `blockchain/web3_client.py`, `OnChainZKReceipt` |
| 5.2 | Confidentialité ZK / commitments | `skills/zk_crypto.py`, `verifyRangeProof` / `verifyOpening` du contrat |
| 6.1 | Dashboard, SSE/WS, n8n | `dashboard/app.py`, `streaming/`, `integrations/`, `n8n/` |
| 6.2 | Docker Compose + README | `docker-compose.yml`, `Dockerfile`, ce fichier |

---

## 3. Architecture en 6 couches

### 3.1 Backend & sécurité
* `StakeholderUser(AbstractUser)` avec 4 rôles et gouvernorat. Les rôles privilégiés ne peuvent pas s'auto-inscrire.
* JWT SimpleJWT : `POST /api/auth/register/`, `/login/`, `/refresh/`, `/verify/`, `/me/`. Le token embarque `role`, `governorate`, `wallet_address`.
* Permissions `IsCoopMember`, `IsRegionalAuditor`, `IsNationalAdmin`, `IsAgentService` + filtrage par ligne : un fermier voit ses parcelles, un auditeur son gouvernorat, l'admin tout.

### 3.2 API multi-protocole
| Endpoint | Rôle |
|---|---|
| `GET/POST /api/v1/cooperatives/` (+ `/governorate-summary/`) | GDA, agrégats carte |
| `GET/POST /api/v1/nodes/` | parcelles |
| `GET/POST /api/v1/telemetry/` (unitaire ou liste) | lecture filtrée / ingestion REST (déclenche le ML) |
| `GET /api/v1/anomalies/` | événements ML |
| `POST /api/v1/darja-intent/` (alias `/voice-intent/`) | texte ou fichier audio → boucle LangGraph |
| `GET /api/v1/agent-executions/` · `POST …/{thread}/approve/` | traces, reprise après validation humaine |
| `POST /api/v1/agent/audit/` · `GET /api/v1/agent/graph/` | audit manuel, graphe d'états |
| `GET /api/v1/zk-receipts/` · `…/{commitment}/verify/` · `…/{commitment}/audit-opening/` | reçus, vérification on-chain, ouverture auditeur |
| `POST /api/v1/external-weather/` | bulletin ET0 n8n (en-tête `X-Tunic-Token`) |
| `/graphql/` | requête imbriquée en un aller-retour + mutation `submitDarjaIntent` |
| gRPC `StreamTelemetry`, `TriggerUrgentAudit`, `EvaluateNodeAnomaly` | ingestion binaire signée HMAC |

### 3.3 ML
Trois détecteurs combinés : IsolationForest (10 variables : valeur, delta, chute sur 2 h, moyenne/écart-type glissants, z, heure sin/cos,
température, fenêtre de pompage), Z-score glissant 6 h, règles du Tableau 2 du sujet (chute > 12 points en 2 h, humidité < 33 % sous > 35 °C,
pompage nocturne, capteur figé). Prévision du déficit à 24 h par tendance linéaire. Évaluation sur données étiquetées
(`python manage.py train_detector`) :

| Méthode | Precision | Recall | F1 |
|---|---|---|---|
| IsolationForest seul | 0.43 | 0.60 | 0.51 |
| Z-score seul | 0.09 | 0.06 | 0.07 |
| Règles seules | 0.94 | 0.61 | 0.74 |
| **Ensemble** | **0.88** | **0.62** | **0.73** |

Rappel au niveau des événements : **100 %** (16/16 anomalies injectées détectées). Détail : `reports/ml_evaluation.md`.
Le rappel point par point est limité par le type SENSOR_STUCK et la fin des vagues de chaleur, qui sont volontairement difficiles.

### 3.4 Agent LangGraph + MCP + skills

![Graphe](docs/img/dashboard_agent.png)

`intake → planner → mcp_context → ml_verify → allocate → policy_gate`, puis selon la décision :
`COMPLIANT → zk_prover → settle → respond` · `REPLAN → replan → policy_gate` (boucle d'auto-correction, max `AGENT_MAX_REPLANS`) ·
`NEEDS_APPROVAL → human_gate (interrupt) → zk_prover | escalate` · `REJECT → escalate → respond` · `INFO → respond`.

* **Plan-and-Solve** : le nœud `planner` demande au LLM un plan explicite avant d'agir.
* **ReAct** : `allocate` agit via les outils MCP, `policy_gate` observe et décide, `replan` corrige.
* **Checkpointing** : `PostgresSaver` (table `checkpoints` dans la même base) ; une exécution interrompue reprend avec `Command(resume=…)`.
* **LLM** : `LLM_PROVIDER=groq` (llama-3.3-70b-versatile, whisper-large-v3) ou `ollama` ; en `offline` des replis déterministes gardent la démo et les tests fonctionnels sans réseau.
* **TuniWaterMCP** : resources `water://governorate/{gov}/aquifer-quota`, `water://node/{code}/profile`, `…/telemetry-history`, `water://governorate/{gov}/weather` ; tools `calculate_evapotranspiration_budget`, `check_quota_compliance`, `get_latest_telemetry` ; prompts `darja_farmer_reply`, `auditor_escalation`. L'agent l'appelle en vrai JSON-RPC (session MCP en mémoire par défaut, `MCP_TRANSPORT=stdio` pour un sous-processus).
* **Skills** : `DarjaDialectParserSkill` (arabe, arabizi 3/7/9, français ; volumes ; urgence ; LLM si doute), `SoilTelemetryAnomalySkill`, `ZKWaterComplianceProverSkill`.

### 3.5 Blockchain & confidentialité
```
C  = sha256(nodeId ‖ allocUnits ‖ quotaUnits ‖ salt)          commitment d'ouverture (formule du sujet)
RC = H^(N − alloc)(seed),  seed = sha256(salt ‖ "range-seed")   engagement de plage, N = borne publique ≥ Q
P  = H^(Q − alloc)(seed)                                         preuve, calculable seulement si alloc ≤ Q
contrat : H^(N − Q)(P) == RC  sinon revert "Quota breach rejected by smart contract"
```
Sur la chaîne : `C`, `RC`, quota public, gouvernorat, thread de l'agent. Hors chaîne : parcelle, GPS, rendement, volume exact, sel.
Un auditeur régional peut demander au contrat de vérifier l'ouverture (`verifyOpening`, appel gratuit) via `/audit-opening/`.
Honnêteté technique : c'est un argument de plage à base de chaînes de hachage (sécurité dans le modèle de l'oracle aléatoire),
pas un zk-SNARK ; Circom/SnarkJS (Poseidon + `LessEqThan`) est la piste d'évolution.
Pour Polygon Amoy : `WEB3_PROVIDER_URL=https://rpc-amoy.polygon.technology`, `WEB3_CHAIN_NAME=Polygon-Amoy`, clé d'un portefeuille de test financé.

### 3.6 Temps réel, dashboard, n8n
* Signaux Django → groupes Channels `telemetry`, `anomalies`, `agent`, `receipts` → WebSocket `/ws/live/` et SSE `/api/v1/stream/events/`.
* Streamlit : carte des gouvernorats, séries temporelles avec anomalies, console Darja + inspecteur de trace + graphe, vérificateur de reçus ZK, explorateur GraphQL, flux SSE.
* n8n : `01_inbound_openmeteo_et0.json` (cron 06:00), `02_inbound_telegram_darja.json`, `03_outbound_escalation.json`.
  Import : `docker compose exec n8n n8n import:workflow --separate --input=/workflows` puis renseigner les identifiants Telegram/SMTP.

---

## 4. Scénario de démonstration (vidéo 5–10 min)

1. `docker compose up --build`, ouvrir le dashboard (auditor_kas).
2. `docker compose --profile demo run --rm simulator --scenario figure3` : les lots gRPC arrivent heure par heure.
3. Onglet Télémétrie, KAS-001 : la chute d'humidité de la Figure 3 apparaît avec les croix CRITICAL.
4. Onglet Console : la trace de l'agent déclenché par l'anomalie (vanne fermée, tx on-chain).
5. Envoyer un SMS Darja « n7eb nesgi el parcelle KAS-002 taw 30 m3 » : plan, appels MCP, skills, tx.
6. Onglet Blockchain : vérification publique puis ouverture auditeur (`commitment_ok/range_ok/within_quota = true`).
7. Onglet GraphQL : la requête imbriquée en un aller-retour. Onglet Flux live pendant un nouvel envoi.
8. Bonus : `AGENT_REQUIRE_HUMAN_APPROVAL=1` pour montrer l'interruption et le bouton « Approuver ».

## 5. Tests

`python -m pytest` : 34 tests (skills, crypto ZK, ML P/R/F1, MCP, JWT/RBAC, filtrage par ligne, validation REST, GraphQL sans N+1,
gRPC avec rejet HMAC, boucle de re-planification, rejet sur quota épuisé, interruption/reprise humaine, règlement sur Anvil réel si disponible).

## 6. Arborescence

```
config/          settings, urls, ASGI (HTTP + WebSocket)
core/            modèles, auth JWT, permissions, REST, signaux, seed
graphql_api/     schéma Strawberry + DataLoaders
grpc_service/    serveur gRPC + stubs générés (scripts/gen_protos.sh)
ml/              détecteurs, évaluation, intégration Django
agent/           graphe LangGraph, runner/checkpointer, LLM, vues
mcp_server/      TuniWaterMCP (FastMCP) + client
skills/          3 skills + primitives ZK
blockchain/      Web3.py, compilation, artefacts ABI/bytecode
contracts/       WaterCoopQuotaRegistry.sol
streaming/       consumers WebSocket, SSE, diffusion
integrations/    webhooks n8n, endpoint météo
simulator/       générateur physique + client gRPC/REST
dashboard/       Streamlit
n8n/             workflows exportés
docs/            UML, architecture, captures
reports/         rapport ML
tests/           pytest
```
