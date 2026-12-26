#!/bin/sh
set -eu
app=threathunter-lab-secrets
driver=threathunter-lab-driver-secrets
executor=threathunter-lab-executor-secrets
for volume in "$app" "$driver" "$executor"; do
  docker volume create "$volume" >/dev/null
done
docker run --rm --network none \
  -v "$app:/app" -v "$driver:/driver" -v "$executor:/executor" \
  --entrypoint sh postgres:17 -ceu '
    umask 077
    work=$(mktemp -d)
    trap "rm -rf \"$work\"" EXIT
    cd "$work"
    openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -days 1 -subj /CN=threathunter-lab-ca -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign -addext subjectKeyIdentifier=hash >/dev/null 2>&1
    issue() {
      name=$1; san=$2; eku=$3
      openssl req -newkey rsa:2048 -nodes -keyout "$name.key" -out "$name.csr" -subj "/CN=$name" >/dev/null 2>&1
      printf "subjectAltName=%s\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=%s\n" "$san" "$eku" > "$name.ext"
      openssl x509 -req -in "$name.csr" -CA ca.crt -CAkey ca.key -CAcreateserial -out "$name.crt" -days 1 -extfile "$name.ext" >/dev/null 2>&1
    }
    issue server DNS:lab-app serverAuth
    issue driver URI:urn:threathunter:lab:test-driver clientAuth
    issue executor URI:urn:threathunter:lab:executor clientAuth
    password=$(openssl rand -base64 36 | tr -d "\n")
    printf "%s" "$password" > demo-password
    printf "%s" "$password" > driver-password
    printf "%s" "{\"sandbox_id\":\"lab-sandbox\",\"application_id\":\"test-app\",\"source_id\":\"synthetic\",\"run_id\":\"run-s1\",\"scenario_id\":\"session-demo\",\"revision\":\"1\"}" > scope.json
    cp ca.crt server.crt server.key demo-password scope.json /app/
    cp ca.crt driver.crt driver.key driver-password scope.json /driver/
    cp ca.crt executor.crt executor.key scope.json /executor/
    chown 10001:10001 /app /driver /executor
    chown 10001:10001 /app/* /driver/* /executor/*
    chmod 0400 /app/* /driver/* /executor/*
    chmod 0550 /app
    chmod 0500 /driver /executor
  '
# The generated CA is intentionally long-lived enough for a local acceptance
# cycle. The mounted driver material is read-only inside SOC services.
docker network create threathunter-control >/dev/null 2>&1 || true
