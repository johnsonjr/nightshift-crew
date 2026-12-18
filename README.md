# nightshift-crew

nightshift-crew is an autonomous multi-agent crew (Omega) that fixes real SonarQube
issues overnight on forks of [pallets/click](https://github.com/pallets/click) and
[psf/requests](https://github.com/psf/requests). Tirion acts as the main code writer,
an independent Verifier reviews every change, and a SonarQube PR quality gate must pass
before any fix is merged.

## Architecture

- **Watcher** — triages SonarQube findings on the target forks and queues fixable issues.
- **Fixer** — drives Tirion to produce the code changes for each queued issue.
- **Verifier** — independently reviews each proposed fix before it goes to the gate.
- **Reporter** — records outcomes and reports on the overnight run.

## How to run

Setup instructions land with the crew scaffold.

## Tools

- Tirion is the main build tool: it writes the code changes.
- Omega orchestrates the crew.
- SonarQube Cloud gates merges via its PR quality gate.

## License

Apache-2.0. See [LICENSE](LICENSE).
