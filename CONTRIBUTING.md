# Contributing to NavRadar

Bug reports, fixes and improvements are welcome.

## Report a bug

[Open an issue](https://github.com/ekansh-exe/NavRadar/issues) with:

- what you ran, what you expected and what happened
- the output of `navradar --version`, `git --version` and `python3 --version`
- your Linux distribution, and your terminal if the dashboard looks wrong

Reports and JSON output contain full local paths and remote URLs. Remove anything private before posting them.

## Propose a feature

Please open an issue before writing code, so that we can agree on the approach. These are out of scope for now:

- anything that changes or deletes files in scanned repositories, including cleaning up `node_modules` or running `git gc`
- secret scanning and dependency vulnerability checks
- historical charts, cloud sync and remote APIs
- Windows support

## Set up

You need Linux, `git` and [uv](https://docs.astral.sh/uv/). Fork the repository, then:

```bash
git clone https://github.com/<your-username>/NavRadar
cd NavRadar
uv sync
uv run navradar ~/projects
```

## Check your changes

CI runs these on Python 3.11, 3.12 and 3.13:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src/
uv run pytest
```

`uv run ruff format .` fixes the formatting. To test another Python version, run `uv run --isolated --python 3.11 pytest`.

If you change the dependencies in `pyproject.toml`, run `uv lock` and commit `uv.lock` too.

## Code guidelines

- **Scanning is read-only.** Never write inside a scanned repository.
- **Use the `git` command** through `git_inspector.py`, not a Git library.
- **Names are untrusted.** Folder names and commit messages can contain anything, so pass them through `printable()` before showing them.
- **Test what you change.** Use the `git_repo_factory` fixture to create repositories. Dashboard tests run headless with Textual's pilot.

The code is in `src/navradar/`. A scan flows from `discovery.py` through `scanner.py`, which runs `git_inspector.py`, `storage.py` and `health.py` for each repository and stores the results through `cache.py`. `cli.py` and `tui/` display them, and `exporters.py` writes reports.

## Open a pull request

1. Create a branch from `main`.
2. Keep the change focused, with commit messages such as `fix(storage): skip unreadable folders`.
3. Describe what changed and why, and include a screenshot for visible dashboard changes.
4. Make sure CI passes.

Contributions are licensed under the project's [MIT license](LICENSE).
