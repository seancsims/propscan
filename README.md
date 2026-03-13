# PropScan — NBA Intelligence Dashboard

Live NBA prop betting analytics. Auto-updates daily at 12 PM ET.

## Setup (one time)

### 1. GitHub Secret
Go to your repo → Settings → Secrets → Actions → New secret:
- Name: `ODDS_API_KEY`
- Value: `708e162bb7affce3d36a4a405f8f6672`

### 2. Netlify
- Go to netlify.com → Add new site → Import from GitHub
- Select this repo
- Build command: (leave blank)
- Publish directory: `.`
- Click Deploy

### 3. Done
Netlify gives you a public URL like `https://propscan-abc123.netlify.app`
Share that with anyone.

## How it works
- GitHub Actions runs `nba_streak_scanner_v3.py` every day at 12 PM ET
- Fetches live FanDuel lines from The Odds API
- Commits fresh `propscan_data_latest.json` to this repo
- Netlify auto-deploys the updated JSON within ~30 seconds
- Dashboard loads fresh data on every visit

## Manual trigger
Go to GitHub repo → Actions → Daily PropScan Update → Run workflow
