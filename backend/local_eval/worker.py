"""Isolated MLX subprocess. One model, one JSON record per request, no sockets."""
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import sys
import time


def send(data):
    print(json.dumps(data, ensure_ascii=False, allow_nan=False), flush=True)


def main():
    # The parent sets HF_HUB_OFFLINE and only passes an existing local path.
    directory = Path(sys.argv[1]).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("Expected local MLX model directory")
    import mlx.core as mx
    from mlx_lm import load, stream_generate
    from mlx_lm.sample_utils import make_sampler

    model, tokenizer = load(str(directory), tokenizer_config={"local_files_only": True})
    send({"packages": {name: version(name) for name in
                       ("mlx", "mlx-lm", "transformers", "tokenizers", "jinja2")}})
    for line in sys.stdin:
        params = json.loads(line)
        gen = params["generation"]
        mx.random.seed(gen["seed"])
        prompt = tokenizer.apply_chat_template(
            params["messages"], tools=params["tools"], tokenize=False,
            add_generation_prompt=True, enable_thinking=gen["enable_thinking"],
        )
        if not prompt.endswith("<think>\n\n</think>\n\n"):
            raise ValueError("Expected Qwen3 non-thinking template")
        tokens = tokenizer.encode(prompt, add_special_tokens=False)
        start = time.monotonic()
        output = []
        for result in stream_generate(
            model, tokenizer, prompt=tokens, max_tokens=gen["max_tokens"],
            sampler=make_sampler(temp=gen["temperature"]),
        ):
            output.append(result.text)
        send({"raw": "".join(output), "finish": result.finish_reason,
              "promptSha256": hashlib.sha256(prompt.encode()).hexdigest(),
              "inputTokens": result.prompt_tokens, "outputTokens": result.generation_tokens,
              "inferenceMs": round(1000 * (time.monotonic() - start))})


if __name__ == "__main__":
    main()
