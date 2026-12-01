# Contributing Guide

Thank you for contributing to `gcp-maintenance-agent-classifier`!

## Public Open-Source Hygiene

- **No proprietary or non-public data**: Never commit internal project IDs, real organization numbers, private URLs, customer names, or non-public API references.
- **No hardcoded credentials**: All external tokens and DSNs must be referenced exclusively by Google Cloud Secret Manager secret IDs.
- **Synthetic fixtures only**: Keep all test and evaluation fixtures under `tests/fixtures/` and `tests/eval/` 100% synthetic.

## Development Workflow

1. Create a feature branch from `main`.
2. Add or update strict Pydantic v2 input/output schemas in `src/gcp_maintenance_agent/schemas/` for any tool changes.
3. Ensure every new tool has a descriptive action-oriented name, Google-style docstring, and guided `ToolErrorResponse` handling.
4. Run all local checks before opening a pull request:
   ```bash
   make lint
   make typecheck
   make security-scan
   make test
   make tf-validate
   ```
5. Update `tests/eval/evalsets/maintenance_classifier.evalset.json` whenever agent trajectories or advisory requirements change.
