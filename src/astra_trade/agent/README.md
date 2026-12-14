# Agent Module

Agent is the AI decision core for AstraTrade AI. It observes market data, calls tools, and returns structured trade decisions. The core principle is that AI only makes decisions; it does not execute trades directly. Write operations are delegated to the Trading Worker.

## Module Structure

```
agent/
|-- main.py                        # CLI entrypoint
|
|-- contracts/                     # Decision contracts
|   |-- decision.py                # AgentDecision / AgentAction / MarketAnalysis
|   |-- context.py                 # AgentContext
|
|-- config/                        # Configuration DTOs
|   |-- agent.py                   # AgentRuntimeConfig / AgentTradeMode
|   |-- models.py                  # AIProviderConfig / AIModelConfig / AITaskBindingConfig
|
|-- llm/                           # LLM communication layer
|   |-- client.py                  # LlmClient protocol
|   |-- model_response.py          # ModelResponse DTO
|   |-- errors.py                  # LLM exception hierarchy
|   |-- http_errors.py             # HTTP error detail parsing
|   |-- openai_client.py           # OpenAIClient implementation of LlmClient
|   |-- factory.py                 # create_llm_client
|   |-- router.py                  # LlmRouter / TaskRoute
|
|-- prompts/                       # Prompt templates
|   |-- system.py                  # SYSTEM_PROMPT / REVERSE_PROBE_PROMPT / context_prompt
|
|-- tools/                         # Tool system
|   |-- backend.py                 # ToolBackend protocol / ToolError
|   |-- definition.py              # ToolDefinition / ToolHandler
|   |-- registry.py                # ToolRegistry
|   |-- builder.py                 # build_tool_registry
|   |-- remote.py                  # RemoteToolBackend implementation of ToolBackend
|   |-- server.py                  # MCP-style tool HTTP entrypoints
|
|-- workflow/                      # Workflow engine
|   |-- runner.py                  # WorkflowRunner protocol
|   |-- result.py                  # WorkflowResult
|   |-- invocation.py              # ToolInvocation
|   |-- error.py                   # WorkflowError
|   |-- helpers.py                 # JSON repair and strategy id/symbol helpers
|   |-- json_parser.py             # parse_json_object / parse_json_objects
|   |-- metadata.py                # collect_workflow_metadata
|   |-- agent_workflow.py          # AgentWorkflow linear implementation of WorkflowRunner
|   |-- langgraph_workflow.py      # LangGraphAgentWorkflow implementation of WorkflowRunner
|
|-- runtime/                       # Runtime orchestration
    |-- agent_runtime.py           # AgentRuntime
    |-- server.py                  # FastAPI app + uvicorn entrypoint
    |-- app.py                     # compatibility re-export
    |-- limits.py                  # risk/limit helpers
    |-- service/
        |-- __init__.py            # AgentService / AgentRunResult re-exports
        |-- result.py              # AgentRunResult / private _ModelUsage
        |-- context_builder.py     # build_context mixin
        |-- decision_executor.py   # decision execution / risk mixin
        |-- reverse_probe.py       # reverse probe mixin
        |-- agent_service.py       # AgentService orchestration
```

## Layering

```
+------------------------------------------------------------------+
| Runtime layer (runtime/)                                          |
|   AgentRuntime -> AgentService -> risk/limit checks               |
+------------------------------------------------------------------+
| Workflow layer (workflow/)                                        |
|   WorkflowRunner protocol + AgentWorkflow + LangGraphAgentWorkflow |
+------------------------------------------------------------------+
| Adapter layer (llm/ + tools/ + prompts/)                         |
|   LLM calling + tool registry + prompt assembly                  |
+------------------------------------------------------------------+
| Contract layer (contracts/ + config/)                            |
|   decision schema + agent context + config DTOs                  |
+------------------------------------------------------------------+
```

## Execution Flow

One complete decision cycle:

1. Build observation context in `AgentService.build_context()` by reading market data, account info, positions, strategies, and risk config from the Worker.
2. Run workflow through `WorkflowRunner.run()`:
   - assemble system prompt + tool specs + serialized `AgentContext`
   - call LLM
   - execute read-only tools when requested, up to `max_tool_calls`
   - validate final output into `AgentDecision`
3. Execute the decision in `AgentService._execute_decision()`:
   - validate mode and symbol
   - run amount/grid/risk checks
   - delegate write operations to the Worker
   - optionally run reverse probe after a close

## Safety Boundaries

- `AgentDecision` uses strict Pydantic validation. Illegal or missing fields are rejected.
- LLM can only call read-only tools inside the workflow loop. Write tools can only be reached through final decision execution.
- Risk is double checked: agent-side limits plus Worker-side `check_strategy_risk`.
- Agent never connects directly to SQLite trading tables, exchange APIs, or raw credentials. It uses `RemoteToolBackend` HTTP calls to the Worker.
- Stop-loss protection remains tight. The prompt schema prevents AI from relaxing or removing enforced stop-loss settings.

## Key Patterns

- **Zero placeholders**: LLM optional fields default to `0`; placeholders are dropped before Pydantic validation.
- **JSON truncation repair**: if `finish_reason=length` is detected, `max_tokens` is raised and the model is asked to retry.
- **Empty reasoning repair**: empty content from reasoning-focused models triggers a one-time token bump.
- **Model routing**: market analysis, tool calls, and strategy decision tasks can bind to different model routes.
- **LangGraph fallback**: if LangGraph is installed, `LangGraphAgentWorkflow` uses a StateGraph wrapper; otherwise it falls back to linear `AgentWorkflow`.
