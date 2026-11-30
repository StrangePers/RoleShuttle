# RoleShuttle roadmap

## OpenCode adapter

30 November 2026. The a18 candidate was built from `deb441d` on top of public main `2f5eac7`. Offline Windows install, upgrade and rollback passed in an isolated profile and on a disposable Windows VM. The installed wheel passed 121 tests locally and 24 targeted tests on the VM. [Hosted Windows and Ubuntu CI](https://github.com/StrangePers/RoleShuttle/actions/runs/46415244562) passed on the exact candidate commit. The owner approved `kimi-k3` as implementer for the isolated Windows acceptance profile after the authenticated OpenCode Go catalog no longer listed `kimi-k2.7-code`. Three isolated T3 trials verified autonomous recovery through the exact None failure handoff and preserved both files. Their final reviews ended at the output limit, returned `request_changes` for the undocumented None behavior, or remained `unconfirmed` without a response ID. No verified final approval was available for application. The backlog tracks final-review context and provider-response handling. The a19 follow-up below covers the live acceptance check.

30 November 2026. The a19 candidate from `f2cb596` binds verified acceptance failure evidence to the final review and checks the recorded prompt before application. The packaged adapter passed both the offline checks and a clean T3 refusal, recovery, final approval and exact application cycle. Both applied files matched the approved worktree and the registered and independent destination checks passed. All six model receipts confirmed the assigned Kimi models and zero balance cost. [Hosted Windows and Ubuntu CI](https://github.com/StrangePers/RoleShuttle/actions/runs/46435290265) passed on the exact a19 candidate commit. The disposable Windows 11 VM also passed offline install and demo, upgrade from both `0.1.0a17+opencode.1` and `0.1.0a18` to a19, and rollback to each baseline. The adapter files and existing receipt matched the baseline hashes after rollback.

1. Windows candidate acceptance passed on the local T3 installation, hosted CI and a separate Windows VM. See [the release checklist](BACKLOG.md).
2. Make the wheel available for Windows only after the release checks and an explicit publication decision. The supported workflow is review, correction and application with Extra Usage disabled.
3. Evaluate remote execution with BenchFlock (agent-mesh) as a separate pilot. BenchFlock owns admission, execution and cancellation. RoleShuttle reviews and accepts the verified diff.

## Client integrations

30 November 2026. Codex and Qwen Code can discover the same local RoleShuttle MCP server. It binds the registered checkout and profile and reuses the guarded review, correction and application flow. The installed candidate passed an offline stdio recovery cycle. Next acceptance uses real model-driven calls in each client. See [client configuration](integrations.md#roleshuttle-mcp-for-codex-qwen-code-and-other-clients).
