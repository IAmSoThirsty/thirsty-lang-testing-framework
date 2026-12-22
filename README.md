# Thirsty-Lang Testing Framework

A local fixture runner for Thirsty-Lang 0.9.25. Guest assertions use `thirst::test`; the Python runner handles case discovery, per-case working directories, process limits, parallel workers, and reporting.

```sh
python -m pip install .
tl-test examples/suite
tl-test examples/suite --jobs 4 --format json
```

A suite contains `*.case.json` manifests and neighboring `.thirsty` programs. Cases have stable IDs and specify the expected exit status and stdout. They may also specify a stderr substring, a deadline, a TARL policy, initial fixture contents and required final file contents. Use `null` in `expected_files` to require that a file not exist. A policy may contain `{{fixture:filename}}` to bind an exact path in that case's temporary directory. An omitted policy denies all effects. See the [working examples](examples/suite).

Fixtures isolate file state across runs. The canned response example supplies data without making a network request. This runner is for trusted suites and policies, not a general-purpose sandbox. A case can pass when the guest is denied, if denial and no side effect are what the manifest expects.

## Reports and coverage

Case order is sorted by ID, independent of worker order. JSON has a versioned shape and returns the same results in serial and parallel for the supplied fixtures. Runner exit codes are **0** for pass, **1** for an unexpected case result, **2** for invalid config or a runner error, and **124** for a timeout.

`coverage_lines` selects entry-program lines to observe with the real 0.9.25 statement debugger. The report lists those reached and not reached. It is selected entry-file line coverage, not whole-project or branch coverage. The supplied fixture reaches lines 2, 4 and 8, and leaves line 6 untouched.

The [CI configuration examples](ci-examples) are inert documentation until copied to a CI configuration path. The included receipts are from Linux, not from hosted CI, Windows, or Node.

## License

Code and documentation in this repository are licensed under the [MIT License](LICENSE).
