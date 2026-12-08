"""MLflow experiment tracking. Local default: SQLite + files under radai/data/; set MLFLOW_TRACKING_URI
to use a shared tracking server (e.g. MLflow on Cloud Run backed by Cloud SQL + GCS)."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path

RADAI = Path(__file__).resolve().parents[1]


@contextmanager
def mlflow_run(experiment: str, run_name: str):
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    try:
        import mlflow
    except ImportError:
        yield None
        return
    data = Path(os.getenv("RADAI_MLFLOW_DIR", RADAI / "data"))
    data.mkdir(exist_ok=True)
    try:  # tracking is a convenience: a store MLflow cannot open (e.g. mlflow-skinny without SQL support) must not
        # lose a training run whose results are written to files anyway
        mlflow.set_tracking_uri(os.getenv("MLFLOW_TRACKING_URI", f"sqlite:///{data / 'mlflow.db'}"))
        if mlflow.get_experiment_by_name(experiment) is None:
            mlflow.create_experiment(experiment, artifact_location=(data / "mlruns" / experiment).as_uri())
        mlflow.set_experiment(experiment)
        run = mlflow.start_run(run_name=run_name)
    except Exception as e:  # noqa: BLE001
        print(f"  (MLflow tracking unavailable, results are still written to files: {type(e).__name__}: {str(e)[:160]})")
        yield None
        return
    with run:
        yield mlflow
