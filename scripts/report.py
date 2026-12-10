"""Build the project report from a single committed PostgreSQL snapshot."""

import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, Preformatted, Table, TableStyle

from project import DATABASE, PORT, ROOT, psql


def read_results():
    queries = {
        "change": "SELECT * FROM hk.industry_change WHERE industry_level IN ('main','subindustry') ORDER BY industry_code",
        "common": "SELECT * FROM hk.shared_years ORDER BY year",
        "trend": "SELECT * FROM hk.workforce_trend ORDER BY frequency, year, quarter",
        "people": "SELECT * FROM hk.workforce_change ORDER BY span, age_group, sex_group",
        "gap": "SELECT * FROM hk.workforce_sex_gap WHERE frequency='annual' ORDER BY year",
        "example": """SELECT * FROM hk.workforce_profile WHERE period_id='2025Q4'
                      AND age_group='15-24' AND sex_group='M'""",
        "status": """SELECT status_code,count(*) AS n FROM hk.industry_observation
                     GROUP BY status_code ORDER BY status_code""",
        "n": """SELECT (SELECT count(*) FROM hk.industry_observation) AS industry,
                       (SELECT count(*) FROM hk.workforce_observation) AS workforce""",
        "choice": "SELECT * FROM hk.forecast_choice",
        "scores": "SELECT * FROM hk.forecast_validation WHERE series='pooled'",
        "path": "SELECT * FROM hk.forecast_path WHERE phase='outlook' ORDER BY h,series",
        "total": "SELECT * FROM hk.total_outlook ORDER BY phase,h",
        "fgap": "SELECT * FROM hk.forecast_sex_gap WHERE phase='outlook' ORDER BY h",
        "last_mix": """SELECT age_group,sex_group,employed_k,sector_share_pct FROM hk.workforce_profile
                       WHERE period_id=(SELECT max(period_id) FROM hk.workforce_trend WHERE frequency='quarterly')""",
    }
    script = ["BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;"]
    for query in queries.values():
        script.append(f"SELECT coalesce(jsonb_agg(to_jsonb(q)), '[]'::jsonb) FROM ({query}) AS q;")
    script.append("COMMIT;")
    raw = subprocess.check_output([*psql(), "-qAt", "-f", "-"], input="\n".join(script), text=True)
    lines = raw.splitlines()
    if len(lines) != len(queries):
        raise RuntimeError("Incomplete SQL report snapshot")
    return {name: json.loads(line) for name, line in zip(queries, lines)}


def raw_rows(table):
    with (ROOT / "data/raw" / f"Table {table}.csv").open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


INK, TEAL, MUTE, GRID = "#152F3A", "#086C68", "#4A6068", "#D4E0DF"
PAPER, LIGHT = "#FFFFFF", "#EDF5F3"
MODELS = {"last": "Last value", "seasonal": "Same quarter", "mean4": "Four-quarter mean",
          "trend12": "12-quarter trend"}
AGE = {"15-24": "15-24", "25-39": "25-39", "40_and_over": "40+"}
SEX = {"F": "Women", "M": "Men"}
SECTORS = {"1": "Financial services", "2": "Tourism", "3": "Trading and logistics",
           "4": "Professional and other support"}


def num(value, decimals=1, signed=False):
    if value is None:
        return "n/a"
    return format(value, f"{'+' if signed else ''},.{decimals}f")


