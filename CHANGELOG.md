# Squid image changelog

## Unreleased — Ceph 19.2.3 on Ubuntu 24.04 LTS (amd64)

These are container-image changes. The upstream Ceph version remains 19.2.3.

- **OSD provisioning:** Cephadm now logs the drive-group service name instead of serializing the entire spec as YAML. This works around a manager failure that could leave `ceph orch apply osd --all-available-devices` scheduled with no OSDs created. Device selection and explicit YAML export are unchanged. This is an image workaround, not a backport of the upstream manager interpreter fix.
- **RESTful manager module:** Self-signed certificate generation now uses Ubuntu’s existing crypto subprocess helper. The module no longer imports PyO3-backed OpenSSL directly into its manager subinterpreter. No new crypto dependency is installed.
- **Cephadm canary:** CI enables `restful`, generates a self-signed certificate, and requires all three OSDs to be up and in within the existing polling window. On OSD timeout it captures cluster health, service events, device inventory, and recent Cephadm logs.
