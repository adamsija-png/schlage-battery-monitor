"""Schlage battery monitor — GitHub Actions version.

Same logic as the original PythonAnywhere script. Passwords come from
environment variables (GitHub Secrets), never from this file.
"""

import os
import smtplib
import logging
from pathlib import Path
from datetime import datetime, timedelta
from email.message import EmailMessage

import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

SCHLAGE_USERNAME = os.environ.get("SCHLAGE_USERNAME", "")
SCHLAGE_PASSWORD = os.environ.get("SCHLAGE_PASSWORD", "")
EMAIL_USER = os.environ.get("EMAIL_USER", "")
EMAIL_PASSWORD = os.environ.get("EMAIL_PASSWORD", "")

from pyschlage import Schlage, Auth

USERNAME = SCHLAGE_USERNAME
PASSWORD = SCHLAGE_PASSWORD

EMAIL_SENDER = EMAIL_USER
EMAIL_RECEIVER = EMAIL_USER

# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
FILE_PATH = BASE_DIR / "data.csv"
PLOT_FILE = BASE_DIR / "battery_plot.png"
README_FILE = BASE_DIR / "README.md"

LOCKS = ["gh", "main", "lockout"]

NAMES = {
    "gh": "Guest House",
    "main": "Main",
    "lockout": "Lockout",
}

COLORS = {
    "gh": "blue",
    "main": "orange",
    "lockout": "green",
}

DEFAULT_START_DATES = {
    "gh": pd.Timestamp("2025-11-29"),
    "main": pd.Timestamp("2026-01-28"),
    "lockout": pd.Timestamp("2026-01-28"),
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s: %(message)s",
)

# ============================================================
# SCHLAGE API
# ============================================================

def get_battery_levels():
    if not USERNAME or not PASSWORD:
        raise RuntimeError(
            "Set SCHLAGE_USERNAME and SCHLAGE_PASSWORD secrets."
        )

    results = {lock: None for lock in LOCKS}

    auth = Auth(USERNAME, PASSWORD)
    schlage = Schlage(auth)

    lock_names = {
        "Guest House": "gh",
        "Condo Main": "main",
        "Condo Lockout": "lockout",
    }

    for lock in schlage.locks():
        key = lock_names.get(lock.name)

        if key is None:
            logging.warning("Unknown lock: %s", lock.name)
            continue

        level = lock.battery_level

        if level is None:
            continue

        level = float(level)

        if 0 <= level <= 1:
            level *= 100

        pct = round(level)

        if 0 <= pct <= 100:
            results[key] = int(pct)
            logging.info("%s battery: %s%%", lock.name, pct)
        else:
            logging.warning(
                "Invalid battery reading for %s: %s", lock.name, level
            )

    if all(v is None for v in results.values()):
        raise RuntimeError("No battery readings received.")

    return results

# ============================================================
# CSV STORAGE
# ============================================================

def load_csv():
    columns = ["date"] + LOCKS

    if not FILE_PATH.exists():
        return pd.DataFrame(columns=columns)

    df = pd.read_csv(FILE_PATH)

    if "date" not in df.columns:
        raise ValueError("CSV is missing its date column.")

    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()
    df = df.dropna(subset=["date"]).copy()

    for col in LOCKS:
        if col not in df.columns:
            df[col] = float("nan")
        df[col] = pd.to_numeric(df[col], errors="coerce")
        df.loc[~df[col].between(0, 100), col] = float("nan")

    return (
        df[columns]
        .sort_values("date")
        .drop_duplicates("date", keep="last")
        .reset_index(drop=True)
    )


def append_today(df, data):
    df = df.copy()
    today = pd.Timestamp.today().normalize()

    if df.empty:
        df = pd.DataFrame(columns=["date"] + LOCKS)

    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()

    valid = {}
    for lock in LOCKS:
        value = data.get(lock)
        if value is None:
            continue
        value = float(value)
        if 0 <= value <= 100:
            valid[lock] = value

    if not valid:
        logging.warning("No new readings; preserving existing data.")
        return df

    mask = df["date"].eq(today)

    if mask.any():
        for lock, value in valid.items():
            df.loc[mask, lock] = value
        logging.info("Updated today's existing row.")
    else:
        row = {
            "date": today,
            **{lock: float("nan") for lock in LOCKS},
            **valid,
        }
        df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
        logging.info("Added today's readings.")

    return (
        df.sort_values("date")
        .drop_duplicates("date", keep="last")
        .reset_index(drop=True)
    )

