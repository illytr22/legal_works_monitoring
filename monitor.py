#!/usr/bin/env python3
"""
Lithuania (Vilnius-first) legal job monitor.

Looks for legal counsel / lawyer / compliance-type vacancies in Lithuania that
need English or Chinese, and e-mails every vacancy it has not seen before.

Sources: LinkedIn (public guest search), CVbankas.lt, CVonline.lt, CV.lt.
State: seen_jobs.json (committed back to the repo by the GitHub workflow).
"""
from __future__ import annotations

import html
import json
import os
import re
import smtplib
import sys
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import quote_plus, urljoin

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "seen_jobs.json"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9,lt;q=0.8"})
TIMEOUT = 30

# --------------------------------------------------------------------------- #
# What counts as a "legal" job (matched against the title)                    #
# --------------------------------------------------------------------------- #
LEGAL_TITLE_RE = re.compile(
    r"""(
        legal | lawyer | counsel | attorney | solicitor | barrister | paralegal |
        jurist | juristas | juristė | teisinink | teisės | advokat |
        compliance | regulatory | contract\s*manager | contracts?\s+specialist |
        privacy\s+officer | data\s+protection | \bDPO\b | \bAML\b | \bKYC\b |
        法务 | 法律 | 律师 | 合规
    )""",
    re.I | re.X,
)
# Titles that match the regex above but are clearly not what we want.
EXCLUDE_TITLE_RE = re.compile(
    r"(legal\s+entit|customer\s+support|call\s+cent|sales\s+manager|driver|vairuotoj)",
    re.I,
)

# Language detection
EN_RE = re.compile(
    r"(\benglish\s+(language|skills|is\s+(a\s+)?(must|required|essential)|at\s+(a\s+)?"
    r"(b2|c1|c2|high|good|advanced|professional|fluent)|level|proficiency|\(|[-–:])"
    r"|\b(fluent|fluency|good|excellent|very\s+good|proficient|strong|advanced|business|"
    r"professional|perfect|working|written\s+and\s+(spoken|oral)|spoken\s+and\s+written)"
    r"\s+(command\s+of\s+|knowledge\s+of\s+|level\s+of\s+|in\s+)?(the\s+)?english"
    r"|\b(in|and)\s+english\b|\benglish\s+and\s+lithuanian|lithuanian\s+and\s+english"
    r"|angl(ų|u)\s+kalb|angliškai|anglu\s+kalb)",
    re.I,
)
ZH_RE = re.compile(
    r"(chinese|mandarin|cantonese|kinų\s+kalb|kinu\s+kalb|中文|汉语|普通话|华语)", re.I
)
# An English-language title is itself a strong signal the job is in English.
LT_CHARS_RE = re.compile(r"[ąčęėįšųūž]", re.I)
LT_WORDS_RE = re.compile(
    r"\b(teisinink\w*|juristas|juristė|vadovas|vadovė|specialist[eė]s?|vyr\.|vyresnysis|"
    r"vyresnioji|skyriaus|darbuotoj\w*|patarėj\w*|padėjėj\w*)\b",
    re.I,
)

VILNIUS_RE = re.compile(r"vilni", re.I)
# "Core" legal roles (lawyer / counsel); everything else is compliance / AML etc.
CORE_LEGAL_RE = re.compile(
    r"(legal|lawyer|counsel|attorney|solicitor|paralegal|jurist|teisinink|advokat|法务|法律|律师)",
    re.I,
)


@dataclass
class Job:
    source: str
    id: str
    title: str
    company: str
    location: str
    url: str
    posted: str = ""
    languages: list[str] = field(default_factory=list)
    note: str = ""
    desc: str = field(default="", repr=False)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"

    @property
    def is_vilnius(self) -> bool:
        return bool(VILNIUS_RE.search(self.location or "")) or bool(
            VILNIUS_RE.search(self.title or "")
        )


