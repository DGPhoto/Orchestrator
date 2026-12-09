# Testing

Run `python -m unittest discover -s tests -v` sequentially in a clean environment. rc4 includes the rc3 suite and additional F1–F6 regression tests, with enhanced diagnostics for F7. Uses local disposable Git repositories and simulated agents. The coordinator crash-during-validation test now runs on Linux and native Windows. Windows-only Job Object tests skip on Linux; Linux-only process-group tests skip on Windows.

Native Windows execution is required before approving rc4, including repeated concurrent-worker tests and the Claude adapter stub case. Real agent CLI integration remains outstanding. Do not equate Linux test results with native Windows verification. Independent review is required.
