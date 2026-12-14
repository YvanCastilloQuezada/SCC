# Export the qualified Cayu environment inventory

## Purpose

Export the actual installed distribution set from the already-qualified Cayu 0.27.0 virtual environment. This is the next evidence step for the transitive dependency and license audit.

The helper is intentionally read-only with respect to:
- the Cayu virtual environment;
- the pinned Cayu source checkout;
- the installed packages.

It writes an evidence folder beneath the existing qualification run's `evidence/` directory. It does not install packages, contact providers, modify upstream, or change SCC runtime code.

## Run

From the SCC server:

```bash
bash scripts/f0/export_cayu_environment.sh
```

Override the qualification root only if the environment was deliberately relocated:

```bash
RUN="/absolute/path/to/cayu-qualification-run" bash scripts/f0/export_cayu_environment.sh
```

## Expected artifacts

- `python-version.txt`
- `pip-version.txt`
- `cayu-version.json`
- `source-commit.txt`
- `source-status.txt`
- `wheel-sha256.txt`
- `pip-inspect.json`
- `pip-list.json`
- `pip-freeze.txt`
- `pip-check.txt`
- `SHA256SUMS`

## Interpretation

`pip inspect` and `pip list` describe the installed environment. They are the input for a separate license/SBOM review; they do not themselves certify license compatibility.

A clean `pip check` verifies declared dependency consistency only. It is not a vulnerability scan, license audit, sandbox test, or proof that the environment is reproducible.

Do not publish the inventory blindly if it contains private package indexes, internal URLs, or environment-specific paths. Review and redact only sensitive metadata while preserving the original local evidence and its hashes.

The script avoids `set` and `exit` and reports partial failures explicitly. It does not convert a failed export into PASS.
