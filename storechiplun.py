import os
import re
import tempfile
from io import BytesIO

import pandas as pd
import streamlit as st
import qrcode
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (Image, PageBreak, Paragraph, SimpleDocTemplate,
                                Table, TableStyle)

# ---------------------------------------------------------------------------
# Label type definitions
#   fields   : rows shown on the label (in order). "QR Code" is always last.
#   default_size : (width_cm, height_cm) - editable in the sidebar
# ---------------------------------------------------------------------------
LABEL_TYPES = {
    "Bin Flow Label": {
        "fields": ["Part No", "Part Description", "Family", "Store Location"],
        "default_size": (10.0, 7.5),
    },
    "Mid Rise Rack": {
        "fields": ["Part No", "Part Description", "Family", "Store Location"],
        "default_size": (10.0, 7.5),
    },
    "Secondary Storage": {
        "fields": ["Store Location"],
        "default_size": (10.0, 4.5),
    },
}

# Accepted Excel header names for each field (compared after removing
# spaces/underscores/symbols and upper-casing)
COLUMN_ALIASES = {
    "Part No": ["PARTNO", "PARTNUMBER", "PARTNUM", "PART", "PART#"],
    "Part Description": ["PARTDESCRIPTION", "DESCRIPTION", "PARTDESC", "DESC", "PARTNAME", "NAME"],
    "Family": ["FAMILY"],
    "Store Location": ["STORELOCATION", "STORELOC", "LOCATION", "LOC"],
}

LABEL_COL_STYLE = ParagraphStyle("lbl", fontName="Helvetica-Bold", fontSize=10, alignment=TA_LEFT, leading=11)
BORDER = colors.black


def norm(text):
    return re.sub(r"[^A-Z0-9#]", "", str(text).upper())


def detect_column(columns, field):
    """Return the original column name that best matches the field, else None."""
    normed = {col: norm(col) for col in columns}
    for alias in COLUMN_ALIASES[field]:
        for col, n in normed.items():
            if n == alias:
                return col
    for alias in COLUMN_ALIASES[field]:          # looser fallback
        for col, n in normed.items():
            if alias in n:
                return col
    return None


def clean(val):
    if val is None or (not isinstance(val, str) and pd.isna(val)):
        return ""
    s = str(val).strip()
    if s.lower() in ("nan", "none", "null"):
        return ""
    if re.fullmatch(r"\d+\.0", s):               # 12.0 -> 12
        s = s[:-2]
    return s


def make_qr(text, size):
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M,
                       box_size=10, border=1)
    qr.add_data(text)
    qr.make(fit=True)
    buf = BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    buf.seek(0)
    return Image(buf, width=size, height=size)


def fit_style(text, base_size, max_chars_per_line, min_size=6):
    """Shrink font for long text so it stays inside its cell."""
    size = base_size
    if len(text) > max_chars_per_line:
        size = max(min_size, base_size * max_chars_per_line / len(text) * 1.6)
        size = min(size, base_size)
    return ParagraphStyle("v", fontName="Helvetica-Bold" if base_size >= 12 else "Helvetica",
                          fontSize=size, leading=size + 1.5, alignment=TA_LEFT)


def build_label_table(label_type, values, width, height):
    """Build one label as a single bordered table."""
    cfg = LABEL_TYPES[label_type]
    fields = cfg["fields"]

    inner_w = width - 0.2 * cm - 12           # frame padding is 6pt each side
    inner_h = height - 0.2 * cm - 12
    col_w = [inner_w * 0.30, inner_w * 0.70]

    # Row heights
    row_heights_map = {
        "Part No": 0.9 * cm,
        "Part Description": 1.2 * cm,
        "Family": 0.65 * cm,
        "Store Location": 0.9 * cm if label_type == "Secondary Storage" else 0.65 * cm,
    }
    rows, heights = [], []
    for f in fields:
        txt = values.get(f, "")
        if f == "Part No":
            style = ParagraphStyle("pn", fontName="Helvetica-Bold", fontSize=13, leading=15)
        elif f == "Part Description":
            style = fit_style(txt, 9.5, 55)
        elif f == "Store Location" and label_type == "Secondary Storage":
            style = ParagraphStyle("sl", fontName="Helvetica-Bold", fontSize=13, leading=15)
        else:
            style = ParagraphStyle("v", fontName="Helvetica", fontSize=10, leading=12)
        safe = (txt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        rows.append([Paragraph(f, LABEL_COL_STYLE), Paragraph(safe, style)])
        heights.append(row_heights_map[f])

    qr_row_h = inner_h - sum(heights)
    qr_size = min(qr_row_h - 0.3 * cm, col_w[1] - 0.3 * cm)
    qr_text = values.get("_qr", "")
    rows.append([Paragraph("QR Code", LABEL_COL_STYLE), make_qr(qr_text, qr_size)])
    heights.append(qr_row_h)

    t = Table(rows, colWidths=col_w, rowHeights=heights)
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.8, BORDER),
        ("GRID", (0, 0), (-1, -1), 1.0, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, -1), (1, -1), "CENTER"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
    ]))
    return t


