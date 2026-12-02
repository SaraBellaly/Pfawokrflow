"""Lance la démo locale de la Box 1 : python tools/run_box1_demo.py"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))

import uvicorn  # noqa: E402

from box1.demo_app import create_demo_app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--samples", type=Path, default=ROOT / "samples" / "box1")
    args = parser.parse_args()
    print(f"Documents synthétiques : {args.samples}", flush=True)
    uvicorn.run(create_demo_app(args.samples), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
