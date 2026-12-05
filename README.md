# Desk Wallpaper

Runs a web page (for example your GitHub Pages clock) as the Windows desktop wallpaper on every screen.

Build: double-click `build.bat`. Run: `app/DeskWallpaper.exe`.

## The one secret: the API field

1. **Wallpaper**: the public page, e.g. `https://you.github.io/clock/`
2. **API**: paste the one **API line** that Apps Script printed when you ran `setup`
   (`https://script.google.com/macros/s/.../exec?key=...`). That is the only address and key there is.

The app opens the wallpaper as `<page>#api=<API line>`, so the page can sync. Nothing else to fill in.

- The API line is saved encrypted with Windows DPAPI (only your Windows user can read it); the config file is in `.gitignore`.
- It travels in the part of the link after `#`, which browsers never send to any server.
- It is never written to the recent-links list or the log (shown as `***`).
- It is only added to the wallpaper's own site, never to another link a screen might use.
- A pasted old link that still ends in `?url=...&key=...` is converted into the API field automatically.
- To change the key: delete `ACCESS_KEY` in the Apps Script Script Properties, run `setup`, and paste the new line.
