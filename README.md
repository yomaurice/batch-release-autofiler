# Batch Release Autofiler

Files monthly **הודעת שחרור אצווה לתכשיר רשום** requests on the MOH pharmacy portal
(`pharmaceuticalil.health.gov.il`) from the SAP inspection-lot export.

You log in yourself in a normal browser window: your **ID number and year of birth** are filled in for you,
you type the code sent to your phone, and the app answers the portal's **לאיזה מוסד להתחבר?** page with
**טבע תעשיות פרמצבטיות בע"מ**. The script then fills one form per Excel row, attaches that batch's
documents and, depending on the mode, sends it.

## The portal, step by step

The home page is tab-based, so for every row the app opens the **אצוות** tab, picks **המכון לביקורת ותקינה**
and **אצווה לתכשיר רשום** in the two dropdowns, presses **להגשת הבקשה**, and then walks the wizard:

| Step | What the app does |
|---|---|
| פרטי האצווה | fills מספר אצווה, תאריך ייצור אצווה, תפוגת אצווה → **שלב הבא** |
| פרטי תכשיר | types מספר רישום תכשיר, presses **הצג תכשיר** so the portal fills the rest → **שלב הבא** |
| הוספת צרופות | uploads the batch's files (**בחר קובץ**), ticks the declaration → **שלח בקשה** |

The tab and the two dropdown values are `batch_tab`, `unit_option` and `request_type_option` in
`config.yaml`, in case the portal renames them. The tab is a convenience rather than a requirement:
the portal opens on it, so when its name cannot be matched the app carries on as long as **להגשת הבקשה**
and its dropdowns are on the page.

### Logging in

The app works through the login one page at a time and tells you, in the yellow banner, what it has
already done and what is left for you:

| Page | What happens |
|---|---|
| תעודת זהות + שנת לידה | filled in from the saved login, then **כניסה**. Only ever on an empty form — pressing it again would send a new code and void the one you were sent |
| the code from your phone | yours to type; the app cannot read it |
| לאיזה מוסד להתחבר? | answered with `institute_option` from `config.yaml` — a search box when there are four institutes or more, radio buttons when there are fewer, then **אישור** |

You see the institute question in the app but not when you open the portal yourself, because your own
browser remembers the answer and the app starts a clean one every run.

Every page the app waits on is saved as a `..._login.png` screenshot in `results\screenshots\`, and each
step is written to `results\website_messages.log` — so a login that goes nowhere leaves a record of what
was actually on the screen.

## What it does per row

| Form field | Source |
|---|---|
| מספר אצווה | `Batch` |
| תאריך ייצור אצווה | `MFG Date` |
| תפוגת אצווה | `Expiry Date` |
| מספר רישום תכשיר | `GI External License number`: `IL-` dropped, `.` → `-` (`IL-146.13.33189.00` → `146-13-33189-00`) |
| צרופות | files from the batch folder, chosen by the rules below |
| הצהרה checkbox | ticked |

**One person per run (guard).** You choose who is filing ("Filing as"), and only rows whose
`Usage dec. made by` is that person are loaded, so Esther can't file Gil's batches. After login the app
also reads the portal greeting (`שלום, <name>`). If it doesn't match that person's `portal_name` in
`config.yaml`, the run is blocked before anything is filled.

**Skipped:** blank or totals rows, rows with an empty `UD code`, non-IL licenses, duplicates of an earlier row (same batch + license +
lot date), and batches that were really filed before (see *Submitted requests* below).

**What counts as "already filed".** The log alone is not enough: a batch number can come round again on a
later delivery with the same lot date, which makes a genuinely new batch look like one already filed and
used to have it silently skipped. A batch counts as filed only when its folder holds the confirmation
screenshot the app saved there (`MOH confirmation <batch> <number>.png`). A row whose record says filed but whose folder
has no screenshot is offered as **Ready** again, with a note on the row naming the earlier request and the
folder that has none. One exception: if that earlier run recorded that it could not copy the confirmation
into the folder, the row stays **Skipped**, because then a missing screenshot explains nothing.

**Attachment folder:** searched only inside the user's own folder:
`attachments_root\<user folder>\`. The folder is mapped from the `Usage dec. made by` value under
`users` in `config.yaml` (`folder: Dudi`). Folders look like
`ABITREN TEVA 75MG_3ML 10 AMP 44216 25.05.2026 1802347455 ...`, and the batch must appear in the name
as a whole word. If several folders match, they are **combined and treated as one folder**: the rules
below look at the files of all of them together. Folders whose name carries a *different* date than
**Lot created on** belong to another lot and are left out. If every matching folder carries a different
date, the row is marked `NEEDS_ATTENTION` and the candidates are listed.

**Which files are uploaded.** The first rule that applies wins:

1. A `MOH_SUB` sub-folder exists → every file inside `MOH_SUB` (nothing outside it).
2. A file whose name starts with `OK 3rd P replenish` exists → every file containing that phrase (data
   logger), plus the **latest** file named exactly as the batch (e.g. `44216.pdf`), which is the COA here.
3. A file containing `report-` exists → every file containing `report-`, plus the **latest** file containing `COA`.
4. A file containing `data logger` exists → every file containing `data logger`, plus the **latest** file
   containing `COA`.
5. None of the above → the row is flagged `NEEDS_ATTENTION`. A COA alone is never uploaded.

"Latest" means most recently modified. A rule whose COA is missing is also flagged. Matching ignores case.

**File names the portal accepts.** The new portal rejects an attachment whose name holds anything outside
Hebrew or English letters, digits, space and `( ) . _ -`, or that is longer than 100 characters — so a
comma, `&`, `#`, `:` or an apostrophe in the name is enough to be refused. (Brackets, dots, underscores
and hyphens are fine; this is the portal's own rule, read from its uploader settings and kept as
`upload_name_pattern` in `config.yaml`.) What happens to such a file depends on the rule that found it:

