"""Run the webhook server. `evalhost serve` does not deploy anywhere."""

from __future__ import annotations

import os

import typer

from .config import Settings

app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.command()
def serve(
    port: int | None = typer.Option(None, "--port", help="Defaults to $PORT or 8787."),
    host: str | None = typer.Option(None, "--host", help="Defaults to $EVALHOST_HOST or 127.0.0.1."),
) -> None:
    """Listen for GitHub webhooks. Refuses to start without GITHUB_WEBHOOK_SECRET."""
    import uvicorn

    from .config import Settings

    settings = Settings.from_env()
    settings.require_webhook_secret()
    bind_port = port if port is not None else int(os.environ.get("PORT") or "8787")
    bind_host = host or os.environ.get("EVALHOST_HOST") or "127.0.0.1"
    uvicorn.run("evalhost.web:app", host=bind_host, port=bind_port)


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


def _require_token_settings() -> Settings:
    from .config import NotConfigured

    settings = Settings.from_env()
    try:
        settings.require_action_token()
    except NotConfigured as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    return settings


@app.command("ingest-token")
def ingest_token(
    repo: str = typer.Option(..., "--repo", help="owner/name"),
    revoke_prefix: str | None = typer.Option(
        None, "--revoke-prefix", help="Revoke the token with this prefix."
    ),
) -> None:
    """Mint a per-repo ingest token. The plaintext is printed once and is not stored."""
    from .state import State
    from .tokens import PREFIX_RE, issue_ingest_token

    settings = _require_token_settings()
    state = State(settings.state_dir / "state.sqlite")
    if revoke_prefix is not None:
        if not PREFIX_RE.fullmatch(revoke_prefix):
            typer.echo("prefix must be 8 hex characters", err=True)
            raise typer.Exit(1)
        removed = state.revoke_ingest_prefix(revoke_prefix)
        if removed == 0:
            typer.echo("no token with that prefix", err=True)
            raise typer.Exit(1)
        typer.echo(f"revoked {removed}")
        return
    try:
        raw, prefix = issue_ingest_token(state, repo)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"prefix {prefix}", err=True)
    typer.echo("Save this token now. It is not stored and will not be shown again.", err=True)
    typer.echo(raw)


@app.command("ingest-tokens")
def ingest_tokens() -> None:
    """List ingest token prefixes. The secret is not stored and is not printed."""
    from .state import State

    settings = _require_token_settings()
    state = State(settings.state_dir / "state.sqlite")
    rows = state.ingest_tokens()
    if not rows:
        typer.echo("no ingest tokens")
        return
    for row in rows:
        typer.echo(f"{row.repo} {row.prefix} {row.created_at}")


@app.command()
def permissions() -> None:
    """Print the GitHub App permission set this host needs."""
    from .github import APP_EVENTS, APP_PERMISSIONS

    for name, level in APP_PERMISSIONS.items():
        typer.echo(f"{name}: {level}")
    typer.echo("events: " + ", ".join(APP_EVENTS))


if __name__ == "__main__":
    app()
