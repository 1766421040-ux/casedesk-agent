"""Optional CPU-only cross-check of prompt hashes and token counts using the local tokenizer."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def render(model):
    # Run in the tokenizer environment. No MLX or generation is needed.
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model, local_files_only=True, trust_remote_code=False)
    examples = json.load(sys.stdin)
    if not examples:
        raise ValueError("Expected at least one real prompt")
    for sample in examples:
        request = sample["request"]
        prompt = tokenizer.apply_chat_template(
            request["messages"], tools=request["tools"], tokenize=False,
            add_generation_prompt=True, enable_thinking=request["generation"]["enable_thinking"],
        )
        tokens = tokenizer.encode(prompt, add_special_tokens=False)
        if (hashlib.sha256(prompt.encode()).hexdigest() != sample["sha256"]
                or len(tokens) != sample["inputTokens"]):
            raise ValueError(f"Rendered prompt differs at {sample['where']}")
    print(f"Checked {len(examples)} prompt hashes and input token counts.")


def collect(folder, splits=("dev", "test")):
    from .run import PROTOCOL, schedule, strict_json, summarize
    from .trial import execute, fingerprint, require

    samples = []
    for split in splits:
        path = folder / f"{split}.jsonl"
        rows = [strict_json(line) for line in path.read_text(encoding="utf-8").splitlines()]
        summarize(split, rows)
        for (case, arm), row in zip(schedule(split), rows, strict=True):
            if arm == "demo":
                continue
            turns = iter(row["turns"])

            def infer(request):
                turn = next(turns, None)
                require(turn is not None and turn["inputSha256"] == fingerprint(request),
                        "The recorded turn and live request differ")
                samples.append({"where": f"{case['id']}/{arm}", "request": request,
                                "sha256": turn["promptSha256"], "inputTokens": turn["inputTokens"]})
                return {k: v for k, v in turn.items() if k not in {"inputSha256", "contextSha256"}}

            actual = execute(case, arm, PROTOCOL["generation"], infer)
            require(next(turns, None) is None and fingerprint(actual) == fingerprint(row),
                    "The replayed row differs")
    return samples


def main():
    from .run import PUBLISHED

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--folder", type=Path, default=PUBLISHED)
    args = parser.parse_args()
    model = args.model.resolve(strict=True)
    examples = collect(args.folder)
    with tempfile.TemporaryDirectory(prefix="casedesk-tokenizer-") as home:
        subprocess.run([str(args.python.absolute()), "-B", __file__, str(model)],
                       text=True, input=json.dumps(examples), check=True,
                       env={"HOME": home, "TMPDIR": home, "HF_HOME": home, "HF_HUB_OFFLINE": "1",
                            "HF_HUB_DISABLE_TELEMETRY": "1", "TOKENIZERS_PARALLELISM": "false",
                            "PYTHONUTF8": "1", "PATH": "/usr/bin:/bin"})


if __name__ == "__main__":
    if __package__:
        main()
    else:
        render(Path(sys.argv[1]).resolve(strict=True))
