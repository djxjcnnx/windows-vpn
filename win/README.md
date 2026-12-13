# ARASH VPN for Windows

A small Windows app around the Aether core by CluvexStudio (AGPL-3.0). Publish your source under the same license, credit the core and keep your own name.

## Get ARASH-VPN.exe (no Python needed)
1. Create a GitHub repository and upload everything in this folder, including `.github`.
2. Open the **Actions** tab and run **Build Windows** (it also runs on every push, about 3 to 6 minutes).
3. When it is green, open the run and download **ARASH-VPN-windows** (a zip with `ARASH-VPN.exe`).
4. Run the exe. Windows SmartScreen may warn about an unknown publisher: More info, then Run anyway.

## How it works
- Pick a country (or "best ping") and press the big button. It starts `aether.exe --h3 --handshake-via <CC>`, then sets the Windows system proxy to it. No admin rights needed.
- The system proxy applies to browsers and apps that follow Windows proxy settings. Apps that ignore it (some games, some desktop apps) are not covered; this is a proxy mode, not a full TUN VPN.
- Buttons "Set system proxy" and "Clear system proxy" do it by hand. The proxy is cleared automatically on disconnect or exit, and restored after a crash on the next start.
- Needs Windows 10/11 with WebView2 (already part of Windows 11 and most Windows 10). Without it the app opens in your default browser.
- Not every country works from every line; use "test ping" and drop the ones that fail (edit `COUNTRIES` in `main.py`).

Never run on real Windows by the author. If the build or the app fails, send the error text.
