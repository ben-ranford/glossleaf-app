# Security policy

## Supported versions

Security fixes are made on the current release line. Use the newest published
release before reporting a problem.

## Report a vulnerability

Do not disclose a suspected vulnerability in a public issue. Use GitHub's
private security advisory form for
[ben-ranford/glossleaf-app](https://github.com/ben-ranford/glossleaf-app/security/advisories/new).
Include the affected version, a minimal reproduction, impact, and any proposed
mitigation. We will acknowledge the report and coordinate a fix and disclosure.

## Operational notes

Glossleaf processes DRM-free EPUB files that you select. The local web service
binds to loopback by default. If you bind it to a network address, people who
can reach that address can submit conversions. Container users should publish
the service to `127.0.0.1` unless they have protected the network route.

Advanced hint providers can receive eligible bounded passages only after you
select and configure one. Review the provider settings and credentials before
using that mode with private material.
