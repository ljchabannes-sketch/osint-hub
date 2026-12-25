"""Construit le moteur en exécutable autonome et le place là où Tauri l'attend.

    uv run python build_sidecar.py

Sortie : app/src-tauri/binaries/osint-hub-sidecar-<triple cible Rust>[.exe]
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent / "app" / "src-tauri" / "binaries"


def target_triple() -> str:
    out = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    return next(line.split(": ")[1] for line in out.splitlines() if line.startswith("host:"))


def main() -> None:
    sep = ";" if sys.platform == "win32" else ":"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--noconfirm", "--clean",
        "--name", "osint-hub-sidecar", "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
        "--add-data", f"{ROOT.parent / 'catalog'}{sep}catalog",
        "--collect-all", "fastembed", "--collect-all", "onnxruntime", "--collect-all", "tokenizers",
        "--collect-submodules", "keyring.backends", "--collect-all", "certifi",
        "--collect-all", "textual", "--collect-submodules", "rich",  # interface terminal
        str(ROOT / "pyinstaller_entry.py"),
    ], check=True)
    ext = ".exe" if sys.platform == "win32" else ""
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / f"osint-hub-sidecar-{target_triple()}{ext}"
    shutil.copy2(ROOT / "dist" / f"osint-hub-sidecar{ext}", dest)
    print(f"-> {dest}")


if __name__ == "__main__":
    main()
