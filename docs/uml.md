# TunicChain-Sovereign — diagrammes UML & architecture

Les diagrammes sont en Mermaid (rendu natif sur GitHub / GitLab / VS Code). Les PNG correspondants sont dans `docs/img/`.

## 1. Diagramme de classes (modèles Django `core/models.py`)

```mermaid
classDiagram
    direction LR
    class StakeholderUser {
        +Role role  «COOP_MEMBER | REGIONAL_AUDITOR | NATIONAL_ADMIN | AGENT_SERVICE»
        +Governorate governorate
        +str wallet_address
        +str preferred_dialect
    }
    class CooperativeUnit {
        +UUID id
        +str name
        +Governorate governorate
        +float daily_quota_limit  (m3/j)
        +str aquifer_name
        +str contract_address
    }
    class ResourceNodePlot {
        +str node_code «unique»
        +str crop_or_sector_type
        +float area_ha
        +float allocated_share_pct  (0..100)
        +bool is_valve_or_dispatch_active
        -float latitude «privé, jamais on-chain»
        -float longitude «privé»
        +daily_quota_m3() float
    }
    class TelemetryReading {
        +datetime timestamp
        +MetricType metric_type «MOISTURE | FLOW | TEMP | STOCK»
        +float value
        +Protocol ingestion_protocol «gRPC | REST | GraphQL»
        +bool is_injected_anomaly
    }
    class AnomalyAndForecastEvent {
        +str anomaly_type
        +Severity severity «LOW | MEDIUM | CRITICAL»
        +float isolation_forest_score
        +float rolling_z_score
        +float forecasted_deficit_24h
        +JSON details
    }
    class AgentLoopExecution {
        +str thread_id
        +str trigger_source
        +str darja_transcript
        +JSON parsed_intent_json
        +JSON mcp_tools_invoked
        +JSON skills_executed
        +JSON reasoning_trace
        +str final_recommendation
        +float confidence_score
        +Status status
    }
    class OnChainZKReceipt {
        +str zk_commitment_hash «unique»
        +JSON public_inputs_json
        +str tx_hash «unique»
        +int block_number
        +str network_name
        +int gas_used
        -JSON private_opening_json «auditeurs uniquement»
    }
    class WeatherBulletin {
        +date date
        +float et0_mm
        +float temp_max_c
        +bool sirocco_alert
    }
    CooperativeUnit "1" --> "*" ResourceNodePlot : nodes
    StakeholderUser "1" --> "*" ResourceNodePlot : owned_nodes
    ResourceNodePlot "1" --> "*" TelemetryReading : readings
    ResourceNodePlot "1" --> "*" AnomalyAndForecastEvent : anomalies
    TelemetryReading "0..1" <-- AnomalyAndForecastEvent : reading
    ResourceNodePlot "0..1" <-- AgentLoopExecution : node
    AgentLoopExecution "1" --> "0..1" OnChainZKReceipt : zk_receipt
```

Index / contraintes Meta : `(node, metric_type, -timestamp)` sur la télémétrie, `(node, -detected_at)` et `severity` sur les anomalies,
`(role, governorate)` sur les utilisateurs, `UniqueConstraint(governorate, name)` et `CheckConstraint(quota ≥ 0)` sur les GDA,
`CheckConstraint(0 ≤ share ≤ 100)` sur les parcelles, `UniqueConstraint(governorate, date)` sur la météo.

### Couche agent & skills

```mermaid
classDiagram
    class BaseAgentSkill~I,O~ {
        <<abstract>>
        +name
        +InputModel
        +OutputModel
        +run(data I) O
        +execute(payload) SkillResult
        +describe() dict
    }
    class DarjaDialectParserSkill { +transcribe_fn +llm_fn +run() DarjaOutput }
    class SoilTelemetryAnomalySkill { +detectors +run() TelemetryOutput }
    class ZKWaterComplianceProverSkill { +ledger +run() ZKOutput }
    class WaterAnomalyDetector { +fit() +score() +save() +load() }
    class LedgerClient { +anchor_settlement() +get_settlement() +verify_opening() }
    class MCPToolClient { +call_tool() +read_resource() +get_prompt() }
    class TuniWaterMCP { <<FastMCP server>> resources x4, tools x3, prompts x2 }
    BaseAgentSkill <|-- DarjaDialectParserSkill
    BaseAgentSkill <|-- SoilTelemetryAnomalySkill
    BaseAgentSkill <|-- ZKWaterComplianceProverSkill
    SoilTelemetryAnomalySkill --> WaterAnomalyDetector
    ZKWaterComplianceProverSkill ..> LedgerClient : injecté
    MCPToolClient ..> TuniWaterMCP : JSON-RPC 2.0
```

