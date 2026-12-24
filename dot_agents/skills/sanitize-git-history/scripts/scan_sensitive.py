#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["torch>=2.6", "transformers==5.27.1", "safetensors", "huggingface_hub"]
# ///
"""Scan every object reachable from any ref for credentials, PII, hostnames and account names.

Usage: uv run scan_sensitive.py REPO --out /path/outside/the/repo/findings.json

Runs two local token-classification models plus a few regexes. Nothing is uploaded;
the only network access is the first-time model download from Hugging Face.
The report holds raw values, so it is created with mode 0600 and must stay outside the repo.
stdout shows credentials masked.
"""
import argparse, ipaddress, json, os, re, subprocess, sys, threading

import torch
from huggingface_hub import snapshot_download
from transformers import AutoModelForTokenClassification, AutoTokenizer

# Pinned: cbx ships Python code that is imported below, so a new revision needs a fresh review.
CBX = ("CobuildX-AI/cbx-secrets-detector-32M", "5c6b9b247c458996e68b3ab4b3b62bdebf3c59a1")
TAM = ("Tamarillo/pii-secrets-guard-base", "a57891c9b0c6d02391bfea8e2b6a994023288f5d")
DEV = "cuda" if torch.cuda.is_available() else "cpu"
SKIP_NAMES = re.compile(r"(^|/)([^/]*\.lock|[^/]*-lock\.(json|yaml)|go\.sum|[^/]*\.min\.(js|css))$")
CREDENTIAL = re.compile(r"SECRET|PASSWORD|KEY|TOKEN|CREDENTIAL|JWT|CERT|PIN|CVV|CARD", re.I)
REGEXES = {
    "PRIVATE_IP": r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))(?:\.\d{1,3}){2}(?![\d.])",
    "INTERNAL_HOST": r"(?<![\w.-])(?:[A-Za-z0-9-]+\.)+(?:local|lan|internal|home\.arpa)(?![\w(-]|\.\w)",
    "HOME_PATH": r"(?:/var)?/(?:home|Users)/[A-Za-z_][\w.-]*",
    "EMAIL": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}",
}


def git(repo, *args, **kw):
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, **kw).stdout


