# Secrets and key rotation

Secrets never live in this repository. `.env` is ignored by git; Compose reads
`ENCRYPTION_KEY` and `ENCRYPTION_KEY_OLD` from the environment and passes them
to the API and poller worker. Credential profile secrets are encrypted with
Fernet before they reach PostgreSQL and are write-only in the API.

## Generate a key

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Store the value only in `.env` on the deployment host (mode `600`, owned by the
deployment user) and in your secret manager if you use one.

## Rotate the Fernet key

1. Generate the new key and keep the old one:

   ```bash
   NEW_KEY=$(uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
   OLD_KEY=$(grep '^ENCRYPTION_KEY=' .env | cut -d= -f2-)
   ```

2. Update `.env`:

   ```dotenv
   ENCRYPTION_KEY=<new key>
   ENCRYPTION_KEY_OLD=<old key>
   ```

3. Recreate the services so both keys are present, then confirm the API is
   healthy:

   ```bash
   docker compose --env-file .env --env-file .env.lab up -d --no-deps api poller-worker
   curl -fsS https://monitor.mgkk.internal/api/health
   ```

4. Re-encrypt every stored profile secret with the new key:

   ```bash
   docker compose --env-file .env --env-file .env.lab exec -T api \
     python -m scripts.rotate_encryption_key
   ```

   The command prints the number of profiles updated and exits non-zero if any
   ciphertext cannot be decrypted; nothing is committed in that case.

5. Verify a device still polls (or edit and re-save one credential profile in
   the UI), then remove `ENCRYPTION_KEY_OLD` from `.env` and recreate the
   services again:

   ```bash
   docker compose --env-file .env --env-file .env.lab up -d --no-deps api poller-worker
   ```

   Open the Credentials tab as an admin and confirm an existing profile is
   still usable. If it is not, restore the old key and repeat from step 2.

## Device profile files

Profile YAML files live in `profiles/` and contain no secrets. Compose mounts
that directory into the API and worker, so admins can edit files in the UI
(admin-only Profiles tab). Every save is validated as a complete set before it
is written: YAML syntax, schema, duplicate names, inheritance cycles, and the
required `generic-snmp` baseline. Secret-like keys are rejected. A rejected
save leaves the previous file untouched. The API reloads immediately; the
worker notices file changes on its next tick (or after
`WORKER_TICK_SECONDS`). Failed worker reloads keep the previous valid registry.

The files remain version-controlled: review `git diff profiles/` and commit
intentional changes after editing through the UI or on disk.
