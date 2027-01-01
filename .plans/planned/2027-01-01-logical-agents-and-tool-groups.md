# Logical agents and tool groups

1 January 2027 · Earth Explorer · Proposed implementation plan · Baseline `b457341`

**Recommendation.** Keep General as the default. Let each session choose General, Documents or Geo, with its own instructions, model preferences and permissions. In the first release the chat model chooses a structured operation. The backend derives its specialization and runs the existing stages after Start. Later, let chat choose between approved agents that can actually do the same background task.

[Goals](#1-goals-and-examples) · [Baseline](#2-current-behavior-and-review-findings) · [Tools](#3-tool-groups-and-permissions) · [Profiles](#4-agent-profiles-and-session-settings) · [Limits](#5-model-context-and-output-limits) · [Navigation](#6-left-panel-navigation) · [Jobs](#7-background-job-selection-and-approval) · [Implementation](#8-implementation) · [Release checks](#9-release-checks) · [Review decisions](#10-decisions-from-claudes-review) · [Additional findings](#11-additional-findings-and-regression-cases)

**Status.** Proposed, with Claude’s review incorporated on 1 January 2027. Sections 3–7 define the intended behavior. Section 8 is the single implementation checklist. Sections 10–11 record the reasons and evidence behind it. Phases 0 to 10 are done; the other phases are open.

## 1. Goals and examples

| What the user asks | Expected behavior |
| --- | --- |
| “Describe the figures that still lack descriptions in this collection.” | General prepares `describe_pictures` under Documents, resolves the current collection and shows the proposed changes and vision model before Start. |
| “Extract the references and summarize this report.” | Documents uses the saved report and its evidence. If two operations are required, show each approval and make the input version of each explicit. No web search. |
| “Find hospitals within 10 km of Lausanne and show them on the globe.” | Geo resolves the place, searches, checks the results and displays the saved table as markers. |
| “Show me all collections.” | Open the Collections list with the topic filter cleared. The user can browse all pages. |
| “Show me the running jobs.” | Open Jobs with a visible Running filter. Include an older running job even when many newer jobs have finished. |
| “Show those places on the globe” after switching from Documents to Geo. | Geo can resolve the saved, permitted table without rereading the document. If the reference is ambiguous, ask which table. |
| “Investigate these places in the background.” | In the later delegation milestone, chat proposes a compatible executor and the user sees its scope, sources, budget and writes before Start. |

A **model** supplies inference and has technical limits. A **logical agent** supplies instructions, permitted tools and defaults for that work. A **tool group** collects related capabilities. An **operation** specifies inputs, stages, validation and outputs. A **job** persists a request, its approval and its progress. Many agents can use the same model, and one operation can use several models.

**Release boundaries.** Phases 0–7 deliver interactive agents, navigation, model limits and existing structured jobs. Phase 8 adapts document windows. Phase 9 pilots one bounded geographic background task. Phase 10 delivers model-driven choice between eligible executors. Ordinary chat, slash commands, library import and reconversion continue working throughout. General remains the default without a feature flag. Its intentional changes are the fixes below, corrected guidance, `show_view` and configured limits.

## 2. Current behavior and review findings

[Chat](../../src/backend/earth_explorer/models.py#L1039) builds one system prompt and resolves tools once per question. [Startup](../../src/backend/earth_explorer/main.py#L79) shares a toolbox across sessions. Each [Question](../../src/backend/earth_explorer/tools.py#L83) holds the session, request ID, resolved subject and pending metadata edits.

Document jobs already have specialized prompts. [Ten registered operations](../../src/backend/earth_explorer/main.py#L86) use [stages](../../src/backend/earth_explorer/analysis_operations.py#L152), [model routes](../../src/backend/earth_explorer/analysis_jobs.py#L170) and [bounded calls](../../src/backend/earth_explorer/analysis_calls.py#L246). For example, [summarization](../../src/backend/earth_explorer/summarize.py#L695) reads, combines, drafts and checks cited sentences. These stages retain their own output contracts.

The first five cases were reproduced with mocks or in-memory data. The follow-up checks in §11 add the remaining cases. Turn each into a regression test.

| Finding | Required change |
| --- | --- |
| A model that received no tool definitions could still call `clear_map`. [Dispatch](../../src/backend/earth_explorer/tools.py#L272) checks global availability independently. | Authorize each call against the exact tools offered for that question and the current global switches. |
| [Job preparation](../../src/backend/earth_explorer/tools.py#L2098) forwards undeclared `model` and `write_model` fields that the [shared validator](../../src/backend/earth_explorer/analysis_operations.py#L355) accepts. They override configured routes. | Separate arguments the model may supply from trusted app fields. Retain deliberate overrides on the Jobs API. |
| [The combined schema](../../src/backend/earth_explorer/tools.py#L2144) reuses the first `write` enumeration. Picture classification accepts `save` or `review`, while heading repair accepts `overwrite` or `review`. | Build choices from eligible operations and validate against the selected operation. |
| A final reply with `finish_reason=length` reached [metadata commit](../../src/backend/earth_explorer/models.py#L1129). | Surface truncation as an incomplete answer and discard pending changes. |
| With one running job followed by 50 finished jobs, [the tool](../../src/backend/earth_explorer/tools.py#L1857) and [the first panel page](../../src/backend/earth_explorer/jobs.py#L1077) both missed it. | Filter by state before pagination. |
| [Chunk reading](../../src/backend/earth_explorer/models.py#L690) does not distinguish an unmarked disconnect from a successful stream. Even a complete-looking call can be dispatched. | Classify every response before executing its calls or saving edits. Propagate incomplete status to the recorder. |
| `identify` suggests nonexistent table tools. Other tool definitions, result hints and [screen notes](../../src/backend/earth_explorer/screen_context.py) refer to capabilities a profile may lack. | Correct the table hint immediately. Generate application guidance from the same permissions as the tool schemas. |

### Baseline for comparison

Compact UTF-8 JSON for the 25 tool definitions occupied 36,134 bytes with default switches and all ten operations registered. The system prompt added about 2,461 bytes. A sample seven-tool document selection used 18,868 bytes and a twelve-tool geographic selection used 10,330 bytes. The two largest definitions were `prepare_analysis_job` (8,204 bytes) and `edit_document_metadata` (5,597 bytes). These are payload sizes for illustrative selections. Measure actual input tokens, tool selection and task success separately for the released profiles.

## 3. Tool groups and permissions

Extend the existing [Tool registry](../../src/backend/earth_explorer/tools.py#L102). A tool can belong to multiple groups. Deduplicate by name and preserve registry order. The following defaults cover the existing tools and one proposed navigation tool.

| Group | Tools | Foreground profiles |
| --- | --- | --- |
| `catalogue` | `identify`, `list_assets` | All |
| `documents.read` | `read_document` | General, Documents |
| `documents.edit` | `edit_document_metadata` | General, Documents |
| `documents.analyze` | `prepare_analysis_job` | General, Documents |
| `collections.read` | `list_collections` | General, Documents |
| `collections.edit` | `propose_collection_description`, `propose_collection_change` | General, Documents |
| `tables.read` | `query_tables` | All |
| `tables.edit` | `create_table`, `edit_table` | General, Geo |
| `charts` | `make_chart` | General, Geo |
| `geo.search` | `search_places`, `find_features`, `search_wikidata` | General, Geo |
| `geo.calculate` | `measure_distance` | General, Geo |
| `wikidata` | `query_wikidata`, `search_wikidata` | General, Geo |
| `web` | `search_web`, `read_webpage` | General |
| `globe` | `show_place`, `show_markers`, `draw_circle`, `clear_map` | General, Geo |
| `jobs.read` | `list_jobs` | All |
| `jobs.manage` | `propose_job_action` | General, Documents |
| `navigation` | `show_view` | All, restricted to relevant destinations |

Resolve an immutable set of allowed tools, operations, argument restrictions and resource scope for each question. Intersect the profile with the execution mode, model capabilities, service availability, global switches and live prerequisites. Use it for prompt hints, generated schemas and dispatch. Gate follow-up suggestions in tool results too. For example, `identify` should only suggest tools available to this agent. Recheck current switches before execution so a disabled service stops immediately. Newly enabled tools become available on the next question. An empty set denies every call.

### Effects and arguments

| Capability | Default policy |
| --- | --- |
| Read saved tables | `tables.read` lets Documents query accessible tables, including tables it produced. It is broader than access to the last result. Apply the current resource scope on every lookup. |
| Save document data | Give General and Documents a specific grant for `read_document(save_as)` to create a new table. Return its versioned reference. Keep this grant separate from ordinary document reads. |
| Save query results | General and Geo can use `query_tables(save_as, replaces)` subject to existing validation. Omit both arguments for Documents and reject either at dispatch, even if the caller fabricates them. |
| Propose changes | `collections.edit` and `jobs.manage` permit their listed proposal tools for Documents. Applying a proposal still requires the corresponding user action and current permission checks. Future direct writes need separate review. |
| Change metadata | Stage `edit_document_metadata` for the current question. Commit only after successful completion and validation. Preserve the restrictions on combining pending edits and job preparation. |
| Store search results | Describe automatic asset creation by geographic searches and `read_webpage` explicitly. Receiving a reference grants no new access. |
| Open a view | Allow only approved foreground destinations. Opening a job or a proposal can never approve, start or modify it. |

Separate facts from optional guidance in descriptions, parameter help, application errors, result hints, system instructions and screen notes. Give each hint its prerequisites, including allowed arguments. Render it only when all are available. When helpful, suggest a capable, enabled profile by command, such as `/agents documents`. Leave quoted document content, user input and data values intact. They are never authority to use tools.

Show groups and effective tools for the selected agent in `/tools`. Explain exclusions such as a disabled service or a profile restriction. Use live parameters for the tool details. Keep the existing global switches authoritative.

## 4. Agent profiles and session settings

Add built-in profiles in `agents.py` and versioned prompt files under `src/backend/earth_explorer/prompts/`. Combine common instructions, the specialist prompt, optional user instructions, today's date and the validated screen note. Include guidance only for available tools. Keep operation-specific JSON, evidence and validation rules in the operation modules.

| Profile | Instructions |
| --- | --- |
| `general` | Answer across domains, select a suitable operation, and explain the source of results. |
| `documents` | Work from saved documents, distinguish original material from generated annotations, cite evidence and use the established analysis operations. Exclude web and geographic tools. |
| `geo` | Resolve ambiguous places, check boundaries and coordinates, select appropriate geographic sources, explain coverage and map the results. |

### Configuration and precedence

Use the existing YAML helpers and resolve the optional `.local/config/agents.yaml` through [paths.py](../../src/backend/earth_explorer/paths.py). Support exactly the three built-in IDs in this release. A missing file yields those profiles and `default: general`. Reject unknown IDs, invalid defaults, invalid group names, unrecognized fields, incompatible tool grants and invalid model or limit values with the field path and valid choices.

The following **example overrides** illustrate the proposed format. Built-in profiles inherit the selected chat model, its saved thinking level and the global step limit. The Documents overrides below illustrate optional settings.

```yaml
default: general
agents:
  general:
    tool_groups: ["*"]
  documents:
    instructions: "When describing figures, cite the source page when available."
    tool_groups: [catalogue, documents.read, documents.edit, documents.analyze,
                  collections.read, collections.edit, tables.read,
                  jobs.read, jobs.manage, navigation]
    model: chat
    thinking: medium
    max_steps: 50
  geo:
    tool_groups: [catalogue, geo.search, geo.calculate, wikidata, tables.read,
                  tables.edit, charts, globe, jobs.read, navigation]
```

1. Load the built-in profile by ID. Its ID selects its versioned prompt. Append bounded `instructions` after the built-in guidance. Define one backend length limit and expose the same value to the editor. Keep common behavior and authorization independent of prompt text.
2. Overlay supplied fields only. An explicitly empty tool list removes access. Expand groups, add explicit tool inclusions, apply exclusions last, then enforce operation, argument and mode restrictions. Allow a narrower operations list. Keep the grants in §3 explicit in the resolved profile. Never allow a grant to resurrect an excluded tool.
3. Resolve `model: chat` or an absent model to the current chat selection. A named model applies to that profile only. Use the profile thinking override if supported, otherwise inherit when omitted. Flag unsupported explicit choices. Use the smaller of global `tool_steps` and any `max_steps`. Introduce an optional lower profile output cap with phase 5. Store credentials only in the existing service or model configuration.
4. Treat `/model off` as an explicit user choice to suspend chat and keep plain-text place search. Preserve agent selection and overrides while suspended. Show clearly when a chat model must be selected. If a named model disappears, explain how to fix it and prevent silent fallback. Use the same readiness decision in the header, submission handler and warm-up.
5. Capture the resolved profile, effective model, allowed capabilities and screen for one question. A settings edit or switch affects the next question. Recheck revocations before side effects. Concurrent sessions share [model slots](../../src/backend/earth_explorer/model_slots.py) and the tool registry without sharing per-question state.

### Selection and editing

Use one optional argument in [commands.js](../../src/frontend/renderer/commands.js). Match an exact ID or title first, then a unique case-insensitive substring. Numbers use the order displayed in the panel, starting at one.

| Command | Result |
| --- | --- |
| `/agents` | Open the Agents panel. It lists General, Documents and Geo, and marks the one that this session uses. |
| `/agents geo` | Use Geo in this session, from the next question. Accept an ID, a title or a unique part of one, in upper or lower case. |
| `/agents 2` | Use the second agent in the list. |
| `/agents general` | Select General even when the new-session default is Geo. There is no `off`, as a session always has an agent. |
| `/agent …` | An alias. |

- **If there is no unique match,** open the panel and explain the ambiguity or missing name in chat. Keep the current selection.
- **While an answer is being written,** let it finish with its original agent. Confirm the change with a message such as “Geo answers from your next question.”
- **New sessions** start with `default` from `agents.yaml`. Choosing an agent changes only the active session, never the default. The panel has a separate **Use for new sessions** action.
- **Without a chat model,** the choice is saved, and the panel says that a model is needed.
- **The panel** shows for each agent its description, model, thinking level, step limit, and effective tools with the reason for each exclusion. **Edit** changes the instructions, model, thinking level, step limit and tools. **Reset** goes back to the built-in values.
- **The header** shows the agent and the model, such as "Geo · Using Gateway". Clicking the agent opens the panel.
- **Concurrent model tasks** replaces the scheduler label “agents” in `/settings`, its panel, [commands.md](../../docs/commands.md) and [guide.md](../../docs/guide.md#threads-and-agents). Keep the `agents` key in `app.yaml`.

Persist each selection immediately, even if there is no subsequent question. Reopen the session on its last selection. Legacy sessions use General. Profile edits change the shared definition for future questions using that profile. Label that scope in the editor and keep it separate from the active session and new-session default. A reset restores the chosen built-in definition. A draft must never enter the screen note or the active prompt.

### One transcript, a filtered history for each request

Keep one visible session transcript. Persist the original question, originating profile and model destination, completion status, final answer and validated resource references, along with the existing step events. Keep the distinction between actual user messages, tool results, intermediate output and app-generated image notices. Form the following history **before** flattening messages.

| Prior turn | What the next request may receive |
| --- | --- |
| Same profile, destination and permissions still compatible | The completed turn, including complete call/result pairs when supported. Apply current access, model capabilities and history budget. |
| Different profile, narrower permissions, different destination or unsupported tools | Original question, final answer and permitted resource references only. Exclude tool messages, argument payloads, intermediate reasoning, image placeholders and raw images. |
| Incomplete, failed or cancelled | Keep the visible record. Exclude it from successful history. A deliberate Continue uses its original profile, rechecks current permissions and avoids replaying completed effects. |
| Legacy turn | Use the existing completed-turn reader. When provenance is uncertain use the limited representation and do not synthesize missing references. |

Collect typed references from successful backend results, such as a saved table version and its purpose. Revalidate them against current access and availability before passing a minimal description to another agent. Never elevate a model-written ID into a trusted reference. Resolve ambiguity with a question. Verify the table has usable geography before `show_markers`. If it contains names alone, use permitted geographic lookup or ask for more information.

For example, a stored turn can carry this small reference alongside its separate message history. The backend obtains the reference from a successful save, checks the resource again at use time and leaves out row contents.

```json
{
  "agent": "documents",
  "status": "complete",
  "question": "Extract the survey locations into a table.",
  "answer": "I saved 42 survey locations.",
  "references": [{"kind": "table", "asset": "12345678_v2", "purpose": "survey locations"}]
}
```

The final answer itself can contain document facts. Show the resolved model destination and explain which earlier content will be forwarded **before** a change of destination sends history. Disabling web tools does not keep a remote model local. Apply the same history rules to live chat, session restoration and Continue.

Debounce Ollama warm-up after a profile or session change. Cancel unnecessary preparation when a real question starts. Record system instructions and tools from the actual request in the correct session. Keep any reusable preparation state scoped to the resolved configuration, including instructions and available tools.

## 5. Model context and output limits

Add optional positive integer fields to [models.yaml](../../docs/config/models.example.yaml) and the Models panel. Permit server defaults and overrides for each resolved model on a multi-model server. Keep an unknown limit explicit. Preserve existing settings and comments when saving or renaming a server.

```yaml
models:
  - name: Gateway
    url: https://gateway.example.com/v1
    model: my-model
    contextWindow: 131072
    maxTokens: 16384
```

- `contextWindow` is the application's total token budget for one request. Show configured and discovered values separately. Honor a known smaller runtime limit. The existing [model facts](../../src/backend/earth_explorer/models.py#L750) can describe a model's advertised maximum even when a local server has loaded it with a smaller context.
- `maxTokens` caps generated tokens, including reasoning where applicable. For [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create), use `max_completion_tokens`. Support compatible servers that require `max_tokens` with a configurable request field. Send only the selected field. Keep `contextWindow` local.

### Runtime limits and estimates

Use the smallest known applicable configured and loaded context values. Show an unknown runtime value explicitly. Distinguish a model’s advertised maximum from what is loaded now. On a multi-model server a model override takes precedence over the server default. Check [Ollama’s running models](https://docs.ollama.com/api/ps) at `models[].context_length` and [LM Studio’s loaded instances](https://lmstudio.ai/docs/developer/rest/list) at `models[].loaded_instances[].config.context_length`. Match the actual model or instance. Report ambiguity when a match cannot be established. Validate both integrations against real servers before relying on discovery.

Start with a measured character-to-token estimate per model, separate image allowance and an initial 10% context margin. Document the initial ratio, sample inputs and behavior when usage is unavailable. No tokenizer dependency in the first release. Count the system prompt, [tool definitions](https://developers.openai.com/api/docs/guides/function-calling), messages, tool arguments and results, images and any repair text. Label estimates and provider counts separately. Treat the margin as a tunable assumption.

Request `stream_options.include_usage` for streaming chat. Handle a usage-only chunk with empty choices. Retry once without the option only on a clear unsupported-option refusal before output or tool activity. Cache that capability by endpoint and model and invalidate on configuration changes. Do not retry authentication failures, timeouts, rate limits, ambiguous transport errors or partial streams for this purpose. Collect usage independently of completion.

### Request and conversation rules

1. Preserve existing input structure, transport, image and byte safeguards. Reject a malformed or oversized current request. Trim old history in complete turns before applying the existing aggregate conversation check in [models.py](../../src/backend/earth_explorer/models.py#L657). Preserve each tool-call batch and all its results together.
2. Reserve the required output budget and margin. Where context is known, compute remaining capacity after estimated input and margin. Bound output by this capacity and the applicable model, profile and request caps. Preserve tiny warm-up and local job-naming caps. Structured stages that require more room must report the shortfall. Never send a zero or negative output allowance.
3. Recompute before every call in a tool loop or repair. Drop oldest complete history first. If required inputs still do not fit, explain which request and limit blocked progress. With unknown limits retain the existing safeguards and report the uncertainty.
4. Share the calculation and output-field selection across [chat](../../src/backend/earth_explorer/models.py#L1039), [warm-up](../../src/backend/earth_explorer/models.py#L1006), [local job naming](../../src/backend/earth_explorer/job_names.py#L75) and [analysis calls](../../src/backend/earth_explorer/analysis_calls.py#L290). Preserve bounded retry and repair accounting.

### Completion rules for chat

Decide completion per model response, before dispatching any call from that response or committing a pending edit. A negative terminal signal takes precedence over a trailing `[DONE]` or a parseable JSON body.

| Evidence | Action |
| --- | --- |
| `stop` with a valid final message | Complete the response and run final checks before committing pending edits. |
| `tool_calls` with a complete batch | Validate names, arguments, permissions and batch constraints before dispatch. Complete the question only after a successful final reply. |
| `[DONE]` without a reason from a compatible server | Accept only a structurally complete, internally consistent message or validated batch. |
| Non-streaming response without a reason | Require a complete valid message with no conflicting failure, refusal or malformed calls. |
| `length`, `content_filter`, refusal, error, cancelled request, inconsistent payload, unsupported reason or EOF without either terminal signal | Stop the affected response, discard pending edits, prevent pending calls and record the appropriate incomplete, failed or cancelled status. Preserve visible partial text and report effects already completed. |

Keep the normal tool-step limit and its deliberate Continue path distinct from a broken response. A usage record alone never proves completion.

### Document jobs

During the first release, preflight only scheduled stages with their actual planned prompts where available, image costs, required output and repair allowance. Use documented conservative bounds for unknown downstream data and disclose uncertainty. Distinguish a known incompatibility from an estimated overrun. Recheck every concrete request including a repair before sending. A stage’s maximum accepted characters alone cannot establish that a particular document is too large. Keep existing windows and call counts in this release.

Later, adapt [document windows](../../src/backend/earth_explorer/document_windows.py) one operation at a time. Recalculate the approved counts and bump each changed operation’s revision. Preserve evidence, ordering, citations and output contracts. If a whole-document decision cannot safely be split, explain the incompatibility before Start.

## 6. Left-panel navigation

Preserve the [validated screen snapshot](../../src/backend/earth_explorer/screen_context.py#L165) sampled [once per question](../../src/frontend/renderer/conversation.js#L504). A list describes a filter, never a selection. An answer that opens Jobs can still prepare work on the collection visible when the question began.

Introduce a foreground-only `show_view` tool. Keep `list_jobs`, `list_collections` and other queries available for answers that need data. A simple request to display a panel needs no preliminary listing of every row.

```jsonl
{"view":"collections"}
{"view":"collections","collection_id":"594f977b-0f9f-4a60-954d-68551f7d2840"}
{"view":"jobs","state":"running"}
{"view":"jobs","job":42}
{"view":"library","document":"3f0c1a2b_v1","picture":3}
{"view":"assets","asset":"abcdef01_v2"}
{"view":"globe"}
```

Validate each destination and its allowed fields. Look up exact IDs, versions and part numbers. Reject unsupported combinations, commands, URLs and arbitrary actions. Emit a typed `navigation` event on the existing chat stream. Route it to the same [panel functions](../../src/frontend/renderer/app.js#L1036) used by slash commands. Handle map events explicitly because [the current fallback](../../src/frontend/renderer/conversation.js#L495) can clear the map for an unfamiliar event.

Apply navigation only for the current answer in the active session. If the user has since navigated elsewhere or has unsaved edits, offer an Open button instead. Record the requested destination and renderer outcome without replaying it on restore. The tool reports that it requested a panel. The renderer confirms success only after rendering and reports failures visibly. The next question samples the actual screen.

Add a job state filter to the catalogue query, cursor identity, HTTP route, preload and backend client, panel controls, polling, `list_jobs` and screen contract. Support pagination for the tool's job list as well as item lists. `running` excludes `scanning` and `waiting_for_start`. Keep filters visible and reset them when opening an unfiltered list.

Apply the same foreground rule to `show_place`, `show_markers`, `draw_circle` and `clear_map`. Preserve valid map state changes in their own session. If focus moved or a draft is open, offer **Show on the globe** without taking focus. Track actual user navigation, including a different object in the same view or a trip away and back. Explicit user commands retain their immediate behavior. Restore saved map state without replaying the actions or reopening panels.

## 7. Background job selection and approval

### First release — structured operations

The chat model selects an operation and provides its allowed inputs. Associate each operation with one specialization in the registry. All ten current operations belong to Documents. Keep `agent`, `model`, `write_model`, instructions, credentials, tool lists and attribution out of the model-facing request. A chat tool example follows.

```json
{
  "operation": "describe_pictures",
  "scope": {"on_screen": true},
  "options": {"write": "fill_missing"}
}
```

1. Authorize the requesting profile for the operation. Resolve `on_screen` from the question’s original subject, including version and scope. Keep app-supplied identity and origin separate from model arguments.
2. Preserve [duplicate detection](../../src/backend/earth_explorer/analysis_jobs.py#L191) by origin, application request ID and normalized intent. A retry of the same submission returns the job already created, including its original routes. Keep the derived specialization and display labels out of the intent.
3. Use [existing route resolution](../../src/backend/earth_explorer/models.py#L340) for every role. The order is a trusted Jobs request override, task role, task, `tasks.default`, then the actual originating chat model or active model when there is no chat. Explicit `chat` resolves at the level where it is selected. Preserve role/task thinking settings and the chosen model’s saved fallback. The profile affects chat. Its model matters to a job only through an actual chat fallback. Reject known vision incompatibility and preserve bounded checks for unknown support.
4. Save only settings that affect execution in the approval comparison. Include the normalized request, pinned inputs, operation and index revisions, resolved routes, destinations, effective limits, writes and call bounds. Preserve existing route and input checks. Keep the requester and specialization as descriptive metadata. Exclude credentials, unused chat instructions, UI preferences and provisional token calibration samples.
5. Present the proposed work in the job card, Jobs and job session. For example, show **Requested by General**, **Specialization Documents**, **Operation Describe pictures**, the actual vision and writing models where applicable, source versions, expected changes and maximum work. For a form request, identify the Jobs form. A specialization label does not cause a second model invocation.
6. Keep the [revision-checked Start](../../src/backend/earth_explorer/jobs.py#L910). Preparation and dry runs make no analysis calls. Recompute the overview when an effective route, limit, scope, revision or approved effect changes. Editing an unrelated agent instruction leaves waiting jobs valid. Resume and Retry retain approved settings, recheck live revocations and pause for review if work can no longer proceed as approved.
7. Execute through the existing operation stages and [request accounting](../../src/backend/earth_explorer/analysis_calls.py#L197). Preserve their prompts, validators and output contracts. Send only stage inputs. Keep chat history, agent instructions and interactive tools out of these calls. Older jobs keep their original semantics.

Assign `extract_metadata`, `classify_types`, `classify`, `extract`, `gather_metrics`, `summarize`, `classify_pictures`, `describe_pictures`, `describe_tables` and `repair_headings` to Documents initially. Geo handles interactive geographic work immediately. A geographic background task becomes available after phase 9. Library add and reconversion keep their current pipelines.

### Document integrity

Follow [AGENTS.md](../../AGENTS.md) throughout. Read archives through `read_dclx` and `part_bytes` in [doclang_io.py](../../src/backend/earth_explorer/doclang_io.py) and use the native DocLang API. Saved content edits go through [archive_editor.py](../../src/backend/earth_explorer/archive_editor.py) and produce a checked new version. Preserve Docling's role in creating documents, indexing and validating readability. Keep catalogue metadata changes separate from content edits. If a necessary operation is missing, propose it upstream in DocLang.

### Later release — bounded exploratory jobs

A later `agent_task` job kind can support requests such as “Compare geothermal plants in these regions and prepare a table for the globe.” Give it private history, a specific objective, approved input references, allowed services and tools, limits for requests, tool calls, tokens and elapsed time, and a declared result type. Use the [job runner](../../src/backend/earth_explorer/jobs.py#L118), its HTTP client and shared model slots. Keep interactive navigation, recursive delegation and job management unavailable. Publish results once through the normal asset APIs and offer a link to display them. Never move the user's current view from a background task.

### Later release — automatic choice by chat

When two or more approved agents can execute the same task, expose their IDs, task-specific descriptions, relevant constraints and a default in the applicable preparation tool. Give the Jobs form the same validated choices. Omit the choice when only one executor is possible. Require a real difference in instructions, capabilities, sources or execution strategy. A geographic pilot with one executor proves only the execution path.

Validate caller delegation rights and eligibility server-side. Reject unknown, incompatible or revoked selections. Resolve omission to a stored default before comparing equivalent intents. Repeated submissions must still find the original decision if defaults later change. Record whether selection came from the model, form or fallback. Freeze the actual execution profile, revision, tools, scope, destinations, prompts and limits used by that task. Only include settings that affect the chosen executor. Never let a model supply a custom prompt, authority, attribution, budget increase or raw model override. Require a new overview for material changes and retain explicit Start.

## 8. Implementation

Use the order below. Each checkbox describes one reviewable change. Earlier numbers identify the original work areas. Suffixes separate independent fixes from later extensions. Dependencies refer to completed steps. A phase can be integrated once its dependencies and checks pass. Release decisions are separate.

| Phase | Deliverable | Steps |
| --- | --- | --- |
| 0 | [Fix existing behavior](#phase-0-fix-existing-behavior) | 02a, 03a, 07a, 13 |
| 1 | [Group tools and enforce permissions](#phase-1-group-tools-and-enforce-permissions) | 01, 02b, 03b, 04 |
| 2 | [Resolve agents and preserve context](#phase-2-resolve-agents-and-preserve-context) | 09, 10a, 10b, 11a |
| 3 | [Select and edit agents](#phase-3-select-and-edit-agents) | 11b, 12a, 12b |
| 4 | [Open and filter panels](#phase-4-open-and-filter-panels) | 14a, 14b, 15 |
| 5 | [Apply model limits](#phase-5-apply-model-limits) | 05a, 05b, 06a, 06b, 07b |
| 6 | [Prepare and approve structured jobs](#phase-6-prepare-and-approve-structured-jobs) | 16, 08a, 17, 18 |
| 7 | [Verify the first release](#phase-7-verify-the-first-release) | 19 |
| 8 | [Adapt document windows](#phase-8-adapt-document-windows) | 08b |
| 9 | [Run bounded exploratory jobs](#phase-9-run-bounded-exploratory-jobs) | 20, 21a, 21b, 22 |
| 10 | [Let chat choose an executor](#phase-10-let-chat-choose-an-executor) | 23, 24, 25 |

For each change, reproduce the case with a focused test, implement the smallest complete path, then inspect the actual model request, saved state or rendered result. Follow the [documentation checks](../../docs/development.md#the-documentation-tests) in the same change. Keep `docs/api.md` current for HTTP and IPC, `docs/code.md` for new source files, `docs/commands.md` and `docs/tools.md` for new actions, `docs/database.md` for migrations and the relevant guides and configuration examples for behavior.

### Phase 0. Fix existing behavior

- [x] **02a. Bind dispatch to the tools actually offered.** Can start independently.

    1. Reproduce a tool-less model returning `clear_map` in [tool-step tests](../../tests/backend/test_tool_steps.py). Record emitted events and side effects. Add a case for a last step where tools have been withdrawn.
    2. Carry the offered set from `find_model` through [chat](../../src/backend/earth_explorer/models.py#L1039), `run_tool` and [Toolbox.run](../../src/backend/earth_explorer/tools.py#L272). Keep the question’s grant local to the question. Intersect it with tools offered on the current model step. Empty means deny all.
    3. Reject unavailable calls before argument-based lookup, service traffic, writes or UI events. Preserve the existing batch rule for job preparation and pending metadata edits. Recheck current global switches and services before each effect.

    **Verify** — A fabricated call produces no map event, storage or service request. Disable a service between two calls and confirm the second stops. Enabling a switch mid-turn gives no new access.

    **Done, 1 January 2027** — `Question.offered` holds the tools of the question, and `Toolbox.run` checks it with the current switches. Tests: `test_chat_ends.py`.

- [x] **03a. Close the job argument and option validation gaps.** Requires 02a.

    1. Define chat-accepted fields separately from the trusted Jobs form in [tools.py](../../src/backend/earth_explorer/tools.py#L2098). Reject undeclared top-level and nested keys before forwarding, including role overrides, caller attribution and model fields.
    2. Build the combined schema from registered operations. Use a compatible union for shared options. Let [operations.checked](../../src/backend/earth_explorer/analysis_operations.py#L355) validate the exact operation, options, scope and writes, including direct API requests.
    3. Replace the nonexistent table-tool suggestion in `identify` with `query_tables` when offered. Leave the facts usable when it is unavailable.

    **Verify** — Exercise all ten operations. Accept `save` for picture classification and `overwrite` for heading repair, reject the inverse, and allow `review` for both. Reject forged `model` and `write_model` in chat while retaining trusted form overrides.

    **Done, 1 January 2027** — `JOB_ARGUMENTS` is what chat may send. The Jobs form can still choose models. Options that several operations share offer all choices, and the description says whose each is. Tests: `test_analysis_jobs.py`, `test_collections.py`.

- [x] **07a. Reject incomplete responses before effects.** Requires 02a.

    1. Extend [read_chunks](../../src/backend/earth_explorer/models.py#L690) and the stream consumer to distinguish terminal reasons, `[DONE]`, unmarked EOF, refusal, server error and cancellation. Use the same classification for non-streaming messages.
    2. Apply §5 before any calls from that response. Validate the complete batch before its first effect. On interruption discard pending metadata, keep already completed effects visible and explain the stopping point. Preserve ordinary tool-step exhaustion and its Continue action.
    3. Return the terminal status through [backend-process.js](../../src/frontend/main/backend-process.js), [main.js](../../src/frontend/main/main.js#L122) and [session-recorder.js](../../src/frontend/main/session-recorder.js). Record a single terminal event. Keep incomplete output visible without restoring it as a successful turn.

    **Verify** — Test bare EOF after text, full calls and partial arguments, negative reasons followed by `[DONE]`, JSON with `length`, successful `stop` and `tool_calls`, compatible `[DONE]`-only messages, cancellation and usage-only chunks. Assert dispatch, pending saves, final status and restored history.

    **Done, 1 January 2027** — The last event has a `status`, and the log ends with `incomplete` and the reason. Two choices: if a server says that its calls are complete but one can't be read, none of that step runs and the model is told, so that it can try again. Without a finish reason, such a call is a reply that broke off. An empty reply with a proper end still counts as complete, as before. Cancelling still records `stopped`. Tests: `test_chat_ends.py`, the conversation, recorder and integration tests. Not tried with a live model server.

- [x] **13. Filter jobs before pagination.** Can start independently.

    1. Add a validated state filter to [Jobs.list_page](../../src/backend/earth_explorer/jobs.py#L1077), the database predicate and the cursor identity. Combine it with existing kind and visibility filters before ordering and limiting. Keep job-item pagination distinct.
    2. Thread the filter and cursor through `/api/jobs`, backend client, preload, [Jobs panel](../../src/frontend/renderer/panels/job-panel.js#L278), polling and [list_jobs](../../src/backend/earth_explorer/tools.py#L1857). Use one definition of `running`, excluding `scanning` and `waiting_for_start`.
    3. Expose filter state through both screen-context implementations. Reset page and cursor when a filter changes. Keep visible filters on refresh. Opening the unfiltered list clears the state constraint.

    **Verify** — Create one running job and 50 newer finished jobs. Both panel and tool return the running job first under the filter. Test empty results, polling after completion, combined filters, multiple pages and rejection of a cursor from another filter.

    **Done, 1 January 2027** — The filter is in the query, the cursor, the API, the panel, `list_jobs` and the screen note. `list_jobs` can now also page through its list. Tests: `test_jobs.py` and the screen tests. Checked in Electron with one failed job behind 55 newer ones.

### Phase 1. Group tools and enforce permissions

- [x] **01. Describe every tool and its effects.** Requires 02a, 03a.

    1. Extend [Tool](../../src/backend/earth_explorer/tools.py#L102) in the existing registry with ordered group membership, applicable modes, service needs, proposal behavior and argument-dependent effects. Describe the current 25 tools first. Reserve navigation for step 15.
    2. Implement group expansion and name-based deduplication in registry order. Check for missing classifications, invalid references and conflicting entries. Generate the global overview from the registry.

    **Verify** — With default switches General still gets all 25 current tools. `search_wikidata` belongs to two groups and appears once in the model schema. The matrix in §3 accounts for each name.

    **Done, 1 January 2027** — The groups are in `permissions.py`, and each `Tool` has its effect, modes, resources and the grants of its arguments. Tests: `test_permissions.py`.

- [x] **02b. Resolve tools, operations, arguments and hints together.** Requires 01, 02a.

    1. Build an immutable per-question permission record from profile grants, exclusions, execution mode, model support, resource scope, switches and service availability. Record why requested capabilities were excluded. Start with General and test synthetic restricted grants.
    2. Extend the dispatch gate from 02a to inspect argument effects and referenced versions before lookups or writes. A caller cannot gain an omitted permission by naming a tool, using an alias, supplying a replacement ID or accessing another asset indirectly.
    3. Separate optional application guidance from facts. Use one helper for descriptions, parameter help, result hints, recoverable errors and later screen notes. Include dependencies on specific arguments where relevant.

    **Verify** — Test allowed document export and forbidden query export or replacement with the same profile. Verify that restricted tables cannot be read indirectly. Scan application guidance for unavailable dependencies while preserving a quoted document that mentions another tool.

    **Done, 1 January 2027** — `Permissions` is made once for a question, by `Toolbox.permissions`, and `Toolbox.refusal` checks each call before anything is looked up. Advice that names a tool is a `When`. A test reads the source and fails if a function names a tool outside one. Under a resource scope, only tools that declare which arguments hold references can be used, so far `query_tables` and `read_document`. The system prompt is still the same for all: its advice follows with the profiles in 10a. Tests: `test_permissions.py`.

- [x] **03b. Generate schemas from effective permissions.** Requires 02b, 03a.

    1. Generate each function definition from allowed arguments. Remove forbidden keys, related examples and invalid required-field references. Restrict analysis operations and option unions to those the caller may prepare.
    2. Use the same constraints during dispatch. Omit `prepare_analysis_job` if no operation remains. Preserve per-operation validation for fields shared by multiple operations. Keep schemas isolated between concurrent requests.

    **Verify** — Compare advertised definitions and actual dispatch for the same fixtures. For every hidden argument, issue a fabricated call and assert zero side effects. Verify read-only `query_tables` and a single-operation job schema.

    **Done, 1 January 2027** — Definitions and dispatch use the same `Permissions`. A forbidden argument that is null, empty or false is ignored, because some models fill in every argument. Tests: `test_permissions.py`.

- [x] **04. Expose grouped tools and exclusion reasons.** Requires 03b.

    1. Extend `/api/tools` and [service-panel.js](../../src/frontend/renderer/panels/service-panel.js#L257) to show grouped tools, actual parameters, permissions and reasons for unavailable actions. Distinguish profile access from a service being offline or globally disabled.
    2. Keep one global switch per tool across all appearances. Refresh after model, profile or service changes. Correct the existing step count and operation list in [tools.md](../../docs/tools.md).

    **Verify** — Toggle a shared tool from either group and verify every occurrence and the next request agree. Ensure a missing service remains visible and an excluded tool cannot be enabled by a panel toggle.

    **Done, 1 January 2027** — `/tools` has the groups, and a tool's page has its groups, effect, real inputs and the reason when it can't be used. A tool that has nothing to work with is now shown with its reason, where it was hidden. The view shows the agent's restrictions once agents can be chosen (12a). Tests: `test_permissions.py`. Checked in Electron: a tool in two groups switches in both.

### Phase 2. Resolve agents and preserve context

- [x] **09. Define and validate the three profiles.** Requires 02b, 03b.

    1. Add `agents.py`, versioned prompts under `src/backend/earth_explorer/prompts/` and `docs/config/agents.example.yaml`. Use the data-home path helper and existing YAML practices. Keep stable IDs and separate user-editable instructions from built-in instructions.
    2. Implement §4 inheritance, explicit empty lists, inclusion and exclusion precedence, optional operations, argument grants, thinking support and the smaller step limit. Leave token caps for phase 5. Resolve missing overrides from built-ins and return actionable field errors for invalid stored values.
    3. Add a load and validation path usable by chat, the future editor and tests. Return resolved values alongside their source, such as built-in, chat setting or override. Keep prompt drafts out of screen context.

    **Verify** — Cover missing files, missing profiles in partial YAML, invalid IDs, unavailable model references, excessive instructions, invalid defaults, explicit empty tool sets and conflicting overrides. Confirm Documents can use tables and proposals without web, Wikidata or geo tools under the built-in policy.

    **Done, 1 January 2027** — `agents.py`, the prompts and `agents.example.yaml`. Settings besides those of §4: `tools`, `exclude_tools`, `grants` and `operations`. The same tool in `tools` and `exclude_tools` is an error. The group `navigation` comes with step 15, and is not valid before. Tests: `test_agents.py`.

- [x] **10a. Resolve each question once on the backend.** Requires 09, 07a.

    1. Extend `/api/chat` and `/api/models/prepare` in [main.py](../../src/backend/earth_explorer/main.py) with the profile ID. Accept identifiers and validated inputs from the app. Resolve instructions, permissions, actual model, thinking, step budget and service destination in the backend. Use General for compatible legacy calls.
    2. Keep the resolved state on [Question](../../src/backend/earth_explorer/tools.py#L83) or a per-question value it owns. Leave the shared toolbox free of session state. Build the system prompt from common and role-specific instructions, the saved user addition, date and validated screen note.
    3. Use the 02b helper for system hints and [screen_context.py](../../src/backend/earth_explorer/screen_context.py#L165). Suggest a switch only if the named agent really has the capability. Apply the same profile resolution to the request used for warm-up.

    **Verify** — Interleave two sessions using different profiles on the same model. Inspect distinct request messages, tools, arguments and step limits. Change settings during one reply and confirm the next question sees the new profile while the running reply keeps its original permissions subject to revocations.

    **Done, 1 January 2027** — `models.find_answerer` resolves the agent once. Advice in the prompt is only for tools that the agent has, and it names another agent only if that one can do more now. A thinking level that the model doesn't have is a `problem` for the panel, and the level of the chat is used. Tests: `test_turns.py`.

- [x] **10b. Preserve turn boundaries and share only permitted context.** Requires 10a.

    1. Replace early `turns.flat()` in [conversation.js](../../src/frontend/renderer/conversation.js#L504) with structured turns and a common history builder. Extend the backend chat contract to validate bounded turn data and form the permitted model history before flattening. Keep a compatibility reader for older messages.
    2. Capture the original question, profile, model destination, final text, outcome and typed resource references from successful backend results. Keep tool calls, results, image notices and display-only events separately identifiable. Do not derive trusted references by parsing assistant prose.
    3. Apply the §4 rules for same-agent requests, profile changes, changed permissions, unsupported tools and changed destinations. Revalidate saved versions and scope. Supply only the references that the receiving agent is allowed to use. Avoid resending synthetic image notices as user questions.
    4. Add a destination notice to the request path before forwarding prior content to a different endpoint, including a profile’s named model. Make the destination visible before sending and allow the user to keep the content local.

    **Verify** — Use a Documents answer that omits a table ID. Inspect the next Geo request for the permitted version and the absence of raw results, intermediate text and image placeholders. Test two candidate tables, an inaccessible version, a model without tools and a changed destination.

    **Done, 1 January 2027** — `turns.py` builds the history. References come from the reports of the tools. A turn with another destination is left out until the user says otherwise; the chat asks once for each server and session, and not for models on this computer. The same agent at another server gets only the answers. The note of a picture is not a question any more. Tests: `test_turns.py`, `conversation-screen.test.js`.

- [x] **11a. Persist profile selection and reconstruct the same history.** Requires 10b.

    1. Thread the session’s selected ID and each turn’s actual ID through [preload.js](../../src/frontend/main/preload.js), the backend client, [main.js](../../src/frontend/main/main.js#L100), recorder and conversation. Record selection changes independently of answer completion and associate turn data with its original question.
    2. Extend [session-restore.js](../../src/frontend/renderer/session-restore.js#L7) to read new events and historical formats. Reuse the 10b builder with the same history limit. Restore the selected ID from its last selection event, even when a prior agent finishes later.
    3. Bind [Continue](../../src/frontend/renderer/app.js#L407) to the originating agent and the relevant turn. Recheck model destination, current access and completed effects. Preserve the selected agent for the next ordinary question. Surface an unavailable configuration explicitly.

    **Verify** — Compare the live and restored next request for each profile. Cover legacy logs, an interrupted turn, Continue after switching, a selection with no following question, restart during a response and two independent sessions.

    **Done, 1 January 2027** — The entry `agent` has each choice, and `finished` has who answered, where, and the references. Old sessions give questions and answers only. Continue keeps its own agent, and names its question when others came after it. The choice to send earlier questions to a server is not saved: a session that is opened again asks once more. Tests: `session-restore.test.js`, `session-recorder.test.js`, `conversation-screen.test.js`.

### Phase 3. Select and edit agents

- [x] **11b. Prepare the correct model without cross-session prompt reuse.** Requires 11a.

    1. Debounce Ollama preparation after an agent change or activation of a session with a different effective configuration. Cancel obsolete preparation when another switch or a question supersedes it. Keep preparation separate from stopping an active reply.
    2. Remove cross-session reuse of [lastSystem](../../src/frontend/main/main.js#L60). Use the [recorder’s request trace](../../src/frontend/main/session-recorder.js#L43) for the actual prompt and tools. Scope any warm-up cache to the destination, model, prompt, tools, relevant configuration and date. Invalidate changes.

    **Verify** — Rapidly switch General → Geo → Documents, then ask a question. Only the final needed preparation survives. A new session never starts with another session’s system entry. Measure cold and warm latency separately before claiming a performance improvement.

    **Done, 1 January 2027** — Preparation starts 0.6 s after the last change, and only when the agent, its model or the day is another, or a setting changed. A newer choice stops the one that runs, and so does a question to another agent. A new session starts without the system entry of another one: its first question or preparation writes it. Latency was not measured, so nothing is claimed about it. Tests: `tests/integration/models.test.js`.

- [x] **12a. Implement selection, matching and session feedback.** Requires 04, 11b.

    1. Add `/agents` and `/agent` to [commands.js](../../src/frontend/renderer/commands.js), help, suggestions and [app.js](../../src/frontend/renderer/app.js#L915). Use one optional argument. Implement the matching order in §4. Reuse the model selector’s matching behavior without its `active.stop()` action.
    2. Add the Agents list and clickable agent and model header. Use the same list order for numbers and rendering. On ambiguous or absent matches, explain the result and open the panel without changing selection. Give next-question feedback during an answer.
    3. Initialize new sessions from the configured default. Save the active session choice independently of the global model choice. Handle no-model mode explicitly at [plain-text submission](../../src/frontend/renderer/app.js#L1248). Relabel concurrency in Settings and its documentation while retaining `app.yaml`’s `agents` value.

    **Verify** — Exercise every command row in §4, mixed case, ambiguous partial matches, zero and out-of-range numbers, `/help agents` and alias suggestions. Test `/agents general` with Geo as default, no model, `/model off`, two sessions, switching during a response and restart.

    **Done, 1 January 2027** — A name matches an ID or title exactly, or else a part that only one agent has. With no or several matches the panel opens and nothing changes. An agent with its own model needs a chat model too, so that `/model off` is for all agents. Concurrency is now "Concurrent model tasks" in Settings, in the docs and in why a job waits. Tests: `agent-panel.test.js`. Checked in Electron: selection, a switch during an answer, restart, `/model off` and a new session with another default.

- [x] **12b. Add editable settings and reset behavior.** Requires 12a.

    1. Expose profile list, validated save, reset and new-session default through backend routes and the Electron bridge. Route writes through the backend. Preserve unrelated YAML entries and comments. Reject invalid or stale edits without losing the stored values or the draft.
    2. Show description, instructions and length counter, inherited and overridden model, thinking level, step limit, tool groups, inclusions, exclusions, effective tools and reasons. Display the difference between editing a shared profile, selecting it here and **Use for new sessions**.
    3. Use server validation for preview and save. Refresh the header, `/tools` and next preparation on successful edits. Reset only the selected profile. Provide a safe screen note for the panel without user-entered drafts. Update [commands.md](../../docs/commands.md) and [guide.md](../../docs/guide.md#threads-and-agents).

    **Verify** — Save, reload and reset each profile. Check another session’s selection, an in-flight answer, global switches, the existing scheduler limit and saved defaults. Attempt invalid and concurrent changes. Inspect screen notes while an unsaved prompt is visible.

    **Done, 1 January 2027** — A save sends only what changed, with the revision of `agents.yaml` that the user saw; an older one saves nothing and keeps the draft. A value that is the built-in one is taken out of the file. **Check** uses the same validation without saving. `/tools` shows what the agent of the session can do. Tests: `test_agents.py`, `agent-panel.test.js`. In Electron an unsaved draft was not in the request of a question. The milestone below was run with a stand-in model server, not with a live model, and its table was put in the catalogue beforehand: Documents queried it, and Geo showed its 3 places, also after a restart.

**Interactive milestone.** Open three sessions on the same model. Confirm distinct instructions and actual permissions for General, Documents and Geo. Use Documents to save a table, query it, switch to Geo and display the correct saved locations. Repeat after restart.

### Phase 4. Open and filter panels

- [x] **14a. Add a typed navigation route and session events.** Requires 11a, 13.

    1. Define a `navigation` event with request, session and destination information. Add an explicit branch in [conversation.js](../../src/frontend/renderer/conversation.js#L484). Handle map event types explicitly. Unknown events must be harmless.
    2. Build an allowlisted renderer router in [app.js](../../src/frontend/renderer/app.js#L1036) using the same entry points as commands. Pass the original question’s screen snapshot unchanged to other calls in that question.
    3. Record the requested destination in [session-recorder.js](../../src/frontend/main/session-recorder.js) and the actual renderer outcome with the same request ID. Distinguish opened, deferred, failed and superseded navigation. Restore the record without issuing a new navigation command.

    **Verify** — A synthetic event opens the intended target and records a single outcome. A missing target reports failure. Unknown and replayed events leave the current map and panel intact.

    **Done, 1 January 2027** — The event `navigation` has an ID and the checked destination. The session log has it, and `navigation_result` with the same ID: opened, deferred, failed or superseded. Opened means that the view itself reports what was asked for. An event that the window does not know changes nothing. Tests: `navigator.test.js`, `conversation-screen.test.js`.

- [x] **14b. Respect manual navigation and unsaved work.** Requires 14a.

    1. Capture the active session, question and user navigation counter when asking. Update the counter for intentional changes including object switches within a panel. Check session, supersession, draft state and the counter before applying a result and again after asynchronous loading.
    2. Defer opening when the user has moved or is editing. Offer a validated **Open** or **Show on the globe** action. Apply this rule to [changeMap](../../src/frontend/renderer/app.js#L349) and all four map tools in §6. Isolate inactive-session map state. Leave explicit commands immediate.

    **Verify** — Test a draft, moving away and back, a different object in the same panel, switching sessions mid-load, an obsolete request and a deleted destination. Validate that a legitimate map update remains accessible without stealing focus.

    **Done, 1 January 2027** — `navigator.js` counts what the user opens: clicks in a view, commands, links in the chat, the way back and another session. Turning the globe does not count. A form with something typed in it, or a table with unsaved cells, holds a view back, also its button. The four map tools follow the same rule: the map changes, and **Show on the globe** brings it forward. The buttons are not shown again with a saved session.

- [x] **15. Expose `show_view` to foreground agents.** Requires 03b, 10a, 14b.

    1. Register `show_view` and generate a destination schema from the profile and allowed resource types. Validate fields, exact versions and references on the backend. Reject unknown fields, commands, URLs and actions such as starting a job. Never grant access to content through navigation.
    2. Implement Collections and Jobs first, including filter reset and running jobs. Then cover a collection, job detail, document version, picture, saved table and globe. Emit a request event and describe it accurately. The renderer supplies the actual outcome.
    3. Use [screen-context.js](../../src/frontend/renderer/screen-context.js) and its backend counterpart for the next question. Update the [fixed 25-tool assertion](../../tests/integration/tools.test.js#L419) to check named tools by profile, including navigation and exclusions.

    **Verify** — Run every example in §6 in Electron. A display-only request needs no preliminary listing. Opening Jobs during a document question leaves its original subject unchanged. Confirm the next question sees the actual panel and filters. All background modes reject navigation.

    **Done, 1 January 2027** — `show_view` offers only the views that fit the tools of the agent: Documents has no globe, Geo no library and no collections. The note for the next question is the one of the actual screen. The prompt says to use it without listing first. Tests: `test_navigation.py`. In Electron, with a stand-in model server: every example of §6, a job that is not there, a move and a draft during the answer, another session, and a restored session.

### Phase 5. Apply model limits

- [x] **05a. Store model configuration and expose resolved limits.** Can start independently.

    1. Extend [server parsing and saving](../../src/backend/earth_explorer/models.py#L152) and the example YAML for optional `contextWindow` and `maxTokens`. Use server defaults with overrides keyed by the resolved model on multi-model servers. Distinguish unset from invalid. Reject booleans, non-integers and non-positive values.
    2. Add a validated output-field choice for compatible endpoints. Preserve a configured provider’s existing compatible field when no setting is supplied. Return configured, detected and effective values through the Models API and [model-panel.js](../../src/frontend/renderer/panels/model-panel.js). Preserve unknown limits, existing comments and unrelated configuration on edit, removal and rename.

    **Verify** — Round-trip existing single-model, multi-model and discovered-server fixtures. Test different overrides on the same host, removing an override, rename, absent values and invalid inputs. Confirm no unconfigured limit is displayed as measured.

    **Done, 1 January 2027** — `contextWindow`, `maxTokens` and `maxTokensField` of a server, and `limits` for single models by their full name, like `thinking`: so also for the servers that the app finds itself. Without a choice the field is `max_completion_tokens` for api.openai.com and `max_tokens` elsewhere. Tests: `test_model_limits.py`.

- [x] **05b. Discover loaded context separately from advertised capacity.** Requires 05a.

    1. Extend [model facts](../../src/backend/earth_explorer/models.py#L750) to read the loaded values in §5. Match server, model and loaded instance. Track provenance and invalidate outdated facts on unload, reload, model switch or configuration change.
    2. Compute effective context from known limits. Show the configured and loaded values side by side when different. Retain manual limits when discovery is unavailable. Report missing or ambiguous loaded values without guessing an instance.

    **Verify** — Use fixtures for smaller loaded contexts, absent fields, unloaded models, conflicting instances and an unreachable server. Repeat against running Ollama and LM Studio instances and record server versions, observed values and unverified combinations.

    **Done, 1 January 2027** — Checked with running servers: LM Studio reported the 24,000 and 16,000 that a model was loaded with, and Ollama 0.40.21 its 8,192. Several instances with different contexts are said to be unclear, and none is guessed. Ollama was only tried with one very small model. The LM Studio version is not in its API, so it is not recorded.

- [x] **06a. Centralize request budgets and output fields.** Requires 05a, 05b, 10a.

    1. Implement a shared budget calculation using §5. Return the effective input estimate, image allowance, reserve, output ceiling, source of each limit and an actionable explanation when essential input cannot fit. Document the conservative initial ratio and margin using a fixed sample corpus.
    2. Introduce the optional lower chat-profile output cap in validation, editor and effective settings. It can reduce the model allowance. Keep the structured task’s stage budget independent of unrelated chat preferences.
    3. Replace hard-coded output fields at every request site. Emit only the selected field. Keep `contextWindow` local. Preserve the warm-up’s one-token request, job naming’s local-only behavior, per-stage caps and existing behavior for legacy unknown limits.

    **Verify** — Inspect actual JSON on mock OpenAI and compatible endpoints for chat, preparation, naming, analysis and repair. Check exact fit, one over, small caps, images, missing limits, reasoning settings and a smaller loaded context.

    **Done, 1 January 2027** — `model_limits.py`. An estimate alone holds no request back: only one that can not fit at the least count is not sent. Without `maxTokens`, the room that is left is sent only when the context was read from a server here: another server can refuse a number above what its model may write. The numbers and how they were measured are in `docs/development.md`. What an image counts for is an assumption. Agents have `max_tokens`.

- [x] **06b. Capture usage and calibrate estimates.** Requires 06a, 07a.

    1. Ask streaming endpoints for usage as described in §5. Capture counts separately from text and finish reasons, including a usage-only chunk following a completed choice. Preserve counts from non-streamed calls.
    2. Implement the one-time unsupported-option fallback. Cache the result without recording secrets. Compare estimates and reported input tokens by endpoint and model. Keep text and image assumptions distinguishable. Bound adjustments and retain the original estimate when no trustworthy sample is available.

    **Verify** — Test a supporting server, explicit initial rejection, a subsequent cached request, missing usage, a partial response, timeout, 401, 429 and a reset configuration. Count requests and assert no duplicated output, tools or writes.

    **Done, 1 January 2027** — The count of the server corrects the estimate for that model, in memory. With granite-4.1-3b in LM Studio the next estimate was 5,824 and the count 5,820. Requests with images are not used for it. Tests: `test_model_limits.py`.

- [x] **07b. Trim history and bound every chat step.** Requires 06a, 06b, 10b, 11a.

    1. Validate the shape and hard size of incoming data independently of the model context. Apply the agent history rules, then remove oldest whole turns until the aggregate message safeguards and token budget are satisfied. Keep the full visible session log.
    2. Recompute the remaining capacity with the actual system prompt, tool schemas, current exchange, tool results and images before every inference. Keep the current question and all required call/result pairs intact. Explain when even the minimum valid request is too large.

    **Verify** — Test a long but trimmable session, irreducible oversized input, multiple calls in one turn, image-heavy results, a switch to a smaller model, restored history and a missing context limit. Inspect request order and prove every tool result has a matching call.

    **Done, 1 January 2027** — Before each step the oldest questions stay out, each with all its steps, and the log says how many. When what a tool found can not fit, the answer ends as incomplete with that reason. Tests: `test_model_limits.py`.

### Phase 6. Prepare and approve structured jobs

- [x] **16. Record operation specialization and the actual requester.** Requires 03b, 10a.

    1. Add the single Documents specialization to the ten [registered operations](../../src/backend/earth_explorer/main.py#L86). Keep `prepare_analysis_job` and the Jobs form free of a redundant specialist choice. Show which operation the caller may prepare.
    2. Pass the effective originating chat model and requesting profile from trusted question state into [analysis_jobs.py](../../src/backend/earth_explorer/analysis_jobs.py#L170). Preserve the existing role resolution order and thinking behavior in §7. Keep descriptive labels outside normalized intent.

    **Verify** — Test all operations, a Jobs form submission, role-specific reader and writer models, explicit `chat`, `tasks.default`, a profile-pinned chat model, an unavailable override and vision checks. Forged agent and route fields must fail before job creation.

    **Done, 1 January 2027** — `Operation.specialization`, and `requester` beside the request, outside `intent`. Tests: `test_analysis_plan.py` (`RequesterTest`: forged fields make no job; `SynthesisPlanTest`: reader and writer) and the older tests of roles, defaults and vision.

- [x] **08a. Check the scheduled work against each model before Start.** Requires 06a, 16.

    1. Build local estimates during the scan from the actual planned units, stage inputs and resolved role models. Skip local-only and unscheduled stages. Reuse the operation’s prompt assembly where possible. Record the largest relevant request per stage and identify values known only during execution.
    2. Include required output, image costs, estimation margin and potential repair input. Preserve existing windows. Show the operation, stage, model, expected size, applicable limit, estimate quality and recovery action when the plan does not fit.
    3. At [Caller.ask](../../src/backend/earth_explorer/analysis_calls.py#L246) and the final send path, recheck actual input including any prior response fragment and correction message. Respect existing retry and repair bounds. Never shorten evidence silently, add calls beyond approval or send a request known to exceed a limit.

    **Verify** — Use the 80/81-heading boundary in §11, a large outline, an image stage, separate read/write limits, a repair crossing the limit and a stage with unknown downstream input. Confirm scans make no analysis requests and planned counts remain unchanged. Release together with 17.

    **Done, 1 January 2027** — `analysis_plan.py`. Each planned step makes its real request during the scan, and the app only measures it, so the prompts are not written twice. Images are not read for it: each counts for the same. What needs earlier results is said to be at least that long, or not known. Some steps that can not fit are said in the overview and fail without a request; when no step of a stage can fit, or the model may not write enough, the job does not start. 80 and 81 headings, images, separate writers and a repair that gets too long are in `test_analysis_plan.py`.

- [x] **17. Persist and enforce the approved execution settings.** Requires 08a, 16.

    1. Extend the saved request and route data described in [0019_analysis_jobs.sql](../../src/backend/earth_explorer/store/migrations/0019_analysis_jobs.sql) with a versioned representation of effective limits and approval-relevant values. Supply a compatible reader for earlier rows. If new columns are needed, add the next migration and leave released migrations intact.
    2. Keep duplicate detection based on original request identity and normalized user intent. Separate the approval comparison from descriptive metadata. Include changes that materially affect work in timing comparisons. Preserve original routes when an existing request is resubmitted.
    3. Compare the effective plan during scan refresh, Start, Resume and Retry. Require review of a changed destination, limit, source, revision, write or work bound. Enforce current revocations before sending. Prevent a restart from expanding approved inputs or calls. Avoid invalidation for an unused profile edit or a change that leaves effective limits unchanged.

    **Verify** — Round-trip old and new jobs through restart, duplicate submission, Stop, Resume and Retry. Test stale Start revisions, a smaller loaded limit, a relaxed configuration, changed credentials without logging them, a revoked service, unused instructions and a changed effective route.

    **Done, 1 January 2027** — Migration 27 adds `analysis_requests.plan`, empty for older jobs, which go on as before. Any change of a limit that somebody set asks for another look. How a server has a model loaded changes by itself, so that only counts when a request may not fit before or after. Limits are not in `basis`, as they change no request. A limit that gets too small while a job runs stops it, and Resume checks it again. Nothing of the approved work gets larger with a larger limit.

- [x] **18. Show the same approved work on every job surface.** Requires 17.

    1. Extend the [chat job card](../../src/frontend/renderer/job-card.js), [Jobs panel](../../src/frontend/renderer/panels/job-panel.js), analysis form and [job session](../../src/backend/earth_explorer/analysis_jobs.py#L684). Reuse a common overview of requester, specialization, operation, scope, source versions, model roles, destinations, limits, expected writes and maximum calls.
    2. Label estimates, unknown capabilities and stale approval clearly. Provide an action to refresh the overview. Preserve explicit Start and distinguish a dry run, a proposal and a running job. Keep secrets out of diagnostics and the overview.

    **Verify** — Compare all surfaces with captured request bodies and stored routes. Preparing, opening or refreshing a card never starts analysis. A changed effective limit prompts review. Editing a chat-only instruction leaves the pending job available to Start.

    **Done, 1 January 2027** — The card, Jobs and the session of a document use the same overview. When Start would be refused, both show why, with **Look again** in the place of **Start**. Checked in Electron with a stand-in model: no request before Start, and a smaller context made the job stale, and then blocked.

### Phase 7. Verify the first release

- [x] **19. Run release checks and record the decision.** Requires 04, 07b, 12b, 15, 18.

    1. Run the focused suites and full test command in §9 with local stand-ins and a disposable data home. Complete the Electron workflows, migration and restoration checks. Keep live-provider trials separate and label any untested provider behavior.
    2. Compare General, Documents and Geo on the same model and prompts. Record definitions, payload bytes, estimated and reported tokens, actual calls, denied calls, tasks completed, elapsed time and writes. Compare General with §2 and explain material regressions.
    3. Confirm the default installation opens in General and selecting Documents or Geo is deliberate. Resolve failed permission, integrity, approval, navigation and recovery checks before release. Record evidence per scenario. Keep later exploratory work outside this release.

    **Verify** — Every first-release row in §9 has supporting evidence before declaring readiness. If a check cannot be run, record the gap and its impact on the release decision. No release switch or autonomous executor is required for existing installations.

    **Done, 1 January 2027** — Evidence for each row of §9:

      - **Existing installation:** the catalogue of this computer, as a copy, went from migration 26 to 27 with no other table changed, and all 17 jobs read. `test_store.py`, `session-restore.test.js`.
      - **Permissions and hints:** `test_permissions.py`, `test_chat_ends.py`, `tests/integration/tools.test.js`, and no tool that was not offered did anything with the two real models.
      - **`/agents`, isolation, Documents to Geo, destination change:** the Electron runs of phases 2 and 3, `test_agents.py`, `test_turns.py`, `tests/integration/models.test.js`. The server elsewhere was a stand-in.
      - **Document integrity:** the suites of the operations, with made-up documents and a stand-in model. Not run again with a real model, as their prompts did not change.
      - **Interrupted responses:** `test_chat_ends.py`.
      - **Model limits:** `test_model_limits.py`, `test_analysis_plan.py`, and a chat in Electron with granite-4.1-3b loaded with 16,000 tokens.
      - **Navigation:** the Electron runs of phase 4, `test_navigation.py`, `navigator.test.js`.
      - **Waiting jobs:** `test_analysis_plan.py`, `test_analysis_jobs.py`, and the Electron run of phase 6.
      - **Quality and cost:** `check-agent-profiles.py`, with the results in `docs/development.md`. §2 had no tokens or tasks to compare with. The definitions of General are 29,684 bytes there without the job operations, and 36,134 in §2 with all ten.

    Gaps: no model of OpenAI or another paid server was tried, Ollama was only tried with one very small model, and no image went to a real model. Those parts rest on stand-ins. They hold nothing back for existing installations, as General stays the default and a limit only counts when somebody sets it or a server reports it. Decision: ready.

### Phase 8. Adapt document windows

- [x] **08b. Adapt one operation at a time after the first release.** Requires 19.

    1. Pass resolved per-role budgets into [operation planning](../../src/backend/earth_explorer/analysis_operations.py#L213), including `units` and `steps` where present. Inventory consumers of the shared window helper and operations with their own planning logic. Preserve current behavior for unconverted operations.
    2. Begin with one shared-window consumer. Deduct fixed prompt, schema, overlap, image and output costs. Split at evidence-preserving boundaries. Recalculate the plan and maximum requests before approval. Keep a stored plan reproducible across Resume and Retry.
    3. Handle [reference extraction](../../src/backend/earth_explorer/extract_metadata.py#L135) separately, preserving overlap and deduplication. Test one entry crossing a window boundary. Keep [heading repair](../../src/backend/earth_explorer/repair_headings.py#L166) as an explained incompatibility if its global outline cannot be divided safely.
    4. For each migrated operation, update its revision, timing basis and tests. Re-run its evidence and output comparisons before moving to the next. Preserve DocLang and Docling responsibilities from §7.

    **Verify** — Compare small and large limits on identical documents. Prove that citations, versions, ordering and deduplication survive splitting, observed calls stay inside the approved count, and an unsplittable unit produces a specific explanation. Make a separate release decision for each migrated operation.

    **Done, 1 January 2027** — `Operation.windows`, `Stage.least_output` and `units_that_fit` in `analysis_jobs.py`: the scan takes the largest windows with which every request of a document fits. Budgets are not passed into `units`; the scan measures the real requests, which also counts prompts, overlap and headers. Migrated, each with a new revision: `extract`, `gather_metrics`, the reading of `summarize`, and the references of `extract_metadata`. Jobs of an earlier revision that did not finish must be asked for again, as with each new revision; finished ones stay readable. Rows, places, references and their order are the same from each size, and calls stay within what was approved (`test_window_fit.py`, `test_extract_metadata.py`). `repair_headings` stays as it is and says why it can not run. All four can be released: with room enough nothing changes. Not measured: how much a real model finds in small windows.

### Phase 9. Run bounded exploratory jobs

- [x] **20. Define one geographic task and its approval contract.** Requires 19.

    1. Specify a pilot such as comparing geographic coverage across two approved regions and publishing one table. Define the objective, permitted input versions, required sources, applicable services, accepted output and failure conditions. Keep this job kind separate from structured document operations.
    2. Register `agent_task` with the existing [job runner](../../src/backend/earth_explorer/jobs.py#L118). Resolve exactly one Geo executor. Define its task-specific instructions, allowed arguments, read scope, destination and permitted writes. Exclude interactive navigation, direct map actions, nested jobs and management of other jobs.
    3. Scan locally and show the planned services, input versions, maximum inferences, retries, tool calls, tokens, elapsed time and output in the existing overview. Freeze the settings that this executor actually uses. Require the usual revision-checked Start.

    **Verify** — An invalid input or prohibited service is rejected. Preparing, refreshing and dry-running make no external investigation requests. One eligible executor needs no model-supplied agent argument.

    **Done, 1 January 2027** — `agent_tasks.py` has one task, `compare_regions`: a subject, 2 to 4 regions, and if there is one a saved table with positions. Only Geo can do it, so no agent is named. Job kind `agent_task`, apart from the document operations. The model chooses tags and conditions; the app copies the rows, so it can not make up a place. The overview gives the services with their addresses, the version of the table, the model and where it runs, and the limits: 16 requests, 24 tools, 24 lookups, 250,000 tokens, 30 minutes. Wrong requests make no job, and nothing goes out before Start, also not from Look again or a dry run (`test_agent_tasks.py`).

- [x] **21a. Execute within the approved scope and limits.** Requires 20.

    1. Use the job-owned event loop, HTTP client and shared model slots. Give each job a private message history, approved instructions, scoped tools and immutable references. Keep the source chat’s transcript and current screen out of the task.
    2. Before every call or read, recheck input versions, resource scope, service availability, destination and remaining per-task limits. Reserve work durably before dispatch. Include repairs and retries in the approved maximum. Observe Stop, deadlines and current revocations between steps.
    3. Enforce the declared output contract and collect evidence for the eventual result. Publish only through the job’s approved completion path. Prevent intermediate work from creating unapproved public assets or moving the UI.

    **Verify** — Exhaust each budget independently. Attempt an off-scope table read, a nested job and a screen change. Disable a service during execution. Inspect actual requests, writes, cancelled calls and interactive model availability.

    **Done, 1 January 2027** — `agent_task_jobs.py` and `agent_task_tools.py`. Each limit ends the work by itself in a test; another table, a nested job, a screen change, another region and an unknown tool do nothing. A service that is turned off stops the job before its next request. The chat answered while a task ran (checked in Electron; the shared slots for models are those of the earlier jobs, with their own tests). Added after the live pilot: a service that does not answer two searches in a row stops the job too.

- [x] **21b. Checkpoint progress and recover after interruptions.** Requires 21a.

    1. Persist attempts, request identity, reservations, validated outputs, completed tool results and the next resumable position using existing job conventions. Use a new migration if required. Keep secrets out of records.
    2. Distinguish a request known to be unsent, a finished result, and work whose outcome is uncertain. Reuse completed results. Reconcile uncertain writes or require review before repeating them. Restore remaining budgets and approved permissions on restart.

    **Verify** — Interrupt before dispatch, after dispatch, after a completed result and during a Stop. Verify Resume and Retry never repeat a known successful effect or grant more work. Confirm that a revoked service stays blocked.

    **Done, 1 January 2027** — Migration 28, `agent_tasks` and `agent_task_events`: everything is written down before it starts, and the conversation is made again from there. Tested: an end before sending, during a request, during a lookup, after an answer, during Stop, and after a power cut; what was answered is not asked again, and what nobody knows the end of stays counted. A service that is off stays blocked after a restart. Migrated on a copy of the real catalogue: 17 of 17 jobs readable, and nothing else changed.

- [x] **22. Publish once and evaluate the pilot.** Requires 21b.

    1. Validate the final rows, coordinates, provenance and expected result type. Publish through the existing asset path with a durable receipt tied to the job. Link the saved version from Jobs and the job session.
    2. Offer a user-activated action to open the table or show it on the globe. Leave the active panel untouched on publication, notification and restore.
    3. Compare the pilot with a scripted geographic search on the same input. Record coverage, provenance, request counts, failure behavior, elapsed time and cost. Decide whether the pilot justifies adding another executor.

    **Verify** — Simulate interruption on each side of publication and receipt storage. Recover exactly one published version and one usable link. Confirm the result is attributable and the active view never moves automatically.

    **Done, 1 January 2027** — One table through the existing path, tied to the item of the job: after a stop on either side of the receipt there is one version and one link. **Open table** and **Show on the globe** in the chat and in Jobs; in Electron the view stayed where it was when the job ended and after a restart. The pilot is compared with the same search by hand in `docs/development.md`: the same 35 places, slower and with more requests. Decision: a second executor for the same task, and no more tasks for now.

Phase 9 can proceed after the first release without waiting for all document window conversions. One Geo executor demonstrates controlled background execution. It leaves automatic choice between agents for phase 10.

### Phase 10. Let chat choose an executor

- [x] **23. Define a task with two genuinely eligible executors.** Requires 22.

    1. Select a shared objective and output contract supported by two distinct execution strategies. One candidate is a location comparison from a saved table. Test General restricted to the approved table and Geo with permitted geographic enrichment. For the overlap case, supply enough coordinates and context for both strategies to be viable. Validate both strategies on the same inputs before exposing the choice.
    2. Register eligibility, default ID, task description, required capabilities, permitted sources, execution settings and meaningful differences for each candidate. Derive the eligible set from caller rights, task requirements, available services and scope. A shared label or additional job kind alone is insufficient.
    3. Specify zero, one and multiple eligible cases. Explain when no strategy fits. Use the sole eligible strategy automatically. For multiple candidates expose brief descriptions that distinguish the work each can do.

    **Verify** — Run both executors directly on a shared fixture. Inspect actual differences in model instructions, allowed tools or acquisition of evidence. Show that disabling a required service removes only the affected choice and cannot broaden scope.

    **Done, 1 January 2027** — `compare_regions` with a saved table: **General** has only that table and no services, **Geo** also searches the map, marks which places are there and adds the others. On the same table they differ in instructions, tools, addresses and rows (`test_agent_choice.py`). Who can do it follows from who asks, the request, `/services` and `/tools`; with a service off only Geo goes, and General gets nothing more. General is the default, so that nothing goes to a map service unless somebody chose that or there is no table.

- [x] **24. Allow chat to select a compatible executor at preparation.** Requires 23.

    1. Expose an optional `agent` and the eligible IDs in the relevant task preparation schema when the choice matters. Give the Jobs form the same choices. Preserve the existing structured schema for operations whose executor remains fixed. Let the existing chat turn make the choice without an extra routing call during scan.
    2. Validate the proposed ID, caller authority, permitted sources and task compatibility against the backend registry. Reject a forged profile, prompt, model or expanded scope. Resolve an omitted choice to the applicable default. Record which decision came from chat, the form or fallback.
    3. Canonicalize explicit and omitted equivalent choices. For a retry with the same origin, request ID and base task, consult the original stored selection before applying a changed default. Treat a deliberately different explicit executor as a distinct intent. Prevent concurrent duplicate preparation.
    4. Freeze the selected executor’s actual profile revision, instructions, grants, input versions, model routes, limits and permitted effects. Present the selection and reason before Start. Recheck approvals, revocations and remaining budget on execution or recovery.

    **Verify** — Test omission, an explicit equivalent, a distinct explicit strategy, concurrent resubmission, changed default, invalid and revoked IDs, a stale overview and Retry. Verify actual execution agrees with the approved selection and the fixed document operations remain unchanged.

    **Done, 1 January 2027** — `agent` in `prepare_agent_task`, only when two can do it, and **Compare regions** in Jobs with the same choice (checked in Electron). Left out and the default named are one job, another agent is its own, 12 at once make 2, and a request finds its first decision after the default changed. The overview says who does it, who chose it, and what the other would do. Document operations are as before.

- [x] **25. Prove automatic delegation end to end.** Requires 24.

    1. Create paired user requests for the shared task. One should favor the coverage of the saved table and one should favor verifying it against geographic sources. Keep both executors eligible for these choice tests. Separately test a hard local-only instruction that removes any executor requiring an external lookup. Include an ambiguous request requiring clarification and a request whose required service is unavailable.
    2. Drive the real chat-to-preparation path with deterministic model fixtures and inspect both offered choices, selected ID, planned actions, approval, actual tools, destinations, published evidence and session record. Repeat after restart and with a changed default.
    3. Run separate live-model trials to evaluate whether the model chooses appropriately without the user naming an agent. Compare task success, wrong selections, unnecessary external calls, cost and time with the single-executor baseline. Document failures before widening availability.

    **Verify** — Two meaningful choices are exercised for the same task. The selected executor changes observed work, no disallowed action succeeds, no job starts before approval, and the recorded decision survives retry. Mark the original automatic agent-selection goal complete only at this point.

    **Done, 1 January 2027** — `DelegationTest`: two questions lead to two agents, other addresses and other rows, each after Start and a restart; also nothing may be looked up, a question back, a service that is off, and a changed default. Live with gpt-oss-20b and Qwen 3.6, on a local copy of the map (`docs/development.md`): right wherever the map was asked for or forbidden; on a question about the table alone gpt-oss chose right only 2 of 5 times, which costs lookups and shows in the overview. It never asked back on an unclear question. Two faults came out of these trials: a saved table that was left out, which the app now refuses, and a broad search that was counted whole, which the result now shows. So no wider choice for now.

## 9. Release checks

Run the [documented suites](../../docs/development.md#tests) with disposable fixtures and local stand-ins. Use a temporary `EARTH_EXPLORER_HOME` for manual Electron trials. Keep live-provider measurements separate and record which models, versions and destinations were actually tested.

```sh
uv run --project src/backend --no-sync python -B -m unittest discover -s tests/backend
node --test tests/frontend/commands.test.js tests/frontend/session-recorder.test.js tests/frontend/session-restore.test.js tests/frontend/conversation-screen.test.js tests/frontend/screen-context.test.js
node --test tests/integration/models.test.js tests/integration/tools.test.js
npm test
```

Start backend coverage in [tool steps](../../tests/backend/test_tool_steps.py), [model facts](../../tests/backend/test_model_facts.py), [jobs](../../tests/backend/test_jobs.py), [analysis jobs](../../tests/backend/test_analysis_jobs.py) and [screen context](../../tests/backend/test_screen_context.py). Extend [job cards](../../tests/frontend/job-card.test.js), [analysis UI](../../tests/frontend/analysis-jobs.test.js), [session restore](../../tests/frontend/session-restore.test.js) and [concurrent conversations](../../tests/frontend/conversation-screen.test.js). Include documentation tests and update [session formats](../../docs/sessions.md).

### First release

| Scenario | Evidence required at step 19 |
| --- | --- |
| Existing installation | With no new files, General completes existing tasks. Old sessions open, previous job approvals retain their meaning and the scheduler still respects `app.yaml` settings. |
| Permissions and hints | For each agent, compare allowed operations, argument schemas and actual dispatch. No fabricated forbidden call reaches a service, write or UI effect. Application hints recommend only permitted actions or an available profile switch. |
| `/agents` | Use each form in §4 in Electron. Check header, panel, help, reset, ambiguity, no-model mode, active selection and new-session default. Inspect the next actual prompt, model and tools. |
| Isolation | Run separate sessions on the same model. Switch mid-answer, edit settings, use Continue and restart. The original question retains its agent and the last independent selection persists. |
| Documents to Geo | Save a georeferenced table with Documents and query it. Switch to Geo and say “Show those on the globe.” Confirm the correct version, no document reread and no raw cross-agent results. Test ambiguous, deleted and forbidden references. |
| Destination change | Change to a remote model. Verify advance notice and the limited history actually forwarded. Test the no-send path. |
| Document integrity | Run picture description, reference extraction and summarization on synthetic documents. Check version history, evidence, citations, proposal approval, maximum calls and absence of web tools or requests. |
| Interrupted responses | Apply every §5 completion case to mock servers. Confirm final status, no pending metadata commit, no rejected call execution, honest reporting of earlier effects and correct restoration. |
| Model limits | Exercise unknown, small, multi-model and smaller runtime contexts with long history, images, structured repairs and usage fallback. Label estimates. Inspect provider request bodies and bounded counts. |
| Navigation | Ask for all collections and running jobs including the 51-job case. Exercise a document picture, changed filters, an unsaved draft, map events, session switch during loading and restore. Record the real outcome without replay. |
| Waiting jobs | Verify submission deduplication, dry run, changed routes, changed effective limits, unrelated agent edits, Start, Stop, restart, Resume and Retry. Compare the approved settings with actual destinations, calls and writes. |
| Quality and cost | For each representative task, capture profile, destination, request sizes, selected tools, actual calls, measured or estimated tokens, task result and elapsed time. Explain regressions against §2. |

### Later releases

| Decision point | Evidence required |
| --- | --- |
| Each operation in 08b | Preserve source evidence, valid citations, approved work counts and compatibility with saved jobs after version changes. |
| Geographic pilot in 22 | Verify all work limits and interruption points, scoped reads, explicit approval, a single durable publication and absence of automatic UI changes. |
| Model-driven choice in 25 | Show two eligible strategies, two observed execution paths, working defaults and rejection of incompatible choices. Separate repeatable fixture evidence from live selection quality. |

## 10. Decisions from Claude’s review

Claude’s review on 1 January 2027 examined baseline `b457341` by reading source. It confirmed the five original issues in §2. The table records how each recommendation is incorporated. The later mock and synthetic checks are described separately in §11.

| Review topic | Decision and reason | Implementation |
| --- | --- | --- |
| Command behavior | Adopt the optional argument, alias, session scope, editor and concurrency rename. Keep an active reply on its original agent and distinguish General from a user-chosen default. | 11a–12b |
| Agents for existing jobs | Derive the specialization from the operation. All ten use their own document stages, so a single-value selector would change no work. Preserve actual requester and route information. | 16–18 |
| Automatic selection | Retain the product goal. A single geographic executor validates the runner. Enable model choice only when two strategies for the same task are available. | 20–25 |
| Document permissions | Add table reads, explicit document export and collection and job proposals. Keep query export and replacement restricted. | 01–04, 09 |
| Shared history | Keep a single transcript. Pass permitted references with final answers so users can continue work across profiles without exposing raw tool data. | 10b, 11a |
| Tool hints | Make application-generated advice conditional wherever it appears. Preserve user text and source material. | 03a, 02b, 03b, 10a |
| Profile format | Three built-ins, inherited defaults, bounded extra instructions and validated overrides. Defer user-defined IDs. | 09, 12b |
| Model preparation | Debounce Ollama warm-up. Use the current request as the source of session prompt evidence. Verify performance empirically. | 11b |
| Context and output | Add configured and runtime limits, optional usage, conservative estimates and an initial margin. Use one calculation for all requests. | 05a–07b |
| Job sizing | Check actual planned stages first. Change window sizes later, one revision at a time. | 08a, 17, 08b |
| Interrupted streams | Handle failed and incomplete requests before any pending effects, including complete-looking JSON with a negative finish reason. | 07a |
| Navigation | Record both request and outcome. Protect drafts and manual movement for panels and existing map tools. | 13–15 |
| Rollout and checks | Fix current issues first, introduce selectable agents before full budgeting and use step 19 for the first release decision. The checklists above incorporate the review’s extra scenarios. | Phases 0–7 |

## 11. Additional findings and regression cases

These observations concern baseline `b457341`. The targeted checks used source inspection, mocks or synthetic data. They are evidence for the proposed tests. The implementation, full regression suite, Electron workflows and live-server measurements remain future work.

### 11.1 A closed connection can still trigger effects

**Observed with mocked model responses.** An unmarked end after partial text reached the metadata-saving path. A complete-looking `clear_map` call followed by EOF emitted the map event and reached the mocked save path. Both `length` and `content_filter` followed by `[DONE]` also reached that path, as did a non-streamed JSON response with `length`. No real user metadata was needed for these checks.

**Why it matters.** [read_chunks](../../src/backend/earth_explorer/models.py#L690) records a finish reason when present but returns on `[DONE]` and can simply run out of lines. The [chat loop](../../src/backend/earth_explorer/models.py#L1088) can then reach dispatch or commit. [main.js](../../src/frontend/main/main.js#L122) marks a normally returned request complete, which affects [restoration](../../src/frontend/renderer/session-restore.js#L7).

**Regression for 07a.** Feed the same payloads through both transport modes. Spy on dispatch, metadata commit, terminal event and restored turn count. Preserve earlier successful effects and never replay them on Continue.

### 11.2 Filtering by message role loses resource identity

**Observed with synthetic messages.** The [tool-less history filter](../../src/backend/earth_explorer/models.py#L1055) removed a tool result containing the only reference to `12345678_v2`. Intermediate assistant text and an app-generated [image notice](../../src/backend/earth_explorer/models.py#L1115) could remain. The renderer currently flattens turns, and old logs have no agent identity.

**Regression for 10b and 11a.** Have Documents create two tables. Put no IDs in its final prose. Associate the last question with exactly one versioned georeferenced result. After `/agents geo` and “Show those on the globe”, inspect the request and [show_markers](../../src/backend/earth_explorer/tools.py#L955) argument for that version. Repeat after restart. Remove the association and require clarification if both are plausible. Delete or restrict one version and verify that no unauthorized data is sent.

### 11.3 Stage ceilings can greatly exceed actual inputs

**Observed with a synthetic outline.** The [heading planner](../../src/backend/earth_explorer/repair_headings.py#L166) skips the global planning request for at most 80 headings. With 81 short headings the constructed planning prompt measured **3,621 characters**. The [stage ceiling](../../src/backend/earth_explorer/repair_headings.py#L276) is **260,000 characters**. These are character counts for one fixture. Token counts and output capacity require separate calculation.

**Regression for 08a.** Compare 80 and 81 short headings with a long outline on the same model. An unused stage contributes nothing. A small request that fits with output and margin must pass. Give an oversized request a stage-specific explanation. In [analysis_calls.py](../../src/backend/earth_explorer/analysis_calls.py#L246) the original size check precedes the addition of previous text and corrective instructions for repair. Construct a repair that crosses the limit and assert the second call is stopped before sending.

### 11.4 Tool references occur beyond the main prompt

**Observed by inspecting definitions.** Seventeen of the 25 original tool descriptions name at least one other registered tool. [identify](../../src/backend/earth_explorer/tools.py#L1954) also recommends `describe_table` or `query_table`, neither of which exists. The registered table reader is `query_tables`. Screen notes and tool results have their own guidance.

**Regression for 02b, 03b and 10a.** Inspect generated descriptions, parameter help, screen notes and application-authored result hints for each default profile and one restricted override. Remove a permission without removing the parent tool. Its guidance must lose the unsupported suggestion. Include a quoted passage naming a tool and verify that it remains intact.

### 11.5 Reusing model selection and warm-up needs care

**Source inspection.** [Model selection](../../src/frontend/renderer/app.js#L915) stops the active answer. [Continue](../../src/frontend/renderer/app.js#L407) submits text through the current chat. A global `lastSystem` in [main.js](../../src/frontend/main/main.js#L60) can carry context from an earlier preparation, while [session-recorder.js](../../src/frontend/main/session-recorder.js#L43) already sees the actual prompt and tool list.

**Regression for 11a–12b.** Switch profiles while an answer is being generated, close and reopen the session, then Continue. Confirm the original agent handles continuation and the newly selected agent handles the next ordinary question. Change instructions without changing the model and inspect the next system record. Measure warm-up performance separately.

### 11.6 Requested navigation and visible navigation can differ

**Source inspection.** [changeMap](../../src/frontend/renderer/app.js#L349) can bring the globe forward after a manual move. [Conversation event handling](../../src/frontend/renderer/conversation.js#L495) has a map fallback. The [recorder](../../src/frontend/main/session-recorder.js#L103) needs explicit handling for a new navigation event.

**Regression for 14a–15.** Start from a document, request Jobs, then open another document before the response arrives. Keep the second document visible, record a deferred outcome and offer Open. Verify that replay opens nothing. Run the same timing case for a delayed map result.

### 11.7 A specialization label cannot demonstrate automatic selection

**Design consequence.** All ten current document operations already control their stages. A future single Geo executor would still offer no choice for a given task. The [current submission identity](../../src/backend/earth_explorer/analysis_jobs.py#L191) also makes it important to normalize equivalent choices before duplicate detection.

**Regression for 23–25.** Prepare a shared task using the default, its equivalent explicit ID and a distinct allowed executor. The first two submissions with the same request identity return one job. The third has its own intent. Change the default and replay the original request. The saved decision still applies. Inspect requests and published evidence to prove the executor actually changed the work.
