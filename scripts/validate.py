"""Check current generated assets and local Markdown links without a network."""

from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]


def main():
    subprocess.run([sys.executable, str(ROOT / "builds/staff-engineer/build.py"), "--check"], check=True)
    documents = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "*.md"],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.split("\0")
    checked = 0
    for name in sorted(set(documents) - {""}):
        path = ROOT / name
        if not path.is_file():  # Files removed from the current tree may remain in Git's index.
            continue
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text()):
            if re.match(r"(?:[a-zA-Z][a-zA-Z0-9+.-]*:|#)", target):
                continue
            target = unquote(target.split("#", 1)[0].strip("<>"))
            if not (path.parent / target).exists():
                raise SystemExit(f"Broken local link in {name}: {target}")
            checked += 1
    print(f"Verified current build assets and {checked} local Markdown links.")


if __name__ == "__main__":
    main()
