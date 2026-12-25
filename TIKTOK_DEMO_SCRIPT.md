# Deploying Publicly on Render (Free) + Recording Your TikTok Demo Video

## Step 1: Deploy AI Caption Studio to Render (Free HTTPS Domain)
1. Push this `newAi` folder (excluding `.env`, `credentials.json`, and `data/` — already protected by `.gitignore` and `.dockerignore`) to a **private or public GitHub repo**, e.g. `multibot-caption-studio`.
2. Go to [render.com](https://render.com) → sign in with GitHub → **New + → Web Service** (or **Blueprint** to auto-read `render.yaml`).
3. Select your repo → Runtime: **Docker** → Plan: **Free**.
4. Add these **Environment Variables** in Render:
   - `PUBLIC_BASE_URL` = `https://<your-service>.onrender.com` *(no trailing slash)*
   - `TT_CLIENT_KEY` = your TikTok **Sandbox** Client Key *(swap to Production key after approval)*
   - `TT_CLIENT_SECRET` = your TikTok **Sandbox** Client Secret
   - `TT_PRIVACY_LEVEL` = `SELF_ONLY`
   - `GOOGLE_CREDS_JSON` = paste the full raw JSON contents of `credentials.json` on one line
   - `GEMINI_API_KEY` = *(optional, if using Gemini billing/free tier)*
   - `OPENAI_API_KEY` = *(optional, alternative)*
5. Click **Create Web Service**. Within 2–3 minutes, your app is live at:
   - **App / Website URL:** `https://<your-service>.onrender.com`
   - **Privacy Policy:** `https://<your-service>.onrender.com/site/privacy.html`
   - **Terms of Service:** `https://<your-service>.onrender.com/site/terms.html`
   - **OAuth Redirect URI:** `https://<your-service>.onrender.com/api/tiktok/callback`

## Step 2: Match Your Domain in TikTok Developer Portal
- Under **Sandbox → Login Kit → Redirect URI**, add:
  `https://<your-service>.onrender.com/api/tiktok/callback`
- Under **Production → App details**:
  - **Website URL:** `https://<your-service>.onrender.com`
  - **Privacy Policy URL:** `https://<your-service>.onrender.com/site/privacy.html`
  - **Terms of Service URL:** `https://<your-service>.onrender.com/site/terms.html`

> **Verify scopes before recording:** Make sure your Production app ONLY lists the scopes you demonstrate in the video (`user.info.basic`, `video.publish`, `video.upload`).

## Step 3: 60–90 Second Demo Video Script (One Continuous Take)
Record your browser screen (MP4 or MOV, under 50 MB) using Windows **Snipping Tool** or **Xbox Game Bar (Win+G)**:
1. **0:00–0:10** — Start on `https://<your-service>.onrender.com` (make sure the address bar is visible!). Click **Sync Google Sheet** to show real `ContentCalendar` items loading.
2. **0:10–0:25** — Click **TikTok: Authorize** → **Generate TikTok Login Link** → open TikTok OAuth consent screen showing `user.info.basic`, `video.publish`, and `video.upload` → click **Authorize** → watch it redirect automatically back to your Render URL!
3. **0:25–0:35** — Click the green **`TikTok: @username`** button to show the loaded TikTok creator nickname, avatar, and privacy options (`user.info.basic` + Creator Info guidelines).
4. **0:35–0:55** — Select `SHEET1-R2` (or `PST-2026-001`), click **Improve Existing Content** (showing Original vs. AI-Improved comparison), edit if desired, and click **Save & Approve for Scheduled Publishing**.
5. **0:55–1:15** — Choose **`TikTok Draft / Inbox (Public OK)`** → click **Post to TikTok** → show the success toast (`video.upload`).
6. **1:15–1:30** — *(If requesting `video.publish` too)* Switch to **`TikTok Direct Post (SELF_ONLY)`** → click **Post to TikTok** → show success toast (`video.publish`) — and briefly show the uploaded draft/post inside TikTok!
