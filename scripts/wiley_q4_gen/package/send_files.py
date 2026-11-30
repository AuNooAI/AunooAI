"""Email released files through Resend. Sends only what a release manifest lists, and only if each file still has
the SHA-256 the manifest recorded.

    MAIL_TO=<address> send_files.py --manifest <client folder>_manifest.json [--subject "..."] [--text note.txt] [--only <name> ...]

The recipient comes from the MAIL_TO environment variable; nothing is sent without it. Files that are not in the
manifest (an editor's list, a source check record, a log) cannot be attached. --only limits the mail to some of the
manifest's files.
"""
import argparse, base64, hashlib, json, os, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import paths  # noqa: E402


def attachments(manifest_path, only=None):
    """[(name, path)] for the manifest's files, after checking each still matches its recorded hash."""
    m = json.load(open(manifest_path, encoding="utf8"))
    names = {f["name"]: f for f in m["files"]}
    unknown = sorted(set(only or []) - set(names))
    if unknown:
        raise SystemExit(f"not in the manifest, so not sent: {unknown}")
    out = []
    for name, f in names.items():
        if only and name not in only:
            continue
        p = os.path.join(m["client_folder"], name)
        if not os.path.exists(p) or hashlib.sha256(open(p, "rb").read()).hexdigest() != f["sha256"]:
            raise SystemExit(f"{name} is missing or has changed since the release; nothing was sent. Run release.py again.")
        out.append((name, p))
    return m, out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True); ap.add_argument("--subject"); ap.add_argument("--text"); ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    to = os.environ.get("MAIL_TO")
    if not to:
        raise SystemExit("set MAIL_TO to the address to send to")
    m, files = attachments(a.manifest, a.only)
    key = next((l.split("=", 1)[1].strip().strip("\"'") for l in open(os.path.join(paths.ROOT, ".env")) if l.startswith("RESEND_API_KEY=")), None)
    if not key:
        raise SystemExit("no RESEND_API_KEY in the site's .env")
    text = open(a.text, encoding="utf8").read() if a.text else f"Attached: {len(files)} released files for {m['client']}, {m['period']}."
    body = {"from": "Aunoo <noreply@aunoo.ai>", "to": [to], "subject": a.subject or f"{m['client']} Horizons {m['period']}: released files", "text": text,
            "attachments": [{"filename": name, "content": base64.b64encode(open(p, "rb").read()).decode()} for name, p in files]}
    req = urllib.request.Request("https://api.resend.com/emails", data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "aunoo-mailer/1.0"})
    r = urllib.request.urlopen(req)
    print(r.status, r.read().decode())


if __name__ == "__main__":
    main()