def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def get(url: str, **kw) -> requests.Response:
    last = None
    for attempt in range(3):
        try:
            r = SESSION.get(url, timeout=TIMEOUT, **kw)
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r
        except requests.RequestException as e:  # noqa: PERF203
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


# --------------------------------------------------------------------------- #
# Sources                                                                     #
# --------------------------------------------------------------------------- #
LINKEDIN_KEYWORDS = [
    "legal counsel",
    "lawyer",
    "legal",
    "compliance",
    "paralegal",
    "Chinese legal",
]
LINKEDIN_LOCATIONS = ["Vilnius, Vilnius, Lithuania", "Lithuania"]


def src_linkedin() -> list[Job]:
    """LinkedIn public (guest) job search; no login needed."""
    jobs: dict[str, Job] = {}
    base = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    for loc in LINKEDIN_LOCATIONS:
        for kw in LINKEDIN_KEYWORDS:
            for start in (0, 25):
                # f_TPR=r604800 -> posted in the last 7 days
                url = (
                    f"{base}?keywords={quote_plus(kw)}&location={quote_plus(loc)}"
                    f"&f_TPR=r604800&start={start}"
                )
                try:
                    r = get(url)
                except RuntimeError as e:
                    print(f"  [linkedin] {e}", file=sys.stderr)
                    break
                soup = BeautifulSoup(r.text, "html.parser")
                cards = soup.select("li")
                if not cards:
                    break
                for li in cards:
                    card = li.select_one("[data-entity-urn]") or li
                    urn = card.get("data-entity-urn", "")
                    jid = urn.rsplit(":", 1)[-1] if urn else ""
                    a = li.select_one("a.base-card__full-link") or li.select_one("a")
                    href = (a.get("href") if a else "") or ""
                    if not jid:
                        m = re.search(r"-(\d{6,})", href)
                        jid = m.group(1) if m else ""
                    if not jid:
                        continue
                    title = clean(
                        (li.select_one(".base-search-card__title") or a or li).get_text()
                    )
                    company = clean(
                        (li.select_one(".base-search-card__subtitle") or li).get_text()
                    ) if li.select_one(".base-search-card__subtitle") else ""
                    location = clean(
                        li.select_one(".job-search-card__location").get_text()
                    ) if li.select_one(".job-search-card__location") else ""
                    t = li.select_one("time")
                    posted = t.get("datetime", "") if t else ""
                    jobs[jid] = Job(
                        "LinkedIn",
                        jid,
                        title,
                        company,
                        location,
                        f"https://www.linkedin.com/jobs/view/{jid}/",
                        posted,
                    )
                if len(cards) < 10:
                    break
                time.sleep(1.5)
    return list(jobs.values())


CVBANKAS_KEYWORDS = [
    "teisininkas",
    "teisininkė",
    "juristas",
    "legal",
    "lawyer",
    "counsel",
    "compliance",
    "atitikties",
]


def src_cvbankas() -> list[Job]:
    jobs: dict[str, Job] = {}
    for kw in CVBANKAS_KEYWORDS:
        for page in (1, 2):
            url = f"https://www.cvbankas.lt/?keyw={quote_plus(kw)}&page={page}"
            try:
                r = get(url)
            except RuntimeError as e:
                print(f"  [cvbankas] {e}", file=sys.stderr)
                break
            soup = BeautifulSoup(r.text, "html.parser")
            arts = soup.select("article.list_article")
            for art in arts:
                a = art.select_one("a.list_a") or art.select_one("a[href]")
                if not a:
                    continue
                href = urljoin("https://www.cvbankas.lt/", a.get("href", ""))
                m = re.search(r"-(\d+)(?:$|[/?#])", href)
                jid = m.group(1) if m else href
                title_el = art.select_one(".list_title") or art.select_one("h3")
                comp_el = art.select_one(".heading_secondary") or art.select_one(
                    ".dib.mt5"
                )
                city_el = art.select_one(".list_city") or art.select_one(
                    ".list_location"
                )
                jobs[jid] = Job(
                    "CVbankas",
                    jid,
                    clean(title_el.get_text() if title_el else a.get_text()),
                    clean(comp_el.get_text() if comp_el else ""),
                    clean(city_el.get_text() if city_el else ""),
                    href,
                )
            if len(arts) < 30:
                break
            time.sleep(1)
    return list(jobs.values())


