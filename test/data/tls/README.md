# Test-only TLS certificates

These are throwaway self-signed certificates for the remote-server TLS tests
(`test/remote/remote_server_tls.py`).  They are **not secrets** and must never
be used outside the test suite.

Regenerate with:

```sh
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem \
    -days 3650 -subj "/CN=vamos-test-ca"
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr \
    -subj "/CN=localhost"
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial \
    -out server.pem -days 3650 -sha256 \
    -extfile <(printf 'subjectAltName=DNS:localhost,IP:127.0.0.1')
openssl req -newkey rsa:2048 -nodes -keyout client.key -out client.csr \
    -subj "/CN=vamos-test-client"
openssl x509 -req -in client.csr -CA ca.pem -CAkey ca.key -CAcreateserial \
    -out client.pem -days 3650 -sha256 \
    -extfile <(printf 'basicConstraints=CA:FALSE\nextendedKeyUsage=clientAuth')
```

* `ca.pem` — the CA that signed both leaf certs (trusted by the test client;
  used as the server's mTLS client-certificate CA).
* `server.pem` / `server.key` — the server certificate (SAN `localhost`,
  `127.0.0.1`).
* `client.pem` / `client.key` — the client certificate for the mTLS test.
