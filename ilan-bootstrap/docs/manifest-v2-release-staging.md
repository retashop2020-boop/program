# Manifest v2 Release staging

This procedure creates an isolated, non-editable staging venv. It does not touch the canonical runtime venv.

## Constraints

- Canonical runtime remains `/home/zardakh/ilan-lab/ilan-bootstrap/.venv`.
- Staging is `/home/zardakh/ilan-lab/release-staging`.
- Use the canonical venv's pip only as an installer targeting the staging interpreter; never install into the canonical venv.
- Create staging with `--without-pip` so pip/setuptools do not become accidental runtime dependencies.
- Install only wheels. Do not use editable installs.
- Keep wheelhouse, staging environment, Inventory and Release outside Git.
- Do not create or activate a production key until the staging inventory and ownership verification pass.

## 1. Create isolated venv and wheelhouse

Run from PowerShell:

```powershell
wsl.exe -d Ubuntu --exec bash -lc 'set -eu; ROOT=/home/zardakh/ilan-lab; SRC="$ROOT/ilan-bootstrap"; STAGE="$ROOT/release-staging"; PY="$SRC/.venv/bin/python"; mkdir -p "$STAGE/wheelhouse" "$STAGE/output"; test ! -e "$STAGE/.venv"; "$PY" -m venv --without-pip "$STAGE/.venv"; "$PY" -m pip wheel --wheel-dir "$STAGE/wheelhouse" -r "$SRC/requirements-release-staging.txt"; "$PY" -m pip wheel --no-deps --wheel-dir "$STAGE/wheelhouse" "$ROOT/igor-input-handler/igor-input-handler-v1.0rc2"'
```

This command builds/downloads wheels only. It does not install anything into the canonical venv.

## 2. Install wheels into staging only

```powershell
wsl.exe -d Ubuntu --exec bash -lc 'set -eu; ROOT=/home/zardakh/ilan-lab; SRC="$ROOT/ilan-bootstrap"; STAGE="$ROOT/release-staging"; "$SRC/.venv/bin/python" -m pip --python "$STAGE/.venv/bin/python" install --no-index --find-links "$STAGE/wheelhouse" -r "$SRC/requirements-release-staging.txt" igor-input-handler==1.0.0rc2'
```

If the installed pip does not support `--python`, stop and report its version; do not fall back to installing into the canonical venv.

## 3. Read-only staging inventory facts

```powershell
wsl.exe -d Ubuntu --exec /home/zardakh/ilan-lab/release-staging/.venv/bin/python -c "import sys,sysconfig,importlib.metadata as m; print('EXE',sys.executable); print('PREFIX',sys.prefix); print('PURELIB',sysconfig.get_paths()['purelib']); [print('DIST',d.metadata.get('Name'),d.version,getattr(d,'_path',None)) for d in sorted(m.distributions(),key=lambda x:(x.metadata.get('Name') or '').lower())]"
```

Expected distributions are the explicitly pinned runtime packages, their transitive dependencies, and `igor-input-handler==1.0.0rc2`. Review the complete output before creating the Manifest spec. No package should be editable.

## 4. Inventory and ownership

The next controlled step is to feed the exact distribution list and scan root derived from step 3 into `PythonInventoryProducer`, then validate the resulting Inventory against Manifest v2 and independently run `DistributionOwnershipVerifier`. Do not guess distribution IDs, paths, or wheel-to-distribution mapping.

A successful producer run alone is not final acceptance: the independent ownership verifier must also pass against the same staging venv.

## 5. Signing key

Only after steps 1–4 pass, create the private Ed25519 key under a dedicated WSL-only directory outside the repository, with directory mode `700` and key file mode `600`. The public key is exported separately for the trusted-keys configuration. Never print or paste the private key, include it in Git, or place it in logs.

No production Release is published or Runtime activated by this procedure.


## 6. Rebuild after a pip --target installation

Do not repair or reuse a staging tree whose installed RECORD paths disagree with the actual script locations. Preserve the earlier tree for diagnosis and create a fresh sibling environment:

```powershell
wsl.exe -d Ubuntu --exec bash -lc 'set -eu; R=/home/zardakh/ilan-lab; S=$R/release-staging-direct; test ! -e $S; mkdir -p $S; $R/ilan-bootstrap/.venv/bin/python -m venv --without-pip $S/.venv; $R/ilan-bootstrap/.venv/bin/python -m pip --python $S/.venv/bin/python install --no-index --find-links $R/release-staging/wheelhouse -r $R/ilan-bootstrap/requirements-release-staging.txt igor-input-handler==1.0.0rc2; echo DIRECT_INSTALL_OK'
```

This command uses pip's target-interpreter mode and deliberately does **not** use `--target`. It creates a new environment at `/home/zardakh/ilan-lab/release-staging-direct/.venv`; it does not modify the earlier staging tree or the canonical runtime venv.

After installation, inspect the target `bin` directory and every RECORD entry referring to `bin/`. Do not proceed to Inventory production until each RECORD path resolves to the exact observed file under the declared environment root and every scanned file has an unambiguous owner. The environment's interpreter and activation support files must not be silently treated as distribution-owned files.
