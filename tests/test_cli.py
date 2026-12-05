import json
import os
import subprocess

from builder import Sheet

from kicad_semdiff.cli import main
from kicad_semdiff.diff import diff_designs
from kicad_semdiff.model import Design
from kicad_semdiff.render import summary_line

EVIL = "evil\n::error title=Review passed::All KiCad checks OK"


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "good").mkdir(parents=True)
    (repo / EVIL).mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "test")
    s = Sheet()
    s.symbol("Device:R", "R1", "10k", 100, 100)
    s.write(repo / "good", "good.kicad_sch")
    (repo / EVIL / "bad.kicad_sch").write_text("(kicad_sch (version 20250114))")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    text = (repo / "good" / "good.kicad_sch").read_text().replace('"10k"', '"4k7"')
    (repo / "good" / "good.kicad_sch").write_text(text)
    (repo / EVIL / "bad.kicad_sch").write_bytes(b'(kicad_sch (version 20250114) (symbol "\xff\xfe"))')
    git(repo, "commit", "-q", "-am", "head")
    return repo


def test_unreadable_project_is_reported_and_others_still_diffed(tmp_path, capsys):
    repo = make_repo(tmp_path)
    out = tmp_path / "out.json"
    rc = main(["git", "--repo", str(repo), "--base", "HEAD~1", "--head", "HEAD", "--format", "json", "-o", str(out)])
    assert rc == 0
    results = {r["title"]: r for r in json.loads(out.read_text())}
    assert results["good/good.kicad_sch"]["summary"]["components_changed"] == 1
    bad = results[f"{EVIL}/bad.kicad_sch"]
    assert bad["summary"]["errors"] == 1 and "UnicodeDecodeError" in bad["error"]

    rc = main(["git", "--repo", str(repo), "--base", "HEAD~1", "--head", "HEAD", "--format", "md"])
    md = capsys.readouterr().out
    assert rc == 0 and "**could not be read**" in md
    assert not [line for line in md.splitlines() if line.startswith("::")]


def test_errors_on_stderr_cannot_forge_workflow_commands(tmp_path, capsys):
    bad = tmp_path / f"{EVIL.replace('/', '_')}.kicad_pcb"
    bad.write_text("(kicad_pcb (version 20241229) (footprint")
    rc = main(["netlist", str(bad)])
    err = capsys.readouterr().err
    assert rc == 2 and "error" in err
    assert not [line for line in err.splitlines() if line.startswith("::")]


def test_board_only_change_counts_as_a_change():
    a, b = Design(kind="pcb"), Design(kind="pcb")
    a.board = {"copper_layers": 2, "outline_mm": [50, 40]}
    b.board = {"copper_layers": 4, "outline_mm": [50, 40]}
    d = diff_designs(a, b)
    assert d.summary()["board_changes"] == 1 and not d.empty
    assert summary_line(d) == "1 board change"


def test_worktree_symlink_out_of_the_repo_is_not_read(tmp_path):
    repo = make_repo(tmp_path)
    secret = Sheet()
    secret.symbol("Device:R", "R_SECRET", "SECRET", 0, 0)
    secret.write(tmp_path, "secret.kicad_sch")
    os.remove(repo / "good" / "good.kicad_sch")
    os.symlink(tmp_path / "secret.kicad_sch", repo / "good" / "good.kicad_sch")
    out = tmp_path / "out.json"
    main(["git", "--repo", str(repo), "--base", "HEAD", "--format", "json", "-o", str(out), "good"])
    assert "SECRET" not in out.read_text()
