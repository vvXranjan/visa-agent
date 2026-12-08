"""Command line: visa-agent discover examples/trip-europe.json"""
from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from .discovery.engine import DiscoveryEngine
from .models import TripRequest
from .rules_brain.loader import RulesBrain


def _print_result(result) -> None:
    print(f"\nVerdict: {result.verdict.value.upper()}")
    for a in result.authorisations:
        print(f"\n== {a.destination}: {a.option_name}  (apply to {a.apply_to})")
        print(f"   Channel: {a.channel}")
        for f in a.fees:
            amount = f"{f.amount:g} {f.currency}" if f.amount is not None else "amount to confirm"
            print(f"   Fee: {f.label}: {amount}" + (f"  ({f.note})" if f.note else ""))
        t = a.timeline
        if t.earliest_submit or t.latest_submit:
            print(f"   Submit window: {t.earliest_submit or '-'} to {t.latest_submit or '-'}")
        if t.planned_submit:
            print(f"   Plan to submit around {t.planned_submit}")
        print(f"   Decision expected by {t.est_decision_by} (worst case {t.est_decision_worst})")
        print(f"   Rules: {a.rule_version} [{a.rule_status.value}]")
        print("   Checklist:")
        for d in a.checklist:
            print(f"     - {d.label}")
        for n in a.notes:
            print(f"   Note: {n}")
    if result.flags:
        print("\nFlags:")
        for f in result.flags:
            print(f"  [{f.severity.value}] {f.message}")
    if result.unsupported:
        print(f"\nNo rules yet for: {', '.join(result.unsupported)}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="visa-agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover", help="run Discovery on a trip JSON file")
    d.add_argument("trip", type=Path)
    d.add_argument("--json", action="store_true", help="print raw JSON")
    sub.add_parser("rules", help="list loaded corridors")
    sub.add_parser("chat", help="try the Discovery chat in the terminal")
    sub.add_parser("watch-rules", help="check every official source page for changes")
    tk = sub.add_parser("tick", help="send due reminders (run hourly or daily)")
    tk.add_argument("--today", help="pretend today is this date (YYYY-MM-DD), for testing")
    pg = sub.add_parser("purge", help="delete data of closed cases older than N days (DPDP)")
    ra = sub.add_parser("rules-agent", help="propose rule edits from changed official pages (an expert approves)")
    ra.add_argument("--corridor", help="rule id, e.g. in-gb (with --old/--new)")
    ra.add_argument("--old", help="file with the old page text")
    ra.add_argument("--new", help="file with the new page text")
    ra.add_argument("--url", default="", help="the page's URL (with --old/--new)")
    ra.add_argument("--pr", action="store_true", help="open a GitHub pull request (needs GITHUB_TOKEN, GITHUB_REPO)")
    ra.add_argument("--no-model", action="store_true", help="use the rule-based baseline even if a model is set up")
    ev = sub.add_parser("eval", help="score the agent on golden trips and synthetic documents; writes evals/REPORT.md")
    ev.add_argument("--min-score", type=float, default=0.0, help="exit 1 if any safety suite scores below this (0-100)")
    ev.add_argument("--rules-model", action="store_true",
                    help="also score the rules agent with the model in VISA_AGENT_LLM_URL/MODEL (slow on a laptop)")
    pg.add_argument("--days", type=int, default=30)
    vb = sub.add_parser("vision-bench", help="read synthetic passport photos (blur, tilt, glare, dim, phone) with OCR "
                        "and vision models; writes evals/VISION_BENCH.md")
    vb.add_argument("--models", default="", help="comma-separated vision models on VISA_AGENT_VISION_URL, e.g. gemma3:4b")
    vb.add_argument("-n", type=int, default=10, help="pages per condition (default 10)")
    vb.add_argument("--conditions", default="", help="comma-separated subset of: " + ", ".join(
        ["clean", "blur", "tilt", "glare", "low_light", "phone"]))
    vb.add_argument("--save-images", default="", help="folder to save one example image per condition")
    vb.add_argument("--models-only", action="store_true", help="skip the OCR rows")
    vb.add_argument("--out", default="evals/VISION_BENCH.md")
    fd = sub.add_parser("finetune-data", help="write synthetic passport photos + answers for fine-tuning (mlx_vlm.train format)")
    fd.add_argument("--out", default="finetune/data")
    fd.add_argument("--train", type=int, default=800)
    fd.add_argument("--valid", type=int, default=80)
    args = p.parse_args(argv)

    brain = RulesBrain.load()
    if args.cmd == "rules":
        for c in brain.corridors():
            print(f"{c.id:15} v{c.version}  {c.destination:9} {c.status.value:9} options={[o.id for o in c.options]}")
        return 0

    if args.cmd == "watch-rules":
        from .rules_brain import watcher
        report = watcher.run(brain)
        marks = {"same": "  same   ", "new": "  NEW    ", "changed": "! CHANGED", "error": "x ERROR  "}
        for r in report:
            print(f"{marks[r['status']]}  {r['url']}")
            print(f"           used by {', '.join(r['corridors'])}" + (f"  ({r['error']})" if r.get("error") else ""))
        changed = [r for r in report if r["status"] == "changed"]
        print(f"\n{len(report)} pages checked, {len(changed)} changed, "
              f"{sum(r['status'] == 'error' for r in report)} could not be reached.")
        if changed:
            print("A visa expert must read the changed pages and update the rules (new version, status: draft).")
        return 1 if changed else 0

    if args.cmd == "tick":
        from datetime import date as _date
        from .channels import whatsapp
        from .conversation.flow import DiscoveryChat
        from .journey import reminders
        today = _date.fromisoformat(args.today) if args.today else None
        n = reminders.run(DiscoveryChat(brain), today=today, send=whatsapp.send_text)
        print(f"Sent {n} reminder(s).")
        return 0

    if args.cmd == "rules-agent":
        from pathlib import Path as _P
        from .llm.openai_compat import TextModel
        from .rules_brain import agent, watcher
        from .rules_brain.loader import default_rules_dir
        model = None if args.no_model else TextModel.from_env()
        rules_dir = default_rules_dir()
        cases = _P.cwd() / "evals" / "discovery_cases.yaml"
        print(f"Proposals by: {model.name if model else 'rule-based baseline'}")
        if args.old and args.new:
            if not args.corridor:
                print("--corridor is needed with --old/--new")
                return 2
            missing = [p for p in (args.old, args.new) if not _P(p).is_file()]
            if missing:
                print(f"File not found: {', '.join(missing)}. Try the example: "
                      "--old examples/rules-agent/uk-old.txt --new examples/rules-agent/uk-new.txt")
                return 2
            recs = agent.handle_change(args.url or "local file", _P(args.old).read_text(), _P(args.new).read_text(),
                                       [args.corridor], rules_dir=rules_dir, model=model, open_pull_request=args.pr,
                                       cases_path=cases)
        else:
            recs = []
            watcher.run(brain, on_change=lambda url, old, new, cs: recs.extend(agent.handle_change(
                url, old, new, cs, rules_dir=rules_dir, model=model, open_pull_request=args.pr, cases_path=cases)))
        for r in recs:
            print(f"\n{r['corridor_id']} <- {r['source_url']}: {r['status']}")
            for s in r["summary"]:
                print(f"  + {s}")
            for e in r["edits"]:
                if not e["ok"]:
                    print(f"  - dropped {e['op']}: {'; '.join(e['rejected_because'])}")
            for f in r["eval_failures"]:
                print(f"  ! golden trip {f['case']}: {f['detail']}")
            if r.get("pr_url"):
                print(f"  Pull request: {r['pr_url']}")
            elif r.get("new_yaml"):
                out = _P.cwd() / "evals" / f"proposal-{r['corridor_id']}-v{r['new_version']}.yaml"
                out.write_text(r["new_yaml"])
                print(f"  Proposed rule file: {out}")
        if not recs:
            print("No changed pages (or nothing that touches a rule).")
        return 0

    if args.cmd == "eval":
        from pathlib import Path as _P
        from . import evals
        root = _P.cwd()
        from .llm.openai_compat import TextModel
        tm = TextModel.from_env() if args.rules_model else None
        if args.rules_model and tm is None:
            print("--rules-model needs VISA_AGENT_LLM_URL and VISA_AGENT_LLM_MODEL (or the vision ones)")
            return 2
        suites = evals.run_all(brain, root, text_model=tm)
        (root / "evals").mkdir(exist_ok=True)
        (root / "evals" / "REPORT.md").write_text(evals.report(suites))
        (root / "evals" / "results.json").write_text(evals.to_json(suites))
        vis = next((s for s in suites if s.name == "vision" and s.raw), None)
        if vis:
            import json as _json
            (root / "evals" / "vision_samples.json").write_text(_json.dumps(vis.raw, indent=2, default=str))
        for s in suites:
            score = f"{100 * s.passed / s.total:5.1f}%" if s.total else "  n/a "
            print(f"{s.name:12} {s.passed:4}/{s.total:<4} {score}  {s.note[:70]}")
        print("Report: evals/REPORT.md")
        safety = [s for s in suites if s.name in ("discovery", "documents", "language") and s.total]
        # The rules agent may miss changes (an expert still reads the page), but must never make a wrong edit.
        wrong_edits = [c for s in suites if s.name.startswith("rules-agent") for c, ok, _ in s.checks
                       if c.endswith("-nothing-else") and not ok]
        if args.min_score and wrong_edits:
            print("Rules agent made wrong edits:", ", ".join(wrong_edits))
            return 1
        return 1 if any(100 * s.passed / s.total < args.min_score for s in safety) else 0

    if args.cmd == "finetune-data":
        from pathlib import Path as _P
        from . import finetune_data
        counts = finetune_data.build(_P(args.out), n_train=args.train, n_valid=args.valid)
        print(f"Wrote {counts['train']} training and {counts['valid']} validation examples to {args.out}/")
        return 0

    if args.cmd == "vision-bench":
        import json as _json
        import os as _os
        from pathlib import Path as _P
        from . import vision_bench as vbm
        readers = {}
        engine = vbm.ocr_engine()
        if engine and not args.models_only:
            readers[f"{engine} (page)"] = vbm.read_ocr_page
            readers["product, OCR only"] = vbm.pipeline_reader(None)
        models = [vbm.parse_model_spec(m.strip()) for m in args.models.split(",") if m.strip()]
        if any(url is None for _, _, url in models) and not _os.environ.get("VISA_AGENT_VISION_URL"):
            print("--models needs VISA_AGENT_VISION_URL (e.g. http://localhost:11434/v1) or name@url for each model")
            return 2
        for label, m, url in models:
            readers[f"model: {label}"] = vbm.model_reader(m, url)
            if engine and not args.models_only:
                readers[f"product, OCR + {label}"] = vbm.pipeline_reader(m, url)
        if not readers:
            print("Nothing to run: install tesseract (brew install tesseract; pip install pytesseract) or pass --models")
            return 2
        conds = [c.strip() for c in args.conditions.split(",") if c.strip()] or None
        res = vbm.run(readers, n=args.n, conditions=conds, progress=print, save_images=args.save_images or None)
        served = ", ".join(f"{label} at {url or _os.environ.get('VISA_AGENT_VISION_URL')}" for label, _, url in models)
        note = "OCR engine: " + (engine or "none") + ". Models: " + (served or "none") + "."
        out = _P(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(vbm.report(res, args.n, note))
        out.with_suffix(".json").write_text(_json.dumps(vbm.to_json(res), indent=2, default=str))
        print("\n" + vbm.report(res, args.n, note))
        print(f"Written: {out} and {out.with_suffix('.json')}")
        return 1 if any(c.wrong for row in res.values() for c in row.values()) else 0

    if args.cmd == "purge":
        from .journey.retention import purge
        n = purge(days=args.days)
        print(f"Deleted {n} closed case(s) older than {args.days} days.")
        return 0

    if args.cmd == "chat":
        from .conversation.flow import DiscoveryChat
        bot = DiscoveryChat(brain)
        print("Visa assistant (type 'quit' to exit, 'hindi' for Hindi, '/upload <file> [doc_id]' to send a document)\n")
        for r in bot.handle("terminal", "hello"):
            print(f"Bot: {r}\n")
        while True:
            try:
                text = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if text.lower() in ("quit", "exit"):
                return 0
            if not text:
                continue
            if text.startswith("/upload"):
                try:
                    parts = shlex.split(text)
                except ValueError:                          # an unclosed quote
                    parts = []
                if len(parts) < 2:
                    print("\nUsage: /upload <path> [doc_id]\n")
                    continue
                path = Path(parts[1]).expanduser()
                if not path.exists():
                    print(f"\nFile not found: {path}\n")
                    continue
                replies = bot.handle_file("terminal", path.name, path.read_bytes(), parts[2] if len(parts) > 2 else None)
            else:
                replies = bot.handle("terminal", text)
            for r in replies:
                print(f"\nBot: {r}")
            print()

    from pydantic import ValidationError
    try:
        req = TripRequest.model_validate(json.loads(args.trip.read_text()))
    except FileNotFoundError:
        print(f"File not found: {args.trip}. Try: visa-agent discover examples/trip-europe.json", file=sys.stderr)
        return 2
    except (ValueError, ValidationError) as e:             # bad JSON, or a trip that doesn't make sense
        print(f"{args.trip} is not a valid trip:\n{e}", file=sys.stderr)
        return 2
    result = DiscoveryEngine(brain).run(req)
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        _print_result(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
