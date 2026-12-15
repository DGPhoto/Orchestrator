# Testing

Run `python -m unittest discover -s tests -v` sequentially in a clean environment. rc4 includes the rc3 suite and additional F1–F6 regression tests, with enhanced diagnostics for F7. Uses local disposable Git repositories and simulated agents. The coordinator crash-during-validation test now runs on Linux and native Windows. Windows-only Job Object tests skip on Linux; Linux-only process-group tests skip on Windows.

Native Windows execution is required before approving rc4, including repeated concurrent-worker tests and the Claude adapter stub case. Real agent CLI integration remains outstanding. Do not equate Linux test results with native Windows verification. Independent review is required.

rc5 adds `test_rc5_regressions.py`: deterministic same-timestamp output isolation,
real parallel bootstrap of two integration branches sharing a log directory
(runs on Linux and native Windows), and fail-closed branch/HEAD mismatch evidence.
The original rc4 failure can be reproduced by forcing `procs.stamp()` to return
one value while two commands write the same shared log path. This is a confirmed
product defect; native Windows must still confirm that fixing it resolves R1.
Run the full suite and repeat `test_h3_threaded_end_to_end_with_parallel_workers`
and the rc5 bootstrap test on native Windows. R2's adapter stub files now use
explicit UTF-8. Real CLIs and nested Jobs under Task Scheduler remain untested.


rc6 adds `test_rc6_regressions.py`: Markdown/punctuation/inline suffixes, missing/contradictory status, strict structured contract, simulated provider envelopes and schema options, isolated recovery after restart, configurable local blocking, independent task continuation, review evidence guard and external interrupt classification. Real CLI and native Windows coverage still required.
