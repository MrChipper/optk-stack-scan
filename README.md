# OPTK Stack Scan

Find out what kind of project you just opened, without reading its source files. This is the standalone, read-only stack detector extracted from Overpowered Toolkits.

It recognizes languages and platforms from filenames, extensions, and known manifest names. It skips common dependency and build folders and does not follow symlinks inside the scan. It never runs project commands or sends anything over the network. The optional JSON output is useful for inventory and CI. Results are hints, not proof: for example, a shared extension can match multiple languages.

## Try it

Requires Python 3.11 or newer. From this checkout:

```sh
python -m pip install .
optk-stack-scan examples/fixture
optk-stack-scan examples/fixture --json
optk-stack-scan /path/to/your/project --max-files 10000
```

The example detects Python and JavaScript. No runtime packages, credentials or external services are required. Installation may fetch standard build tools; scanning itself is offline.

Without installing, run `python -m optk_stack_scan examples/fixture` with `src` on your `PYTHONPATH`.

Review JSON before sharing it: it can reveal the kinds of tools and files in a project. It does not include the absolute project root or read your project’s file contents.

## Tests

With `src` on `PYTHONPATH`, run `python -m unittest discover -s tests -v`.

MIT licensed. The parent toolkit's dashboard, execution engine, runbooks, and Git history are not included.