# ============================================================
# BATTERY CYCLE DETECTION
# ============================================================

def get_cycle_start(series, lock):
    s = series.dropna().sort_index()
    if s.empty:
        return None
    jumps = s.diff()
    resets = jumps[jumps > 20].index
    if len(resets):
        return pd.Timestamp(resets[-1]).normalize()
    return DEFAULT_START_DATES[lock]


def get_current_cycle(series, lock):
    s = series.dropna().sort_index()
    if s.empty:
        return s
    start = get_cycle_start(s, lock)
    return s[s.index >= start]

# ============================================================
# NONLINEAR BATTERY MODEL
# ============================================================

MODEL_TABLE = [
    (86, 100, 0.233),
    (65, 86, 0.350),
    (45, 65, 0.400),
    (25, 45, 0.450),
    (0, 25, 0.500),
]


def get_segment_index(percent):
    for i, (low, high, _) in enumerate(MODEL_TABLE):
        if low <= percent <= high:
            return i
    return len(MODEL_TABLE) - 1


def calculate_historical_rates(series):
    totals = {i: {"days": 0, "drain": 0.0} for i in range(len(MODEL_TABLE))}
    s = series.dropna().sort_index()

    if len(s) < 2:
        return {i: row[2] for i, row in enumerate(MODEL_TABLE)}

    values = list(s.items())

    for i in range(1, len(values)):
        date1, p1 = values[i - 1]
        date2, p2 = values[i]
        days = (date2 - date1).days
        if days <= 0:
            continue
        drain = float(p1) - float(p2)
        if drain <= 0:
            continue
        midpoint = (float(p1) + float(p2)) / 2
        segment = get_segment_index(midpoint)
        totals[segment]["days"] += days
        totals[segment]["drain"] += drain

    rates = {}
    for i, (_, _, baseline) in enumerate(MODEL_TABLE):
        days = totals[i]["days"]
        drain = totals[i]["drain"]
        if days > 5:
            actual = drain / days
            rate = actual * 0.70 + baseline * 0.30
        elif i > 0:
            # No real history in this band (e.g. below the lowest level
            # ever observed): assume the same slope as the band above
            # instead of falling back to the flatter baseline.
            rate = rates[i - 1]
        else:
            rate = baseline
        rates[i] = max(rate, 0.01)

    return rates


def battery_rate(percent, rates):
    return rates[get_segment_index(percent)]

# ============================================================
# BATTERY PROJECTION
# ============================================================

def project_battery(last_date, last_percent, rates, max_days=400):
    dates, values = [], []
    current_date = pd.Timestamp(last_date).normalize()
    current_percent = float(last_percent)
    dates.append(current_date)
    values.append(current_percent)

    for _ in range(max_days):
        if current_percent <= 0:
            break
        current_percent -= battery_rate(current_percent, rates)
        current_date += timedelta(days=1)
        dates.append(current_date)
        values.append(max(0.0, current_percent))

    return dates, values


def days_until_level(percent, target, rates):
    current = float(percent)
    days = 0
    while current > target and days < 2000:
        current -= battery_rate(current, rates)
        days += 1
    return days

# ============================================================
# DISPLAY HELPERS
# ============================================================

def format_time(days):
    days = max(0, int(days))
    months = days // 30
    remaining = days % 30
    if months == 0:
        return f"{remaining}d"
    if remaining == 0:
        return f"{months}m"
    return f"{months}m {remaining}d"


def battery_color(percent):
    if percent > 60:
        return "green"
    if percent > 30:
        return "gold"
    return "red"

# ============================================================
# SUMMARY (shared by plot, README, email)
# ============================================================

