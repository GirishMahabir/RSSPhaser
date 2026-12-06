# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub private vulnerability
reporting: open the repository's **Security** tab and choose **Report a
vulnerability**. Do not open a public issue for a security problem.

The maintainer enables this feature in the repository's security settings. If the
Security tab does not offer the report form, it is not enabled yet; open a public issue
that says only "I need to report a security problem privately", with no details.

Helpful details: affected version or commit, steps to reproduce, and the impact you
expect. This is a volunteer-run project, so response times are best effort.

## Supported versions

| Version | Status |
|---|---|
| v2 (development, `docs/V2_DESIGN.md`) | Under development; not yet released |
| v1 | Supported until v2.0.0 ships; `release/v1` then receives security fixes for 6 months |

## Scope and design

The security design is in [docs/V2_DESIGN.md](docs/V2_DESIGN.md) section 6, and the
draft threat model is in [docs/security/threat-model.md](docs/security/threat-model.md).
RSSPhaser sends no telemetry.
