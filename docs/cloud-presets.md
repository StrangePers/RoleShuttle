# Cloud presets

Read a preset from any installed RoleShuttle wheel. Running `roleshuttle preset NAME` prints the complete settings as JSON, suitable for an agent to read or for you to save and adapt. Role and lane lookups return one model assignment.

| Role | Codex | Effort | OpenCode Go | Ordered Go fallbacks |
| --- | --- | --- | --- | --- |
| Assistant | gpt-6-luna | low | deepseek-v4.1-flash | claude-haiku-5-5, glm-5.3-flash |
| Coordinator | gpt-6.2-sol | low | gpt-6-luna | deepseek-v4.1-flash, qwen3.7-plus |
| Implementer | gpt-6.2-sol | medium | glm-5.3-flash | deepseek-v4.1-flash |
| Specialist | gpt-6.2-sol | high | glm-5.3 | qwen4-max, deepseek-v4-pro |
| Architect | gpt-6.2-astra | medium | gemini-4-argon | qwen4-max, kimi-k3.1-pro |
| Reviewer | gpt-6.2-astra | medium | kimi-k3.1-pro | qwen4-max, glm-5.3 |

The Go `architecture` task category uses Qwen4 Max, with Gemini 4 Argon,
Kimi K3.1 Pro and GLM-5.3 in reserve. The `critical` category keeps the reviewer
order. An independent text reviewer excludes the author's model from the
entire candidate list. The Codex effort settings apply
only to Codex.

## OpenCode Go routing evidence

