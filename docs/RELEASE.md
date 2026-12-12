# Release guide (`evalbot` on PyPI + GitHub Actions)

This repo prepares the release path but never publishes automatically. Publishing happens only when you manually push a semver tag (`vX.Y.Z`).

## Package name check

Verified via `https://pypi.org/pypi/<name>/json`:

- `evalcore` is already taken on PyPI (HTTP 200).
- `vibecheck` is already taken on PyPI (HTTP 200).
- `evalbot` is available on PyPI (HTTP 404).

`core/pyproject.toml` publishes the PyPI distribution as **`evalbot`**, installs the CLI command **`evalbot`**, and keeps the Python import package **`evalcore`** (`packages = ["evalcore"]`).

## One-time PyPI Trusted Publisher setup

1. Sign in to [pypi.org](https://pypi.org/) and open **Your account -> Publishing -> Add a new pending publisher**.
2. Fill in:
   - **PyPI Project Name:** `evalbot`
   - **Owner:** `eosterloh`
   - **Repository name:** `vibecheck`
   - **Workflow name:** `release.yml`
   - **Environment name:** `pypi`
3. In GitHub repo **Settings -> Environments**, create an environment named `pypi` (optional: add yourself as required reviewer).

## Cut a release (one-time per version)

1. Confirm `main` is green in GitHub Actions (`ci`).
2. Bump `version` in `core/pyproject.toml` and `core/evalcore/__init__.py` (keep both equal, e.g. `0.1.0`), then update the lockfile:

```bash
uv lock
git add core/pyproject.toml core/evalcore/__init__.py uv.lock
git commit -m "Release v0.1.0"
git push origin main
```

3. Tag and push the tag to trigger `.github/workflows/release.yml`:

```bash
git tag -a v0.1.0 -m "v0.1.0"
git push origin v0.1.0
```

4. `.github/workflows/release.yml` verifies the tag matches `core/pyproject.toml`, runs ruff, mypy, pytest, offline calibration `--check`, builds the sdist and wheel, smoke-tests installing the wheel in a clean venv, publishes `evalbot` to PyPI via Trusted Publishing, and creates the GitHub Release with attached artifacts.

## Verify after release

Run from any directory outside this repo:

```bash
uvx evalbot --version
uvx evalbot --help
```

Strangers can also use the GitHub Actions directly at the pushed tag:

- Standalone PR gate (no hosted server or App install): `uses: eosterloh/vibecheck@v0.1.0`
- Private-endpoint action mode (uploads to `evalhost`): `uses: eosterloh/vibecheck/host/action@v0.1.0`
- External results ingest: `uses: eosterloh/vibecheck/host/action/ingest@v0.1.0`

## Optional: create the public demo repository

Once `v0.1.0` is tagged (or using `@main`), run `scripts/make_demo_repo.sh` to create `eosterloh/vibecheck-demo` with the three demo pull requests (pass, blocked regression, latency warning):

```bash
./scripts/make_demo_repo.sh --dry-run   # preview locally without touching GitHub
./scripts/make_demo_repo.sh             # creates eosterloh/vibecheck-demo and opens the 3 PRs
```
