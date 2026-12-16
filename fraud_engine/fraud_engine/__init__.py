"""Real-time fraud detection engine.

Modules:
    config:     Shared constants (categories, cities, feature names).
    simulator:  Synthetic card transactions with labelled fraud scenarios.
    features:   Per-card streaming feature state, shared by training and serving.
    dataset:    Simulator -> features -> time-based train / validation / test split.
    model:      PyTorch network (category embedding + MLP, normalisation built in).
    train:      Training loop, early stopping, threshold choice, model bundle export.
    evaluate:   Metrics and baselines (rules engine, logistic regression).
    registry:   Save / load model bundles locally or on Amazon S3.
    scoring:    Online scorer: features + model + reason codes for one transaction.
    api:        FastAPI scoring service.
    stream:     Kafka source/sink, MongoDB alert store, the streaming worker and a replay tool.
"""

__version__ = "0.1.0"
