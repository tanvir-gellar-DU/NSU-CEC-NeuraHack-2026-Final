Optional model artifacts. Every one is optional: the app trains or falls back on CPU when a file is missing.

| File / folder | Used by | Fallback when absent |
|---|---|---|
| `temporal_iforest.joblib` | R1 IsolationForest | trained at startup on clean history |
| `hydraulic_logreg.joblib` | R2 logistic regression | trained at startup on synthetic episodes |

None are shipped: the app trains both models on CPU at startup. To replace one, save a scikit-learn model
(same features, scikit-learn version pinned in requirements.txt) under this folder.
