# RoleShuttle roadmap

## OpenCode adapter

30 November 2026. The a18 candidate was built from `deb441d` on top of public main `2f5eac7`. Offline Windows install, upgrade and rollback passed in an isolated profile and on a disposable Windows VM. The installed wheel passed 121 tests locally and 24 targeted tests on the VM. [Hosted Windows and Ubuntu CI](https://github.com/StrangePers/RoleShuttle/actions/runs/46415244562) passed on the exact candidate commit. The owner approved `kimi-k3` as implementer for the isolated Windows acceptance profile after the authenticated OpenCode Go catalog no longer listed `kimi-k2.7-code`. Three isolated T3 trials verified autonomous recovery through the exact None failure handoff and preserved both files. Their final reviews ended at the output limit, returned `request_changes` for the undocumented None behavior, or remained `unconfirmed` without a response ID. No verified final approval was available for application. The backlog tracks final-review context and provider-response handling. Full live acceptance remains open.

1. Prepare the Windows wheel for review and acceptance on a separate installation. See [the release checklist](BACKLOG.md).
2. Make the wheel available for Windows only after the release checks and an explicit publication decision. The supported workflow is review, correction and application with Extra Usage disabled.
3. Evaluate remote execution with BenchFlock (agent-mesh) as a separate pilot. BenchFlock owns admission, execution and cancellation. RoleShuttle reviews and accepts the verified diff.