def generate_labels(df, label_type, colmap, width_cm, height_cm, out_path, progress=None):
    width, height = width_cm * cm, height_cm * cm
    doc = SimpleDocTemplate(out_path, pagesize=(width, height),
                            leftMargin=0.1 * cm, rightMargin=0.1 * cm,
                            topMargin=0.1 * cm, bottomMargin=0.1 * cm)
    fields = LABEL_TYPES[label_type]["fields"]
    elements = []
    total = len(df)
    for i, (_, row) in enumerate(df.iterrows()):
        values = {f: clean(row[colmap[f]]) for f in fields}
        if label_type == "Secondary Storage":
            values["_qr"] = values["Store Location"]
        else:
            values["_qr"] = "\n".join(f"{f}: {values[f]}" for f in fields)
        elements.append(build_label_table(label_type, values, width, height))
        if i < total - 1:
            elements.append(PageBreak())
        if progress:
            progress((i + 1) / total)
    doc.build(elements)
    return out_path


def read_table(path, name):
    if name.lower().endswith(".csv"):
        try:
            return pd.read_csv(path)
        except UnicodeDecodeError:
            return pd.read_csv(path, encoding="latin1")
    return pd.read_excel(path)


def main():
    st.set_page_config(page_title="Label Generator", page_icon="🏷️", layout="wide")
    st.title("🏷️ Label Generator")
    st.markdown("<p style='font-size:18px; font-style:italic; margin-top:-10px;'>"
                "Designed and Developed by Agilomatrix</p>", unsafe_allow_html=True)

    # ---- Sidebar: label type + size ----
    st.sidebar.header("Configuration")
    label_type = st.sidebar.selectbox("Label type", list(LABEL_TYPES.keys()))
    dw, dh = LABEL_TYPES[label_type]["default_size"]
    width_cm = st.sidebar.number_input("Label width (cm)", 2.0, 30.0, dw, 0.1, key=f"w_{label_type}")
    height_cm = st.sidebar.number_input("Label height (cm)", 2.0, 30.0, dh, 0.1, key=f"h_{label_type}")
    fields = LABEL_TYPES[label_type]["fields"]
    st.sidebar.caption("Label contains: " + ", ".join(fields) + ", QR Code")

    st.header("📁 File Upload")
    up = st.file_uploader("Choose an Excel or CSV file", type=["xlsx", "xls", "csv"])
    if up is None:
        st.info("👆 Upload a file, then choose the label type in the sidebar.")
        st.subheader("Columns needed")
        st.markdown("- **Bin Flow Label / Mid Rise Rack:** Part No, Part Description, Family, Store Location\n"
                    "- **Secondary Storage:** Store Location")
        return

    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(up.name)[1]) as tmp:
        tmp.write(up.getvalue())
        in_path = tmp.name
    try:
        df = read_table(in_path, up.name)
    except Exception as e:
        st.error(f"Error reading file: {e}")
        return
    finally:
        try:
            os.unlink(in_path)
        except OSError:
            pass

    st.success(f"✅ {up.name}: {len(df)} rows")
    st.dataframe(df.head(5), use_container_width=True)

    # ---- Column mapping (auto-detected, can be changed) ----
    st.subheader("🔧 Column Mapping")
    options = list(df.columns)
    colmap, cols_ui = {}, st.columns(len(fields))
    for ui, f in zip(cols_ui, fields):
        guess = detect_column(options, f)
        idx = options.index(guess) if guess is not None else 0
        colmap[f] = ui.selectbox(f, options, index=idx, key=f"map_{label_type}_{f}")
    if any(detect_column(options, f) is None for f in fields):
        st.warning("Some columns were not auto-detected – please check the mapping above.")

    # ---- Generate ----
    st.subheader("🚀 Generate")
    if st.button(f"🏷️ Generate {label_type} PDF", type="primary"):
        bar = st.progress(0.0)
        out_path = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf").name
        try:
            generate_labels(df, label_type, colmap, width_cm, height_cm, out_path, bar.progress)
            with open(out_path, "rb") as fh:
                pdf = fh.read()
            st.success(f"✅ {len(df)} labels generated")
            st.download_button("📥 Download PDF", pdf,
                               file_name=f"{label_type.replace(' ', '_')}_{os.path.splitext(up.name)[0]}.pdf",
                               mime="application/pdf")
        except Exception as e:
            st.error(f"❌ Error: {e}")
            st.exception(e)
        finally:
            try:
                os.unlink(out_path)
            except OSError:
                pass


if __name__ == "__main__":
    main()
