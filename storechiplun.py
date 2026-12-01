"""Location Label Generator - 150 mm x 50 mm sticker: QR code + store location + optional arrow."""
import os
import re
from io import BytesIO

import pandas as pd
import qrcode
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

# ---------------------------------------------------------------------------
# Sticker layout (change these to adjust the design)
# ---------------------------------------------------------------------------
LABEL_W, LABEL_H = 150 * mm, 50 * mm
MARGIN = 4 * mm                 # white space at the left and right edges
QR_SIZE = 42 * mm               # QR code width and height
GAP = 5 * mm                    # space between QR code and text
ARROW_W = 24 * mm               # width reserved for the arrow
ARROW_GAP = 3 * mm              # space between text and arrow
MAX_CAP_HEIGHT = 28 * mm        # tallest the letters may be
MAX_STRETCH = 1.6               # how much letters may be made taller than normal

ARROWS = ["No arrow", "Left", "Right", "Up", "Down"]

FONT = "BarlowCondensed-Bold"
FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", FONT + ".ttf")
pdfmetrics.registerFont(TTFont(FONT, FONT_PATH))
CAP_RATIO = 0.70                # capital letter height / font size for this font

COLUMN_ALIASES = ["STORELOCATION", "STORELOC", "LOCATION", "LOC"]


def clean(val):
    if val is None or (not isinstance(val, str) and pd.isna(val)):
        return ""
    s = str(val).strip()
    if s.lower() in ("nan", "none", "null"):
        return ""
    if re.fullmatch(r"\d+\.0", s):               # 12.0 -> 12
        s = s[:-2]
    return s


def detect_column(columns):
    """Return the column that best matches 'Store Location', else None."""
    normed = {col: re.sub(r"[^A-Z0-9]", "", str(col).upper()) for col in columns}
    for alias in COLUMN_ALIASES:
        for col, n in normed.items():
            if n == alias:
                return col
    for alias in COLUMN_ALIASES[:-1]:            # looser fallback
        for col, n in normed.items():
            if alias in n:
                return col
    return None


def draw_qr(c, text, x, y, size):
    """Draw the QR code as vector squares so it prints sharp on any printer."""
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    cell = size / len(matrix)
    path = c.beginPath()
    for r, row in enumerate(matrix):
        col = 0
        while col < len(row):
            if row[col]:
                start = col
                while col < len(row) and row[col]:
                    col += 1
                path.rect(x + start * cell, y + size - (r + 1) * cell, (col - start) * cell, cell)
            else:
                col += 1
    c.drawPath(path, stroke=0, fill=1)


def draw_text(c, text, x, width):
    """Draw the location as large as possible, centred in the given space."""
    unit_w = pdfmetrics.stringWidth(text, FONT, 1)
    max_size = MAX_CAP_HEIGHT / CAP_RATIO
    size = min(width / unit_w, max_size)         # font size that fits the width
    stretch = min(MAX_STRETCH, max_size / size)  # use spare height
    cap_h = size * CAP_RATIO * stretch
    c.saveState()
    c.translate(x + (width - unit_w * size) / 2, (LABEL_H - cap_h) / 2)
    c.scale(1, stretch)
    c.setFont(FONT, size)
    c.drawString(0, 0, text)
    c.restoreState()


def draw_arrow(c, direction, cx, cy):
    """Draw a solid block arrow centred on (cx, cy)."""
    horizontal = direction in ("Left", "Right")
    length = ARROW_W if horizontal else 38 * mm
    head_w = 30 * mm if horizontal else ARROW_W
    head_l = length * (0.52 if horizontal else 0.46)
    shaft = head_w * 0.44
    tip, base, tail = length / 2, length / 2 - head_l, -length / 2
    # Shape pointing right, then rotated to the chosen direction
    points = [(tip, 0), (base, head_w / 2), (base, shaft / 2), (tail, shaft / 2),
              (tail, -shaft / 2), (base, -shaft / 2), (base, -head_w / 2)]
    c.saveState()
    c.translate(cx, cy)
    c.rotate({"Right": 0, "Up": 90, "Left": 180, "Down": 270}[direction])
    path = c.beginPath()
    path.moveTo(*points[0])
    for p in points[1:]:
        path.lineTo(*p)
    path.close()
    c.drawPath(path, stroke=0, fill=1)
    c.restoreState()


