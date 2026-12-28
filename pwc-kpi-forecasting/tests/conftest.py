import os
from contextlib import suppress
from uuid import uuid4

import pytest


@pytest.fixture(scope="session")
def sql_server():
    """Set KPI_TEST_SQL_PASSWORD (and _SERVER) to run the tests that need SQL Server."""
    password = os.environ.get("KPI_TEST_SQL_PASSWORD")
    if not password:
        pytest.skip("SQL Server is not available")
    server = os.environ.get("KPI_TEST_SQL_SERVER", "127.0.0.1,14333")
    if os.environ.get("KPI_TEST_SQL_DRIVER") == "mssql-python":
        import mssql_python as driver

        prefix = ""
    else:
        import pyodbc as driver

        driver.pooling = False
        prefix = "Driver={ODBC Driver 18 for SQL Server};"

    def connect(database, autocommit=False):
        connection = driver.connect(
            f"{prefix}Server={server};Database={database};UID=sa;PWD={password};"
            "Encrypt=yes;TrustServerCertificate=yes;"
        )
        connection.autocommit = autocommit
        return connection

    return connect


@pytest.fixture
def database(sql_server):
    from pwc_kpi_forecasting.operations.store import Store

    name = f"kpi_{uuid4().hex}"
    master = sql_server("master", autocommit=True)
    master.execute(f"CREATE DATABASE {name}")
    opened = []

    def connect(role=None):
        connection = sql_server(name)
        if role:
            # The restricted role shows a missing permission that an administrator would hide.
            connection.execute(f"EXECUTE AS USER = 'test_{role}'")
            connection.commit()
        opened.append(connection)
        return connection

    admin = Store(connect())
    admin.apply_schema()
    admin.apply_schema()
    with admin.transaction() as cursor:
        for role in ("kpi_job", "kpi_portal"):
            cursor.execute(f"CREATE USER test_{role} WITHOUT LOGIN")
            cursor.execute(f"ALTER ROLE {role} ADD MEMBER test_{role}")
    yield connect
    for connection in opened:
        # The portal closes its connections itself, and pyodbc refuses a second time.
        with suppress(Exception):
            connection.close()
    master.execute(f"ALTER DATABASE {name} SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
    master.execute(f"DROP DATABASE {name}")
    master.close()
