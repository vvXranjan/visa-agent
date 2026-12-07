"""The benchmark's own plumbing: images degrade, scoring is right, and a reader that lies is caught."""
import random
from datetime import date

import pytest

from visa_agent import vision_bench as vb
from visa_agent.collection.passport import deskew

T = date(2026, 12, 8)


def test_every_condition_makes_an_image():
    p = vb.make_pages(1, T)[0]
    rng = random.Random(1)
    for c in vb.CONDITIONS:
        out = vb.degrade(p.clean_png, c, rng)
        assert out[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xdb") and len(out) > 1000, c


def test_scoring_counts_a_wrong_acceptance():
    pages = vb.make_pages(3, T)

    def truthful(img, today):           # always the first page's data
        p = pages[0]
        return vb.Reading(True, p.number, p.dob, p.expiry)

    res = vb.run({"liar": truthful, "shy": lambda img, today: vb.Reading(False)}, n=3, today=T, conditions=["clean"])
    assert (res["liar"]["clean"].correct, res["liar"]["clean"].wrong) == (1, 2)
    assert res["shy"]["clean"].refused == 3
    md = vb.report(res, 3)
    assert "| liar | 1 **(2)** |" in md


def test_deskew_straightens_a_turned_page():
    import io
    from PIL import Image
    p = vb.make_pages(1, T)[0]
    img = Image.open(io.BytesIO(p.clean_png)).convert("RGB")
    turned = img.rotate(5, expand=True, fillcolor=(118, 104, 92))
    assert deskew(turned).size != turned.size          # it did rotate back
    assert deskew(img).size == img.size                 # a straight page is left alone


def test_ocr_reads_tilted_pages():
    if not vb.ocr_engine():
        pytest.skip("no OCR engine installed")
    res = vb.run({"product": vb.pipeline_reader(None)}, n=3, today=T, conditions=["clean", "tilt"])
    for c in ("clean", "tilt"):
        assert res["product"][c].wrong == 0
    assert res["product"]["tilt"].correct >= 2


def test_model_spec():
    assert vb.parse_model_spec("gemma3:4b") == ("gemma3:4b", "gemma3:4b", None)
    assert vb.parse_model_spec("tuned=mlx-community/gemma-3-4b-it-4bit@http://127.0.0.1:8091/v1") == (
        "tuned", "mlx-community/gemma-3-4b-it-4bit", "http://127.0.0.1:8091/v1")


def test_finetune_data_is_in_the_trainer_format(tmp_path):
    import json
    from visa_agent import finetune_data
    from visa_agent.llm.vision import PROMPTS, verify_passport
    counts = finetune_data.build(tmp_path, n_train=12, n_valid=3, today=T)
    assert counts == {"train": 12, "valid": 3}
    rows = [json.loads(x) for x in (tmp_path / "train.jsonl").read_text().splitlines()]
    for r in rows:
        assert [m["role"] for m in r["messages"]] == ["system", "user", "assistant"]
        assert (tmp_path / "images").exists() and r["images"][0].startswith("/")
        ans = json.loads(r["messages"][2]["content"])
        # Every passport answer is one the product's own verifier accepts: we never train on a wrong strip.
        if r["messages"][1]["content"] == PROMPTS["passport"] and ans["is_passport"]:
            assert verify_passport(ans, today=T)["verified"]
    # Training pages never repeat the benchmark's pages.
    bench = {p.number for p in vb.make_pages(20, T, seed=7)} | {p.number for p in vb.make_pages(20, T, seed=11)}
    train = {json.loads(r["messages"][2]["content"]).get("passport_number") for r in rows}
    assert not bench & train
