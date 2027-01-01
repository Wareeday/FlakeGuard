# Contributing to FlakeGuard

Run `python3 -m unittest discover -s tests -v` on Python 3.10+. Open the project in VS Code and press F5 to launch the editor extension. Use the two example XML files in separate imports with the same revision and different IDs.

- Add anonymized JUnit dialect fixtures and expected attempt counts to `tests/test_flakeguard.py`.
- Keep revision evidence and scope isolation explicit in `src/flakeguard.py`.
- Check keyboard navigation, small screens and hostile test names in `src/dashboard.html`. Use textContent for names and preserve the nonce policy.
- Keep workflow inputs out of shell expressions and pass them through quoted environment variables.

For parser changes, include one unusual but valid XML case and a malformed input test. Avoid real test logs, credentials and personal data in fixtures.
