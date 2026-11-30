# Security policy

## Supported versions

papaia Data has not been released. No version is supported yet; the support
period per line and per sandbox package set is published in `SUPPORT.md` with
the first release (OS-20).

## Reporting a vulnerability

**Do not open a public issue for security problems.**

Report vulnerabilities through the hosting platform's private vulnerability
reporting for this repository. If you cannot use it, write to
`security@fidonis.de`. Reports are handled confidentially.

Please include a description and the impact, steps to reproduce, the affected
commit and, if you have one, a suggested fix.

## What to expect

| Step | Target |
|---|---|
| Acknowledgement | ≤ 3 working days |
| Initial assessment | ≤ 7 days |
| Critical issue in the isolation runtime of the sandbox | security release ≤ 72 h (SE-30) |
| Fix for a critical issue (CVSS ≥ 9.0) | ≤ 7 days on all maintained lines |
| Fix for high / medium / low | ≤ 30 days / ≤ 90 days / next regular release |
| Actively exploited vulnerability or severe incident | early warning to the authority ≤ 24 h, notification ≤ 72 h (Cyber Resilience Act) |

The procedure for the reporting obligations of the Cyber Resilience Act,
including deputies for the 24-hour early warning, is kept in `docs/cra/`.
Disclosure is coordinated with the reporter; with your permission you are
credited in the advisory.

## Out of scope

- Vulnerabilities in third-party software listed in
  [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md); please report them
  upstream.
- Code under `spikes/`: throw-away experiment code that is never shipped.
- The development environment in `deploy/compose/dev/`: synthetic users, never
  to be exposed.
- Hardware side channels of the sandbox runtime (documented residual risk).
