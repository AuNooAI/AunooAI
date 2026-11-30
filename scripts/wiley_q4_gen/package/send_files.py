"""Email the clean-build brief, the editor's flag page and the corrected chapter through Resend.
The recipient comes from the MAIL_TO environment variable; nothing is sent without it.

    MAIL_TO=you@example.com /home/orochford/tenants/wileytest.aunoo.ai/.venv/bin/python /home/orochford/wiley-q4-rewrite/send_files.py
"""
import base64, json, os, urllib.request

to = os.environ.get("MAIL_TO")
if not to:
    raise SystemExit("set MAIL_TO to the address to send to")
key = None
for line in open("/home/orochford/tenants/wileytest.aunoo.ai/.env"):
    if line.startswith("RESEND_API_KEY="):
        key = line.split("=", 1)[1].strip().strip("\"'")
D = "/home/orochford/wiley-q4-rewrite/"
files = [D + "package_20261127/Wiley_Horizons_Q4_2026_package.pdf",
         D + "brief_rebuild_20261127b/Q4_executive_brief_FINAL.pdf",
         D + "brief_rebuild_20261127b/Q4_executive_brief_FINAL.pptx",
         D + "package_20261127/chapter_sentences_for_the_editor.html",
         D + "package_20261127/sources_confirmed_20261127.txt"]
text = """Attached is the Wiley Horizons Q4 package as one PDF of 243 pages: the opening slides, contents, coverage, the final executive brief and the five chapters. The executive brief is also attached on its own as PDF and PowerPoint.

All five chapters have been through the reasoning check. The fourth attachment shows the chapter sentences the check disputed and what was decided for each: most were reworded to say no more than their evidence, and a few were kept as written with the reason. Claude made those decisions on your instruction; skim the page before the package goes out.

Four of the five sources that could not be downloaded have been read again and their quoted passages match word for word: Wiley's 10-K, Wiley's first-quarter presentation and the funding law. The fifth, Wiley's page on the eleven medical societies, still refuses the server, so please open it once in your browser. The last attachment is the record of that check.

Nothing has gone to Wiley.
"""
body = {"from": "Aunoo <noreply@aunoo.ai>", "to": [to], "subject": "Wiley Horizons Q4: assembled package and final executive brief", "text": text,
        "attachments": [{"filename": os.path.basename(f), "content": base64.b64encode(open(f, "rb").read()).decode()} for f in files]}
req = urllib.request.Request("https://api.resend.com/emails", data=json.dumps(body).encode(),
                             headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "aunoo-mailer/1.0"})
r = urllib.request.urlopen(req)
print(r.status, r.read().decode())
