from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALL_PS1 = ROOT / "scripts" / "install.ps1"


def _install_script() -> str:
    return INSTALL_PS1.read_text(encoding="utf-8")


def test_zip_fallback_creates_updateable_branch_checkout() -> None:
    source = _install_script()
    fallback_start = source.index("# Fallback: download ZIP archive")
    fallback_end = source.index("# Cleanup temp files", fallback_start)
    fallback = source[fallback_start:fallback_end]

    assert "git -c windows.appendAtomically=false init -b $Branch" in fallback
    assert "git -c windows.appendAtomically=false fetch --depth 1 origin $Branch" in fallback
    assert "git -c windows.appendAtomically=false checkout -B $Branch FETCH_HEAD" in fallback


def test_existing_repo_validation_rejects_unborn_or_originless_repo() -> None:
    source = _install_script()
    validation_start = source.index("$repoValid = $false")
    validation_end = source.index("if ($repoValid)", validation_start)
    validation = source[validation_start:validation_end]

    assert "git -c windows.appendAtomically=false remote get-url origin" in validation
    assert "git -c windows.appendAtomically=false rev-parse --verify HEAD" in validation
