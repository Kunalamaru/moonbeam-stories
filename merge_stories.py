#!/usr/bin/env python3
"""
Embeds stories_v2.json cleanly into index.html so Moonbeam Tales V2 stays a
single self-contained HTML file alongside the audio/ folder on GitHub Pages.

Usage:
  python merge_stories.py
"""

import json
from pathlib import Path

HTML_FILE = Path("index.html")
JSON_FILE = Path("stories_v2.json")
START_MARK = "/*__MOONBEAM_DATA_START__*/"
END_MARK = "/*__MOONBEAM_DATA_END__*/"


def main():
    if not HTML_FILE.exists():
        raise SystemExit("index.html not found in current folder.")
    if not JSON_FILE.exists():
        raise SystemExit("stories_v2.json not found in current folder.")

    data = json.loads(JSON_FILE.read_text(encoding="utf-8"))
    stories = data.get("stories", [])
    html = HTML_FILE.read_text(encoding="utf-8")

    s_idx = html.find(START_MARK)
    e_idx = html.find(END_MARK)
    if s_idx == -1 or e_idx == -1 or e_idx <= s_idx:
        raise SystemExit("Data markers not found inside index.html.")

    embedded = f"{START_MARK}\nconst MOONBEAM_DATA = {json.dumps(data, ensure_ascii=False)};\n{END_MARK}"
    updated = html[:s_idx] + embedded + html[e_idx + len(END_MARK):]
    HTML_FILE.write_text(updated, encoding="utf-8")

    word_counts = [
        len((st["title"] + " " + " ".join(st["paragraphs"]) + " " + st.get("moral", "")).split())
        for st in stories
    ]
    avg_wc = sum(word_counts) / len(word_counts) if word_counts else 0
    print(f"SUCCESS! Embedded {len(stories)} stories into {HTML_FILE.resolve()}")
    print(f"Average length: {avg_wc:.0f} words (~{avg_wc/128 + 0.3:.1f} min per story)")


if __name__ == "__main__":
    main()
