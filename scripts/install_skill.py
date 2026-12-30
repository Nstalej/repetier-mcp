"""Install the public Repetier-G-code skill from a checked-out repository.

Only creates a new skill directory. Does not modify any MCP configuration,
existing skills, printer, or registry. For updates, first review and back up
the existing skill including the private local files; never overwrite silently.
"""
import argparse
import os
from pathlib import Path
import shutil
import sys

SKILL_NAME = "repetier-gcode"
PRIVATE_NAMES = {"local-machine.md", "fleet.local.json", "registry.local.json", "printers.local.json"}


def install(source: Path, skills_dir: Path) -> Path:
    source = source.resolve(strict=True)
    files = [p for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts
             and p.suffix != ".pyc"]
    if not (source / "SKILL.md").is_file() or not files:
        raise ValueError("Skill source not found")
    # Public repo checkout only, and fail closed on private/runtime material.
    for p in files:
        if p.is_symlink() or not p.resolve().is_relative_to(source):
            raise ValueError("Symlinks are not supported in skill source")
        if p.name in PRIVATE_NAMES or p.name.endswith(".local.json") or p.name.startswith(".env"):
            raise ValueError("Private runtime configuration detected. Install only from the public checkout.")
    skills_dir = skills_dir.expanduser().resolve()
    target = skills_dir / SKILL_NAME
    if target.exists() or target.is_symlink():
        raise FileExistsError("Skill already installed; keep local settings and review changes before updating")
    skills_dir.mkdir(parents=True, exist_ok=True)
    target.mkdir(exist_ok=False)
    for p in files:
        dest = target / p.relative_to(source)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with p.open("rb") as inp, dest.open("xb") as out:
            shutil.copyfileobj(inp, out)
        if dest.read_bytes() != p.read_bytes():
            raise OSError("Skill install verification failed")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, default=Path.home() / ".agents" / "skills",
                        help="Skill discovery directory of your Codex client")
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1] / "skills" / SKILL_NAME
    try:
        legacy_root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "skills"
        legacy = legacy_root.expanduser().resolve() / SKILL_NAME
        if args.skills_dir.expanduser().resolve() != legacy.parent and legacy.exists():
            raise FileExistsError("Existing skill in CODEX_HOME/skills; preserve it instead of installing a duplicate")
        print(f"Installed new skill at {install(source,args.skills_dir)}")
        print("Restart or open a new Codex conversation if the skill is not yet listed.")
    except (OSError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