def summarize(df):
    """Return a list of dicts, one per lock with data."""
    indexed = (
        df.set_index("date").sort_index()
        if not df.empty
        else pd.DataFrame(columns=LOCKS)
    )
    out = []
    for lock in LOCKS:
        full = indexed[lock].dropna().sort_index()
        if full.empty:
            continue
        current = get_current_cycle(full, lock)
        if current.empty:
            continue
        rates = calculate_historical_rates(full)
        last_date = pd.Timestamp(current.index[-1])
        last_percent = float(current.values[-1])
        days20 = days_until_level(last_percent, 20, rates)
        days0 = days_until_level(last_percent, 0, rates)
        date20 = last_date + timedelta(days=days20)
        date0 = last_date + timedelta(days=days0)
        start = get_cycle_start(full, lock)
        out.append({
            "lock": lock,
            "name": NAMES[lock],
            "full": full,
            "current": current,
            "rates": rates,
            "start": start,
            "last_date": last_date,
            "last_percent": last_percent,
            "date20": date20,
            "date0": date0,
            "life20": max(0, (date20 - start).days),
            "life0": max(0, (date0 - start).days),
        })
    return out

# ============================================================
# PLOT
# ============================================================

def create_plot(df, summary):
    fig = plt.figure(figsize=(15, 9))
    gs = fig.add_gridspec(2, 1, height_ratios=[1, 4])
    ax_bar = fig.add_subplot(gs[0])
    ax = fig.add_subplot(gs[1])

    ax_bar.set_xlim(0, 115)
    ax_bar.set_ylim(-0.5, 2.5)
    ax_bar.axis("off")

    lines, labels = [], []
    life_text = "Projected Full Battery Life\n\n"
    projection_end = pd.Timestamp.today().normalize()
    any_data = False

    for i, s in enumerate(summary):
        lock = s["lock"]
        any_data = True
        dates = s["current"].index
        values = s["current"].values

        line, = ax.plot(
            dates, values, marker="o", markersize=4,
            linewidth=2, color=COLORS[lock],
        )
        lines.append(line)

        future_dates, future_values = project_battery(
            s["last_date"], s["last_percent"], s["rates"]
        )
        if future_dates:
            projection_end = max(
                projection_end, pd.Timestamp(future_dates[-1])
            )
        if len(future_dates) > 1:
            ax.plot(
                future_dates, future_values, linestyle="--",
                linewidth=2, color=COLORS[lock], alpha=0.65,
            )

        y = 2 - i
        ax_bar.barh(y, 100, color="lightgray", height=0.5)
        ax_bar.barh(
            y, s["last_percent"],
            color=battery_color(s["last_percent"]), height=0.5,
        )
        ax_bar.text(
            s["last_percent"] / 2, y, f"{s['last_percent']:.0f}%",
            ha="center", va="center", weight="bold",
        )
        ax_bar.text(102, y, s["name"], va="center")

        labels.append(
            f"{s['name']} | {s['last_percent']:.0f}% "
            f"({s['last_date']:%m/%d/%y}) | "
            f"20%: {s['date20']:%m/%d/%y} | "
            f"0%: {s['date0']:%m/%d/%y} | "
            f"20% life: {format_time(s['life20'])} | "
            f"0% life: {format_time(s['life0'])}"
        )

        life_text += (
            f"{s['name']}\n"
            f"  Start: {s['start']:%m/%d/%y}\n"
            f"  Latest: {s['last_percent']:.0f}% "
            f"on {s['last_date']:%m/%d/%y}\n"
            f"  20%: {s['date20']:%m/%d/%y} "
            f"({format_time(s['life20'])})\n"
            f"  0%:  {s['date0']:%m/%d/%y} "
            f"({format_time(s['life0'])})\n\n"
        )

    ax.axhline(20, linestyle=":", color="gray", linewidth=1.5)
    ax.set_ylim(0, 100)
    ax.set_ylabel("Battery %")
    ax.set_title("Schlage Battery History and Projected Life")
    ax.grid(axis="y", alpha=0.25)

    if not df.empty and df["date"].notna().any():
        plot_start = df["date"].min()
        latest_date = df["date"].max()
    else:
        plot_start = (
            pd.Timestamp.today().normalize() - pd.DateOffset(months=1)
        )
        latest_date = plot_start

    plot_end = max(projection_end, latest_date) + pd.Timedelta(days=7)
    if plot_end <= plot_start:
        plot_end = plot_start + pd.DateOffset(months=3)

    ax.set_xlim(plot_start, plot_end)
    ax.xaxis.set_major_locator(
        mdates.AutoDateLocator(minticks=6, maxticks=14)
    )
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d/%y"))
    fig.autofmt_xdate(rotation=30)

    if lines:
        ax.legend(
            lines, labels, loc="upper left",
            bbox_to_anchor=(1.02, 1.0), fontsize=8, frameon=True,
        )

    fig.text(
        0.72, 0.52, life_text, fontsize=9, va="top", ha="left",
        bbox=dict(
            boxstyle="round,pad=0.5", facecolor="white", alpha=0.95,
        ),
    )

    if not any_data:
        ax.text(
            0.5, 0.5,
            "No battery readings available.\n"
            "Check the Schlage API and data.csv.",
            transform=ax.transAxes, ha="center", va="center",
        )

    plt.subplots_adjust(
        left=0.07, right=0.68, top=0.94, bottom=0.15, hspace=0.25,
    )

    temp_file = PLOT_FILE.with_name(PLOT_FILE.stem + ".tmp.png")
    try:
        fig.savefig(
            temp_file, dpi=300, bbox_inches="tight", format="png",
        )
        os.replace(temp_file, PLOT_FILE)
    finally:
        plt.close(fig)
        if temp_file.exists():
            temp_file.unlink()

    logging.info("Plot saved: %s", PLOT_FILE)

