# Keycloak and AD sign-in

Keycloak provides the OIDC login for the monitoring UI and the `admin`,
`operator`, and `viewer` realm roles. It runs inside Compose with a separate
`keycloak` database on the existing PostgreSQL service. The container publishes
no host ports: browsers reach it through Caddy on the `auth.<domain>` name once
the reverse-proxy step is in place.

## What is imported and what is configured

`realm-mgkk.json` is the version-controlled realm export. It contains no
users, client secrets, or directory bind credentials. It defines:

- the `admin`, `operator`, and `viewer` realm roles;
- the public `mgkk-web` browser client using authorization code + PKCE;
- the bearer-only `mgkk-api` audience client and an audience mapper on
  `mgkk-web`;
- the `MGKK-Admins`, `MGKK-Operators`, and `MGKK-Viewers` groups with their
  realm role mappings;
- a five-minute access-token lifetime and brute-force protection.

Keycloak imports the realm on first start. Later changes to the JSON are not
re-applied because the import strategy is `IGNORE_EXISTING`. The one-shot
`keycloak-config` service applies deployment-specific settings after every
start:

- sets the `mgkk-web` redirect URIs and web origins from
  `MONITOR_PUBLIC_URL`, plus `KEYCLOAK_DEV_ORIGIN` when set;
- ensures the three role groups and their role mappings exist;
- optionally creates or updates the AD/LDAP user federation and group mapper;
- optionally creates local `dev-admin`, `dev-operator`, and `dev-viewer` users
  for a lab without AD.

The script is idempotent and never prints the bind credential or passwords.

## Required settings

Add these to `.env`; the Compose file refuses to start Keycloak without the
bootstrap password.

```dotenv
KEYCLOAK_PUBLIC_URL=https://auth.mgkk.internal
MONITOR_PUBLIC_URL=https://monitor.mgkk.internal
KEYCLOAK_ADMIN_USERNAME=kcadmin
KEYCLOAK_ADMIN_PASSWORD=<random bootstrap password>
KEYCLOAK_DEV_ORIGIN=http://localhost:5273
```

`KEYCLOAK_ADMIN_PASSWORD` bootstraps the temporary admin only for the first
start. Keycloak stores the account in its database afterwards. Put a random
password in `.env`, never in git or the realm export. Remove
`KEYCLOAK_DEV_ORIGIN` in production unless the Vite development server must be
able to sign in.

The initial login URLs will use the names in `KEYCLOAK_PUBLIC_URL` and
`MONITOR_PUBLIC_URL`. Change both before deploying, and point internal DNS and
the Caddy certificate at them.

## Active Directory / LDAP federation

Federation is off by default. Enable it after creating the bind account and
confirming that the three AD groups exist at the group search root:

```dotenv
KEYCLOAK_AD_FEDERATION_ENABLED=true
KEYCLOAK_AD_VENDOR=ad
KEYCLOAK_AD_URL=ldaps://dc1.example.internal:636
KEYCLOAK_AD_BIND_DN=CN=svc-mgkk,OU=Service Accounts,DC=example,DC=internal
KEYCLOAK_AD_BIND_CREDENTIAL=<random bind password>
KEYCLOAK_AD_USERS_DN=OU=Users,DC=example,DC=internal
KEYCLOAK_AD_GROUPS_DN=OU=Groups,DC=example,DC=internal
```

The lab default `ldaps://` URL is preferred. If the domain controller requires
StartTLS on `ldap://`, set `KEYCLOAK_AD_USE_STARTTLS=true`. The AD groups must
be named exactly `MGKK-Admins`, `MGKK-Operators`, and `MGKK-Viewers`, or the
group mapper will import them without granting an application role. Users
without one of those groups can authenticate but receive no role and the API
will reject them. `KEYCLOAK_AD_SYNC_ON_START=true` triggers a full user/group
sync each time the configuration job runs; with roughly ten users this is
cheap. Set it to `false` after the initial sync if you prefer.

