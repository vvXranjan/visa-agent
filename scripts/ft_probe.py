"""Show exactly what the base and the fine-tuned model write for one passport photo.

    python scripts/ft_probe.py                 # base and tuned, one benchmark-style photo
    python scripts/ft_probe.py --train-image   # a photo the model trained on (memorised or not?)
    python scripts/ft_probe.py --valid 4 --adapter finetune/adapters-v2
                                               # tuned only, on 4 held-out validation photos: a quick
                                               # check after each training session

Prints each raw answer, whether it ended by itself or ran into the token limit, and whether the
product's verifier accepts it. Uses the same chat formatting as training (mlx_vlm.apply_chat_template).
"""
from __future__ import annotations

import argparse
import gc
import glob
import json
import random
import tempfile
from datetime import date

from visa_agent import vision_bench
from visa_agent.llm.openai_compat import parse_json
from visa_agent.llm.vision import PROMPTS, SYSTEM, verify_passport

BASE = "mlx-community/gemma-3-4b-it-4bit"


def run(adapter, image_path, max_tokens):
    import mlx.core as mx
    from mlx_vlm import apply_chat_template, generate, load
    model, processor = load(BASE, adapter_path=adapter)
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": PROMPTS["passport"]}]
    prompt = apply_chat_template(processor, model.config, msgs, num_images=1)
    out = generate(model, processor, prompt, [image_path], max_tokens=max_tokens, temperature=0.0)
    text = getattr(out, "text", str(out))
    n = getattr(out, "generation_tokens", None)
    del model, processor
    gc.collect()
    mx.clear_cache()
    return prompt, text, n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train-image", action="store_true")
    ap.add_argument("--adapter", default="finetune/adapters")
    ap.add_argument("--max-tokens", type=int, default=400)
    ap.add_argument("--valid", type=int, default=0, help="check the tuned model on N validation photos")
    a = ap.parse_args()
    if a.valid:
        return check_valid(a)
    today = date.today()
    if a.train_image:
        path = sorted(glob.glob("finetune/data/images/train-*-page-clean*.png"))[0]
        truth = None
    else:
        p = vision_bench.make_pages(1, today, seed=7)[0]
        img = vision_bench.degrade(p.clean_png, "clean", random.Random(1))
        f = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        f.write(img)
        f.close()
        path, truth = f.name, p
    print("Image:", path)
    if truth:
        print("Truth:", truth.line2)
    for label, adapter in (("BASE", None), ("TUNED", a.adapter)):
        prompt, text, n = run(adapter, path, a.max_tokens)
        if label == "BASE":
            print("\nPrompt ends with:", repr(prompt[-120:]))
        print(f"\n===== {label}: {n} tokens{' (hit the limit)' if n and n >= a.max_tokens else ''} =====")
        print(text[:1500])
        out = parse_json(text) or {}
        v = verify_passport(out, today=today) if out else {"verified": False, "problems": ["no JSON found"]}
        print("-> verifier:", "ACCEPTED" if v["verified"] else f"refused: {v['problems'][:3]}")


def check_valid(a):
    """Tuned model on held-out validation photos (whole pages only): does it stop by itself, and
    does the verifier accept what it writes?"""
    import mlx.core as mx
    from mlx_vlm import apply_chat_template, generate, load
    rows = [json.loads(x) for x in open("finetune/data/valid.jsonl")]
    rows = [r for r in rows if r["messages"][1]["content"] == PROMPTS["passport"]
            and json.loads(r["messages"][2]["content"]).get("is_passport")][: a.valid]
    model, processor = load(BASE, adapter_path=a.adapter)
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": PROMPTS["passport"]}]
    prompt = apply_chat_template(processor, model.config, msgs, num_images=1)
    stopped = verified = right = 0
    for r in rows:
        truth = json.loads(r["messages"][2]["content"])
        out = generate(model, processor, prompt, r["images"], max_tokens=a.max_tokens, temperature=0.0)
        text = getattr(out, "text", str(out))
        n = getattr(out, "generation_tokens", 0) or 0
        stopped += n < a.max_tokens
        parsed = parse_json(text) or {}
        v = verify_passport(parsed, today=date.today()) if parsed else {"verified": False, "problems": ["no JSON"]}
        ok = v["verified"] and parsed.get("passport_number") == truth["passport_number"]
        verified += v["verified"]
        right += ok
        print(f"{r['images'][0].rsplit('/', 1)[-1]:<34} {n:>3} tokens  "
              f"{'ACCEPTED' if v['verified'] else 'refused'}{' (right)' if ok else ''}  {text[:90]!r}")
    print(f"\nStopped by itself: {stopped}/{len(rows)}.  Accepted: {verified}/{len(rows)}.  Right: {right}/{len(rows)}.")
    print("Healthy = stops by itself on every photo. If not, stop training and tell me.")
    mx.clear_cache()


if __name__ == "__main__":
    main()
