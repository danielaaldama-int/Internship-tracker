# Internship Tracker

A free website that checks company job boards and USAJOBS every day and lists
US internships in your fields: legal, consulting, research, advocacy, media,
government, journalism, criminal justice, investigation, social impact, forensic.

On the site you can search, filter by field, see what's new, and track each role
(Saved / Applied / Follow up / Interview / Rejected). Your tracker is stored in
your own browser, and you can export it to CSV.

## Deploy (about 10 minutes, free)

1. Create a GitHub account if you don't have one, then make a **new public repository**.
2. Upload everything in this folder to it, including the hidden `.github` folder.
   (Easiest: unzip, then drag all the contents into the repo page on github.com. If the
   hidden folder won't drag, use "Add file > Create new file" and type
   `.github/workflows/update.yml`, pasting in that file's contents.)
3. In the repo, go to **Settings > Pages**. Under "Build and deployment", set Source to
   **Deploy from a branch**, Branch **main**, folder **/docs**. Save.
4. Go to the **Actions** tab, open **Update internships**, and click **Run workflow**.
   After about a minute `docs/jobs.json` fills in. Your site is at
   `https://YOUR-USERNAME.github.io/YOUR-REPO/`.

From then on it refreshes itself every day.

## Add federal jobs (USAJOBS)

Government internships (including Pathways) come from USAJOBS, which needs a free key.

1. Request one at https://developer.usajobs.gov/APIRequest/ (uses your email).
2. In your repo: **Settings > Secrets and variables > Actions > New repository secret**.
   Add `USAJOBS_API_KEY` (the key) and `USAJOBS_EMAIL` (the email you registered with).

## Make the employer list better

The starter list in `config.json` is a guess at employers relevant to your fields.
Employer board names are not guaranteed to be right, so first prune it:

```
python scripts/fetch_jobs.py --validate
```

(Or run the workflow and read the log; failed boards are also listed at the top of the site.)
Delete entries that fail. To add an employer, find its careers page and look at the link:

- `boards.greenhouse.io/NAME` or `job-boards.greenhouse.io/NAME` -> source `greenhouse`, token `NAME`
- `jobs.lever.co/NAME` -> source `lever`, token `NAME`
- `jobs.ashbyhq.com/NAME` -> source `ashby`, token `NAME`

Many law firms, agencies, and big nonprofits use other systems (Workday, iCIMS, their own
sites) that this tool can't read. For those, use the "Search other boards directly" links at
the bottom of the site, and message people directly as in the guide you shared.

## Tuning

- `fields` in `config.json`: keywords that decide which field tags a title gets.
- `intern_regex` / `exclude_regex`: which titles count as internships.
- `us_only`: set to `false` to include non-US postings.
- A role only shows up if its title looks like an internship, so odd titles can be missed.

## Preview locally

```
python scripts/fetch_jobs.py --demo
cd docs && python -m http.server 8000
```
Then open http://localhost:8000 (opening index.html by double-clicking won't work).
Run `python scripts/fetch_jobs.py` instead of `--demo` for real data.
