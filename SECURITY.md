# Security policy - splatvr-studio

- Report vulnerabilities privately to the owner; do not open public issues.
- Secrets live only in environment variables / the OS secret store. `.env` is never committed.
- Every change passes the `secret_scan` and `dependency_scan` gates.
