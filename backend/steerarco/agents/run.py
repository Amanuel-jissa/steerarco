"""Submit a domain envelope, or run a real LLM agent on a confirmed root."""
import argparse
import json
import os
from pathlib import Path

from .client import GovernedClient, GovernanceError, json_object
from .llm import HTTPModelBridge, OpenAICompatibleAgent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--envelope", type=Path)
    mode.add_argument("--root")
    parser.add_argument("--key", help="Persist and reuse this key when resubmitting the same envelope")
    parser.add_argument("--objective", default="Complete the approved task through its permitted actions.")
    parser.add_argument("--max-rounds", type=int, default=8)
    parser.add_argument("--run-id", help="Stable UUID for tool call idempotency within a persisted transcript")
    args = parser.parse_args()
    token = os.environ["STEERARCO_AGENT_TOKEN"]
    options = {"allow_private_http": os.environ.get("STEERARCO_INTERNAL_HTTP") == "1"}
    client = GovernedClient(os.environ["STEERARCO_API_URL"], token, **options)
    try:
        if args.envelope:
            if not args.key:
                parser.error("--envelope requires --key for durable duplicate identity")
            result = client.propose_task(json_object(args.envelope.read_bytes()), key=args.key)
        else:
            bridge = HTTPModelBridge(os.environ["STEERARCO_MODEL_BRIDGE_URL"], token, args.root, **options)
            agent = OpenAICompatibleAgent(client, bridge, args.root, max_rounds=args.max_rounds, run_id=args.run_id)
            result = agent.run(args.objective)
    except GovernanceError as exc:
        result = {"status": "UNCERTAIN" if "UNCERTAIN" in exc.code else "BLOCKED",
                  "reason_code": exc.code, "root_id": args.root}
    # Bounded stdout is the only output path; the isolated profile captures it.
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