- **Inside a `MOH_SUB` folder:** the file is **renamed on the share itself**, since those files exist only to
  be filed. It keeps the `<product number> <n>.pdf` naming, with `-2`, `-3` appended if that name is taken.
  A dry run uploads the files to the form as well, so a `MOH_SUB` file can be renamed during a dry run too.
- **Found by any of the other rules:** the file is **never renamed on the share**. It is copied to
  `results\renamed uploads\<date>_row<n>_<batch>\` under a name the portal takes, and that copy is what is
  uploaded.

Either way the new name is the product's registration number plus the file's place in the request, e.g.
`146-13-33189-00 2.pdf`, and the row's message and the *Submitted requests* log show
`original name.pdf -> 146-13-33189-00 2.pdf`, so every upload is traceable back to the file it came from.

The portal also takes **PDFs only, at most 15 MB each**. A chosen file that is neither is reported on the
row instead of failing silently on send.

**Nothing is reported as sent unless the portal confirmed it.** A row is marked **Sent** only when the portal
answered with its confirmation text (`התקבלה בקשה...`) or with a request number. Otherwise the row gets the
status **Not confirmed** (red, like Failed): **שלח בקשה** was pressed, but nobody can tell whether the request
arrived, so a person has to look in the portal for that batch before it is filed again. Such a request is
deliberately **not** written to the *Submitted requests* log, so the app never claims a batch was filed.

**The request number** is read from the confirmation page and, when the page does not spell it out, from the
portal's own reply to the send call, so it no longer comes out blank; the portal's new wording
(`...אצווה שמספרה : 12345`) is recognised too. If the request is confirmed but the number still cannot be
read, the row says so instead of pretending.

**After a real send**, the confirmation page (with its request number) is screenshotted into
`results\screenshots\`, and a copy is saved **into the batch's own folder(s)** as
`MOH confirmation <batch> <number>.png`. When one submission covers several of the batch's folders, each of
them gets its own copy, and a folder that refuses the copy no longer costs the others theirs: the row says
how many folders were reached and names any that failed. Dry runs never do this.

**Submitted requests log.** Every confirmed request is added to `results\Submitted requests.xlsx` (newest
first): time, MOH request number, batch, product, license, dates, who filed it, the SAP export, the files
uploaded, the screenshot and the batch folder(s). It is one cumulative file across all runs. It is safe to
keep it open in Excel: each submission is first recorded in `results\submissions.jsonl` (never opened by
people; it also keeps which folders the confirmation screenshot actually reached, for the "already filed"
check above), and the Excel
file is rebuilt from it. If it is open at that moment, an up-to-date `Submitted requests - updated copy.xlsx`
is written instead, and the main file catches up as soon as it is closed (or when you click **Submitted
requests** in the app).

## Setup on a PC (once)

Needs **Git**, **Python 3.11+** (with the `py` launcher) and **Google Chrome**.

```bat
cd C:\
git clone https://github.com/yomaurice/batch-release-autofiler
```

Then double-click **`start.bat`** in that folder. The first time it creates the Python environment and
installs the packages (a minute or two), then opens the app. Create a desktop shortcut to `start.bat` if
you like.

In the app, click **⚙ Settings** and fill in:
- **Attachments root**: the S: folder that holds one sub-folder per person
  (`S:\Batch ready for release\AA Pending QP Release\AA RELEASED & BEFORE MOH PORTAL`).
- **People who file**: for each person, their SAP user (as in `Usage dec. made by`), their sub-folder, and
  their **portal name**, exactly as in the portal's `שלום, ...` greeting.
- **Run modes**: which modes the app offers, and which one is selected when it opens.

Settings are saved in `config.yaml` (not in git, so each PC keeps its own). **Open config file** in Settings
shows the file itself. The app uses your installed Chrome, so `playwright install` isn't needed.

**Login details (optional, once per person and PC).** In the app, choose your name and click **Login
details**. Your **ID number (ת.ז) and year of birth** are saved encrypted in **Windows Credential Manager**,
for your Windows account only, never in a file. Each run then fills them on the MOH identification page, and
you type only the code sent to your phone. Anything saved for the old portal (username + password) is
deleted the moment you save the new details.

### Updating to a new version

```bat
cd C:\batch-release-autofiler
git pull
```

Then start the app with `start.bat` as usual. It installs any new packages by itself. Your `config.yaml`,
saved logins and `results\` are kept.

## Monthly use — the app

Double-click **`start.bat`**. The first time, it sets up Python packages, which takes a minute.

0. Pick your name under **Filing as** (top right).
1. **Browse…** to the month's SAP export. It is checked straight away: every one of your rows is shown,
   colour-coded **Ready** / **Needs attention** / **Skipped**, with the files that will be uploaded and
   the reason for anything not ready. Double-click a row to open its folder.
2. Pick a **mode**: *Dry run* (fill only, never send), *Ask before each send*, or *Send all*. Which modes
   are offered, and which one is selected at start-up, is set under **Run modes** in Settings (e.g. offer
   only *Send all* once things are stable).
3. **Start**. This files every Ready row, or only the rows you selected (Ctrl/Shift-click). Chrome opens.
   Your ID number and year of birth are filled in if saved. Type the code sent to your phone, then click
   **I'm logged in** in the yellow banner; the app then answers the institute page itself. In *ask* mode the banner shows
   **Send it / Don't send** for each filled form. **Stop** finishes the current request and stops.
   Each row ends as **Sent**, **Filled (dry run)**, **Not confirmed**, **Failed** or **Not sent**.
   **Not confirmed** is the one that needs a person: look in the portal whether that batch arrived.

Every check and run is saved as an Excel file in `results\` (**Open results folder**).

### Command line (same engine)

```bat
.venv\Scripts\python run.py plan   "...\05.10.26.XLSX"
.venv\Scripts\python run.py submit "...\05.10.26.XLSX" --user DSABAG01 [--mode dry-run|confirm|auto] [--limit 1] [--rows 4 7]
```

## Testing without the real share

```bat
.venv\Scripts\python tools\make_test_tree.py "...\05.10.26.XLSX" --limit 12
```

This creates `test_data\s_drive\<user folder>\<PRODUCT> <batch> <dd.mm.yyyy> <delivery>\` with dummy
PDFs. The rows cycle through the attachment cases (MOH_SUB / replenish / report- / data logger / nothing), so
`plan` shows each rule working.

## When a run goes wrong

Everything the app does is appended to `results\run.log`: which rows were filled, every step of the
login, what the website said, what went up under which name, what the portal answered when the request
was sent, and the full traceback of anything that failed. It is rotated at 2 MB and kept for three turns,
so it is the history of the install rather than of one run.

**Save diagnostics** (next to *Open results folder*) packs that log together with
`website_messages.log`, `app_errors.log`, `submissions.jsonl`, your `config.yaml`, the three newest
result workbooks and the 40 newest screenshots into one
`results\diagnostics_<date>.zip` to send on. It asks first whether to include the screenshots: they say
far more about what went wrong, but the ones taken during login show the ID number that was typed.

Nothing in the bundle holds a password or a year of birth — the saved login lives in Windows Credential
Manager, which the app never writes to a file.

## Calibrating the form (first run)

The form fields are located by their Hebrew labels, a best guess made from a screenshot. If a field
isn't found:

```bat
.venv\Scripts\python run.py inspect
```

Log in, open the form and press Enter. This writes `results\form_controls.json` and a screenshot. Then put
the right selectors under `selectors:` in `config.yaml` (see the comments there).

## Notes

- Each run opens a fresh browser session, so you log in (ID number, year of birth, phone code) at the start
  of every run. Old session cookies made the MOH login gateway hang.
- Between requests the app answers the portal's "תוקף הדף עומד לפוג" prompt with **המשך פעילות**, so a long
  run is not logged out halfway.
- Nothing is sent in `plan` or `dry-run` mode.
- On the attachments share (S:), the only things ever written are the confirmation screenshot, saved into a
  batch folder after a real send, and the rename of a `MOH_SUB` file whose name the portal would refuse.
  Everything else stays in the project folder (`results\`, `test_data\`).
  Each generated test tree logs its folders in `test_data\<root>\_test_tree_manifest.csv`.
- To switch from testing to the real share, change `attachments_root` in `config.yaml`. Nothing else changes.
- A failed row is screenshotted and the run carries on. Check the `results_*.xlsx` workbook at the end.
- **Website popups.** Every popup or message box the portal shows during a run (also ones that close again
  by themselves) is written to `results\website_messages.log`, with the time, row and batch. An error popup
  (`שגיאה`, ...) stops that request: it is marked **Failed** with the website's own message, and the run
  moves on to the next one. Such errors can be the portal's fault, but they are always recorded.
- `results\` is per PC: the *Submitted requests* log and the "already filed" check only know about
  requests sent from that PC.