CVONLINE_TOWNS = {540: "Vilnius"}  # CVonline town ids (only Vilnius needed)
CVONLINE_KEYWORDS = ["legal", "lawyer", "teisininkas", "counsel", "compliance", "juristas"]


def src_cvonline() -> list[Job]:
    """CVonline.lt public search API (used by their own web front-end)."""
    jobs: dict[str, Job] = {}
    for kw in CVONLINE_KEYWORDS:
        url = (
            "https://www.cvonline.lt/api/v1/vacancies-service/search"
            f"?limit=100&offset=0&keywords[]={quote_plus(kw)}"
            "&fuzzy=true&suitableForRefugees=false&isHourlySalary=false"
            "&isRemoteWork=false&isQuickApply=false&lang=en"
        )
        try:
            r = get(url, headers={"Accept": "application/json"})
            data = r.json()
        except Exception as e:  # noqa: BLE001
            print(f"  [cvonline] {kw}: {e}", file=sys.stderr)
            continue
        vacs = data.get("vacancies") or data.get("items") or []
        for v in vacs:
            if v.get("countryId") not in (None, 92):  # 92 = Lithuania
                continue
            jid = str(v.get("id"))
            loc = CVONLINE_TOWNS.get(v.get("townId"), "Lithuania")
            if v.get("remoteWork"):
                loc += f" ({(v.get('remoteWorkType') or 'remote').lower()})"
            jobs[jid] = Job(
                "CVonline",
                jid,
                clean(v.get("positionTitle") or v.get("title") or ""),
                clean(v.get("employerName") or ""),
                clean(loc or "Lithuania"),
                f"https://www.cvonline.lt/en/vacancy/{jid}",
                v.get("publishDate", "") or "",
                desc=clean(v.get("positionContent") or ""),
            )
        time.sleep(1)
    return list(jobs.values())


CVLT_KEYWORDS = ["teisininkas", "teisininkė", "legal", "lawyer", "juristas", "compliance", "atitikties"]


def src_cvlt() -> list[Job]:
    jobs: dict[str, Job] = {}
    for kw in CVLT_KEYWORDS:
        try:
            r = get("https://www.cv.lt/jobs", params={"search[keyword]": kw})
        except RuntimeError as e:
            print(f"  [cv.lt] {e}", file=sys.stderr)
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        for art in soup.select("article[data-component=jobad]"):
            try:
                jid = str(json.loads(art.get("data-props", "{}"))["job_id"])
            except (ValueError, KeyError):
                continue
            a = art.select_one("a[href] .job-title")
            a = a.find_parent("a") if a else None
            if not a:
                continue
            title = art.select_one(".job-title")
            comp = art.select_one(".job-company")
            loc = art.select_one(".job-location")
            jobs[jid] = Job(
                "CV.lt",
                jid,
                clean(title.get_text()),
                clean(comp.get_text() if comp else ""),
                clean(loc.get_text() if loc else ""),
                urljoin("https://www.cv.lt/", a.get("href", "")),
            )
        time.sleep(1)
    return list(jobs.values())


