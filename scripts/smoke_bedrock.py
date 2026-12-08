"""Run THIS FIRST on your machine. It checks, in order: AWS credentials, the Nova model id, tool-calling, Langfuse.

    python scripts/smoke_bedrock.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novaops import config, llm, tracing  # noqa: E402


def main() -> None:
    print(f"region={config.AWS_REGION} model={config.MODEL_ID}")
    try:
        r = llm.converse(name="smoke", system="Reply with one short word.", messages=[{"role": "user", "content": [{"text": "ping"}]}], max_tokens=20)
        print("1. text call OK:", r.text.strip()[:40])
    except Exception as e:  # noqa: BLE001
        print("1. FAILED:", type(e).__name__, e)
        print("   -> list available ids:  aws bedrock list-inference-profiles --region", config.AWS_REGION,
              '--query "inferenceProfileSummaries[].inferenceProfileId"')
        print("   -> then:  export NOVAOPS_MODEL_ID=<id containing 'nova'>   and make sure model access is enabled in the console")
        raise SystemExit(1)
    schema = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
    spec = [{"toolSpec": {"name": "answer", "description": "Submit the answer.", "inputSchema": {"json": schema}}}]
    r = llm.converse(name="smoke.tool", system="Always answer by calling the tool.", tools=spec, tool_choice={"tool": {"name": "answer"}},
                     messages=[{"role": "user", "content": [{"text": "Capital of France?"}]}], max_tokens=80)
    print("2. forced tool call:", "OK" if r.tool_uses else "NO TOOL CALL (agent would fall back to JSON-in-text)", [t.input for t in r.tool_uses])
    if tracing.enabled():
        with tracing.trace("smoke", caller_id="E001", caller_group="UG_REGULAR", workflow="maya", thread_id="smoke", request_id="smoke", input="ping") as th:
            pass
        tracing.flush()
        print("3. Langfuse OK, trace id:", getattr(th, "trace_id", None))
    else:
        print("3. Langfuse NOT configured (set LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST)")


if __name__ == "__main__":
    main()