## 2. Diagramme de séquence — fuite détectée par gRPC (Figure 3 du sujet)

```mermaid
sequenceDiagram
    autonumber
    participant S as Simulateur IoT
    participant G as gRPC TelemetryIngestService
    participant DB as PostgreSQL
    participant ML as ML (IsolationForest + Z + règles)
    participant A as LangGraph Agent
    participant M as TuniWaterMCP (FastMCP)
    participant K as Skills
    participant C as WaterCoopQuotaRegistry.sol (Anvil)
    participant W as Channels (WS/SSE) + n8n
    S->>G: StreamTelemetry(stream TelemetryPacket + HMAC)
    G->>G: vérifie HMAC, rejette les paquets forgés
    G->>DB: bulk_create(TelemetryReading, protocol=gRPC)
    G->>ML: signal telemetry_batch_ingested
    ML->>DB: AnomalyAndForecastEvent(PIPE_BURST, CRITICAL)
    ML-->>W: anomaly_detected → WS/SSE + webhook n8n
    ML->>A: start_run_async(trigger=gRPC_Anomaly)
    G-->>S: IngestAck(accepted, anomaly_triggered, agent_thread_id)
    A->>A: intake → planner (Plan-and-Solve)
    A->>M: read_resource aquifer-quota / profile / telemetry-history / weather
    A->>K: SoilTelemetryAnomalySkill (confirme la fuite)
    A->>M: call_tool calculate_evapotranspiration_budget, check_quota_compliance
    A->>A: policy_gate (REPLAN ↺ / NEEDS_APPROVAL ⏸ / COMPLIANT)
    A->>K: ZKWaterComplianceProverSkill → C, RC, P
    A->>C: anchorZKSettlement(C, RC, P, gouvernorat, thread, Q, N)
    C->>C: vérifie H^(N−Q)(P) == RC sinon revert "Quota breach"
    C-->>A: tx_hash, block, events SettlementAnchored + ValveCommand
    A->>DB: OnChainZKReceipt + vanne fermée/ouverte
    A-->>W: receipt_anchored → dashboard + n8n (SMS Darja fermier, reçu auditeur)
```

## 3. Diagramme de séquence — SMS Darja d'un fermier (REST)

```mermaid
sequenceDiagram
    autonumber
    actor F as Fermier (Telegram/SMS)
    participant N as n8n
    participant R as DRF /api/v1/darja-intent/
    participant A as LangGraph (PostgresSaver)
    participant H as Auditeur régional
    F->>N: "n7eb nesgi KAS-002 30 m3"
    N->>R: POST + JWT AGENT_SERVICE
    R->>A: start_run(trigger=Darja_Telegram)
    A->>A: DarjaDialectParserSkill → REQUEST_IRRIGATION, 30 m3
    A->>A: MCP context → ML → allocate → policy_gate
    alt dépassement du quota
        A->>A: replan (plafonne à 95 % du restant) ↺ policy_gate
    else anomalie critique et validation humaine requise
        A-->>H: interrupt() — état checkpointé dans Postgres
        H->>R: POST /agent-executions/{thread}/approve/
        R->>A: Command(resume={approved})
    end
    A->>A: zk_prover → settle (Web3.py) → respond
    R-->>N: AgentLoopExecution (trace, tx_hash, SMS Darja)
    N-->>F: "Ya fallah, el vanne t7allet: 30 m3 lyoum..."
```

## 4. Architecture multi-protocole (6 couches)

