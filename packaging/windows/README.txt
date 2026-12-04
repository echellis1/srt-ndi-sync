SRT NDI Sync for Windows
========================

1. Install NDI Tools from https://ndi.video/tools/ (it includes the NDI runtime).
   If NDI Tools is already installed, skip this.
2. Unzip this folder anywhere you can write to (Desktop, Documents, C:\SrtSync).
   Keep the files together: SrtSync.exe runs the Python and GStreamer in python\.
3. Double-click SrtSync.exe. The admin page opens at http://localhost:8080.
   Close the black window (or press Ctrl+C in it) to stop.

Settings are saved in config.json in this folder.
Windows Firewall will ask to allow Python on first run: allow it on private
networks, or cameras (SRT listener ports 9001-9004) and vMix (NDI) can't connect.

Options: SrtSync.exe --port 8090   (another admin port)
         SrtSync.exe --sink test   (no NDI output, for checking sync)
         SrtSync.exe -v            (more logging)

Windows' built-in time service is loose. For frame-accurate sync, point this PC
at the same NTP server as the cameras (Meinberg NTP, or w32tm; see the README on GitHub).
