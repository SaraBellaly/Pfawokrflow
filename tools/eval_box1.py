"""Évalue la Box 1 sur des données synthétiques. Usage : python tools/eval_box1.py [--out rapport.json]"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))

import numpy as np  # noqa: E402

from box1 import synthetic as syn  # noqa: E402
from box1.face import LIVENESS_THRESHOLD, HogFaceEngine, liveness_score  # noqa: E402
from box1.models import IdentityDocumentKind as Kind, ReviewStatus  # noqa: E402
from box1.ocr import RapidOcrEngine  # noqa: E402
from box1.scan import scan_identity_document  # noqa: E402
from box1.scenarios import (IDENTITY_SCENARIOS, RESPONSE_SCENARIOS, TODAY, identity_inputs, issue_codes, make_service,  # noqa: E402
                            run_response_scenario)


def evaluate(document_count: int, face_count: int) -> dict:
    ocr, face = RapidOcrEngine(), HogFaceEngine()
    kinds = list(Kind)
    correct_fields = total_fields = passed = 0
    durations, portraits, selfies = [], [], []
    for offset in range(document_count):
        person = syn.make_person(500 + offset)
        capture = syn.capture_document(syn.render_identity_document(person, kinds[offset % 3]), f"eval-{offset}", angle=(-1) ** offset * 1.5)
        started = time.perf_counter()
        output = scan_identity_document(capture, person.applicant, ocr, TODAY)
        durations.append(time.perf_counter() - started)
        passed += output.result.status is ReviewStatus.PASSED
        expected = {"full_name": f"{person.given_names} {person.surname.replace('-', ' ')}", "document_number": person.document_number,
                    "birth_date": person.birth_date.isoformat(), "expiry_date": person.expiry_date.isoformat(), "nationality": "UTO"}
        values = {item.name: item.value for item in output.result.fields}
        correct_fields += sum(values.get(name) == value for name, value in expected.items())
        total_fields += len(expected)
        if offset < face_count and output.portrait is not None:
            portraits.append(face.embedding(output.portrait))
            selfies.append(face.embedding(syn.selfie(person.key)))
    matrix = np.array(portraits) @ np.array(selfies).T
    genuine, impostor = np.diag(matrix), matrix[~np.eye(len(matrix), dtype=bool)]
    identity_ok = []
    for scenario in IDENTITY_SCENARIOS:
        applicant, document, selfie, frames = identity_inputs(scenario)
        case = make_service(ocr, face).start_application("APP-EVAL", applicant, document, selfie, frames)
        codes = issue_codes(case.issues)
        ok = scenario.expected <= codes and (bool(scenario.expected) or not codes)
        identity_ok.append({"scenario": scenario.name, "ok": ok, "issues": sorted(codes)})
    response_ok = []
    for index, scenario in enumerate(RESPONSE_SCENARIOS):
        _, case = run_response_scenario(scenario, ocr, face, 600 + index)
        codes = issue_codes(case.form.issues)
        response_ok.append({"scenario": scenario.name, "ok": codes == set(scenario.expected), "issues": sorted(codes)})
    attacks = [liveness_score(fn(syn.make_person(700 + index).key)) for index in range(20) for fn in (syn.static_photo_attack, syn.moved_photo_attack)]
    live = [liveness_score(syn.blink_sequence(syn.make_person(700 + index).key)) for index in range(20)]
    return {"warning": "Résultats sur données synthétiques : ils ne mesurent pas la performance sur de vrais documents ou visages.",
            "documents": {"count": document_count, "passed_without_review": passed, "field_accuracy": round(correct_fields / total_fields, 4),
                          "median_seconds": round(float(np.median(durations)), 3)},
            "face": {"engine": face.name, "people": len(matrix), "match_threshold": face.match_threshold, "review_threshold": face.review_threshold,
                     "genuine_min": round(float(genuine.min()), 4), "impostor_max": round(float(impostor.max()), 4),
                     "false_accept_rate": round(float((impostor >= face.match_threshold).mean()), 5),
                     "genuine_sent_to_review_rate": round(float((genuine < face.match_threshold).mean()), 4),
                     "impostors_sent_to_review_rate": round(float(((impostor >= face.review_threshold) & (impostor < face.match_threshold)).mean()), 5)},
            "liveness": {"genuine_pass_rate": float(np.mean([value >= LIVENESS_THRESHOLD for value in live])), "attack_accept_rate": float(np.mean([value >= LIVENESS_THRESHOLD for value in attacks]))},
            "identity_scenarios": identity_ok, "response_scenarios": response_ok}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--documents", type=int, default=60)
    parser.add_argument("--faces", type=int, default=40)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = evaluate(args.documents, args.faces)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if all(item["ok"] for key in ("identity_scenarios", "response_scenarios") for item in report[key]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
