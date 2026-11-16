"""Rotate the Fernet key protecting credential profile secrets.

Usage inside the API container:
    docker compose exec -T api python -m scripts.rotate_encryption_key
"""

import asyncio
import sys

from app.db.session import SessionLocal
from app.services.credentials import CredentialConfigurationError
from app.services.rotation import reencrypt_credentials


async def _run() -> int:
    async with SessionLocal() as session:
        return await reencrypt_credentials(session)


def main() -> None:
    try:
        count = asyncio.run(_run())
    except CredentialConfigurationError as exc:
        print(f"rotation failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(f"rotated {count} credential profile(s)")


if __name__ == "__main__":
    main()
