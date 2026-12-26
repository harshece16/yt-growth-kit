# ytg for Chrome

A panel on YouTube video, Shorts and channel pages. It needs no API key and no sign-in.

| Page | What the panel shows |
|---|---|
| Video or Short | views an hour since upload, views against the channel's usual for that format, likes per 100 views, the title checklist, the description and tags checklist, and the tags |
| Channel | usual views for long videos, Shorts and live streams, uploads in the last 30 days, and the newest uploads running at 1.5x or more |

"Usual" is the middle value of the channel's other newest uploads of the same format (up to 14). YouTube's
public feed lists only the newest 15 per format, and young videos pull that middle down. `ytg.py outliers`
reads 50 and is the better number when the two disagree. The checklists are the same rules of thumb as
`ytg.py title` and `ytg.py video`. Nothing here predicts views.

## Install

1. Download `ytg-extension.zip` from the [latest release](https://github.com/harshece16/yt-growth-kit/releases/latest) and unzip it, or clone this repo.
2. Open `chrome://extensions` and switch on **Developer mode**.
3. Click **Load unpacked** and pick the `extension` folder.

It works for every YouTube account signed in to that Chrome profile. Repeat the steps in each other profile.
Hide the panel with its **Hide** button; Chrome remembers the choice.

Check the code: `node extension/ytg.js` prints `selftest ok`.

## Privacy

- It runs only on `https://www.youtube.com/*` and asks for no other permission.
- It reads the video or channel page you have open, and fetches YouTube's public upload feeds for that channel from youtube.com.
- It sends nothing to any other server. There is no account, no analytics and no tracking.
- It stores one value in the page's local storage: whether the panel is hidden.

## Chrome Web Store listing

- Name: ytg: growth notes for YouTube
- Summary: On any YouTube video or channel: views an hour, how it runs against the channel's usual, and a title and description checklist.
- Category: Tools
- Single purpose: show public statistics and a title and description checklist for the YouTube video or channel page that is open.
- Host permission reason: the content script reads the open youtube.com page and YouTube's public feeds for that channel.
- Data use: collects no user data.
- Screenshots: `docs/extension.png` and `docs/extension-channel.png` (1280 x 800).

Not affiliated with YouTube or Google. YouTube is a trademark of Google LLC.
