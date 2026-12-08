"""drivelinux.trayapp — system tray observer process (design ②③, US3).

The tray is a SEPARATE process (`python -m drivelinux.trayapp`) that observes
state.json read-only. It never talks to Proton Drive, never invokes the CLI,
never touches systemctl (WA-3). The daemon knows nothing about the tray.
"""
