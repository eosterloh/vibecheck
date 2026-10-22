"""Run the webhook server. `evalhost serve` does not deploy anywhere."""

from __future__ import annotations

import os

import typer

app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.command()
def serve(port: int = typer.Option(8787, "--port")) -> None:
    """Listen for GitHub webhooks. Refuses to start without GITHUB_WEBHOOK_SECRET."""
    import uvicorn

    from .config import Settings

    settings = Settings.from_env()
    settings.require_webhook_secret()
    os.environ.setdefault("PORT", str(port))
    uvicorn.run("evalhost.web:app", host="127.0.0.1", port=port)


@app.command()
def work() -> None:
    """Drain the queue until stopped. This is the process a separate worker (or Modal) runs."""
    import asyncio

    from .config import Settings
    from .web import create_app

    settings = Settings.from_env()
    api = create_app(None, settings, start_worker=False)
    service = api.state.service

    async def _forever() -> None:
        while True:
            await service.drain(limit=10)
            await asyncio.sleep(0.4)

    asyncio.run(_forever())


@app.command()
def permissions() -> None:
    """Print the GitHub App permission set this host needs."""
    from .github import APP_EVENTS, APP_PERMISSIONS

    for name, level in APP_PERMISSIONS.items():
        typer.echo(f"{name}: {level}")
    typer.echo("events: " + ", ".join(APP_EVENTS))


if __name__ == "__main__":
    app()
