# When podcast discovery fails

Open **Actions → Daily 5 Reels Automation → Run Pipeline** on a new run of main. Check the yt-dlp and yt-dlp-ejs versions and the first failed source. A failed discovery run never reaches the editor.

- **Missing JS runtime / JS challenge failed** — check the Deno setup step and the installed yt-dlp and yt-dlp-ejs versions. Install requirements together.
- **Cookie error** — the optional YT_COOKIES Actions secret accepts a Netscape cookie file. Remove an invalid secret for public-only discovery. Never paste cookies in logs, issues or commits.
- **Rate limited** — let the scheduled run try later. Avoid repeated manual retries.
- **Access denied / authentication required** — check source permissions. Only process material you are authorized to use.
- **download failed** — the error did not match a known category. This alone cannot identify a cookie problem.

## Optional MP4 backup

This repository is public. Use only podcasts you can publish publicly in full. Never attach private footage.

1. Under **Releases**, publish a release with the exact tag `podcast-inbox`. Keep it separate from the pending reels release.
2. Attach an MP4 containing video and clear speech. For example, `GL_Media_House--Startup_Lessons_01.mp4`. Use letters, digits, dots, hyphens and underscores. The text before the double hyphen becomes the credit. Give every episode a unique filename and keep it available for Telegram re-edits.
3. The daily workflow checks this release after six unsuccessful video scans, on a rate limit, or when discovery ends empty. It tries up to three eligible files, transcribes up to six minutes per file and uses the same editing and approval flow. If no backup is available it continues normal discovery unless rate limited.

A valid source still needs enough speech for a 45-second excerpt, a working Gemini key and the existing Telegram settings. If nothing is usable the job fails visibly.
