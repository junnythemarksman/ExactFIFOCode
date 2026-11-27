import pytest


@pytest.fixture(scope="session")
def sioux_run_report():
    """The Sioux Falls report of ``exactfifo run``, built once for every test that reads it.

    It runs the exact, proportional and A-FIFO variants (about two minutes),
    so the CLI tests and the paper parity tests share one run.
    """
    from exactfifo import cli
    from exactfifo.scenarios import sioux_falls

    if not sioux_falls.available():
        pytest.skip("run scripts/fetch_sioux_falls.py to fetch the data")
    return cli.build_report("sioux-falls", cli.NETWORKS["sioux-falls"].run_variants)
