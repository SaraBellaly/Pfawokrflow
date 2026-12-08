"""Génère la startup fictive FOC dans fixtures/startups/ (FOC.json et FOC/).

Usage :
    python tools/gen_foc.py            # (ré)écrit les fichiers
    python tools/gen_foc.py --check    # compare sans écrire ; code retour 1 si écart
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))

from startups import foc  # noqa: E402

OUT = ROOT / "fixtures" / "startups"
REFERENCE_DATE = date(2026, 12, 8)


def build() -> dict[str, bytes]:
    files = {f"FOC/{name}": content for name, content in foc.box1_files(REFERENCE_DATE).items()}
    files["FOC.json"] = (json.dumps(foc.profile(REFERENCE_DATE), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return files


def pdf_content(content: bytes) -> tuple[list[str], dict[str, str | None]]:
    """Contenu d'un PDF : texte de chaque page et valeur de chaque champ de formulaire."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    fields = {name: None if field.get("/V") is None else str(field.get("/V")) for name, field in (reader.get_fields() or {}).items()}
    return [page.extract_text() for page in reader.pages], fields


def same_content(name: str, stored: bytes, expected: bytes) -> bool:
    if name.endswith(".jpg"):
        return True
    if name.endswith(".pdf"):
        return pdf_content(stored) == pdf_content(expected)
    return stored == expected


def main() -> int:
    parser = argparse.ArgumentParser(description="Génère la startup fictive FOC.")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    files = build()
    if args.check:
        # Les images dépendent du rendu des polices (versions de FreeType, système) : on vérifie seulement
        # leur présence. Les octets d'un PDF dépendent de la version de pypdf ou de ReportLab, alors que son
        # contenu ne change pas : on compare son texte et les valeurs de ses champs. Les JSON et les autres
        # fichiers texte sont comparés octet par octet.
        diffs = [name for name, content in files.items() if not (OUT / name).is_file()
                 or not same_content(name, (OUT / name).read_bytes(), content)]
        for name in diffs:
            print(f"ÉCART   {name}")
        print(f"{len(files)} fichiers attendus, {len(diffs)} écart(s)")
        return 1 if diffs else 0
    for name, content in files.items():
        (OUT / name).parent.mkdir(parents=True, exist_ok=True)
        (OUT / name).write_bytes(content)
    print(f"{len(files)} fichiers écrits dans {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
