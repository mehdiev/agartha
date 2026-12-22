"""Experiment tracking with MLflow: one run per trained model and dataset version, with parameters, metrics and the model.

Tracking never breaks the app: any failure is swallowed and the run is simply not logged.
Set AGARTHA_MLFLOW=0 to turn it off. Set MLFLOW_TRACKING_URI to log to a server; the default is a SQLite file next to the app database.
"""
import os
import threading

from . import store


def enabled() -> bool:
    return os.getenv("AGARTHA_MLFLOW", "1") != "0"


def uri() -> str:
    return os.getenv("MLFLOW_TRACKING_URI") or "sqlite:///" + (store.path().parent / "mlflow.db").as_posix()


def log_run(experiment: str, run_name: str, key: str, params: dict, metrics: dict, series: dict | None = None,
            documents: dict | None = None, model=None, register: str | None = None) -> bool:
    """Log once per `key`. `series` maps a metric name to [(step, value)]. `documents` maps a file name to a JSON-able dict."""
    if not enabled() or store.get_meta("mlflow:" + key):
        return False
    try:
        import mlflow
        mlflow.set_tracking_uri(uri())
        client = mlflow.MlflowClient()
        if client.get_experiment_by_name(experiment) is None:
            where = None if uri().startswith("http") else (store.path().parent / "mlartifacts" / experiment).as_uri()
            client.create_experiment(experiment, artifact_location=where)
        mlflow.set_experiment(experiment)
        with mlflow.start_run(run_name=run_name) as run:
            mlflow.log_params({k: str(v)[:250] for k, v in params.items()})
            mlflow.log_metrics({k: float(v) for k, v in metrics.items() if v is not None})
            for name, points in (series or {}).items():
                for step, value in points:
                    mlflow.log_metric(name, float(value), step=int(step))
            for name, body in (documents or {}).items():
                mlflow.log_dict(body, name)
            if model is not None:
                mlflow.sklearn.log_model(model, name="model", registered_model_name=register, serialization_format="cloudpickle")
            store.set_meta("mlflow:" + key, run.info.run_id)
        return True
    except Exception:
        return False


def in_background(*args, **kwargs):
    """Log without making the caller wait."""
    if enabled():
        threading.Thread(target=log_run, args=args, kwargs=kwargs, daemon=True).start()
