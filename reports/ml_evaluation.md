# ML anomaly detection - evaluation report

Generated: 2026-12-04T13:26:25.134451+00:00  
Dataset: 8 plots x 120 h @10 min, 17280 points, 744 labelled anomalous, 16 injected events (seed 2).

## Point-level metrics (MOISTURE + FLOW + TEMP)

| Method | Precision | Recall | F1 | TP | FP | FN |
|---|---|---|---|---|---|---|
| IsolationForest | 0.4342 | 0.6035 | 0.5051 | 449 | 585 | 295 |
| RollingZScore | 0.0914 | 0.0632 | 0.0747 | 47 | 467 | 697 |
| DomainRules | 0.9402 | 0.6129 | 0.7421 | 456 | 29 | 288 |
| Ensemble | 0.8755 | 0.6237 | 0.7284 | 464 | 66 | 280 |

## Ensemble per metric

| Metric | Precision | Recall | F1 |
|---|---|---|---|
| FLOW | 1.0 | 1.0 | 1.0 |
| MOISTURE | 0.9081 | 0.649 | 0.757 |
| TEMP | 0.7351 | 0.4405 | 0.5509 |

## Event-level recall: 1.0

| Anomaly type | Events | Detected | Recall |
|---|---|---|---|
| PIPE_BURST | 3 | 3 | 1.0 |
| SENSOR_STUCK | 4 | 4 | 1.0 |
| SIROCCO_STRESS | 7 | 7 | 1.0 |
| WATER_THEFT | 2 | 2 | 1.0 |