def draw_label(c, location, arrow):
    c.setFillColor(colors.black)
    draw_qr(c, location, MARGIN, (LABEL_H - QR_SIZE) / 2, QR_SIZE)
    text_x = MARGIN + QR_SIZE + GAP
    text_end = LABEL_W - MARGIN
    if arrow != "No arrow":
        draw_arrow(c, arrow, LABEL_W - MARGIN - ARROW_W / 2, LABEL_H / 2)
        text_end -= ARROW_W + ARROW_GAP
    draw_text(c, location, text_x, text_end - text_x)


def generate_pdf(locations, arrow="No arrow"):
    """Return PDF bytes with one 150 x 50 mm page per location."""
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(LABEL_W, LABEL_H))
    c.setTitle("Location Labels")
    for location in locations:
        draw_label(c, location, arrow)
        c.showPage()
    c.save()
    return buf.getvalue()


def preview_image(pdf_bytes):
    import pypdfium2 as pdfium
    return pdfium.PdfDocument(pdf_bytes)[0].render(scale=4).to_pil()


def read_table(file):
    """Read everything as text so leading zeros are kept."""
    if file.name.lower().endswith(".csv"):
        try:
            return pd.read_csv(file, dtype=str)
        except UnicodeDecodeError:
            file.seek(0)
            return pd.read_csv(file, dtype=str, encoding="latin1")
    return pd.read_excel(file, dtype=str)


def main():
    st.set_page_config(page_title="Location Label Generator", page_icon="🏷️", layout="wide")
    st.title("🏷️ Location Label Generator")
    st.markdown("<p style='font-size:18px; font-style:italic; margin-top:-10px;'>"
                "Designed and Developed by Agilomatrix</p>", unsafe_allow_html=True)

    st.sidebar.header("Configuration")
    arrow = st.sidebar.selectbox("Arrow on sticker", ARROWS, index=0)
    st.sidebar.caption("Sticker size: 150 mm x 50 mm. The selected arrow applies to every "
                       "sticker in the PDF.")

    source = st.radio("Location input", ["Upload Excel / CSV", "Type manually"], horizontal=True)
    locations, name = [], "manual"

    if source == "Type manually":
        text = st.text_area("Store locations (one per line)", placeholder="A-01-03-02")
        locations = [clean(line) for line in text.splitlines()]
    else:
        up = st.file_uploader("Choose an Excel or CSV file", type=["xlsx", "xls", "csv"])
        if up is None:
            st.info("👆 Upload a file with a **Store Location** column.")
            return
        try:
            df = read_table(up)
        except Exception as e:
            st.error(f"Error reading file: {e}")
            return
        if df.empty:
            st.warning("The file has no data rows.")
            return
        st.dataframe(df.head(5))
        options = list(df.columns)
        guess = detect_column(options)
        column = st.selectbox("Store Location column", options,
                              index=options.index(guess) if guess is not None else 0)
        if guess is None:
            st.warning("Store Location column was not auto-detected - please check the selection.")
        locations = [clean(v) for v in df[column]]
        name = os.path.splitext(up.name)[0]

    total = len(locations)
    locations = [v for v in locations if v]
    if not locations:
        if total:
            st.warning("No location values found.")
        return
    if source != "Type manually" and total > len(locations):
        st.warning(f"{total - len(locations)} blank row(s) skipped.")

    try:
        st.subheader("👁️ Preview (first sticker)")
        with st.container(border=True):
            st.image(preview_image(generate_pdf(locations[:1], arrow)), width=750)
        pdf = generate_pdf(locations, arrow)
    except Exception as e:
        st.error(f"❌ Error: {e}")
        return

    st.success(f"✅ {len(locations)} sticker(s) ready")
    st.download_button("📥 Download PDF", pdf, file_name=f"Location_Labels_{name}.pdf",
                       mime="application/pdf", type="primary")


if __name__ == "__main__":
    main()
