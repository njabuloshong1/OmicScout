"""The desktop launcher starts its own server and serves the interface."""
import synth
from omicscout.desktop import main


def test_smoke(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    folder = synth.merscope(tmp_path / "m")
    assert main(["--home", str(tmp_path / "home"), "--smoke-test", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "smoke test passed" in out and "MERSCOPE, 250 cells" in out
