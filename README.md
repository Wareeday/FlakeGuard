# FlakeGuard

[![Tests](https://github.com/Wareeday/FlakeGuard/actions/workflows/tests.yml/badge.svg)](https://github.com/Wareeday/FlakeGuard/actions/workflows/tests.yml)

**Did the test pass on retry, or did the code change?** Compare JUnit XML runs in a local dashboard. Keep inconsistent results on the same revision separate from failures across different commits.

![Offline test reliability dashboard](media/preview.png)

## Try two runs

Use Python 3.10+ with SQLite. No pip packages or account required.

```sh
git clone https://github.com/Wareeday/FlakeGuard.git
cd FlakeGuard
python3 -I src/flakeguard.py record --scope demo --run-id first --revision abc examples/first.xml
python3 -I src/flakeguard.py record --scope demo --run-id retry --revision abc examples/retry.xml
python3 -I src/flakeguard.py report --scope demo --format html > dashboard.html
```

Open `dashboard.html` locally. Select **Flaky** to inspect two cases. A cart test recovered on retry, and checkout reported a failed attempt before success. Search consistently failed. Expand a row for run IDs, revisions and timings.

## VS Code

Download the **flakeguard** artifact from a successful [Actions run](https://github.com/Wareeday/FlakeGuard/actions/workflows/tests.yml), unzip it and choose **Extensions → … → Install from VSIX…**. Use VS Code 1.95+ with Python available as `python3` on macOS/Linux or `python` on Windows.

1. Open a trusted local folder. Run **FlakeGuard: Import JUnit Reports** and select one or more XML files representing a single test run.
2. Enter the tested revision if known. Leave it blank if the checkout was dirty. Each import needs its own run ID. Use the original ID for an exact reimport.
3. Use **Open Test Dashboard** after subsequent CLI imports, or **Copy Markdown Summary** to share a short report. Review test names before sharing.

Set `flakeguard.scope` for each test environment and `flakeguard.window` for the number of recent runs. The CLI and editor both use `.flakeguard/history.sqlite` relative to the project root.

## GitHub Actions

After your test step, add the following. Replace `test-results` with a JUnit XML file or directory. Keep different environments in separate scopes. Use a reviewed commit SHA in place of `main` for reproducible CI.

```yaml
- name: Analyze test results
  if: always()
  uses: Wareeday/FlakeGuard@main
  with:
    reports: test-results
    scope: linux-py312
    fail-on: new
    window: '30'
```

The composite action uses Bash and Python 3.10+. It writes the job summary, uses the GitHub run ID plus attempt as the default run key and assumes the tested revision is the workflow SHA. Override `revision`, `scope` and `run-id` when testing a different checkout or multiple runs in one job.

**A fresh runner has no previous history.** Single-run retry evidence works immediately. To compare jobs, restore the database before the action and save it afterwards. For example, sandwich the step above between these two steps on a trusted branch.

```yaml
- uses: actions/cache/restore@v4
  if: always()
  with:
    path: .flakeguard/history.sqlite
    key: fg-linux-${{ github.ref_name }}-${{ github.run_id }}-${{ github.run_attempt }}
    restore-keys: fg-linux-${{ github.ref_name }}-

# Run the FlakeGuard step here.

- uses: actions/cache/save@v4
  if: always() && hashFiles('.flakeguard/history.sqlite') != ''
  with:
    path: .flakeguard/history.sqlite
    key: fg-linux-${{ github.ref_name }}-${{ github.run_id }}-${{ github.run_attempt }}
```

Caches can expire. Use per-environment keys and serialize writers to avoid losing concurrent updates. Only restore trusted databases. Never cache sensitive test names where untrusted workflows could read them. The action leaves your normal test failure policy in place.

## How to read the results

| Signal | Evidence in the selected window |
| --- | --- |
| Flaky | Both pass and fail in a single run, or across runs with the same explicit revision and scope. Investigate environmental differences too. |
| Mixed | Passes and failures without a matching revision or single-run retry. |
| Failing | At least one failure and no passes. |
| Passing | At least one pass and no failures. |
| Skipped | No executed attempts. |

**New** compares the current window with the same number of runs ending one run earlier. A past flake can become new again when old evidence ages out. Attempts are grouped by suite path, class and test name. Parameterized cases need distinct names. Failure rate divides failed attempts by all executed attempts. Common JUnit failure, error, skipped, flakyFailure, flakyError, rerunFailure and rerunError elements are recognized. Timing sums reported testcase durations.

## CLI reference

- `record` accepts files or directories. Each invocation groups all matching XML into one run. Repeat imports with an identical ID and the same parsed results are idempotent. Conflicting reuse is rejected.
- `report` reads history. Both commands accept `--scope`, `--window 30` (1–1000), `--db PATH`, `--format markdown|json|html` and `--fail-on none|new|any`. The default gate is off. Exit code 1 means a flake gate fired. Exit code 2 means an input or runtime error.
- Markdown lists at most 100 tests. JSON includes per-run observations. The offline dashboard shows up to 30 observations per expanded test. The window limits analysis, not database retention.
- Use UTF-8 JUnit files up to 16 MiB each without DTDs. The database stores identifiers, counts and timings. Failure bodies and captured logs are discarded. Add `.flakeguard/` to your project's `.gitignore`. Secure the database and exported reports like test artifacts.

## Development

Run `python3 -m unittest discover -s tests -v`. Build the VSIX with Node 22+ and `npx --yes @vscode/vsce@3.6.2 package --no-dependencies`. See [CONTRIBUTING.md](CONTRIBUTING.md).

Apache-2.0
