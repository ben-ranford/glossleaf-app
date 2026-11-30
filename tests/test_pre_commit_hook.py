import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]


def run(*arguments: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        arguments, cwd=cwd, check=False, capture_output=True, text=True
    )


def test_hook_requires_a_makefile_in_the_staged_snapshot(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    assert run("git", "init", cwd=repository).returncode == 0
    hooks = repository / ".git" / "hooks"
    shutil.copy(ROOT / "hooks" / "pre-commit", hooks / "pre-commit")
    (hooks / "pre-commit").chmod(0o755)
    (repository / "note.txt").write_text("staged")
    assert run("git", "add", "note.txt", cwd=repository).returncode == 0
    result = run(str(hooks / "pre-commit"), cwd=repository)
    assert result.returncode == 1
    assert "Missing Makefile" in result.stderr


def test_hook_runs_ci_from_the_staged_snapshot(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    assert run("git", "init", cwd=repository).returncode == 0
    hooks = repository / ".git" / "hooks"
    shutil.copy(ROOT / "hooks" / "pre-commit", hooks / "pre-commit")
    (hooks / "pre-commit").chmod(0o755)

    makefile = repository / "Makefile"
    makefile.write_text('ci:\n\t@test "$$(cat marker.txt)" = staged\n')
    (repository / "marker.txt").write_text("staged")
    assert run("git", "add", "Makefile", "marker.txt", cwd=repository).returncode == 0
    (repository / "marker.txt").write_text("unstaged")

    result = run(str(hooks / "pre-commit"), cwd=repository)
    assert result.returncode == 0


def test_installer_adds_merge_commit_dispatcher(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    assert run("git", "init", cwd=repository).returncode == 0
    shutil.copytree(ROOT / "hooks", repository / "hooks")

    result = run(str(ROOT / "scripts" / "install-hooks.sh"), cwd=repository)

    assert result.returncode == 0
    dispatcher = repository / ".git" / "hooks" / "pre-merge-commit"
    assert dispatcher.is_file()
    assert dispatcher.stat().st_mode & 0o111
    assert "pre-commit" in dispatcher.read_text()
