#!/usr/bin/env bash
set -euo pipefail

# Creates an internal-CA-signed certificate for the lab host names.
# Output goes to .lab/certs (ignored by git); never commit the key.

OUT_DIR="${1:-.lab/certs}"
export MSYS_NO_PATHCONV=1
HOSTS="${LAB_TLS_HOSTS:-monitor.mgkk.internal auth.mgkk.internal grafana.mgkk.internal}"

mkdir -p "$OUT_DIR"
umask 077

if [[ ! -f "$OUT_DIR/lab-ca.key" ]]; then
  openssl genrsa -out "$OUT_DIR/lab-ca.key" 3072
  openssl req -x509 -new -nodes -sha256 -days 3650 \
    -key "$OUT_DIR/lab-ca.key" \
    -subj "/CN=MGKK Lab CA" \
    -out "$OUT_DIR/lab-ca.crt"
fi

SAN="DNS:${HOSTS// /,DNS:},IP:127.0.0.1,IP:::1"
cat >"$OUT_DIR/server.ext" <<EOF
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = $SAN
EOF

openssl genrsa -out "$OUT_DIR/tls.key" 2048
openssl req -new -sha256 \
  -key "$OUT_DIR/tls.key" \
  -subj "/CN=${HOSTS%% *}" \
  -out "$OUT_DIR/server.csr"
openssl x509 -req -sha256 -days 825 \
  -in "$OUT_DIR/server.csr" \
  -CA "$OUT_DIR/lab-ca.crt" \
  -CAkey "$OUT_DIR/lab-ca.key" \
  -CAcreateserial \
  -extfile "$OUT_DIR/server.ext" \
  -out "$OUT_DIR/tls.crt"
rm -f "$OUT_DIR/server.csr" "$OUT_DIR/server.ext" "$OUT_DIR/lab-ca.srl"
chmod 600 "$OUT_DIR/tls.key" "$OUT_DIR/lab-ca.key"

echo "CA:     $OUT_DIR/lab-ca.crt"
echo "Cert:   $OUT_DIR/tls.crt"
echo "Key:    $OUT_DIR/tls.key"
