"""M7 evaluation commands.

python -m app.evaluation freeze split-manifest-vN.toml   lock a NEW manifest; prints the
                                                         snapshot entry for review
python -m app.evaluation check [--base REF | --ci-base] [--git-history]
                                                         deterministic CI smoke check
python -m app.evaluation build-pilot         regenerate the pilot datasets
python -m app.evaluation build-corpus-v3     regenerate the v3 fresh corpus (deterministic)
python -m app.evaluation overlap             fresh-vs-dev and cross-family overlap report
python -m app.evaluation build-checker-batch silver checker pairs from the train split
python -m app.evaluation checker-baselines --scorer {deberta,qwen-judge,predictions} [--out F]
python -m app.evaluation checker-baselines --synthetic-selftest
python -m app.evaluation report [--json]     dataset counts and label status
python -m app.evaluation labels export --annotator ID [--out-dir DIR]
python -m app.evaluation labels import --sheet A.csv --key A.key.json --sheet B.csv --key B.key.json
python -m app.evaluation labels status
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.config import Settings
from app.evaluation import checker_baselines as cb
from app.evaluation import checker_pairs, corpus_v3, freeze, labels, overlap
from app.evaluation import manifest as mf
from app.evaluation.checks import counts_report, format_report, run_checks
from app.evaluation.pilot import write_pilot
from app.evaluation.sources import M7
from app.reporting.model_client import build_model_client


def cmd_freeze(args: argparse.Namespace) -> int:
    """Write the lock for a NEW manifest file and print its snapshot entry for review.

    It never writes frozen-snapshots.json and never overwrites a lock.
    """

    manifest_file = args.manifest
    lock_file = manifest_file.removesuffix(".toml") + ".lock.json"
    manifest, problems = mf.load_manifest(M7 / manifest_file)
    if problems:
        print("\n".join(f"manifest: {p}" for p in problems), file=sys.stderr)
        return 1
    lock = M7 / lock_file
    if lock.exists():
        print(f"{lock_file} exists: a frozen manifest is never re-frozen", file=sys.stderr)
        return 1
    lock.write_text(mf.lock_text(mf.build_lock(manifest, manifest_file)))
    print(f"froze {manifest.name}: wrote {lock_file}")
    print("Add this entry to frozen-snapshots.json by hand, for independent review:")
    print(json.dumps(freeze.snapshot_entry(manifest_file, lock_file), indent=2))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    base = args.base
    if args.ci_base:
        event_name = os.environ.get("GITHUB_EVENT_NAME", "")
        try:
            event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8"))
            base = freeze.ci_baseline(event_name, event)
        except (KeyError, OSError, ValueError, freeze.BaselineError) as exc:
            print(f"M7 check FAILED: no CI baseline: {exc}", file=sys.stderr)
            return 1
        print(f"CI baseline: {base} ({event_name} event)")
    problems, summary = run_checks(base=base, git_history=args.git_history)
    print(summary)
    if problems:
        print(f"\nM7 check FAILED ({len(problems)} problem(s)):", file=sys.stderr)
        print("\n".join(f"  - {p}" for p in problems), file=sys.stderr)
        return 1
    print("\nM7 check passed")
    return 0


def cmd_build_pilot(_: argparse.Namespace) -> int:
    for path, count in write_pilot().items():
        print(f"wrote {path} ({count} records)")
    return 0


def cmd_build_corpus_v3(_: argparse.Namespace) -> int:
    count = corpus_v3.write_corpus()
    print(
        f"wrote {count} documents to {corpus_v3.CORPUS_DIR} (seed {corpus_v3.SEED}, "
        f"generator {corpus_v3.GENERATOR_VERSION} sha256 {corpus_v3.generator_sha256()[:12]}…)"
    )
    return 0


def cmd_build_checker_batch(_: argparse.Namespace) -> int:
    index = checker_pairs.write()
    print(
        json.dumps(
            {
                k: index[k]
                for k in (
                    "batch",
                    "pairs",
                    "by_label",
                    "by_family",
                    "duplicates_removed",
                    "gap_to_target_lower_bound",
                )
            },
            indent=2,
        )
    )
    print("Recount token lengths with the pinned tokenizer (see ml/checker-tokenizer).")
    return 0


def cmd_checker_baselines(args: argparse.Namespace) -> int:
    if args.synthetic_selftest:
        report = cb.synthetic_selftest()
    else:
        label_dir = Path(args.label_dir) if args.label_dir else labels.LABEL_DIR
        pairs, dataset = cb.dev_eval_set(label_dir)
        if args.export_inputs:
            if not pairs:
                print("blocked: no human-reviewed dev pairs to export", file=sys.stderr)
                return cb.EXIT_BLOCKED
            Path(args.export_inputs).write_text(cb.export_inputs(pairs), "utf-8")
            print(f"wrote {len(pairs)} inputs, inputs_sha256 {cb.inputs_digest(pairs)}")
            return 0

        def factory() -> cb.Scorer:
            if args.scorer == "predictions":
                if not args.predictions:
                    raise SystemExit("--predictions FILE is required for --scorer predictions")
                return cb.PredictionsScorer(Path(args.predictions), pairs)
            settings = Settings(
                DATABASE_URL=os.environ.get("DATABASE_URL", "postgresql+psycopg://unused@x/none"),
                REDIS_URL=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
                QDRANT_URL=os.environ.get("QDRANT_URL", "http://localhost:6333"),
                S3_ENDPOINT_URL=os.environ.get("S3_ENDPOINT_URL", "http://localhost:8333"),
                JWT_SECRET=os.environ.get("JWT_SECRET", "checker-baselines-only-not-a-secret-0"),
            )
            client = build_model_client(settings)
            if args.scorer == "deberta":
                return cb.DebertaGatewayScorer(client, settings.checker_entailment_threshold)
            return cb.QwenJudgeScorer(client)

        if not args.scorer:
            raise SystemExit("--scorer is required (or use --synthetic-selftest)")
        try:
            report = cb.run(factory, pairs, dataset)
        except cb.BackendRejected as exc:
            print(f"rejected: {exc}", file=sys.stderr)
            return 4
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, "utf-8")
    summary = {k: report.get(k) for k in ("status", "reason", "not_a_result")}
    summary["dataset"] = {
        k: report["dataset"].get(k) for k in ("candidate_pairs", "human_reviewed_pairs")
    }
    if "metrics" in report:
        m = report["metrics"]
        summary["metrics"] = {
            "unsupported": m["unsupported"],
            "false_support_rate": m["false_support_rate"]["rate"],
            "ece": m["calibration"]["ece"],
            "latency_p50_ms": m["latency_per_claim"]["p50_ms"],
        }
    print(json.dumps({k: v for k, v in summary.items() if v is not None}, indent=2))
    return cb.EXIT_BLOCKED if report["status"] == "blocked" else 0


def cmd_overlap(_: argparse.Namespace) -> int:
    manifest, problems = freeze.check_snapshot(freeze.disk_reader())
    if manifest is None:
        print("\n".join(problems), file=sys.stderr)
        return 1
    report = overlap.overlap_report(manifest)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if overlap.overlap_problems(report) else 0


def cmd_report(args: argparse.Namespace) -> int:
    report = counts_report()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(format_report(report))
    return 0


def cmd_labels(args: argparse.Namespace) -> int:
    try:
        if args.action == "export":
            if not args.annotator:
                print("--annotator is required", file=sys.stderr)
                return 2
            out = Path(args.out_dir) if args.out_dir else None
            sheet, key = labels.export_sheet(args.annotator, out)
            print(f"blind sheet for {args.annotator}: {sheet}")
            print(f"coordinator key (keep private, never send or commit): {key}")
            return 0
        if args.action == "import":
            sheets, keys = args.sheet or [], args.key or []
            if len(sheets) != len(keys):
                print("give one --key per --sheet, in the same order", file=sys.stderr)
                return 2
            written = labels.import_sheets(
                list(zip(map(Path, sheets), map(Path, keys), strict=True))
            )
            for name, path in written.items():
                print(f"imported labels for {name}: {path}")
            return 0
    except labels.LabelError as exc:
        print(f"labels: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(labels.status(), indent=2, sort_keys=True, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation")
    sub = parser.add_subparsers(dest="command", required=True)
    frz = sub.add_parser("freeze")
    frz.add_argument("manifest", help="new manifest file name, e.g. split-manifest-v3.toml")
    frz.set_defaults(func=cmd_freeze)
    chk = sub.add_parser("check")
    baseline = chk.add_mutually_exclusive_group()
    baseline.add_argument("--base", help="git ref whose frozen manifests must be unchanged")
    baseline.add_argument(
        "--ci-base",
        action="store_true",
        help="take the base from the GitHub event (push: before; pull_request: base.sha)",
    )
    chk.add_argument("--git-history", action="store_true", help="require freeze-before-pilot order")
    chk.set_defaults(func=cmd_check)
    sub.add_parser("build-pilot").set_defaults(func=cmd_build_pilot)
    sub.add_parser("build-corpus-v3").set_defaults(func=cmd_build_corpus_v3)
    sub.add_parser("overlap").set_defaults(func=cmd_overlap)
    sub.add_parser("build-checker-batch").set_defaults(func=cmd_build_checker_batch)
    base = sub.add_parser("checker-baselines", help="score checker baselines on human dev labels")
    base.add_argument("--scorer", choices=["deberta", "qwen-judge", "predictions"])
    base.add_argument("--predictions", help="JSONL scores (e.g. HHEM-2.1-open from Colab)")
    base.add_argument("--out", help="write the full JSON report here")
    base.add_argument("--label-dir", help="human label directory (default: the pilot labels)")
    base.add_argument("--export-inputs", help="write the exact scored inputs (with digests)")
    base.add_argument(
        "--synthetic-selftest",
        action="store_true",
        help="exercise the runner on synthetic inputs (not a result)",
    )
    base.set_defaults(func=cmd_checker_baselines)
    report = sub.add_parser("report")
    report.add_argument("--json", action="store_true")
    report.set_defaults(func=cmd_report)
    lab = sub.add_parser("labels")
    lab.add_argument("action", choices=["export", "import", "status"])
    lab.add_argument("--annotator")
    lab.add_argument("--out-dir")
    lab.add_argument("--sheet", action="append", help="filled sheet (import; give two)")
    lab.add_argument("--key", action="append", help="coordinator key for each sheet")
    lab.set_defaults(func=cmd_labels)
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
