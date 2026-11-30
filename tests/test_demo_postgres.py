"""Demo workspace against PostgreSQL: the same scenarios, the same refusals."""
from test_storage_pg import postgres_config, postgres_client  # noqa: F401
from tests import test_demo as contracts


def test_postgres_demo_opens_with_debtors_on_every_stage(postgres_client):
    contracts.test_demo_opens_with_debtors_on_every_stage(postgres_client)


def test_postgres_demo_refuses_anything_that_leaves_the_service(postgres_client):
    contracts.test_demo_refuses_anything_that_leaves_the_service(postgres_client)