def objects(repo, max_bytes):
    """Yield (location, text) for every blob, commit and tag reachable from any ref."""
    names = {}
    for line in git(repo, "rev-list", "--all", "--objects").decode(errors="replace").splitlines():
        sha, _, path = line.partition(" ")
        names[sha] = path
    # rev-list names annotated tags after the tag, but omits nested ones only reachable via refs.
    for sha in git(repo, "for-each-ref", "--format=%(objectname)").decode().split():
        names.setdefault(sha, "")
    proc = subprocess.Popen(["git", "-C", repo, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def feed():
        proc.stdin.write("".join(f"{s}\n" for s in names).encode())
        proc.stdin.close()

    threading.Thread(target=feed, daemon=True).start()
    for _ in names:
        sha, kind, size = proc.stdout.readline().decode().split()
        data = proc.stdout.read(int(size) + 1)[:-1]
        if kind == "tree":
            continue
        where = f"{names[sha] or kind}@{sha[:10]}"
        if len(data) > max_bytes or b"\0" in data[:8192] or SKIP_NAMES.search(names[sha]):
            print(f"skipped: {where} ({len(data)} bytes)", file=sys.stderr)
            continue
        text = data.decode(errors="replace")
        if kind == "commit":  # drop tree/parent hashes, keep identities and message
            text = re.sub(r"^(tree|parent) .*\n", "", text, flags=re.M)
            text = re.sub(r"^gpgsig .*\n( .*\n)*", "", text, flags=re.M)
        if kind != "blob":  # epoch timestamps read as phone numbers
            text = re.sub(r"^((?:author|committer|tagger) .*>) \d+ [+-]\d{4}$", r"\1", text, flags=re.M)
        elif len(data) > 20_000 and len(data) / (data.count(b"\n") + 1) > 500:
            print(f"skipped: {where} (minified, {len(data)} bytes)", file=sys.stderr)
            continue
        yield where, text


def load_cbx():
    path = snapshot_download(CBX[0], revision=CBX[1])
    sys.path.insert(0, path)
    from cbx_secrets import SecretDetector
    from transformers.models.modernbert.modeling_modernbert import ModernBertRotaryEmbedding as Rotary

    init = Rotary.__init__  # the model's code passes device=, which this transformers version rejects
    Rotary.__init__ = lambda self, config, device=None: init(self, config)
    detector = SecretDetector(path)
    return lambda text: [(x["start"], x["end"], x["label"]) for x in detector.extract(text)]


def load_tamarillo(batch=16):
    path = snapshot_download(TAM[0], revision=TAM[1], ignore_patterns=["onnx/*", "assets/*", "scripts/*"])
    tok = AutoTokenizer.from_pretrained(path)
    model = AutoModelForTokenClassification.from_pretrained(path, dtype=torch.float32).to(DEV).eval()
    labels = model.config.id2label

    @torch.inference_mode()
    def run(text):
        enc = tok(text, truncation=True, max_length=512, stride=128, return_overflowing_tokens=True,
                  return_offsets_mapping=True, padding=True, return_tensors="pt")
        spans = []
        for i in range(0, len(enc["input_ids"]), batch):
            pred = model(input_ids=enc["input_ids"][i:i + batch].to(DEV),
                         attention_mask=enc["attention_mask"][i:i + batch].to(DEV)).logits.argmax(-1).tolist()
            for offsets, row in zip(enc["offset_mapping"][i:i + batch].tolist(), pred):
                cur = None
                for (a, b), p in zip(offsets, row):
                    prefix, _, label = labels[p].partition("-")
                    if a == b or not label:
                        cur = None
                    elif cur and cur[2] == label and prefix != "B":
                        cur[1] = b
                    else:
                        cur = [a, b, label]
                        spans.append(cur)
        return spans

    return run


def widen(text, a, b):
    """Grow a span that starts or ends inside an ASCII word to the whole word."""
    word = re.compile(r"[A-Za-z0-9_]")
    while 0 < a < len(text) and word.match(text[a]) and word.match(text[a - 1]):
        a -= 1
    while 0 < b < len(text) and word.match(text[b - 1]) and word.match(text[b]):
        b += 1
    return a, b


def plausible(value, label):
    if label == "IP_ADDRESS":  # the model also tags OIDs and version numbers
        try:
            ipaddress.ip_interface(re.sub(r"(?<=\d):\d+$", "", value))
        except ValueError:
            return False
    return len(value) >= (3 if value.isascii() else 2)  # Chinese names are two characters


def regexes(text):
    return [(m.start(), m.end(), label) for label, rx in REGEXES.items() for m in re.finditer(rx, text)]


def mask(value):
    return f"{value[:4]}…({len(value)} chars)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--out", required=True, help="JSON report path, outside the repo")
    ap.add_argument("--max-bytes", type=int, default=1_000_000, help="skip larger objects (default 1 MB)")
    args = ap.parse_args()
    repo = os.path.realpath(git(args.repo, "rev-parse", "--show-toplevel").decode().strip())
    if os.path.realpath(args.out).startswith(repo + os.sep):
        sys.exit("--out must be outside the repository: the report contains raw secrets")

    detectors = {"tamarillo": load_tamarillo(), "cbx": load_cbx(), "regex": regexes}
    found, count = {}, 0
    for where, text in objects(repo, args.max_bytes):
        if not text.strip():
            continue
        count += 1
        for name, detect in detectors.items():
            for a, b, label in detect(text):
                a, b = widen(text, a, b)
                value = text[a:b].strip(" \t\r\n\"'`,;")
                if not plausible(value, label):
                    continue
                f = found.setdefault(value, {"value": value, "labels": set(), "detectors": set(), "locations": []})
                f["labels"].add(label)
                f["detectors"].add(name)
                if where not in f["locations"]:
                    f["locations"].append(where)

    report = sorted(({**f, "labels": sorted(f["labels"]), "detectors": sorted(f["detectors"])} for f in found.values()),
                    key=lambda f: (not any(CREDENTIAL.search(x) for x in f["labels"]), f["labels"], f["value"]))
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        os.fchmod(fd, 0o600)
        json.dump(report, out, ensure_ascii=False, indent=1)

    print(f"{count} objects scanned on {DEV}, {len(report)} distinct values -> {args.out}")
    for f in report:
        secret = any(CREDENTIAL.search(x) for x in f["labels"])
        value = mask(f["value"]) if secret else f["value"][:80].replace("\n", "⏎")
        print(f"{'/'.join(f['labels'])}\t{value}\t{','.join(f['detectors'])}\t"
              f"{len(f['locations'])}x {f['locations'][0]}")


if __name__ == "__main__":
    main()