```mermaid
flowchart LR
    subgraph Edge["Bord du système"]
      SIM["Simulateur IoT<br/>(NumPy, diurne + anomalies)"]
      TG["Telegram / SMS Darja"]
      OM["Open-Meteo ET0"]
      N8N["n8n<br/>(cron 06:00, webhooks)"]
    end
    subgraph Core["Django 6 (ASGI / Daphne)"]
      GRPC["gRPC proto3<br/>StreamTelemetry"]
      REST["DRF + SimpleJWT<br/>4 rôles RBAC"]
      GQL["Strawberry GraphQL<br/>+ DataLoader"]
      CH["Channels<br/>WebSocket + SSE"]
      SIG["Bus de signaux"]
      MLM["ML : IsolationForest<br/>+ Z-score + prévision 24 h"]
    end
    subgraph Agent["Couche agentique"]
      LG["LangGraph StateGraph<br/>Plan-and-Solve + ReAct + gate humain"]
      MCP["TuniWaterMCP (FastMCP)<br/>resources / tools / prompts"]
      SK["3 skills"]
      LLM["Groq llama-3.3 / Whisper<br/>ou Ollama"]
    end
    subgraph Chain["Blockchain & ZK"]
      SOL["WaterCoopQuotaRegistry.sol<br/>(Anvil / Amoy)"]
    end
    PG[("PostgreSQL 16<br/>domaine + checkpoints")]
    RD[("Redis<br/>channel layer")]
    UI["Streamlit + Plotly"]
    SIM -- protobuf/HTTP2 --> GRPC
    TG --> N8N -- REST --> REST
    OM --> N8N
    GRPC --> SIG --> MLM --> LG
    REST --> LG
    LG <--> MCP
    LG --> SK --> SOL
    LG --> LLM
    LG --> PG
    Core --> PG
    CH <--> RD
    SIG --> CH --> UI
    GQL --> UI
    SIG -.-> N8N
```

## 5. Matrice de comparaison des protocoles

| Critère | REST (DRF) | GraphQL (Strawberry) | gRPC (proto3) | WebSocket / SSE (Channels) |
|---|---|---|---|---|
| Usage dans TunicChain | CRUD, auth JWT, webhooks n8n, intent Darja | Requête imbriquée GDA → parcelles → anomalies → agent → reçus | Ingestion haute fréquence des capteurs | Diffusion live (télémétrie, anomalies, étapes de l'agent, reçus) |
| Format | JSON texte | JSON texte, schéma typé | Binaire protobuf | JSON poussé par le serveur |
| Transport | HTTP/1.1 | HTTP/1.1 | HTTP/2 (multiplexé, streaming) | WS full-duplex / SSE unidirectionnel |
| Contrat | OpenAPI implicite (serializers) | Schéma SDL introspectable | `.proto` contract-first, stubs générés | Groupes Channels |
| Sur/sous-récupération | Oui (plusieurs appels) | Non (client choisit les champs) | N/A | N/A |
| N+1 | `select_related` | DataLoader (5 requêtes SQL constantes) | N/A | N/A |
| Streaming | Non | Subscriptions possibles | Client/serveur/bidirectionnel | Oui |
| Pourquoi ici | Universel, simple pour n8n et mobiles | Un seul aller-retour pour le dashboard | Faible latence, paquets signés HMAC | Mise à jour temps réel du centre de contrôle |

## 6. Où l'automatisation (n8n) est utilisée — et où elle ne l'est pas

| Flux | Outil | Justification |
|---|---|---|
| Télémétrie capteurs → Django | gRPC direct | Volume élevé, binaire : passer par n8n ajouterait sérialisation JSON et latence |
| Raisonnement, quotas, preuves ZK | LangGraph + FastMCP + Web3.py | Typage Pydantic, checkpointing transactionnel, boucle d'auto-correction |
| Météo ET0 quotidienne (06:00) | n8n Cron → `POST /api/v1/external-weather/` | Données ouvertes externes, planifiées, faible fréquence |
| SMS / Telegram Darja entrants | n8n Webhook → `POST /api/v1/darja-intent/` | Intégration de canaux de messagerie |
| Alertes critiques, reçus d'audit | Django webhook → n8n → Telegram / e-mail | Fan-out multi-canal à la frontière du système |
