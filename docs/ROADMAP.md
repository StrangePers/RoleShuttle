# RoleShuttle roadmap

## OpenCode adapter

30 November 2026. The a18 candidate was built from `deb441d` on top of public main `2f5eac7`. Offline Windows install, upgrade and rollback passed in an isolated profile and on a disposable Windows VM. The installed wheel passed 121 tests locally and 24 targeted tests on the VM. [Hosted Windows and Ubuntu CI](https://github.com/StrangePers/RoleShuttle/actions/runs/46415244562) passed on the exact candidate commit. The live run on isolated Windows reached zero-balance review. The live OpenCode Go catalog lacked the assigned implementer, so admission blocked correction before submission and both working files retained their initial hashes. Full live acceptance is pending an authorized implementer route and a clean rerun.

1. Prepare the Windows wheel for review and acceptance on a separate installation. See [the release checklist](BACKLOG.md).
2. Make the wheel available for Windows only after the release checks and an explicit publication decision. The supported workflow is review, correction and application with Extra Usage disabled.
3. Evaluate remote execution with BenchFlock (agent-mesh) as a separate pilot. BenchFlock owns admission, execution and cancellation. RoleShuttle reviews and accepts the verified diff.
