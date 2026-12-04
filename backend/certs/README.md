# Public CA certificates

`prod-jobs-server-ca.pem` is the public server CA of the Cloud SQL instance `prod-jobs`. It is a Google-managed internal CA, valid until 2036-10-19. Go queue erase recovery uses it to verify the server with `sslmode=verify-full`: the `GO_QUEUE_ERASE_RECOVERY_DATABASE_URL` DSN sets `sslrootcert=/app/certs/prod-jobs-server-ca.pem`. It is a public certificate, not a secret.

To refresh it, run `gcloud sql instances describe prod-jobs --format='value(serverCaCert.cert)'`. When the instance rotates its CA, update this file and the test fingerprint together.
