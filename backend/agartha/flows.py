"""Prefect flow for a retrain run: train or load the champion, write metrics, drift report and features.

The flow never promotes a model. Promotion stays an explicit analyst action (POST /api/v1/model/promote).
Run once locally with: poetry run python -m agartha.flows
"""

from prefect import flow, task

from . import pipeline


@task(name="evaluate-model", retries=1)
def evaluate() -> dict:
    return pipeline.run()


@flow(name="agartha-retrain")
def retrain() -> dict:
    return evaluate()


if __name__ == "__main__":
    print(retrain())
