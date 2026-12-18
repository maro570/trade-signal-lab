"""The bench file route hands out a named allowlist, nothing else."""
import pytest


def test_an_allowlisted_file_is_served(tmp_path, monkeypatch):
    import main
    from fastapi.testclient import TestClient
    target = tmp_path / "panel.csv"
    target.write_text("series,frame\nEURUSD,4h\n")
    monkeypatch.setitem(main._BENCH_SERVED, "panel.csv", str(target))
    response = TestClient(main.app).get("/bench/files/panel.csv")
    assert response.status_code == 200
    assert "EURUSD" in response.text
    assert response.headers["content-type"].startswith("text/csv")


def test_a_name_that_is_not_on_the_list_is_a_404():
    import main
    from fastapi.testclient import TestClient
    response = TestClient(main.app).get("/bench/files/..%2F..%2Fetc%2Fpasswd")
    assert response.status_code == 404


def test_a_listed_file_that_is_missing_is_a_404_not_a_crash(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setitem(main._BENCH_SERVED, "vix.csv", "/app/data/bench/does_not_exist.csv")
    assert TestClient(main.app).get("/bench/files/vix.csv").status_code == 404
