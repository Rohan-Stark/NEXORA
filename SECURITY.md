# Security policy

## Supported versions

Nexora is pre-1.0. Security fixes go to the latest release on `main`; older versions are not patched.

## Reporting a vulnerability

**Do not open a public issue.** Use GitHub's private vulnerability reporting ("Security" tab, "Report a
vulnerability") on this repository, or email the maintainers at the address listed on the repository profile.

Please include: the affected component and version, a description and impact, steps to reproduce (or a proof of
concept), and any suggested fix. You will get an acknowledgement within 5 working days and an assessment within 14
days. We will credit you in the release notes unless you prefer otherwise, and ask for coordinated disclosure: please
give us a reasonable time to ship a fix before publishing details.

## Scope and expectations

Nexora is designed for **trusted private networks** (a tailnet or LAN) and a single operator. Known, documented
limitations are not vulnerabilities, but we want to hear if you can go beyond them: no user authentication or TLS in
the application, static join and operator tokens, task output stored as written, the development-only local
execution engine, Docker daemon access being root-equivalent. See the [security review](docs/security-review.md) for
the full threat model and risk register.

In scope: authentication or authorisation bypass, container escape or isolation weaknesses in the execution plane,
injection (SQL, command, log), token disclosure, denial of service from a single unauthenticated request, and the
dashboard's proxy allow-list and cross-site protections.

Out of scope: attacks that need the operator token or host access, denial of service by an authorised operator,
findings against a deployment that exposes Nexora to the open internet without a reverse proxy, and issues in
third-party dependencies already tracked upstream (report those upstream; tell us if we should upgrade).

## Hardening checklist for operators

- Keep the coordinator and dashboard on a private network; terminate TLS in front of them if they leave it.
- Generate long random tokens; keep them in the environment or a secret store; rotate them if exposed.
- Run agents under a dedicated account; keep Docker current; leave the image allow-list narrow.
- Never run the agent with `NEXORA_AGENT_EXECUTION_ENGINE=local` outside development.
