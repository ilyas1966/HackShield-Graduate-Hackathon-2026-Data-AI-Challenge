import argparse
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from .contextual import evidence_packet, packet_digest
from .decision import decide
from .errors import ClaimError
from .extract import build_store


DEFAULT_DATASET = Path(__file__).resolve().parents[1] / "data" / "synthetic-dataset"


def save_store(path, store):
    """Replace the destination only once the complete JSON has been written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary_path = Path(tmp.name)
    try:
        with tmp:
            json.dump(store, tmp, ensure_ascii=False, indent=2, allow_nan=False)
            tmp.write("\n")
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Triage a synthetic VeriClaim claim locally.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Extract evidence and print the decision as JSON")
    run.add_argument("claim_id", help="Claim identifier in claims.json")
    run.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="Batch dataset or standalone claim directory")
    run.add_argument("--save-store", type=Path, metavar="FILE", help="Write the evidence used for this decision")
    run.add_argument("--authorized-payment-record", type=Path, help="Claim-scoped operator-authorized local ledger export")
    verification = run.add_mutually_exclusive_group()
    verification.add_argument("--verify-photos", action="store_true", help="Send real photos and the incident description to Gemini")
    verification.add_argument("--photo-records", type=Path, help="Use saved direct photo assessments offline")
    verification.add_argument("--no-images", action="store_true", help="Use the form and document baseline without image evidence")
    replay = commands.add_parser("replay", help="Decide again using only a saved EvidenceStore")
    replay.add_argument("store", type=Path, help="EvidenceStore JSON file")
    packet = commands.add_parser("context-packet", help="Export the offline arm C input from a saved store")
    packet.add_argument("store", type=Path)
    context = commands.add_parser("context-review", help="Evaluate a packet-bound offline arm C recording")
    context.add_argument("store", type=Path)
    mode = context.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record", type=Path)
    mode.add_argument("--gemini", action="store_true", help="Send this evidence packet to Gemini once")
    context.add_argument("--save-store", type=Path, required=True)
    photo = commands.add_parser("photo", help="Inspect one vehicle image and print its evidence as JSON")
    photo.add_argument("path", type=Path)
    photo.add_argument("--model", choices=["v1", "v2"], help="Select the photo detector")
    args = parser.parse_args(argv)

    try:
        if args.command == "photo":
            from .images import DEFAULT_PHOTO_MODEL, image_evidence

            row = image_evidence(args.path.name, args.path, 1, model=args.model or DEFAULT_PHOTO_MODEL)
            print(json.dumps(row, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if args.command == "run":
            records = None
            if args.photo_records is not None:
                records = json.loads(args.photo_records.read_text(encoding="utf-8"))
                if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
                    raise ClaimError("invalid_input", "Recordings must be an array of objects.")
            store = build_store(args.dataset, args.claim_id, include_images=not args.no_images,
                                verify_photos=args.verify_photos or records is not None, photo_records=records, payment_path=args.authorized_payment_record)
        else:
            store = json.loads(args.store.read_text(encoding="utf-8"))
        if args.command in ("context-packet", "context-review"):
            if not isinstance(store, dict) or "context_review" in store or "context_failure" in store:
                raise ClaimError("invalid_input", "Expected a baseline store for the contextual comparison.")
            if args.command == "context-packet":
                decide(store)
                print(json.dumps(evidence_packet(store), ensure_ascii=False, indent=2, allow_nan=False))
                return 0
            if args.save_store.resolve() == args.store.resolve() or (args.record and args.save_store.resolve() == args.record.resolve()):
                raise ClaimError("invalid_input", "Use a separate destination for the arm C store.")
            if args.gemini:
                from .gemini_context import MODEL, request_context

                decide(store)
                try:
                    review, metrics = request_context(evidence_packet(store))
                    candidate = dict(store, context_review=review, context_metrics=metrics)
                    decide(candidate)
                    store = candidate
                except ClaimError as error:
                    # The baseline passed arbitration above. Only the provider output is new.
                    code = "invalid_model_response" if error.code == "invalid_input" else error.code
                    message = (str(error) if code == "context_unavailable" else
                               "Gemini returned a review that failed evidence validation.")
                    store["context_failure"] = {"packet_sha256": packet_digest(store), "code": code,
                                                "message": message, "requested_model": MODEL,
                                                "prompt_version": "context-v1"}
            else:
                store["context_review"] = json.loads(args.record.read_text(encoding="utf-8"))
        decision = decide(store)
        for row in store["evidences"]:
            facts = row.get("attributes", {})
            if row["evidence_id"] == "ev-repair-estimate" and facts.get("reported_statements"):
                decision["workshop_context"] = {
                    "source": row["source_ref"].rsplit("#", 1)[0],
                    "sha256": facts["sha256"], "evidence_id": row["evidence_id"],
                    "statements": facts["reported_statements"],
                }
        for key in ("photo_assessments", "photo_verification_failures"):
            if key in store:
                decision[key] = store[key]
        if args.command in ("run", "context-review") and args.save_store:
            save_store(args.save_store, store)
        print(json.dumps(decision, ensure_ascii=False, indent=2, allow_nan=False))
    except (ClaimError, OSError, UnicodeError, json.JSONDecodeError) as error:
        code = error.code if isinstance(error, ClaimError) else "invalid_input"
        print(json.dumps({"error": code, "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