# ============================================================
# README DASHBOARD
# ============================================================

def write_readme(summary):
    today = datetime.today().strftime("%A, %B %d, %Y")
    lines = [
        "# Schlage Battery Monitor",
        "",
        f"Last updated: {today}",
        "",
        "| Lock | Battery | Last reading | Hits 20% | Hits 0% | "
        "Battery start |",
        "|---|---|---|---|---|---|",
    ]
    for s in summary:
        lines.append(
            f"| {s['name']} | **{s['last_percent']:.0f}%** | "
            f"{s['last_date']:%m/%d/%y} | {s['date20']:%m/%d/%y} | "
            f"{s['date0']:%m/%d/%y} | {s['start']:%m/%d/%y} |"
        )
    lines += [
        "",
        "![Battery history and projection](battery_plot.png)",
        "",
        "Runs daily on GitHub Actions. History is in `data.csv`.",
        "A report email is sent every Tuesday.",
        "",
    ]
    README_FILE.write_text("\n".join(lines), encoding="utf-8")
    logging.info("README saved: %s", README_FILE)

# ============================================================
# EMAIL
# ============================================================

def send_email(summary):
    if not EMAIL_SENDER or not EMAIL_PASSWORD or not EMAIL_RECEIVER:
        raise RuntimeError(
            "Set EMAIL_USER and EMAIL_PASSWORD secrets."
        )
    if not PLOT_FILE.exists():
        raise FileNotFoundError(f"Plot not found: {PLOT_FILE}")

    body_lines = ["Schlage battery status report:", ""]
    for s in summary:
        body_lines.append(
            f"{s['name']}: {s['last_percent']:.0f}% "
            f"(20% around {s['date20']:%m/%d/%y}, "
            f"0% around {s['date0']:%m/%d/%y})"
        )
    body_lines += ["", "Chart attached."]

    msg = EmailMessage()
    msg["Subject"] = "Schlage Battery Report"
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECEIVER
    msg.set_content("\n".join(body_lines))

    with open(PLOT_FILE, "rb") as f:
        msg.add_attachment(
            f.read(), maintype="image", subtype="png",
            filename=PLOT_FILE.name,
        )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(EMAIL_SENDER, EMAIL_PASSWORD)
        smtp.send_message(msg)

    logging.info("Battery report email sent.")

# ============================================================
# MAIN
# ============================================================

def main():
    logging.info("Starting battery monitor.")

    df = load_csv()

    try:
        readings = get_battery_levels()
    except Exception:
        logging.exception(
            "Schlage API failed; preserving saved readings."
        )
        readings = {lock: None for lock in LOCKS}

    df = append_today(df, readings)
    df = (
        df.sort_values("date")
        .drop_duplicates("date", keep="last")
        .reset_index(drop=True)
    )
    df.to_csv(FILE_PATH, index=False)
    logging.info("CSV saved: %s", FILE_PATH)

    summary = summarize(df)
    create_plot(df, summary)
    write_readme(summary)

    # Tuesday only; plot and dashboard update on every run.
    if datetime.today().weekday() == 1:
        try:
            send_email(summary)
        except Exception:
            logging.exception("Email delivery failed.")
    else:
        logging.info("Not Tuesday; skipping email.")

    logging.info("Battery monitor finished.")


if __name__ == "__main__":
    main()
