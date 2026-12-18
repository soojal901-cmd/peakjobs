# PEAKJOBS

Minimalist English job board with an automated GitHub Actions AI pipeline.

## Setup on GitHub

1. **Add your Gemini API Key as a Repository Secret**
   - Go to **Settings -> Secrets and variables -> Actions -> New repository secret**.
   - Name: `GEMINI_API_KEY`
   - Value: your Gemini API key.

2. **Enable GitHub Pages**
   - Go to **Settings -> Pages**.
   - Under **Build and deployment -> Source**, select **GitHub Actions**.

3. **Automation Schedule**
   - The workflow [`.github/workflows/peakjobs-pipeline.yml`](.github/workflows/peakjobs-pipeline.yml) runs automatically every hour between **9:00 AM and 6:00 PM PKT (UTC+5)** (`cron: 0 4-13 * * *`).
   - You can also run it anytime manually from the **Actions** tab via **Run workflow**.