class Report:
    def __init__(self, path):
        import reportlab
        fonts = Path(reportlab.__file__).parent / "fonts"
        pdfmetrics.registerFont(TTFont("ProjectSans", str(fonts / "Vera.ttf")))
        pdfmetrics.registerFont(TTFont("ProjectSansBold", str(fonts / "VeraBd.ttf")))
        pdfmetrics.registerFontFamily("ProjectSans", normal="ProjectSans", bold="ProjectSansBold")
        title_face = Path("/System/Library/Fonts/Supplemental/Georgia Bold.ttf")
        self.title_font = "ProjectSansBold"
        if title_face.exists():
            pdfmetrics.registerFont(TTFont("ProjectSerif", str(title_face)))
            self.title_font = "ProjectSerif"
        code_face = Path("/System/Library/Fonts/Supplemental/Courier New.ttf")
        self.code_font = "ProjectSans"
        if code_face.exists():
            pdfmetrics.registerFont(TTFont("ProjectMono", str(code_face)))
            self.code_font = "ProjectMono"
        self.c = Canvas(str(path), pagesize=A4, pageCompression=1)
        self.c.setTitle("Hong Kong's Key Industries | Economic Contribution, Workforce Transformation and Outlook")
        self.c.setAuthor("Hong Kong employment project")
        self.c.setSubject("Metadata-based cleaning, industry analysis and validated employment forecasts")
        self.c.setCreator("HK employment project using PostgreSQL and ReportLab")
        self.w, self.h = A4
        self.left, self.right = 46, self.w - 46
        self.width = self.right - self.left
        self.page = 0

    def start(self, part, title, intro):
        if self.page:
            self.c.showPage()
        self.page += 1
        self.y = self.h - 49
        self.c.setFillColor(colors.HexColor(TEAL))
        self.c.setFont("ProjectSansBold", 8.4)
        self.c.drawString(self.left, self.y, part.upper())
        self.c.setStrokeColor(colors.HexColor(GRID))
        self.c.line(self.left, 41, self.right, 41)
        self.c.setFont("ProjectSans", 8.2)
        self.c.setFillColor(colors.HexColor(MUTE))
        self.c.drawString(self.left, 26, "Hong Kong's Key Industries     /     Census and Statistics Department extracts")
        self.c.drawRightString(self.right, 26, str(self.page))
        self.y -= 17
        self.para(title, size=25, leading=30, font=self.title_font, space=8)
        self.para(intro, size=11.5, leading=15.5, color=MUTE, space=17)
        self.c.bookmarkPage(f"p{self.page}")
        self.c.addOutlineEntry(title, f"p{self.page}", 0)

    def fit(self):
        if self.y < 48:
            raise ValueError(f"Report page {self.page} exceeded its content area ({self.y:.0f})")

    def para(self, text, *, size=9.9, leading=14.0, font="ProjectSans", color=INK, space=8):
        style = ParagraphStyle("text", fontName=font, fontSize=size, leading=leading,
                               textColor=colors.HexColor(color))
        p = Paragraph(text, style)
        _, height = p.wrap(self.width, self.h)
        self.y -= height
        p.drawOn(self.c, self.left, self.y)
        self.y -= space
        self.fit()

    def heading(self, title):
        self.y -= 3
        self.para(title, size=13.0, leading=17, font="ProjectSansBold", color=TEAL, space=5)

    def note(self, text):
        self.para(text, size=9, leading=12.3, color=MUTE, space=10)

    def code(self, text):
        style = ParagraphStyle("code", fontName=self.code_font, fontSize=9, leading=12,
                               textColor=colors.HexColor(INK))
        block = Preformatted(text, style)
        inset = 8
        _, height = block.wrap(self.width - 2 * inset, self.h)
        bottom = self.y - height - 2 * inset
        self.c.setFillColor(colors.HexColor(LIGHT))
        self.c.rect(self.left, bottom, self.width, height + 2 * inset, fill=1, stroke=0)
        block.drawOn(self.c, self.left + inset, bottom + inset)
        self.y = bottom - 10
        self.fit()

    def table(self, headers, rows, widths, left_cols=(0,), size=9.2):
        data = []
        for i, row in enumerate([headers, *rows]):
            cells = []
            for j, value in enumerate(row):
                style = ParagraphStyle("cell", fontName="ProjectSansBold" if i == 0 else "ProjectSans",
                    fontSize=size - 0.4 if i == 0 else size, leading=size + 2.7,
                    textColor=colors.HexColor(TEAL if i == 0 else INK),
                    alignment=TA_LEFT if j in left_cols else TA_RIGHT)
                cells.append(Paragraph(escape(str(value)), style))
            data.append(cells)
        table = Table(data, colWidths=[self.width * w / sum(widths) for w in widths],
                      style=TableStyle([
                          ("VALIGN", (0,0), (-1,-1), "MIDDLE"), ("BACKGROUND", (0,0), (-1,0), colors.HexColor(LIGHT)),
                          ("LINEBELOW", (0,0), (-1,-1), 0.35, colors.HexColor(GRID)),
                          ("LEFTPADDING", (0,0), (-1,-1), 5), ("RIGHTPADDING", (0,0), (-1,-1), 5),
                          ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 4)]))
        _, height = table.wrap(self.width, self.h)
        self.y -= height
        table.drawOn(self.c, self.left, self.y)
        self.y -= 10
        self.fit()

    def yoy_chart(self, rows):
        rows = [r for r in rows if r["yoy_pct"] is not None]
        ys = [r["yoy_pct"] for r in rows]
        lo, hi = min(0, math.floor(min(ys) / 5) * 5), max(5, math.ceil(max(ys) / 5) * 5)
        x, end, top, bottom = self.left + 33, self.right - 10, self.y - 7, self.y - 101
        def y(value):
            return bottom + (value - lo) / (hi - lo) * (top - bottom)
        self.c.setFont("ProjectSans", 8)
        for tick in range(lo, hi + 1, 5):
            self.c.setFillColor(colors.HexColor(MUTE))
            self.c.drawRightString(x - 5, y(tick) - 3, f"{tick}%")
            self.c.setStrokeColor(colors.HexColor(MUTE if tick == 0 else GRID))
            self.c.setLineWidth(0.6 if tick == 0 else 0.35)
            self.c.line(x, y(tick), end, y(tick))
        path = self.c.beginPath()
        for i, row in enumerate(rows):
            at = x + (end - x) * i / (len(rows) - 1)
            (path.moveTo if i == 0 else path.lineTo)(at, y(row["yoy_pct"]))
            if i in (0, len(rows) // 3, 2 * len(rows) // 3, len(rows) - 1):
                self.c.drawCentredString(at, bottom - 13, row["period_id"])
        self.c.setStrokeColor(colors.HexColor(TEAL))
        self.c.setLineWidth(1.8)
        self.c.drawPath(path)
        self.y = bottom - 25
        self.fit()


def overview(p, d):
    change = {r["industry_code"]: r for r in d["change"]}
    finance = change["ind_KEY_IND_1"]
    common = d["common"]
    total_choice = next(r for r in d["choice"] if r["axis"] == "total")
    whole = next(r for r in d["people"] if r["span"] == "full history" and
                 r["sex_group"] == "BOTH_SEXES" and r["age_group"] == "40_and_over")
    future = [r for r in d["total"] if r["phase"] == "outlook"]
    p.start("Project overview", "Hong Kong's Key Industries",
            "Economic contribution, employment efficiency and workforce transformation. "
            "An eight-quarter outlook for finance and related business services follows the historical analysis.")
    p.heading("Key findings")
    p.para(f"<b>Industry performance.</b> Financial services generated HK&#36;{num(finance['va_hkd_m']/1000)} billion in "
           f"{finance['last_year']}, or {num(finance['gdp_share_pct'])}% of GDP at basic prices. From "
           f"{finance['first_year']} to {finance['last_year']}, "
           f"its nominal value added changed by {num(finance['va_growth_pct'],1,True)}% and employment by "
           f"{num(finance['employment_growth_pct'],1,True)}%.")
    p.para(f"<b>Workforce composition.</b> In the broader survey sector, people aged 40+ accounted for "
           f"{num(whole['first_share_pct'])}% of employment in {whole['first_year']} and "
           f"{num(whole['last_share_pct'])}% in {whole['last_year']}. Composition and headcounts come from "
           "the General Household Survey.")
    p.para(f"<b>Forecast validation.</b> The {MODELS[total_choice['model']].lower()} model had the lowest "
           "development mean absolute error (MAE) for total employment. Across the eight held-out quarters, "
           f"its MAE was {num(total_choice['holdout_mae_k'], 2)} thousand people, compared with "
           f"{num(total_choice['seasonal_holdout_mae_k'], 2)} thousand for the seasonal baseline. From "
           f"{future[0]['origin_id']}, it projects {num(future[-1]['point_k'])} thousand in {future[-1]['period_id']}.")
    p.heading("How the two sources connect")
    p.para("Table 655-82101 describes the four key industries. Financial services combines banking, insurance "
           "and other finance. Table 210-06306 groups financing, insurance, real estate, professional and "
           "business services under industry code 6. The overlap motivates a workforce case study. "
           "The classifications support parallel comparisons during the four shared years.")
    p.table(["Year","Financial services VA, HK$bn","Financial services jobs, '000","Professional / support jobs, '000","Broad survey sector jobs, '000"],
            [[r["year"],num(r["financial_va_hkd_m"]/1000),num(r["financial_jobs"]/1000),
              num(r["professional_support_jobs"]/1000),num(r["broad_sector_employed_k"])] for r in common],
            [47,98,105,125,120])
    p.note("The first three measures are from Table 655. The last is from Table 210. Adding the counts across tables would double-count overlapping activities. All forecasts refer to the broad survey sector.")
    common40 = next(r for r in d["people"] if r["span"] == "shared years" and
                    r["age_group"] == "40_and_over" and r["sex_group"] == "BOTH_SEXES")
    p.para(f"Across {common40['first_year']}-{common40['last_year']}, nominal VA per worker in financial services "
           f"changed by {num(finance['va_per_worker_growth_pct'],1,True)}%. Across the same years, the share of "
           f"workers aged 40+ changed by {num(common40['share_change_pp'],1,True)} pp in the broader survey sector.")
    p.note("The outlook extends historical employment patterns. Changes in policy, migration, prices or the "
           "economy can shift employment. Explaining the causes of demographic change requires evidence "
           "beyond these two datasets.")
    p.heading("Reading the report")
    p.para("Pages 2-3 trace both cleaning notebooks. Pages 4-6 cover industries, employment and demographics. "
           "Pages 7-8 show validation and projections. Pages 9-10 cover the SQL refresh, source files and DBeaver. "
           "Page 11 gives the queries behind the three README findings.")


def cleaning(p, d):
    statuses = {r["status_code"]:r["n"] for r in d["status"]}
    p.start("Data preparation / Table 655-82101", "From source codes to measures",
            "Metadata is the publisher's codebook for a table. It defines variables, units, classifications and notes attached to individual values.")
    p.heading("Read the source and its codebook together")
    p.para("The notebook reads Table 655-82101.csv as text and opens Table_meta 655-82101.csv, its companion "
           "codebook. This preserves identifiers and intentional blanks. It requires the expected columns, "
           "checks the source key (industry, year, variable, presentation) and parses numeric fields explicitly. "
           "Pandas Int64 stores years and status codes as integers while allowing a missing status. "
           "The export keeps the original codes beside their readable labels.")
    p.heading("How the metadata mapping works")
    p.para("Each codebook is a single CSV containing several tables. <b>read_section()</b> finds a title "
           "whose other cells are blank, uses row positions to find its header and the next section, then checks "
           "the header names before reading the data rows between them. Each lookup key must have one definition. "
           "A many-to-one left join keeps every observation and checks for unmatched codes and extra rows.")
    p.table(["Codebook section at first use","What it supplies to the observation"],
            [["Statistical Variable", "Meaning of the measured quantity, such as value added at current prices."],
             ["Statistical Variable Presentation","Unit and representation for a variable/presentation pair. Two variables can share the same percentage presentation code."],
             ["Classification Code","Official description for each industry identifier. Codes distinguish identical names under different parents."],
             ["Classification Code Group and Parent-and-Child Relationship","Published levels and the link from each child to its parent. There are four main industries, nine subindustries, 14 detailed activities and a separate aggregate."],
             ["Special Display Value","Meaning of a status attached to a reported value or a blank."]],
            [178,325],left_cols=(0,1))
    p.heading("Why take definitions directly from metadata?")
    p.para("Prop_1dp_%_n means a percentage with one decimal place. Paired with the value-added variable it "
           "identifies GDP share. Paired with the employment variable it identifies employment share. Reading "
           "both keys from the codebook keeps units, labels and parent links tied to the release. The project "
           "defines short analysis names such as gdp_share and explicitly checks the expected coverage.")
    p.para(f"<b>Publication checks.</b> Status 84 marks {statuses.get(84,0)} blank value below HK$50 million. "
           f"Status 208 marks {statuses.get(208,0)} shares displayed as 0% because they are below 0.05%. "
           "Both appear for inbound tourism retail trade in 2021, on value added and employment share "
           "respectively. SQL leaves ratios and share changes blank when a required share carries status 208.")
    p.note("The notebook checks shares from 0% to 100%, whole-person employment and every combination of "
           f"28 industry codes, four years and four measures. The {d['n'][0]['industry']:,}-row export has "
           "one row per industry_code, year and metric. Codes distinguish activities that share a name.")

    source = raw_rows("210-06306")
    ref = next(r for r in source if (r["CCYY"],r["Q"],r["MIND"],r["AGE"],r["SEX"],r["STAT_PRES"])
               == ("2025","4","","15-24","M","Raw_K_1dp_per_n"))
    example = d["example"][0]
    p.start("Data preparation / Table 210-06306", "Who is in the denominator?",
            "One row describes a main-employment industry, reporting period, age group, sex and measure. Published counts are in thousands of persons.")
    p.heading("Interpret blanks before filtering")
    p.para("Table_meta 210-06306.csv is the workforce codebook. Its variable and presentation sections define "
           "employed persons and their measures. Classification Code assigns labels separately within industry "
           "(MIND), age (AGE) and sex (SEX). Special Display Value explains withheld estimates.")
    p.table(["Source field","Meaning in this table","Cleaning decision"],
            [["Blank quarter","Official annual estimate","Keep annual and quarterly records in separate series."],
             ["Blank industry","All industries","Keep as a temporary reference for matching denominators."],
             ["Blank age / sex","All ages / both sexes","Retain source blanks and label the totals ALL_AGES and BOTH_SEXES."],
             ["Blank value + status 6","Withheld for sampling error","Preserve the missing value and attach the publisher's note."]],
            [100,145,258],left_cols=(0,1,2))
    p.heading("Two percentages from the same 2025Q4 count")
    p.para(f"Men aged 15-24 in the broad sector numbered <b>{num(example['employed_k'])} thousand</b>. "
           f"Across all Hong Kong industries there were {num(float(ref['OBS_VALUE']))} thousand employed men "
           f"of that age. Their published industry share was <b>{num(example['published_industry_share_pct'])}%</b>. "
           f"Dividing the same {num(example['employed_k'])} by the sector's {num(example['sector_k'])} thousand "
           f"workers gives <b>{num(example['sector_share_pct'])}%</b> of its workforce. Part 2 uses this second denominator.")
    p.heading("Verify coverage, rounding and preserved values")
    p.para(f"The notebook checks the full {len(source):,}-row source for status/value agreement "
           f"({sum(r['SD_VALUE']=='6' for r in source):,} withheld rows). It then validates sector 6 and the "
           "all-industry reference across 18 annual and 73 quarterly periods. Each period has four age scopes, "
           "three sex scopes and two measures. Nullable Int64 keeps Q as an integer with a blank for annual rows. "
           "The period_id separates a year such as 2025 from a quarter such as 2025Q4.")
    p.para("A reported count to one decimal place can differ from the underlying count by up to 0.05 thousand. "
           "The check uses those bounds for the numerator and denominator and allows 0.05 percentage points "
           "for the published share. It checks sex and age subtotals against official totals where all component "
           "counts are available. Annual levels come directly from the annual survey series.")
    p.para(f"The export contains only sector 6 ({d['n'][0]['workforce']:,} rows), keyed by industry, period_id, "
           "age group, sex group and metric. Both notebooks compare the typed source fields by key. They write "
           "a temporary CSV, reread it with explicit types and replace the processed file after an exact match.")


def industries(p, d):
    sectors = {r["industry_code"].removeprefix("ind_KEY_IND_"):r for r in d["change"]}
    mains = [(label, sectors[k]) for k,label in SECTORS.items()]
    start, end = mains[0][1]["first_year"], mains[0][1]["last_year"]
    finance = sectors["1"]
    p.start("Part 1 / Industry performance", "Economic contribution and jobs",
            "The SQL view pairs the four published measures into one row per industry code and year. "
            f"Compare only the four rows tagged main in each year from {start} to {end}.")
    p.heading(f"Size and employment efficiency in {end}")
    p.table(["Industry","VA, HK$bn","GDP share, %","Jobs, '000","Job share, %","HK$m per worker","Share ratio"],
            [[label,num(r["va_hkd_m"]/1000),num(r["gdp_share_pct"]),num(r["employment"]/1000),
              num(r["employment_share_pct"]),num(r["va_per_worker_hkd"]/1e6,2),num(r["gdp_to_employment_share"],2)]
             for label,r in mains],[120,58,62,65,59,75,56])
    p.note(f"Financial services produced HK${num(finance['va_hkd_m']/1000)}bn in nominal value added (VA) "
           f"with {num(finance['employment']/1000)} thousand jobs, giving "
           f"HK${num(finance['va_per_worker_hkd']/1e6,2)}m per worker. Dividing "
           f"{num(finance['gdp_share_pct'])}% of basic-price GDP by {num(finance['employment_share_pct'])}% of jobs "
           f"gives a share ratio of {num(finance['gdp_to_employment_share'],2)}. Prices and activity mix can affect "
           "nominal VA per worker.")
    p.heading(f"Change from {start} to {end}")
    p.table(["Industry","VA change, HK$bn","VA CAGR, %","Job change, '000","VA/worker change, %","GDP share change, pp","Job share change, pp"],
            [[label,num(r["va_change_hkd_m"]/1000,1,True),num(r["va_cagr_pct"],1,True),
              num(r["jobs_change"]/1000,1,True),num(r["va_per_worker_growth_pct"],1,True),
              num(r["gdp_share_change_pp"],1,True),num(r["employment_share_change_pp"],1,True)]
             for label,r in mains],[105,69,55,66,65,69,66],size=8.8)
    p.note(f"YoY uses the previous year within each industry. CAGR takes the endpoint ratio to the power "
           f"1/{end-start} and subtracts one. Financial services' GDP share changed from "
           f"{num(finance['gdp_share_pct']-finance['gdp_share_change_pp'])}% to {num(finance['gdp_share_pct'])}%, "
           f"a difference of {num(finance['gdp_share_change_pp'],1,True)} percentage points (pp).")
    p.para("<b>Historical momentum.</b> " + ". ".join(f"{label} ({r['historical_momentum'].lower()})" for label,r in mains)
           + ". The labels use endpoint VA and job changes across the four observed years.")
    p.heading("Which subindustries explain the differences?")
    def va(k):
        value = sectors[k]["va_change_hkd_m"]/1000
        return f"{'+' if value >= 0 else '-'}HK&#36;{num(abs(value))}bn"
    p.para(f"<b>Finance.</b> The changes in VA were {va('1A')} in banking, {va('1B')} in insurance "
           f"and {va('1C')} in other finance. Banking alone added more VA than the parent industry's net gain. "
           "The divergence in output and jobs motivates the workforce case study.")
    p.para(f"<b>Trading and logistics.</b> VA changed by {va('3A')} in trading and {va('3B')} in logistics. "
           f"<b>Professional and other support.</b> The corresponding changes were "
           f"{va('4A')} in professional services and {va('4B')} in other support.")
    p.para(f"<b>Tourism.</b> Inbound tourism added {num(sectors['2A']['jobs_change']/1000)} thousand jobs and "
           f"outbound tourism added {num(sectors['2B']['jobs_change']/1000)} thousand. Sector-wide percentage "
           f"growth starts from a small base of HK&#36;{num((sectors['2']['va_hkd_m']-sectors['2']['va_change_hkd_m'])/1000)}bn in VA.")


def workforce(p, d):
    annual = [r for r in d["trend"] if r["frequency"] == "annual"]
    quarters = [r for r in d["trend"] if r["frequency"] == "quarterly"]
    latest = quarters[-1]
    low, high = min(quarters,key=lambda r:r["employed_k"]), max(quarters,key=lambda r:r["employed_k"])
    yoy = [r for r in quarters if r["yoy_pct"] is not None]
    rise, fall = max(yoy,key=lambda r:r["yoy_pct"]), min(yoy,key=lambda r:r["yoy_pct"])
    turn = next(r for r in reversed(quarters) if r["turning_point"])
    annual_high, annual_low = max(annual,key=lambda r:r["employed_k"]),min(annual,key=lambda r:r["employed_k"])
    p.start("Part 2 / Workforce case study", "Employment through the cycle",
            "The General Household Survey classifies employed people by industry of main employment. "
            "Part 2 follows the broad finance and business-services sector.")
    p.heading("Annual employment")
    p.table(["Official annual estimate","Employed, '000","YoY change, %"],
            [[r["year"],num(r["employed_k"]),num(r["yoy_pct"],1,True)] for r in annual
             if r["year"] in {annual[0]["year"],annual[-1]["year"],d["common"][0]["year"],d["common"][-1]["year"]}],
            [200,150,145])
    p.para(f"The annual low was {num(annual_low['employed_k'])} thousand in {annual_low['year']}. "
           f"The high was {num(annual_high['employed_k'])} thousand in {annual_high['year']}. "
           "These are published annual estimates. The SQL keeps the annual and quarterly series separate "
           "and calculates growth within each frequency.")
    p.heading("Quarterly employment growth, year on year")
    p.yoy_chart(quarters)
    p.note("YoY divides by the level four quarters earlier before subtracting one. Comparing the same season "
           "helps control for recurring patterns. QoQ uses the previous quarter to show recent movement.")
    p.table(["Observed feature","Quarter","Value"],
            [["Lowest quarterly level",low["period_id"],num(low["employed_k"])+" thousand"],
             ["Highest quarterly level",high["period_id"],num(high["employed_k"])+" thousand"],
             ["Strongest year-on-year growth",rise["period_id"],num(rise["yoy_pct"],2,True)+"%"],
             ["Weakest year-on-year growth",fall["period_id"],num(fall["yoy_pct"],2,True)+"%"],
             ["Most recent interior turning point",turn["period_id"],turn["turning_point"]]],
            [241,102,152])
    p.para(f"The final observation, <b>{latest['period_id']}</b>, is {num(latest['employed_k'])} thousand "
           f"({num(latest['yoy_pct'],2,True)}% YoY and {num(latest['qoq_pct'],2,True)}% QoQ). "
           "The two rates can point in different directions because they use different starting quarters. "
           "A local peak or trough requires a level strictly above or below both neighbouring periods. "
           "An endpoint requires a later observation before it can qualify.")

    groups = { (r["age_group"],r["sex_group"]):r for r in d["people"] if r["span"] == "full history" }
    sector = groups["ALL_AGES","BOTH_SEXES"]
    p.start("Part 2 / Workforce composition", "Who accounts for the change?",
            f"Official annual counts connect {sector['first_year']} to {sector['last_year']}. Every age or sex share below uses the sector's published total for that year.")
    p.heading("Age and sex margins")
    margin = [(a,groups[k,"BOTH_SEXES"]) for k,a in AGE.items()]
    margin += [(s,groups["ALL_AGES",k]) for k,s in SEX.items()]
    p.table(["Group",f"{sector['first_year']}, '000",f"{sector['last_year']}, '000","First share, %","Last share, %","Change, pp"],
            [[label,num(r["first_k"]),num(r["last_k"]),num(r["first_share_pct"]),num(r["last_share_pct"]),
              num(r["share_change_pp"],1,True)] for label,r in margin], [100,82,82,80,80,71])
    first, last = d["gap"][0],d["gap"][-1]
    p.para(f"The female-minus-male gap went from {num(first['female_minus_male_k'],1,True)} to "
           f"{num(last['female_minus_male_k'],1,True)} thousand, or from {num(first['female_minus_male_pp'],1,True)} "
           f"to {num(last['female_minus_male_pp'],1,True)} pp of sector employment. The sign identifies which group was larger.")
    p.heading("Six age-by-sex groups")
    rows = [(f"{AGE[a]}, {SEX[s].lower()}",groups[a,s]) for a in AGE for s in SEX]
    p.table(["Group","First, '000","Last, '000","Change, '000","Growth, %","Share change, pp","Growth contrib., pp"],
            [[label,num(r["first_k"]),num(r["last_k"]),num(r["change_k"],1,True),num(r["growth_pct"],1,True),
              num(r["share_change_pp"],1,True),num(r["contribution_to_sector_growth_pp"],1,True)] for label,r in rows],
            [105,65,65,66,61,69,64],size=8.9)
    p.note("Growth compares a group with its own starting headcount. Its contribution divides its headcount change by initial sector employment. The six contributions add to sector growth within rounding. A share change uses the sector denominator in both endpoint years.")
    leader, value = max(rows,key=lambda item:item[1]["change_k"])
    p.para(f"The largest absolute increase was among <b>{leader}</b> ({num(value['change_k'],1,True)} thousand). "
           f"Dividing that increase by the initial sector total of {num(sector['first_k'])} thousand explains its "
           f"{num(value['contribution_to_sector_growth_pp'],1,True)} pp contribution. For ageing within each sex, "
           "divide each age count by that sex's total. On this basis the 40+ share rose "
           f"{num(groups['40_and_over','F']['within_sex_age_share_change_pp'])} pp among women and "
           f"{num(groups['40_and_over','M']['within_sex_age_share_change_pp'])} pp among men. "
           "Following individuals through ageing, retirement or job changes would require longitudinal data.")
    short = next(r for r in d["people"] if r["span"]=="shared years" and r["age_group"]=="ALL_AGES" and r["sex_group"]=="BOTH_SEXES")
    p.para(f"<b>Back to the shared years.</b> From {short['first_year']} to {short['last_year']}, employment in the "
           f"broad sector changed by {num(short['change_k'],1,True)} thousand. The SQL comparison includes "
           "the same six groups for this shorter interval. The four-industry source has no age-by-sex value added.")


def forecasts(p, d):
    scores = {(r["phase"],r["axis"],r["model"]):r for r in d["scores"]}
    chosen = {r["axis"]:r for r in d["choice"]}
    test = [r for r in d["total"] if r["phase"]=="holdout"]
    outlook = [r for r in d["total"] if r["phase"]=="outlook"]
    train = [r for r in d["trend"] if r["frequency"]=="quarterly" and r["period_id"]<=test[0]["origin_id"]]
    folds = scores["development","total","seasonal"]["origins"]
    p.start("Part 3 / Forecast validation", "How the forecasts performed",
            "Historical momentum provides the economic context. All forecasting inputs are past quarterly employment counts from the broad survey sector.")
    p.heading("Simulate the information available at the time")
    p.para(f"Start with 32 available quarters from {train[0]['period_id']} through {train[31]['period_id']}. "
           f"Move the cutoff forward one quarter at a time through {train[30+folds]['period_id']}. "
           f"The {folds} cutoffs yield {folds*8} predictions per total model, with overlapping targets. "
           "Each fit uses only its own lookback window at that cutoff. The development targets end by "
           f"{test[0]['origin_id']}. The holdout is one eight-quarter path from {test[0]['period_id']} "
           f"through {test[-1]['period_id']}.")
    p.para("<b>Four candidates.</b> Last value repeats the latest count. Same quarter repeats the latest observed "
           "four-quarter seasonal pattern. Four-quarter mean repeats its recent average. The 12-quarter trend fits "
           "a straight line on the latest three years and floors negative forecasts at zero.")
    p.heading("Total employment model comparison")
    p.table(["Candidate","Development MAE, '000","Holdout MAE, '000","Holdout RMSE, '000","Holdout MAPE, %"],
            [[name,num(scores["development","total",m]["mae_k"],2),num(scores["holdout","total",m]["mae_k"],2),
              num(scores["holdout","total",m]["rmse_k"],2),num(scores["holdout","total",m]["mape_pct"],2)]
             for m,name in MODELS.items()], [129,92,90,92,92])
    p.note("MAE is the average absolute miss in thousands of people. RMSE gives more weight to large errors. MAPE averages the absolute miss relative to each actual value and excludes zero denominators.")
    better_on_test = [label.lower() for model, label in MODELS.items()
                      if scores["holdout","total",model]["mae_k"] < chosen["total"]["holdout_mae_k"]]
    p.para(f"The lowest development MAE selects <b>{MODELS[chosen['total']['model']].lower()}</b>. "
           "Keeping that choice fixed preserves the holdout as an independent test. "
           + (f"The holdout favours {', '.join(better_on_test)}, so read the selected path with caution."
              if better_on_test else "Compare its error with the seasonal reference to judge the outlook."))
    p.heading("Test the demographic breakdown as it will be published")
    p.para("Within each age or sex breakdown, divide each raw group forecast by the sum of its breakdown, "
           "then multiply by the selected total. This preserves predicted shares and makes the counts add up "
           "at each cutoff and horizon. Choose the model with the lowest pooled development MAE for each "
           "breakdown, giving equal weight to each group-quarter.")
    p.table(["Series","Selected method","Test MAE, '000","Seasonal MAE, '000","Interpretation"],
            [[axis.title(),MODELS[r["model"]],num(r["holdout_mae_k"],2),num(r["seasonal_holdout_mae_k"],2),
              r["status"]] for axis,r in [(s,chosen[s]) for s in ("total","age","sex")]],
            [56,106,84,91,158],left_cols=(0,1,4),size=8.9)
    p.note("The demographic benchmark repeats each group's raw same-quarter count. A breakdown whose pooled holdout error exceeds that benchmark is published as a conditional scenario. Individual groups may perform differently from their pooled result.")

    end = outlook[-1]
    coverage = sum(r["lower80_k"] <= r["actual_k"] <= r["upper80_k"] for r in test)
    p.start("Part 3 / Integrated outlook", "Eight quarters from the cutoff",
            f"Keep the selected methods and move the cutoff to {end['origin_id']}. Use each method's lookback "
            "window at that cutoff, then scale both demographic breakdowns to the new total path. "
            "Counts are in thousands.")
    p.heading("Total employment and uncertainty")
    p.table(["Quarter","Point estimate","Seasonal reference","Lower band","Upper band"],
            [[r["period_id"],num(r["point_k"]),num(r["seasonal_reference_k"]),num(r["lower80_k"]),num(r["upper80_k"])]
             for r in outlook],[90,105,114,93,93])
    p.note(f"For each horizon, use the 80th percentile of absolute development errors as the distance from "
           f"the point estimate, with a lower bound of zero. These bands covered {coverage} of {len(test)} "
           "quarters on a single holdout path. Overlapping development windows limit how much that result "
           "can tell us about future coverage.")
    p.para(f"By {end['period_id']} the point estimate is <b>{num(end['point_k'])} thousand</b>, with an empirical "
           f"range of {num(end['lower80_k'])}-{num(end['upper80_k'])} thousand. "
           + ("The selected last-value model projects a flat path. Its holdout error provides little support for a directional call."
              if chosen["total"]["model"]=="last" else "The seasonal reference shows how much the selected path differs from a simple benchmark."))
    p.heading("Age and sex outlook")
    groups = {(r["h"],r["series"]):r for r in d["path"]}
    gaps = {r["h"]:r for r in d["fgap"]}
    p.table(["Quarter","15-24","25-39","40+","Women","Men","Women - men"],
            [[r["period_id"],*[num(groups[r["h"],key]["point_k"]) for key in (*AGE,*SEX)],
              num(gaps[r["h"]]["female_minus_male_k"],1,True)] for r in outlook],
            [88,62,63,64,68,66,84],size=9)
    by_age = [groups[end["h"],key] for key in AGE]
    last_mix = {(r["age_group"],r["sex_group"]):r for r in d["last_mix"]}
    latest40 = last_mix["40_and_over","BOTH_SEXES"]["sector_share_pct"]
    p.para(f"At horizon eight, the age shares are {', '.join(num(r['share_pct'])+'%' for r in by_age)} "
           f"in ascending age order. The last observed 40+ share was {num(latest40)}%. "
           f"The female share reaches {num(groups[end['h'],'F']['share_pct'])}%, a female-minus-male gap of "
           f"{num(gaps[end['h']]['female_minus_male_pp'],1,True)} pp. The sex outlook is labelled "
           f"<b>{chosen['sex']['status'].lower()}</b>. The age and sex forecasts each partition the total. "
           "Part 2's six age-by-sex groups are historical. Rounded counts may differ slightly from their total.")


def reproduce(p):
    p.start("Implementation / Sources", "Reproduce the analysis in VS Code",
            "Open the hk_employment folder as the workspace. The default build task runs the notebooks, reloads PostgreSQL, checks the results and regenerates this report.")
    p.heading("One run from the raw files")
    p.para("Run <b>python3 scripts/project.py run</b> in the terminal, or use <b>Run Build Task</b> in VS Code. "
           "The local project database uses a private Unix socket and the current macOS account. "
           "Open the Hong Kong employment connection in the PostgreSQL extension to query the results.")
    p.table(["Stage","Executable file or database object","Purpose"],
            [["1. Clean","notebook/key_industries_cleaning.ipynb and notebook/workforce_demographics_cleaning.ipynb","Rebuild and verify both processed CSVs from their raw sources and codebooks."],
             ["2. Load","sql/00_load.sql","Check CSV headers and load typed observations with unique keys."],
             ["3. Compare industries","sql/01_industry.sql","Construct industry-year measures, growth and historical momentum. Filter on hierarchy level."],
             ["4. Describe the workforce","sql/02_workforce.sql","Separate frequencies, define internal shares, identify turning points and compare annual endpoints."],
             ["5. Test and project","sql/03_outlook.sql","Fit the candidates, test eight-step paths, reconcile age and sex and record uncertainty."],
             ["6. Verify and report","sql/04_checks.sql and scripts/report.py","Check periods, forecasts and totals. Read a committed database snapshot to build the PDF."]],
            [91,189,215],left_cols=(0,1,2),size=9)
    p.para("The runner calls sql/refresh.sql from the project root. It takes a PostgreSQL transaction lock and "
           "includes 00_load.sql through 04_checks.sql in order. The load uses psql's client-side copy command "
           r"(\copy), which reads both CSV paths relative to the project root. The forecast creates temporary "
           "tables that the last checks use in the same transaction.")
    p.para("Checks verify extract coverage, the separation of development and holdout targets, and that age "
           "and sex counts each reconcile to the projected total. A failure rolls back the refresh. The PDF "
           "generator reads one committed snapshot and replaces the previous PDF after generation.")
    p.heading("Source extracts and codebooks")
    for table, label in [("655-82101","Value added and employment in respect of the Four Key Industries"),
                         ("210-06306","Employed persons by industry of main employment, age and sex")]:
        url = f"https://www.censtatd.gov.hk/en/web_table.html?id={table}"
        p.para(f"<b>Hong Kong Census and Statistics Department, Table {table}.</b> {label}. "
               f"The source files are Table {table}.csv and Table_meta {table}.csv. "
               f"<link href='{url}' color='{TEAL}'>Open the official table</link>.")
    p.note("The bundled inputs identify the release used here. Source fingerprints (first 12 digits of SHA-256) "
           + " / ".join(f"{path.stem}: {hashlib.sha256(path.read_bytes()).hexdigest()[:12]}"
                        for path in sorted((ROOT/'data/raw').glob('Table*.csv'))) + ".")


def dbeaver(p, d):
    main_rows = 4 * len(d["common"])
    p.start("Implementation / DBeaver", "Check the database in DBeaver",
            "Use the desktop connection to browse the hk schema and query the published analysis.")
    p.heading("1. Start PostgreSQL and set up the connection")
    p.para(f"Run <b>python3 scripts/project.py start</b> from the project root. PostgreSQL listens on this "
           f"machine at 127.0.0.1:{PORT}. If the owner has no PostgreSQL password, run "
           r"<b>python3 scripts/project.py sql</b> and enter <b>\password</b> in psql. Choose the password "
           r"at the prompt, then type <b>\q</b> to exit.")
    p.table(["Field","Value"],
            [["Host", "127.0.0.1"], ["Port", PORT], ["Database", DATABASE],
             ["Username", "The database owner (your macOS username on the original setup)"],
             ["Password", "The PostgreSQL password for that owner"]],
            [117, 386], left_cols=(0,1), size=9)
    p.para("In DBeaver select <b>New Database Connection</b>, choose PostgreSQL, enter these values, "
           f"then select <b>Test Connection</b> and <b>Finish</b>. "
           f"<link href='https://dbeaver.com/docs/dbeaver/Create-Connection/' color='{TEAL}'>Connection help</link>.")
    p.heading("2. Check the server and project data")
    p.para("Open a new SQL script under the connection, paste the query and select <b>Execute SQL Statement</b>.")
    p.code("SELECT current_database() AS db, inet_server_port() AS port,\n"
           "       current_setting('data_directory') AS data_directory;")
    p.para(f"Expect <b>{DATABASE}</b>, port <b>{PORT}</b> and the project folder followed by "
           "<b>.local/postgres</b>. The data directory identifies the cluster on this machine.")
    p.code("SELECT count(*) AS industry_years FROM hk.industry_year\n"
           "WHERE industry_level = 'main';")
    p.para(f"Run this second query to check the analysis view. Expect a count of <b>{main_rows}</b>, "
           f"one row for each of the four main industries in each of the {len(d['common'])} years.")
    p.heading("3. Refresh from the SQL folder when needed")
    p.para("Replace the example folder with the absolute path to your checkout. Run the whole block using "
           "DBeaver's <b>Execute SQL Script natively</b> with psql as the local client. "
           f"<link href='https://dbeaver.com/docs/dbeaver/SQL-Execution/' color='{TEAL}'>SQL execution help</link>.")
    p.code("\\set ON_ERROR_STOP on\n"
           "\\cd '/path/to/hk_employment'\n"
           "BEGIN;\n"
           "\\i sql/refresh.sql\n"
           "COMMIT;")


def verify_findings(p, d):
    annual_years = [row["year"] for row in d["trend"] if row["frequency"] == "annual"]
    first_year, last_year = min(annual_years), max(annual_years)
    p.start("Implementation / SQL", "Verify the README findings",
            "Run these queries in the project database. Each uses the same industry, period and unit "
            "as the corresponding finding on page 1.")

    p.heading("1. Compare output and jobs in financial services")
    p.para("Table 655-82101 assigns a single code to the whole financial services industry. "
           "For each measure, the view divides the difference between the last and first annual values "
           "by its own starting value and multiplies by 100.")
    p.code("SELECT first_year, last_year,\n"
           "       round(va_growth_pct, 1) AS nominal_va_growth_pct,\n"
           "       round(employment_growth_pct, 1) AS jobs_growth_pct\n"
           "FROM hk.industry_change\n"
           "WHERE industry_code = 'ind_KEY_IND_1';")
    p.note("A positive output change alongside a negative job change raises nominal VA per worker. "
           "Page 4 breaks down the financial services result across banking, insurance and other finance.")

    p.heading("2. Recover both counts behind the age share")
    p.para("Use the official annual series for the broader sector in Table 210-06306. Both counts are in "
           "thousands of people. Divide employment at age 40 and over by employment across all ages "
           "in that sector and year, then multiply by 100.")
    p.code("SELECT year, employed_k, sector_k,\n"
           "       round(sector_share_pct, 1) AS age_40_plus_pct\n"
           "FROM hk.workforce_profile\n"
           "WHERE frequency = 'annual' AND sex_group = 'BOTH_SEXES'\n"
           f"  AND age_group = '40_and_over' AND year IN ({first_year}, {last_year})\n"
           "ORDER BY year;")
    p.note("The two rows give the starting and ending workforce mix. Subtracting the first percentage "
           "from the last gives the change in percentage points reported on page 6.")

    p.heading("3. Check the model choice against the seasonal baseline")
    p.para("The development MAE determines which model is carried forward. The two holdout columns "
           "then compare that model and the seasonal baseline against the same eight observed quarters.")
    p.code("SELECT model, round(development_mae_k, 2) AS dev_mae_k,\n"
           "       round(holdout_mae_k, 2) AS holdout_mae_k,\n"
           "       round(seasonal_holdout_mae_k, 2) AS seasonal_mae_k\n"
           "FROM hk.forecast_choice\n"
           "WHERE axis = 'total';")
    p.note("Each error is an average absolute miss in thousands of employed people. A smaller value "
           "means a closer forecast. Page 7 shows the development and holdout scores for all four candidates.")


def main(target):
    data = read_results()
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".hk-report-") as folder:
        temp = Path(folder) / target.name
        report = Report(temp)
        overview(report,data)
        cleaning(report,data)
        industries(report,data)
        workforce(report,data)
        forecasts(report,data)
        reproduce(report)
        dbeaver(report,data)
        verify_findings(report,data)
        report.c.save()
        temp.replace(target)
    print(f"Saved {report.page} pages to {target}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
