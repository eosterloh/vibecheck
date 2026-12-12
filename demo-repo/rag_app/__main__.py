"""Run the Parcelpath docs assistant: ``python -m rag_app --host 127.0.0.1 --port 8765``."""

from __future__ import annotations

import argparse

import uvicorn

from rag_app.app import app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Parcelpath docs assistant")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
