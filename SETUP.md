# Setup — Schlage Battery Monitor on GitHub (free)

Do this on your Chromebook or a computer, not the phone. About 15 minutes.

## Before you start

1. Change your Schlage password in the Schlage Home app
   (the old one was pasted into a chat).
2. Revoke the old Gmail app password and make a new one:
   Google Account → Security → App passwords.
   Name it "battery monitor". You will paste it into GitHub in step 4.
   It is only used to email you the Tuesday report.

## 1. Create a free GitHub account

- Go to github.com and click Sign up.
- Use your Gmail address. Pick any username.

## 2. Create a private repository

- Click the + at the top right, then "New repository".
- Repository name: `schlage-battery-monitor`
- Choose **Private**.
- Do NOT check any of the "initialize" boxes.
- Click "Create repository".

## 3. Upload the files

- Unzip `schlage-battery-monitor-github.zip` on your computer.
- On the new repository page, click "uploading an existing file"
  (or Add file → Upload files).
- Drag in everything from the unzipped folder, **including the
  `.github` folder**. If you cannot see `.github`, press Ctrl+H
  in the file picker to show hidden folders, or drag the whole
  unzipped folder's contents.
- Click "Commit changes".

Files that must be there:
`monitor.py`, `requirements.txt`, `data.csv`, `README.md`,
`battery_plot.png`, `SETUP.md`, and `.github/workflows/daily.yml`.

## 4. Add your four secrets

In the repository: **Settings → Secrets and variables → Actions →
New repository secret**. Add these four, one at a time:

| Name | Value |
|---|---|
| `SCHLAGE_USERNAME` | your Schlage account email |
| `SCHLAGE_PASSWORD` | your new Schlage password |
| `EMAIL_USER` | your Gmail address |
| `EMAIL_PASSWORD` | the new Gmail app password (16 letters) |

Secrets are encrypted. Nobody can read them back, not even you.

## 5. Test it

- Click the **Actions** tab.
- If GitHub asks, click "I understand my workflows, enable them".
- Click "Schlage Battery Monitor" on the left.
- Click "Run workflow" → "Run workflow".
- Wait about a minute. A green check means it worked.
- Go back to the repository home page. The dashboard table and
  chart should show today's date.

If it fails, click the failed run and read the red step — usually
a mistyped secret. Fix the secret and run it again.

## 6. Cancel PythonAnywhere

Once the GitHub run works and tomorrow's automatic run appears in
the Actions tab, cancel the paid PythonAnywhere plan. Keep the
account until you have seen a Tuesday email arrive from GitHub.

## How it runs from then on

- Every day at 9:00 AM Eastern (10:00 in summer) it reads the
  three locks, adds a row to `data.csv`, redraws the chart, and
  updates the dashboard on the repository home page.
- Every Tuesday it emails you the report with the chart attached.
- Bookmark the repository page on your phone for the dashboard.

## Notes

- GitHub pauses scheduled runs if a repository has no activity
  for 60 days. This one commits every day, so it stays active.
- If you change your Schlage or Gmail password later, update the
  matching secret in Settings → Secrets and variables → Actions.