For generic LDAP rather than AD, set `KEYCLOAK_AD_VENDOR=other`. The defaults
then use `uid`, `entryUUID`, `inetOrgPerson`, and `groupOfNames`; override
`KEYCLOAK_AD_USERNAME_ATTRIBUTE`, `KEYCLOAK_AD_RDN_ATTRIBUTE`,
`KEYCLOAK_AD_UUID_ATTRIBUTE`, `KEYCLOAK_AD_USER_OBJECT_CLASSES`, or
`KEYCLOAK_AD_GROUP_OBJECT_CLASSES` if the directory differs.

### LDAPS certificate trust

Keycloak verifies the LDAPS server certificate. If the domain controller uses
an internal CA, add that CA to a JVM truststore and pass it through
`KEYCLOAK_JAVA_OPTS_APPEND`, for example:

```dotenv
KEYCLOAK_JAVA_OPTS_APPEND=-Djavax.net.ssl.trustStore=/certs/keycloak-truststore.p12 -Djavax.net.ssl.trustStorePassword=<truststore password>
```

Mount the truststore read-only in a Compose override. Do not disable
certificate verification or commit a truststore containing private keys.

## Local development users

For a lab without a domain controller, set a random lab-only value and enable
the gated accounts:

```dotenv
KEYCLOAK_DEV_USERS=true
KEYCLOAK_DEV_PASSWORD=<random lab password>
```

The config job creates `dev-admin`, `dev-operator`, and `dev-viewer`, resets
their password to that value, and puts each in the matching role group. Never
enable this outside a lab. These are local Keycloak users, not AD users.

## Run and verify

```bash
docker compose --env-file .env up -d postgres keycloak-db-init keycloak keycloak-config
docker compose logs --tail 50 keycloak keycloak-config
```

The config job exits after applying settings. A non-zero exit is visible in
`docker compose ps -a` and its logs. Keycloak remains running.

Verify the imported realm with the admin CLI. On Windows Git Bash, keep
`MSYS_NO_PATHCONV=1` so the container paths are not rewritten.

```bash
MSYS_NO_PATHCONV=1 docker compose exec -T keycloak \
  /opt/keycloak/bin/kcadm.sh config credentials \
  --server http://localhost:8080 --realm master \
  --user "$KEYCLOAK_ADMIN_USERNAME" --password "$KEYCLOAK_ADMIN_PASSWORD"
MSYS_NO_PATHCONV=1 docker compose exec -T keycloak \
  /opt/keycloak/bin/kcadm.sh get realms/mgkk --fields realm,enabled
MSYS_NO_PATHCONV=1 docker compose exec -T keycloak \
  /opt/keycloak/bin/kcadm.sh get roles -r mgkk --fields name
MSYS_NO_PATHCONV=1 docker compose exec -T keycloak \
  /opt/keycloak/bin/kcadm.sh get groups -r mgkk --fields name
```

Expected realm roles are `admin`, `operator`, and `viewer` alongside Keycloak’s
built-in roles. The three `MGKK-*` groups must each map to their role. After
enabling AD, check the federation component and mapper:

```bash
MSYS_NO_PATHCONV=1 docker compose exec -T keycloak \
  /opt/keycloak/bin/kcadm.sh get components -r mgkk
```

Look for `MGKK AD` (`ldap` provider) and `MGKK AD groups` (`group-ldap-mapper`).
Do not paste the component output into tickets or git: the LDAP component
contains the bind credential.

## Operational notes

- The realm export is safe to commit; runtime Keycloak exports can contain
  imported users, hashed credentials, and directory bind secrets. Keep runtime
  exports out of git.
- Back up the `keycloak` database with PostgreSQL. Losing it loses realm
  settings and local users, but AD identities remain in the directory.
- Rotate the AD bind credential in `.env`, then re-run `keycloak-config`. It
  updates the existing LDAP component in place. Do not put the credential in
  `realm-mgkk.json`.
- Role changes made in AD appear after the group sync and the next sign-in or
  token refresh. Access tokens last five minutes.
- To reset a lab realm, remove the `keycloak` database and restart Keycloak.
  Never do that on a deployed server without a backup.
