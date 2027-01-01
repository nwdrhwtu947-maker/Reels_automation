# Daily 5 Reels Automation · Setup and operations

[Back to the video demos](../README.md) · [First run](#your-first-reel) · [Caption controls](#change-the-caption-style) · [Schedule](#daily-schedule) · [Troubleshooting](#troubleshooting)

## What you review on Telegram

Imagine an interview guest says *“Jaipur ka future sirf Jaipur tak limited nahi hai.”* You want the clip to start where the thought begins, keep the speaker in frame and show the words in Roman script. The editor handles the first cut. Play it once with sound to check the context, then mute it to see whether the captions are easy to follow.

| Telegram button | What happens next |
| --- | --- |
| **Upload IG + FB + YT** | The approval worker reserves the next available publishing slot and sends you the scheduled time. |
| **Re-Edit Style** | Cycle to the next style. Re-edits can use an alternate local track if available. Review the new preview before approving. |
| **Podcast · Marker · Aura Glow** | Request preset 11, 8 or 19 directly. Use the newest preview for approval. |
| **Edit with chat** | Select a pending reel, then type an instruction. Examples: `caption niche`, `preset 19`, `professional editing`, `no music`. |
| **Fix captions** | Render the current preset with the updated font registration and final speech model. |
| **Add podcast link** | Send an authorized YouTube video URL in the configured chat. |
| **Add script** | Submit 8–650 words actually spoken in the selected podcast. A matching excerpt is rendered. Unmatched scripts are rejected; no narration is fabricated. |
| **Reject** | The worker marks the draft as rejected and requests deletion of its release assets. |

The worker is scheduled every 5 minutes (GitHub can delay scheduled runs); a cheap preflight skips editor setup unless messages or due queue work exist and starts after a successful daily reel run. Send /status to test bot processing. Reply to the newest preview or choose Edit with chat; without a selection, edits target the newest pending reel. Use /cancel to clear the selection. Manual workflow dispatch defaults to chat-only, so it processes commands without publishing due scheduled reels. FFmpeg decodes audio to mono 16 kHz PCM before multilingual Whisper transcription, avoiding PyAV decoding conflicts. The caption model defaults to small and retries with base if inference fails or yields no words. Set GL_CAPTION_MODEL only to override it. The first model download can take time.

## How the edit comes together

1. **Find a segment.** [The finder](../agent1_finder.py) reads the configured YouTube channels and looks for usable transcripts. The pipeline considers up to three candidates per run. If a subtitle track is missing or too short, the finder can transcribe the first six minutes of up to three previously unused videos with Faster Whisper. It stops on a rate limit.
2. **Choose the cut.** [The selection script](../agent2_editor.py) uses Gemini to score candidates and prepare the clip details, social caption and first comment.
3. **Frame the speaker.** [The video editor](../editor_4_7.py) trims pauses, tracks faces for the vertical crop, uses conservative visual heuristics to preserve full-frame slides, charts, text-heavy graphics and face-free shots (not a guaranteed detector), and combines the footage with captions, optional B-roll and audio. Check wide shots and conversations with several speakers especially carefully.
4. **Time the words.** Faster Whisper supplies speech timing. The editor keeps Latin words and converts Hindi words into Roman spellings. It uses familiar spellings first, then optional Gemini suggestions and a phonetic fallback. Check names, numbers and mixed-language phrases before posting.
5. **Send a preview.** [The pipeline](../run_pipeline.py) uploads the video and cover to a GitHub Release, sends the Telegram preview and saves the draft in the review queue.
6. **Publish approved clips.** [The worker](../approval_worker.py) processes decisions and calls [the uploader](../agent3_uploader.py) when a slot is due. Where Instagram metrics are available, it also checks views after 48 hours to inform future selections.

## Your first reel

### 1. Prepare your copy

Fork the repository and use the `main` branch. Both workflows push their queue updates to `main`. Before enabling scheduled runs, review the following in your copy.

- Replace `CHANNELS` in [agent1_finder.py](../agent1_finder.py) with sources you have permission to edit and republish. Check the rights for footage, B-roll and music separately.
- Start with an empty review queue. If your fork inherited entries, set `pending_reels.json` to `{}` in your copy before connecting social accounts.
- Allow the workflows to write repository contents so they can update the queue and manage release assets.

**Draft visibility matters.** The pipeline stores media in the `pending-reels` release and commits queue metadata to Git. In a public repository, people can access drafts before Telegram approval. Keep confidential client material out of this setup. If you change storage visibility, check that the publishing platforms can still fetch the media URLs.

### 2. Connect Gemini and Telegram

In your fork, open **Settings → Secrets and variables → Actions → New repository secret**. Add each value under its exact name. Keep credentials out of source files, issues and screenshots.

| Secret | When to add it |
| --- | --- |
| `GEMINI_API_KEY` | For clip analysis and caption processing. |
| `TELEGRAM_BOT_TOKEN` | For the bot that sends previews and receives button taps. |
| `TELEGRAM_CHAT_ID` | For the review chat. Start a conversation with the bot first. |
| `YT_COOKIES` | Optional for authorized sources that require a signed-in session. The finder expects cookie file contents. |
| `PEXELS_API_KEY` | Optional for Pexels B-roll. |

GitHub Actions supplies the workflow token and repository name. The workflow installs Python 3.11, FFmpeg, fonts, Deno and the packages in [requirements.txt](../requirements.txt). The caption renderer also uses Node.js and npm.

### 3. Run a preview before connecting social accounts

1. Enable GitHub Actions in your fork. Open **Actions → Daily 5 Reels Automation → Run workflow** and select `main`.
2. Open the **Run Pipeline** step. Look for `GL captions V3` followed by the preset number and name, then `Sent for approval` with the reel ID.
3. Watch the Telegram preview. Check the opening sentence, speaker crop, caption spelling, music level and final cut.
4. Try **Re-Edit Style** or **Reject** on the test draft. To process the decision immediately, manually run **Telegram Approval, 5-Slot Queue & Auto Upload**. Leave chat_only enabled to test commands without uploading scheduled reels. Uncheck it to also process due uploads.

### 4. Connect the publishing destinations

Add the credentials for the accounts you manage before approving a live upload.

| Destination | Repository secrets |
| --- | --- |
| Instagram Reels | `META_ACCESS_TOKEN`, `IG_USER_ID` |
| Facebook Reels | `META_ACCESS_TOKEN`, `FB_PAGE_ID` |
| YouTube Shorts | `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` |

After the first scheduled upload, read the result for **each platform** in Telegram and check the destination accounts. The worker snapshots fully configured destinations on the first attempt. It requires a receipt from each selected destination. Unconfigured platforms are skipped. An empty destination list requires review.

## Change the caption style

Download [GL-Presets.html](../GL-Presets.html) and open it in a browser to preview the designs. Then edit [caption_preset.txt](../caption_preset.txt) on `main`. Put **one value** in the file and commit the change.

| Value | Result |
| --- | --- |
| `rotate` | Default. Cycles through all 52 presets using the GitHub Actions run number. Run 53 starts again at 1. |
| `random` | Picks a preset for each run. The same style can appear twice. |
| `7` | Locks new daily renders to preset 7. Use any number from 1 to 52. |
| `Attention` | Selects a preset by name. Use the spelling shown in the preview. |

For a consistent client series, pick one style and run a fresh draft. Existing MP4s keep their original captions. If you run the editor yourself, the `GL_CAPTION_PRESET` environment variable takes priority over the file.

### Test all 52 presets locally

With Git, Python 3.11, Node.js, npm, fontconfig and fonts such as DejaVu/Liberation installed, run these commands in a macOS or Linux terminal. This test uses sample words and does not publish a video.

```bash
git clone https://github.com/nwdrhwtu947-maker/Reels_automation.git
cd Reels_automation
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install numpy Pillow
python gl_motion.py
```

The first run may install the canvas dependency through npm. A successful check prints `52 presets passed`. It checks sample frames against the vertical canvas bounds. Watch a real preview to judge readability and timing.

## Studio controls

The default daily workflow and manual trigger stay the same. A fresh draft uses the new logic. Existing MP4 files retain their original edit.

| Stage | Behavior and limits |
| --- | --- |
| Research | Rank recent eligible uploads within each configured YouTube channel using available views, age and recurring title terms. Missing timestamps use a common age estimate. This is a channel sample, not a YouTube-wide chart. |
| Clip selection | Gemini proposes hooks, a mood, spoken keywords, a look and optional stock queries. The editor compares usable candidates and rejects the same source within 45 seconds of a saved start. Model scores are editorial estimates. |
| Camera | The tracker uses visible lower-face motion and a two-sample switch threshold. It cannot identify speakers by voice. Review panels, profile shots and faces near the edges. |
| Graphics | A selected keyword can get an underline or accent while active. Lower-third positioning and Roman Hinglish remain enabled. The cover uses frame sharpness, brightness and face evidence. |
| Color and sound | Gemini suggests neutral, warm, cool or contrast. The renderer adapts exposure to sampled frames. Speech compression, a limiter and short noise swishes are local. |
| Stock footage | Put licensed MP4s with descriptive filenames under `assets/broll/` or configure Pexels. A word match can shift the cutaway to the spoken anchor. Missing footage leaves the speaker visible. |
| Music | Only use authorized audio in `assets/music/` with WAV, MP3 or M4A extensions. A filename starting with the selected mood gets priority. Without a track, the edit uses speech and transition effects. Never commit material you cannot distribute publicly. |
| Feedback | After 48 hours the worker can record Instagram views by creator, mood and preset. Median views from the last 20 samples with at least three observations inform the analysis prompt. No model training or changes to preset rotation occur. |

### Delivery recovery

Use a dedicated Telegram chat. Anyone with access to its inline buttons may be able to approve a draft. The worker checks the chat ID and preview revision. A re-edit stages a new release asset before retiring the previous one.

The worker requires permission to push queue state to main. A non-fast-forward push stops the worker. Check the latest queue and run a fresh worker on main. Never force-push an old queue. Platform requests with a saved receipt are skipped, and uncertain requests are held for manual verification.

1. For `needs_review`, inspect the reel's `delivery` and `destinations` in the queue. Check the actual account before any retry.
2. Keep confirmed IDs. For an already published post with a lost response, record its actual platform ID and mark that destination `sent`. For Instagram also set `ig_media_id`.
3. Only after confirming a post is absent, clear that individual failed receipt. Fix missing credentials first. If the saved destination list is empty, remove that empty field so it can be rebuilt.
4. Once verified, set the item back to `queued` with a future `scheduled_ist` time. Recheck each account after the worker runs.

Use `python -m unittest discover` with the project dependencies installed. The tests use mocks for publishing. No external posts are required.

## Daily schedule

All times below are in India Standard Time (IST). Generation and publishing have separate schedules.

| Task | Scheduled times |
| --- | --- |
| [Generate a draft](../.github/workflows/daily_reels.yml) | 8:15 AM, 11:15 AM, 2:15 PM, 5:45 PM, 8:45 PM |
| [Check approvals and due uploads](../.github/workflows/approve_and_upload.yml) | Every 5 minutes (best effort), after a daily run, or manually |
| [Publishing slots](../approval_worker.py) | 9:00 AM, 12:00 PM, 3:00 PM, 6:30 PM, 9:30 PM |

For example, if the worker processes your approval at 11:45 AM and noon is free, the reel is queued for noon. Actual posting depends on when the worker runs and how long the platform takes to process the upload.

To change draft times, edit the UTC cron entries in the daily workflow. To change publishing times, edit `PRIME_SLOTS_IST` in the worker.

## Troubleshooting

Start with the first failed step in GitHub Actions. A failure during source selection occurs before the editor loads any caption preset.

| Finder message | Next step |
| --- | --- |
| `subtitles empty` or `subtitles too short` | Check whether the next line selects speech. The finder needs more than 1,000 transcript characters. |
| `authentication required` or `cookie error` | Check access to the authorized source and update `YT_COOKIES` privately if needed. |
| `rate limited` | Pause further requests. Repeated retries may prolong the issue. |
| `No usable podcast transcript` | Inspect the diagnostic counts. Check source availability and try a different authorized channel with long-form speech. |

Run `python -m unittest test_finder` with Python 3.11 to test the finder locally using simulated downloads and transcripts.


| What you see | What to check first |
| --- | --- |
| One manual run produced one video | This is expected. The daily schedule starts five separate runs. |
| The captions still look the same | Confirm the run used your latest commit. Check the preset number beside `GL captions V3` and compare the new reel ID with the preview you opened. |
| The video has no captions | Search the render log for `Caption model`. Check the speech and Gemini steps before changing the design. |
| Telegram buttons or links do nothing | Send /status, run the approval workflow in chat-only mode, and inspect Telegram received counts. Code 409 means another poller or a webhook may be using the token; do not delete a webhook without checking its purpose. |
| No Telegram preview arrived | Check whether the run reached `Sent for approval`. If it stopped earlier, inspect the first error in **Run Pipeline**. Verify the bot and chat ID if the send step failed. |
| A button seems unresponsive | Check the latest approval workflow run and confirm the reel ID is still pending. |
| A reel is queued but missing from a platform | Check the assigned IST slot, the worker run after that time and the platform-specific response in Telegram. |

For changes to the caption renderer, start with [gl_motion.py](../gl_motion.py) and [gl_canvas.cjs](../gl_canvas.cjs). For changes to the approval buttons, update [run_pipeline.py](../run_pipeline.py) and the matching handlers in [approval_worker.py](../approval_worker.py) together.

