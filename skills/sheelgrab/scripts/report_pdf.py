"""Portable local PDF fallback for generated reports when Chromium cannot print."""

import argparse
import re
from pathlib import Path


def export(folder):
    import pymupdf as pdf

    folder = folder.resolve()
    html = (folder / "report.html").read_text(encoding="utf-8")
    html = re.sub(r"<head>.*?</head>", "", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"</?(?:details|summary)\b[^>]*>", "<br>", html)
    html = html.replace("</tr>", "<br>").replace("</td>", " · ").replace("</th>", " · ")
    html = re.sub(r"</?(?:table|tbody|thead|tr|th|td)\b[^>]*>", " ", html)
    html = re.sub(
        r'<img[^>]*src="([^"]+)"[^>]*>', r'<p><img src="\1" width="320"></p>', html
    )
    assets = pdf.Archive()
    for name in set(re.findall(r'src="([a-zA-Z0-9/_-]+[.](?:jpg|jpeg|png))"', html)):
        path = (folder / name).resolve()
        if path.is_relative_to(folder) and path.is_file():
            import io

            from PIL import Image

            with Image.open(path) as image:
                image.thumbnail((900, 950))
                buf = io.BytesIO()
                image.convert("RGB").save(buf, format="JPEG")
                assets.add(buf.getvalue(), name)
    story = pdf.Story(
        html=html,
        archive=assets,
        user_css="""
    body { font-family:sans-serif; font-size:10pt; color:#192635 }
    h1,h2,h3 { color:#17547b; page-break-after:avoid }
    img { max-width:480pt; max-height:460pt; }
    table {font-size:8pt; width:100%} td,th {border:0.5pt solid #ccc;padding:3pt}
    """,
    )
    target = folder / "report-portable.pdf"
    page = pdf.paper_rect("a4")
    writer = pdf.DocumentWriter(str(target))
    try:
        for _ in range(250):
            device = writer.begin_page(page)
            more, _ = story.place(page + (36, 36, -36, -36))
            story.draw(device)
            writer.end_page()
            if not more:
                return target
        raise ValueError(
            "Report exceeds the portable page limit. Use the HTML version."
        )
    finally:
        writer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(export(parser.parse_args().folder))