def _walk_dicts(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk_dicts(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk_dicts(v)


SOURCES = {
    "LinkedIn": src_linkedin,
    "CVbankas": src_cvbankas,
    "CVonline": src_cvonline,
    "CV.lt": src_cvlt,
}


# --------------------------------------------------------------------------- #
# Filtering                                                                   #
# --------------------------------------------------------------------------- #
def is_legal(job: Job) -> bool:
    return bool(LEGAL_TITLE_RE.search(job.title)) and not EXCLUDE_TITLE_RE.search(
        job.title
    )


def in_lithuania(job: Job) -> bool:
    if job.source != "LinkedIn":
        return True  # Lithuanian job boards
    loc = job.location.lower()
    return "lithuania" in loc or "lietuva" in loc or bool(VILNIUS_RE.search(loc)) or any(
        c in loc for c in ("kaunas", "klaipėda", "klaipeda", "šiauliai", "panevėžys")
    )


def title_is_english(title: str) -> bool:
    return not LT_CHARS_RE.search(title) and not LT_WORDS_RE.search(title)


def fetch_description(job: Job) -> str:
    """Return only the vacancy text (not site menus / footers)."""
    if job.desc:
        return job.desc
    url, sel = job.url, None
    if job.source == "LinkedIn":
        url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job.id}"
        sel = ".show-more-less-html__markup, .description__text"
    elif job.source == "CVbankas":
        sel = "#jobad_content_main, [itemprop=description], .jobad_txt"
    try:
        r = get(url)
    except RuntimeError:
        return ""
    soup = BeautifulSoup(r.text, "html.parser")
    for s in soup(["script", "style", "noscript", "header", "nav", "footer", "form", "select"]):
        s.decompose()
    node = soup.select_one(sel) if sel else None
    if node is None:
        node = soup.select_one("main") or soup.body or soup
    return clean(node.get_text(" "))


def detect_languages(job: Job) -> None:
    """Fill job.languages; fetches the detail page (only done for new jobs)."""
    langs: list[str] = []
    if ZH_RE.search(job.title):
        langs.append("Chinese")
    if title_is_english(job.title):
        langs.append("English (title)")
    desc = fetch_description(job)
    if len(desc) < 400:  # e.g. ad only links out to the employer's own ATS
        desc = ""
    if desc:
        if ZH_RE.search(desc) and "Chinese" not in langs:
            langs.append("Chinese")
        if EN_RE.search(desc) and not any(l.startswith("English") for l in langs):
            langs.append("English")
        elif title_is_english(job.title) and not LT_CHARS_RE.search(desc[:3000]):
            langs[langs.index("English (title)")] = "English"
    else:
        job.note = "未能读取职位描述，语言未知"
    job.languages = langs


def wanted(job: Job) -> bool:
    # English- or Chinese-speaking role, or description couldn't be read
    # (better a false alarm than a missed job).
    return bool(job.languages) or job.note.startswith("未能读取")


# --------------------------------------------------------------------------- #
# State & e-mail                                                              #
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"seen": {}}


