"""Verify the removal notice frame and the sealed, pre-lookup case selection."""

import argparse
import json

from . import removal_classes as cl
from . import removal_inputs as tr
from .sources import ROOT, digest, require

FRAME = ROOT / "evidence/removal_frame.json"


def protocols():
    plan = json.loads(tr.PLAN.read_bytes())
    require(plan["inputs"]["frozen"] == list(tr.INPUTS), "different inputs")
    paths = [tr.PLAN]
    for name in ("removal_formats", "removal_screen"):
        p = tr.PLAN.with_name(name + ".json")
        require(json.loads(p.read_bytes())["follows"] == plan["id"], "mislinked amendment")
        paths.append(p)
    return {p.name: digest(p) for p in paths}


def replay(saved, fetch=False):
    require(saved["spec_digests"] == protocols(), "changed protocol")
    inputs, hashes = tr.main_inputs()
    require(saved["anchor_hashes"] == hashes and saved["schema"] == 1, "anchor changed")
    frame = tr.frame(tr.read_index(inputs["edgar_2019q4"], tr.TYPES))
    source = tr.Sources(saved["sources"], fetch)
    observed = cl.classify(frame, source)
    require(source.used.keys() == source.meta.keys(), "unregistered notice")
    require(
        observed
        == {
            k: v
            for k, v in saved.items()
            if k not in {"schema", "sources", "anchor_hashes", "spec_digests"}
        },
        "notice or sample changed",
    )
    return inputs, frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing frozen SEC notices")
    args = parser.parse_args()
    saved = json.loads(FRAME.read_bytes())
    _, frame = replay(saved, args.fetch)
    print(f"Verified {len(frame)} filings and {len(saved['ordered_sample'])} selected notices.")


if __name__ == "__main__":
    main()