Snapshot from 1 December 2026. The authenticated catalogue included Qwen4 Max,
GLM-5.3 and GLM-5.3 Flash, Qwen3.7 Plus, Qwen3.8 Max and Flash, Kimi K3.1 Pro,
DeepSeek V4 Pro and V4.1 Flash, GPT-6 Luna, GPT-5.6 Luna and Claude Haiku 5.5.
The broader Console catalogue lists separately metered models such as GPT-6.2
Astra and Sol. Access to a model in the OpenCode interface does not establish
inclusion in a Go subscription.
[OpenCode Go](https://opencode.ai/docs/console/go/).
[OpenCode Console models](https://opencode.ai/docs/console/models/).

| Routing question | Comparable evidence | Decision |
| --- | --- | --- |
| Architecture and difficult reasoning | Artificial Analysis Intelligence Index reports Gemini 4 Argon High 51, Kimi K3.1 Pro 47, Qwen4 Max 43 and GLM-5.3 Max 32. Arena Agent Code placed Qwen4 Max xHigh 21st and Kimi K3.1 Pro Max 24th in one snapshot. | Retain Argon for the text architect and pilot Qwen4 Max on the architecture patch lane. Kimi stays on review, with Qwen4 Max and GLM-5.3 in reserve. |
| Implementation in OpenCode | With the same OpenCode harness, Artificial Analysis scores GLM-5.3 Max 40, GLM-5.3 Flash Max 39 and GPT-6 Luna Max 23. Terminal-Bench 4.1 scores are 40, 41 and 13 respectively. | Keep GLM-5.3 Flash for routine patches and DeepSeek V4.1 Flash as the reserve. Keep Luna on bounded coordination. |
| Small jobs and quota | OpenCode's illustrative Go Plus monthly counts are 1,850 for Qwen4 Max, 5,280 for GLM-5.3, 12,900 for Qwen3.7 Plus, 15,400 for Haiku 5.5, 16,900 for GPT-6 Luna and 18,900 for GLM-5.3 Flash. | Reserve Qwen4 Max for architecture and critical review. Use Haiku for short assistant text. Keep Qwen3.7 Plus as a cheaper coordination reserve. |

Sources for the table are the [Artificial Analysis model leaderboard](https://artificialanalysis.ai/leaderboards/models/),
[Arena Agent Code](https://arena.ai/leaderboard/agent/code),
[Artificial Analysis with the OpenCode harness](https://artificialanalysis.ai/agents/coding-agents/comparisons/opencode-vs-qwen-code)
and the [OpenCode subscription comparison](https://opencode.ai/console/go).
The measurements use different workloads and reasoning settings. No matching
OpenCode harness score for Qwen3.7 Plus establishes its rank against Qwen4 Max.
The Console estimates use model-specific request examples. Actual Go quota
consumption depends on input, cache and output tokens.

The proposal check used a synthetic one-file repository and the configured Go Plus
credential. GLM-5.3 Flash reached a deliberately limited 32-token output cap.
Its stream confirmed the model, provider response ID, terminal reason and zero
balance cost. One request to Qwen4 Max used the same approved prompt. Its diff
passed the registered worktree check. The installed candidate wheel also used
GLM-5.3 Flash → Qwen4 Max for a synthetic review through the MCP review adapter.
Reopening that review returned the stored receipt without submitting again.
A standalone text role also switched on verified Go Plus receipts in a
fixture with Qwen4 Max configured as its reserve.
GPT-6 Luna and Claude Haiku 5.5 also returned the expected short text through
the same Go adapter. These calls verified Go Plus billing and zero balance cost.
The text probes establish transport
compatibility. Role quality still needs paired trials with real-sized context,
a multifile patch, a clarification and a review with a planted defect.

## OpenRouter Free

This preset captures the selection rule for bounded tasks. Intersect its preferences with the provider's currently available, tool-capable models offering free input and output and carrying the `:free` suffix. Prefer `cohere/north-mini-code:free`, then `nvidia/nemotron-3-ultra-550b-a55b:free`. Order other eligible models by ID. An unavailable favorite can be skipped. If no model qualifies, return the stage to the main chat. There is no paid fallback.

## Choose equivalents on another subscription

Start with the least expensive model in your plan that can complete the role’s check. The main chat can stay on a lightweight, tool-capable model while another worker handles a difficult stage. These are RoleShuttle’s suggestions based on provider descriptions. Pick the version available in your client. The examples have not been benchmarked here.

| Role | Starting level | Claude example | Gemini example |
| --- | --- | --- | --- |
| Assistant | Fast | Claude Haiku | Gemini Flash |
| Coordinator | Fast with reliable tools | Claude Haiku | Gemini Flash |
| Implementer | Coding | Claude Sonnet | Gemini Flash for a small patch |
| Specialist | Targeted reasoning | Claude Sonnet | Gemini Pro |
| Architect | Deep reasoning | Claude Opus | Gemini Pro |
| Reviewer | Independent reasoning | Claude Sonnet for routine review, Opus for critical changes | Gemini Flash for routine review, Pro for critical changes |

The Codex column below follows the packaged role preset, including reasoning effort. Kimi examples marked Go come from the Go assignments above. Other Kimi and Qwen entries are starting points for an executor that supports your subscription. Model names and available modes vary by plan. [Kimi model selection](https://www.kimi.com/en/help/new-user-guide/agentic-chat) · [Qwen plan setup](https://www.alibabacloud.com/help/en/model-studio/qwen-code)

| Role | Codex preset | Kimi example | Qwen family |
| --- | --- | --- | --- |
| Assistant | Luna · low | K2.6 for quick lookups | Flash |
| Coordinator | Sol 6.2 · low | K3 with tool support | Plus with tool support |
| Implementer | Sol 6.2 · medium | K3 for larger patches | Plus |
| Specialist | Sol 6.2 · high | K3 | Plus, then Max for unresolved cases |
| Architect | Astra 6.2 · medium | K3.1 Pro (Go fallback) | Max |
| Reviewer | Astra 6.2 · medium | K3.1 Pro (Go reviewer) | Plus for routine review, Max for critical changes |

A model earns its place by passing a small trial. Ask a coordinator to dispatch one task and collect the result. Ask an implementer for a patch that passes a project check. Give a reviewer a fresh context and a patch with a known edge case. A subscription with only one model can still use separate contexts for implementation and review. Keep the final acceptance check in the main chat.

See the [worked example](../examples/choose-workers.md) and the role guide in `roleshuttle demo --open`. Use your client’s model picker to confirm availability. Gemini CLI’s chat-level model selector has a separate scope from its subagents. [Claude model selection](https://platform.claude.com/docs/en/docs/about-claude/models/choosing-a-model) · [Gemini CLI model selection](https://geminicli.com/docs/cli/model/)

## Use from a conversation

> Keep my current chat model. Use the Codex preset for implementation and review. Show me the two assignments before sending any project code.

The agent can query both assignments without a provider account. For a Codex text proposal or review it can invoke the [native subscription stage](codex-stage.md). For execution it must check project permissions, model availability, subscription or billing policy, and support for the requested effort in the user's own client or runtime. Collect the actual model and checks with the result. These snapshots describe configured choices and do not establish current access, speed or cost. The built-in Ollama delegate accepts a separate local profile.


## Fallbacks and launch modes

Each Codex and Go template defines a fallback for every role and for the
`architecture` and `critical` categories. A saved primary whose model matches a
template inherits its fallback. **Advanced settings → Ordered fallback overrides**
replaces the list for the selected role or category. An empty list disables the
default for that entry. A saved Go primary that moves into the preset's
fallback list retains the other preset models as fallbacks. The CLI prints
the complete template, including
fallbacks, with `roleshuttle preset NAME`.

Choose **Recommended** when preparing a task to compare fresh Codex and Go
quota windows among routes that the project authorizes. The selector can skip
one unavailable model, or skip a whole subscription when its quota or admission
fails. It preserves a 15% reserve. The task pins its candidate list at
preparation. After submission, an uncertain outcome requires reconciliation
before further work on that attempt.

Panel patch requests, text role stages and the MCP review/correction adapter
automatically switch at most once after OpenCode Go confirms an output-token limit. The terminal receipt must
match the requested model and show subscription billing with zero balance cost.
A patch stream also has to match the saved response ID. RoleShuttle persists
the failure before reauthorizing the next distinct model from the saved Go
candidates. Timeouts, disconnects and unverifiable receipts leave the outcome
for reconciliation. MCP keeps the primary assignment and the actual fallback
model in the same workflow receipt. Final application verifies the fallback
receipt, configured reviewer authorization, independent review, diff and check
evidence.

The task-scoped MCP summary includes a `fallback` object after a confirmed Go
switch reaches a patch proposal or another question. Its fields are
`from_model`, `to_model` and `reason`. The summary verifies the linked prior
operation and both subscription receipts. Provider response IDs and raw
receipts stay in the private task record.

**Free only** supports bounded and medium tasks. It tries the approved local
Mac route and up to three exact, zero-price OpenRouter models, admitted from
the current catalogue. OpenRouter uses a dedicated key for a workspace with
BYOK disabled, confirms zero cost and no BYOK on the receipt, and disables
provider fallback. The optional Windows adapter uses an existing local
Console free-worker installation configured through
`ROLESHUTTLE_FREE_ADAPTER_ROOT`. Configure the dedicated key file using
`AGENT_CONSOLE_OPENROUTER_FREE_KEY_FILE` and set
`ROLESHUTTLE_OPENROUTER_BYOK_DISABLED=1` after verifying the key's workspace.

**OpenCode Free catalogue** refreshes metadata in an isolated guest process.
A separate test request can verify a specific model for 24 hours. Every task
rechecks the model against the guest catalogue before submission. A 429
invalidates the test result and records the provider's retry time. The guest
route keeps Extra Usage disabled.

## Text role stages

Use **Run a text role stage** to select a registered project, a saved role,
and the material to send. The project must explicitly allow the provider and
external transfer. A review stage also asks for the author's model, which is
excluded from the reviewer candidates. Stages return text and a separate
receipt. They do not edit the project or approve a task. Patch generation and
acceptance stay in the task panel.