def save_state(state: dict) -> None:
    # Forget entries older than ~180 days to keep the file small.
    cutoff = time.time() - 180 * 86400
    state["seen"] = {
        k: v for k, v in state["seen"].items() if v.get("ts", time.time()) >= cutoff
    }
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def render_email(jobs: list[Job], first_run: bool) -> tuple[str, str, str]:
    jobs = sorted(
        jobs,
        key=lambda j: (
            "Chinese" not in j.languages,
            not j.is_vilnius,
            not CORE_LEGAL_RE.search(j.title),
        ),
    )
    n = len(jobs)
    vil = sum(j.is_vilnius for j in jobs)
    prefix = "[初始快照] " if first_run else ""
    subject = f"{prefix}立陶宛法律岗位新增 {n} 个（Vilnius {vil} 个）"

    rows_html, rows_txt = [], []
    for j in jobs:
        badge = "📍Vilnius" if j.is_vilnius else "Lithuania"
        kind = "法律" if CORE_LEGAL_RE.search(j.title) else "合规/AML"
        badge = f"{badge}<br>{kind}" 
        langs = ", ".join(j.languages) or ("?" if j.note else "")
        extra = f" — {j.note}" if j.note else ""
        rows_html.append(
            f"<tr><td>{badge}</td>"  # badge is our own fixed text
            f'<td><a href="{html.escape(j.url)}"><b>{html.escape(j.title)}</b></a>'
            f"<br><small>{html.escape(j.company)} · {html.escape(j.location)}</small></td>"
            f"<td>{html.escape(langs)}{html.escape(extra)}</td>"
            f"<td>{html.escape(j.source)}</td></tr>"
        )
        rows_txt.append(
            f"- [{badge.replace('<br>', ' / ')}] {j.title} | {j.company} | {j.location} | {langs}{extra} | "
            f"{j.source}\n  {j.url}"
        )
    intro = (
        "首次运行：以下是当前在招的全部匹配岗位。之后只会推送新出现的岗位。"
        if first_run
        else "监控发现以下新发布的岗位："
    )
    body_html = f"""<html><body style="font-family:Arial,sans-serif">
<p>{intro}</p>
<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse">
<tr style="background:#eee"><th>地点</th><th>职位</th><th>语言</th><th>来源</th></tr>
{''.join(rows_html)}
</table>
<p style="color:#888;font-size:12px">legal_works_monitoring · {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC</p>
</body></html>"""
    body_txt = intro + "\n\n" + "\n".join(rows_txt)
    return subject, body_txt, body_html


def send_email(subject: str, body_txt: str, body_html: str) -> None:
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ["SMTP_USER"]
    pwd = os.environ["SMTP_PASSWORD"]
    to = [a.strip() for a in os.environ["EMAIL_TO"].split(",") if a.strip()]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = ", ".join(to)
    msg.attach(MIMEText(body_txt, "plain", "utf-8"))
    msg.attach(MIMEText(body_html, "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=60) as s:
            s.login(user, pwd)
            s.sendmail(user, to, msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=60) as s:
            s.starttls()
            s.login(user, pwd)
            s.sendmail(user, to, msg.as_string())


# --------------------------------------------------------------------------- #
def main() -> int:
    dry = "--dry-run" in sys.argv
    state = load_state()
    first_run = not state["seen"]

    collected: dict[str, Job] = {}
    ok_sources = 0
    for name, fn in SOURCES.items():
        try:
            found = fn()
            ok_sources += 1
            print(f"{name}: {len(found)} raw")
            for j in found:
                collected.setdefault(j.key, j)
        except Exception:  # noqa: BLE001
            print(f"{name}: FAILED", file=sys.stderr)
            traceback.print_exc()

    candidates = [j for j in collected.values() if is_legal(j) and in_lithuania(j)]
    print(f"legal & in Lithuania: {len(candidates)}")

    new_jobs: list[Job] = []
    now = time.time()
    for j in candidates:
        if j.key in state["seen"]:
            continue
        detect_languages(j)
        state["seen"][j.key] = {
            "ts": now,
            "title": j.title,
            "company": j.company,
            "url": j.url,
            "languages": j.languages,
            "notified": wanted(j),
        }
        if wanted(j):
            new_jobs.append(j)
        time.sleep(0.5)

    print(f"new matching jobs: {len(new_jobs)}")
    for j in new_jobs:
        print("  +", asdict(j))

    if new_jobs:
        subject, txt, htm = render_email(new_jobs, first_run)
        if dry:
            print("\n(dry run – not sending)\n", subject)
        elif not all(os.environ.get(k) for k in ("SMTP_USER", "SMTP_PASSWORD", "EMAIL_TO")):
            # Don't mark jobs as seen, otherwise they'd never be e-mailed.
            print("SMTP_USER / SMTP_PASSWORD / EMAIL_TO secrets are not set", file=sys.stderr)
            return 1
        else:
            send_email(subject, txt, htm)
            print("e-mail sent")

    if not dry:
        save_state(state)
    if ok_sources == 0:
        print("All sources failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
