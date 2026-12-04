Optional model artifacts. Every one is optional: the app trains or falls back on CPU when a file is missing.

| File / folder | Used by | Fallback when absent |
|---|---|---|
| `temporal_iforest.joblib` | R1 IsolationForest | trained at startup on clean history |
| `hydraulic_logreg.joblib` | R2 logistic regression | trained at startup on synthetic episodes |
| `report_encoder/` (sentence-transformers) | R3 cross-lingual dedup | TF-IDF char n-grams + bilingual lexicon |

Produce them with `notebooks/train_and_validate.ipynb` (Colab/GPU). Keep scikit-learn at the version pinned in
requirements.txt.
